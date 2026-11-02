"""Scheduler: Thứ Hai 6:00 chạy quy trình tuần; 7:00 hằng ngày cảnh báo hết hàng; poll Telegram mỗi 10 giây.

Chạy: python -m src.scheduler
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from .agent.runner import InventoryAgent
from .agent.tools import AgentToolkit
from .config import get_settings
from .notify.channels import TelegramNotifier, make_notifier
from .service import InventoryService
from .workflows import run_daily_alert, run_weekly

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scheduler")


def main():
    settings = get_settings()
    notifier = make_notifier(settings)
    sched = BlockingScheduler(timezone="Asia/Ho_Chi_Minh")

    def weekly_job():
        out = run_weekly(InventoryService(settings=settings), notifier=notifier)
        log.info("weekly run %s: %s", out["run_id"], out["pending"])

    def daily_job():
        log.info("daily alert: %s", run_daily_alert(InventoryService(settings=settings), notifier))

    sched.add_job(weekly_job, "cron", day_of_week="mon", hour=6, minute=0, id="weekly")
    sched.add_job(daily_job, "cron", hour=7, minute=0, id="daily")
    if isinstance(notifier, TelegramNotifier):
        def poll_job():
            svc = InventoryService(settings=settings)
            notifier.poll(svc, agent_factory=lambda: InventoryAgent(AgentToolkit(svc, notifier=notifier)))

        sched.add_job(poll_job, "interval", seconds=10, id="telegram_poll", max_instances=1)
    log.info("Scheduler started")
    sched.start()


if __name__ == "__main__":
    main()
