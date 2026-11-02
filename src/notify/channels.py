"""Kênh thông báo & duyệt: Console (demo/test) và Telegram Bot API (nút Duyệt / Từ chối)."""
from __future__ import annotations

import json
import logging

log = logging.getLogger(__name__)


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


class TelegramNotifier:
    """Gửi đề xuất qua Telegram, kèm inline keyboard; xử lý callback duyệt/từ chối bằng long-polling."""

    name = "telegram"

    def __init__(self, token: str, chat_id: str, timeout: int = 20):
        import requests

        self.requests = requests
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = chat_id
        self.timeout = timeout
        self.offset = None

    def _post(self, method: str, payload: dict) -> dict:
        r = self.requests.post(f"{self.base}/{method}", json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def send_approval_request(self, po_ids: list[str], message: str) -> None:
        keyboard = [[{"text": f"✅ Duyệt {p}", "callback_data": f"approve:{p}"},
                     {"text": f"❌ Từ chối {p}", "callback_data": f"reject:{p}"}] for p in po_ids]
        keyboard.append([{"text": "✅ Duyệt tất cả", "callback_data": "approve_all:" + ",".join(po_ids)}])
        self._post("sendMessage", {"chat_id": self.chat_id, "text": message[:4000],
                                   "reply_markup": {"inline_keyboard": keyboard}})

    def send_alert(self, message: str) -> None:
        self._post("sendMessage", {"chat_id": self.chat_id, "text": message[:4000]})

    def send_to_supplier(self, supplier: dict, text: str) -> None:
        # Demo: NCC dùng Telegram thì gửi trực tiếp; kênh khác ghi ra outbox (email/Zalo OA tích hợp sau)
        if supplier.get("contact_channel") == "telegram":
            self._post("sendMessage", {"chat_id": supplier.get("contact_value"), "text": text[:4000]})

    def poll(self, service, agent_factory=None) -> list[dict]:
        """Đọc update mới: callback duyệt/từ chối → gọi service (người duyệt = user Telegram);
        tin nhắn chữ → chuyển cho agent trả lời."""
        params = {"timeout": self.timeout}
        if self.offset is not None:
            params["offset"] = self.offset
        r = self.requests.get(f"{self.base}/getUpdates", params=params, timeout=self.timeout + 5).json()
        handled = []
        for u in r.get("result", []):
            self.offset = u["update_id"] + 1
            if "callback_query" in u:
                cq = u["callback_query"]
                user = "tg:" + (cq["from"].get("username") or str(cq["from"]["id"]))
                action, _, arg = cq.get("data", "").partition(":")
                ids = arg.split(",") if action == "approve_all" else [arg]
                for po_id in ids:
                    try:
                        res = service.reject(po_id, user) if action == "reject" else service.approve(po_id, user)
                    except Exception as e:
                        res = {"po_id": po_id, "error": str(e)}
                    handled.append(res)
                self._post("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Đã ghi nhận"})
                self.send_alert(json.dumps(handled[-len(ids):], ensure_ascii=False))
            elif "message" in u and u["message"].get("text") and agent_factory is not None:
                agent = agent_factory()
                res = agent.run(u["message"]["text"])
                self._post("sendMessage", {"chat_id": u["message"]["chat"]["id"], "text": res.text[:4000]})
                handled.append({"chat": u["message"]["text"]})
        return handled


def make_notifier(settings):
    if settings.telegram_token and settings.telegram_chat_id:
        return TelegramNotifier(settings.telegram_token, settings.telegram_chat_id)
    return ConsoleNotifier(echo=True)
