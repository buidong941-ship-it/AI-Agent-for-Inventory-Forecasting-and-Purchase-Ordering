"""Telegram bot – giao diện chat chính cho chủ cửa hàng (chỉ cần điện thoại).

Chức năng
- Nhận đề xuất đơn hằng tuần: mỗi đơn một thẻ với nút [📄 Chi tiết] [✅ Duyệt] [✏️ Sửa] [❌ Từ chối],
  kèm nút [✅ Duyệt tất cả]. Duyệt xong → hệ thống gửi đơn cho NCC và báo lại.
- Sửa đơn: bấm ✏️ → gõ "2 = 3" (dòng 2 còn 3 thùng) hoặc câu tự nhiên "giảm nước suối còn 5 thùng".
- Nhận cảnh báo hàng sắp hết (job hằng ngày).
- Hỏi đáp tiếng Việt với agent: "vì sao đặt nhiều sữa?", "mặt hàng nào sắp hết?".
- Lệnh: /start /help /tonkho /donhang /chay
- Chỉ chat/user được cấu hình (TELEGRAM_CHAT_ID, TELEGRAM_ALLOWED_USERS) mới được duyệt/sửa.

Chạy riêng: python -m src.notify.telegram_bot  (long polling, không cần webhook / IP public)
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict, deque

log = logging.getLogger("telegram_bot")

HELP = ("Tôi là trợ lý tồn kho 🤖\n"
        "• /donhang – đơn đang chờ duyệt\n"
        "• /tonkho – hàng sắp hết\n"
        "• /chay – chạy đề xuất đặt hàng ngay\n"
        "• Hỏi tự nhiên: \"vì sao đặt nhiều sữa?\", \"còn bao nhiêu bia Tiger?\", \"giảm nước suối còn 5 thùng\"")


def _vnd(x) -> str:
    return f"{float(x or 0):,.0f}đ".replace(",", ".")


def _num(x) -> str:
    x = float(x)
    return f"{x:,.0f}".replace(",", ".") if abs(x - round(x)) < 1e-9 else f"{x:.1f}".replace(".", ",")


class TelegramBot:
    name = "telegram"

    def __init__(self, token: str, chat_id: str | int, service_factory=None, agent_factory=None,
                 allowed_users: str = "", http=None, timeout: int = 25, auto_send_after_approval: bool = True):
        if http is None:
            import requests

            http = requests.Session()
        self.http = http
        self.base = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)
        self.allowed = {self.chat_id} | {u.strip().lstrip("@").lower() for u in allowed_users.split(",") if u.strip()}
        self.service_factory = service_factory
        self.agent_factory = agent_factory
        self.timeout = timeout
        self.offset = None
        self.auto_send = auto_send_after_approval
        self.history = defaultdict(lambda: deque(maxlen=8))  # chat_id → các lượt hội thoại gần nhất
        self.edit_state: dict[str, str] = {}  # chat_id → po_id đang sửa

    # ------------------------------------------------------------------ HTTP
    def api(self, method: str, payload: dict | None = None) -> dict:
        r = self.http.post(f"{self.base}/{method}", json=payload or {}, timeout=self.timeout + 10)
        try:
            data = r.json()
        except Exception:  # pragma: no cover
            data = {"ok": False}
        if not data.get("ok", False):
            log.warning("Telegram %s failed: %s", method, str(data)[:300])
        return data

    def send_text(self, chat_id, text: str, keyboard: list | None = None) -> dict:
        payload = {"chat_id": chat_id, "text": text[:4000]}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        return self.api("sendMessage", payload)

    # ------------------------------------------------------------------ giao diện Notifier (gửi đi)
    @staticmethod
    def po_keyboard(po_id: str) -> list:
        return [[{"text": "📄 Chi tiết", "callback_data": f"detail:{po_id}"},
                 {"text": "✅ Duyệt", "callback_data": f"approve:{po_id}"}],
                [{"text": "✏️ Sửa", "callback_data": f"edit:{po_id}"},
                 {"text": "❌ Từ chối", "callback_data": f"reject:{po_id}"}]]

    def po_card(self, svc, po_id: str) -> str:
        po = svc.get_po(po_id)
        sup = svc.suppliers().set_index("supplier_id")["name"].get(po["supplier_id"], po["supplier_id"])
        flags = json.loads(po.get("note") or "[]")
        txt = (f"🧾 {po_id} · {sup}\n{len(po['lines'])} mặt hàng · {_vnd(po['total_amount'])} · "
               f"giao dự kiến {po['expected_delivery']} · trạng thái: {po['status']}")
        if "below_min_order_value" in flags:
            txt += "\n⚠ Dưới giá trị đơn tối thiểu của NCC"
        return txt

    def send_approval_request(self, po_ids: list[str], message: str) -> None:
        self.send_text(self.chat_id, message, [[{"text": "✅ Duyệt tất cả", "callback_data": "approve_all:" +
                                                 ",".join(po_ids)}]])
        if self.service_factory is None:
            return
        svc = self.service_factory()
        for p in po_ids:
            self.send_text(self.chat_id, self.po_card(svc, p), self.po_keyboard(p))

    def send_alert(self, message: str) -> None:
        self.send_text(self.chat_id, message, [[{"text": "▶ Tạo đơn gấp", "callback_data": "run_weekly:"}]])

    def send_to_supplier(self, supplier: dict, text: str) -> None:
        # NCC dùng Telegram: gửi thẳng; kênh email/Zalo: file đã được ghi ra outbox
        if supplier.get("contact_channel") == "telegram" and str(supplier.get("contact_value", "")).startswith("-"):
            self.send_text(supplier["contact_value"], text)

    # ------------------------------------------------------------------ nhận vào
    def is_authorized(self, user: dict, chat_id, strict: bool = False) -> bool:
        """strict=True (duyệt/sửa/từ chối): xác thực theo NGƯỜI bấm; chat nhóm được cấu hình không đủ.
        strict=False (hỏi đáp): chấp nhận nếu chat hoặc người dùng được cấu hình."""
        cands = {str(user.get("id", "")), str(user.get("username") or "").lower()}
        if not strict or str(chat_id) == str(user.get("id")):
            cands.add(str(chat_id))
        return bool(cands & self.allowed)

    def poll_once(self) -> list:
        params = {"timeout": self.timeout, "allowed_updates": ["message", "callback_query"]}
        if self.offset is not None:
            params["offset"] = self.offset
        data = self.api("getUpdates", params)
        out = []
        for u in data.get("result", []):
            self.offset = u["update_id"] + 1
            try:
                out.append(self.handle_update(u))
            except Exception as e:  # không để 1 update lỗi làm chết bot
                log.exception("update failed")
                out.append({"error": repr(e)})
        return out

    def run_forever(self) -> None:  # pragma: no cover - vòng lặp thật
        log.info("Telegram bot polling…")
        while True:
            try:
                self.poll_once()
            except Exception:
                log.exception("poll failed")
                time.sleep(5)

    def handle_update(self, u: dict) -> dict:
        if "callback_query" in u:
            return self.handle_callback(u["callback_query"])
        if "message" in u and u["message"].get("text"):
            return self.handle_message(u["message"])
        return {"ignored": True}

    # --- nút bấm
    def handle_callback(self, cq: dict) -> dict:
        user = cq.get("from", {})
        chat_id = cq.get("message", {}).get("chat", {}).get("id", self.chat_id)
        action, _, arg = (cq.get("data") or "").partition(":")
        actor = "tg:" + (user.get("username") or str(user.get("id")))
        if action != "detail" and not self.is_authorized(user, chat_id, strict=True):
            self.api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Bạn không có quyền thao tác",
                                             "show_alert": True})
            return {"action": action, "denied": True}
        svc = self.service_factory()
        self.api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Đã nhận"})
        if action == "detail":
            self.send_text(chat_id, self.po_detail(svc, arg), self.po_keyboard(arg))
        elif action in ("approve", "approve_all"):
            ids = arg.split(",") if action == "approve_all" else [arg]
            lines = []
            for p in ids:
                lines.append(self._approve_and_send(svc, p, actor))
            self.send_text(chat_id, "\n".join(lines))
        elif action == "reject":
            try:
                svc.reject(arg, actor)
                self.send_text(chat_id, f"❌ Đã từ chối {arg}.")
            except Exception as e:
                self.send_text(chat_id, f"Không từ chối được {arg}: {e}")
        elif action == "edit":
            self.edit_state[str(chat_id)] = arg
            self.send_text(chat_id, self.po_detail(svc, arg, numbered=True) +
                           "\n\n✏️ Gõ \"<số dòng> = <số thùng>\" (vd: 2 = 3) hoặc câu tự nhiên "
                           "(vd: giảm nước suối còn 5 thùng). Gõ \"xong\" để kết thúc.")
        elif action == "run_weekly":
            from ..workflows import run_weekly

            run_weekly(svc, notifier=self)
        return {"action": action, "arg": arg, "actor": actor}

    def _approve_and_send(self, svc, po_id: str, actor: str) -> str:
        try:
            svc.approve(po_id, actor)
        except Exception as e:
            return f"⚠ {po_id}: {e}"
        if not self.auto_send:
            return f"✅ Đã duyệt {po_id}."
        try:
            r = svc.send_po_to_supplier(po_id, self, actor=actor)
            return f"✅ Đã duyệt {po_id} và gửi NCC qua {r['channel']} ({_vnd(r['total_amount'])})."
        except Exception as e:
            return f"✅ Đã duyệt {po_id}, nhưng gửi NCC lỗi: {e}"

    def po_detail(self, svc, po_id: str, numbered: bool = False) -> str:
        po = svc.get_po(po_id)
        out = [self.po_card(svc, po_id), ""]
        for i, l in enumerate(po["lines"], 1):
            r = json.loads(l.get("reason_json") or "{}")
            packs = l["final_qty"] / max(int(l["pack_size"]), 1)
            head = f"{i}. " if numbered else "• "
            out.append(f"{head}{l['name']}: {_num(l['final_qty'])} {l['unit']} ({_num(packs)} thùng)")
            out.append(f"   dự báo {_num(r.get('forecast_daily', 0))}/ngày · tồn {_num(r.get('on_hand', 0))} · "
                       f"đang về {_num(r.get('on_order', 0))} · giao {_num(r.get('lead_time_days', 0))} ngày · "
                       f"tồn an toàn {_num(r.get('safety_stock', 0))}")
            flags = json.loads(l.get("flags_json") or "[]")
            if flags:
                out.append("   ⚠ " + ", ".join(flags))
        return "\n".join(out)

    # --- tin nhắn chữ
    def handle_message(self, msg: dict) -> dict:
        chat_id = msg["chat"]["id"]
        text = msg["text"].strip()
        user = msg.get("from", {})
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else None
        if cmd in ("/start", "/help"):
            self.send_text(chat_id, HELP + f"\n\n(chat id của bạn: {chat_id})")
            return {"cmd": cmd}
        if not self.is_authorized(user, chat_id):
            self.send_text(chat_id, "Xin lỗi, bạn chưa được cấp quyền dùng trợ lý của cửa hàng.")
            return {"denied": True}
        svc = self.service_factory()
        if cmd == "/donhang":
            pos = svc.list_pos("pending_approval")
            if pos.empty:
                self.send_text(chat_id, "Không có đơn nào đang chờ duyệt.")
            for p in pos["po_id"]:
                self.send_text(chat_id, self.po_card(svc, p), self.po_keyboard(p))
            return {"cmd": cmd, "n": len(pos)}
        if cmd == "/tonkho":
            from ..workflows import run_daily_alert

            r = run_daily_alert(svc, None)
            self.send_text(chat_id, r.get("message") or "✅ Không có mặt hàng nào sắp hết.")
            return {"cmd": cmd}
        if cmd == "/chay":
            from ..workflows import run_weekly

            self.send_text(chat_id, "⏳ Đang chạy dự báo và lập đề xuất…")
            run_weekly(svc, notifier=self)
            return {"cmd": cmd}
        key = str(chat_id)
        if key in self.edit_state and self.is_authorized(user, chat_id, strict=True):
            po_id = self.edit_state[key]
            if text.lower() in ("xong", "huỷ", "hủy", "ok"):
                self.edit_state.pop(key)
                self.send_text(chat_id, self.po_card(svc, po_id), self.po_keyboard(po_id))
                return {"edit_done": po_id}
            m = re.fullmatch(r"(\d+)\s*=\s*(\d+(?:[.,]\d+)?)\s*(thùng|thung|đv|dv|đơn vị)?", text.lower())
            actor = "tg:" + (user.get("username") or str(user.get("id")))
            if m:
                lines = svc.get_po(po_id)["lines"]
                i = int(m.group(1)) - 1
                unit = "unit" if (m.group(3) or "") in ("đv", "dv", "đơn vị") else "pack"
                if not 0 <= i < len(lines):
                    self.send_text(chat_id, f"Đơn {po_id} chỉ có {len(lines)} dòng.")
                    return {"edit_error": "index"}
                try:
                    r = svc.update_po_line(po_id, lines[i]["sku_id"], float(m.group(2).replace(",", ".")), unit,
                                           actor=actor)
                    self.send_text(chat_id, f"✔ {r['name']}: {_num(r['old_qty'])} → {_num(r['new_qty'])}. "
                                            f"Tổng đơn: {_vnd(r['new_total_amount'])}", self.po_keyboard(po_id))
                    return {"edited": r}
                except Exception as e:
                    self.send_text(chat_id, f"⚠ Không sửa được: {e}")
                    return {"edit_error": str(e)}
            text = f"(Đang sửa đơn {po_id}) {text}"
        return self._chat(svc, chat_id, text)

    def _chat(self, svc, chat_id, text: str) -> dict:
        if self.agent_factory is None:
            from ..agent.runner import InventoryAgent
            from ..agent.tools import AgentToolkit

            agent = InventoryAgent(AgentToolkit(svc, notifier=self))
        else:
            agent = self.agent_factory(svc)
        hist = list(self.history[str(chat_id)])
        res = agent.run(text, history=hist)
        self.history[str(chat_id)].extend([{"role": "user", "content": text},
                                           {"role": "assistant", "content": res.text or "…"}])
        self.send_text(chat_id, res.text or "(không có nội dung)")
        return {"chat": text, "tools": [c["name"] for c in res.tool_calls]}


def main():  # pragma: no cover
    from ..config import get_settings
    from ..service import InventoryService

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    if not (s.telegram_token and s.telegram_chat_id):
        raise SystemExit("Cần TELEGRAM_BOT_TOKEN và TELEGRAM_CHAT_ID trong .env")
    bot = TelegramBot(s.telegram_token, s.telegram_chat_id, service_factory=lambda: InventoryService(settings=s),
                      allowed_users=s.telegram_allowed_users)
    bot.run_forever()


if __name__ == "__main__":  # pragma: no cover
    main()
