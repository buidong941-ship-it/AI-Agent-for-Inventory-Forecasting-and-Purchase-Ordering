"""Kênh thông báo & duyệt: Console (demo/test) và Telegram bot (giao diện chat chính)."""
from __future__ import annotations

from .telegram_bot import TelegramBot

TelegramNotifier = TelegramBot  # tên cũ, giữ tương thích


class ConsoleNotifier:
    """Ghi tin nhắn ra bộ nhớ/stdout – dùng cho demo và kiểm thử."""

    name = "console"

    def __init__(self, echo: bool = False):
        self.sent: list[dict] = []
        self.echo = echo

    def send_approval_request(self, po_ids: list[str], message: str) -> None:
        self.sent.append({"type": "approval", "po_ids": po_ids, "message": message})
        if self.echo:
            print(message)

    def send_alert(self, message: str) -> None:
        self.sent.append({"type": "alert", "message": message})
        if self.echo:
            print(message)

    def send_to_supplier(self, supplier: dict, text: str) -> None:
        self.sent.append({"type": "supplier", "supplier": supplier.get("name"), "message": text})


def make_notifier(settings, service_factory=None):
    if settings.telegram_token and settings.telegram_chat_id:
        if service_factory is None:
            from ..service import InventoryService

            def service_factory():
                return InventoryService(settings=settings)

        return TelegramBot(settings.telegram_token, settings.telegram_chat_id, service_factory=service_factory,
                           allowed_users=settings.telegram_allowed_users)
    return ConsoleNotifier(echo=True)
