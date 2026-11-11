"""Scheduler + Telegram bot trong một tiến trình.

- Thứ Hai 6:00: quy trình đặt hàng tuần → gửi thẻ đơn có nút Duyệt/Sửa/Từ chối lên Telegram
- Hằng ngày 7:00: cảnh báo hàng sắp hết
- Luồng chính: Telegram long polling (nhận nút bấm & câu hỏi). Không có Telegram → chỉ chạy lịch.

Chạy: python -m src.scheduler
"""
from __future__ import annotations

import logging
import time

from apscheduler.schedulers.background import BackgroundScheduler

from .config import get_settings
from .notify.channels import TelegramBot, make_notifier
from .service import InventoryService
from .workflows import run_daily_alert, run_weekly

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scheduler")


def main():
    settings = get_settings()
    notifier = make_notifier(settings)
    sched = BackgroundScheduler(timezone="Asia/Ho_Chi_Minh")

    def weekly_job():
        out = run_weekly(InventoryService(settings=settings), notifier=notifier)
        log.info("weekly run %s: %s", out["run_id"], out["pending"])

    def daily_job():
        log.info("daily alert: %s", run_daily_alert(InventoryService(settings=settings), notifier).get("alerts"))

    sched.add_job(weekly_job, "cron", day_of_week="mon", hour=6, minute=0, id="weekly")
    sched.add_job(daily_job, "cron", hour=7, minute=0, id="daily")
    sched.start()
    log.info("Scheduler started")
    if isinstance(notifier, TelegramBot):
        notifier.run_forever()
    else:
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
