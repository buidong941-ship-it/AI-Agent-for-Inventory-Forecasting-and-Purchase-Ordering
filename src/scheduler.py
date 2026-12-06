"""Scheduler + Telegram bot trong một tiến trình.

- Thứ Hai 6:00: quy trình đặt hàng tuần → gửi thẻ đơn có nút Duyệt/Sửa/Từ chối lên Telegram
- Hằng ngày 7:00: cảnh báo hàng sắp hết
- Luồng chính: Telegram long polling (nhận nút bấm & câu hỏi). Không có Telegram → chỉ chạy lịch.

Chạy: python -m src.scheduler
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

from .config import get_settings
from .notify.channels import TelegramBot, make_notifier
from .service import InventoryService
from .workflows import run_daily_alert, run_weekly
from .operations import backup

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scheduler")


def main():
    settings = get_settings()
    notifier = make_notifier(settings)
    sched = BackgroundScheduler(timezone="Asia/Ho_Chi_Minh")

    def weekly_job():
        service = InventoryService(settings=settings)
        try:
            out = run_weekly(service, notifier=notifier)
            log.info("weekly run %s: %s", out["run_id"], out["pending"])
        finally:
            service.close()

    def daily_job():
        service = InventoryService(settings=settings)
        try:
            log.info("daily alert: %s", run_daily_alert(service, notifier).get("alerts"))
            problems = service.q("SELECT po_id,status FROM dispatches WHERE status IN ('unknown','sending','failed')")
            if len(problems):
                notifier.send_alert(f"Có {len(problems)} đơn cần kiểm tra gửi/đối soát; mở Vận hành trên dashboard")
        finally:
            service.close()

    def backup_job():
        service = InventoryService(settings=settings)
        try:
            name = datetime.now().strftime('%Y%m%d-%H%M%S') + '.db'
            backup(service.conn, str(Path(settings.db_path).parent / 'backups' / name))
        finally:
            service.close()

    sched.add_job(weekly_job, "cron", day_of_week="mon", hour=6, minute=0, id="weekly", coalesce=True, misfire_grace_time=3600)
    sched.add_job(daily_job, "cron", hour=7, minute=0, id="daily", coalesce=True, misfire_grace_time=3600)
    sched.add_job(backup_job, "cron", hour=3, minute=0, id="backup", coalesce=True, misfire_grace_time=3600)
    sched.start()
    log.info("Scheduler started")
    if isinstance(notifier, TelegramBot):
        notifier.run_forever()
    else:
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    main()
