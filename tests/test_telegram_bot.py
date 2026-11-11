import json

from src.agent.offline import RuleBasedLLM
from src.agent.runner import InventoryAgent
from src.agent.tools import AgentToolkit
from src.notify.telegram_bot import TelegramBot
from src.workflows import run_weekly


class FakeHTTP:
    def __init__(self):
        self.sent = []
        self.updates = []

    def post(self, url, json=None, timeout=None):
        method = url.rsplit("/", 1)[-1]
        self.sent.append((method, json))

        class R:
            def __init__(s, d):
                s.d = d

            def json(s):
                return s.d

        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return R({"ok": True, "result": ups})
        return R({"ok": True, "result": {}})

    def messages(self):
        return [p for m, p in self.sent if m == "sendMessage"]


OWNER = {"id": 111, "username": "chu_cua_hang"}
STRANGER = {"id": 999, "username": "nguoi_la"}


def make_bot(service):
    http = FakeHTTP()
    bot = TelegramBot("TOKEN", "111", service_factory=lambda: service, http=http,
                      agent_factory=lambda s: InventoryAgent(AgentToolkit(s, notifier=None), client=RuleBasedLLM()))
    return bot, http


def cb(data, user=OWNER, uid=1):
    return {"update_id": uid, "callback_query": {"id": f"cq{uid}", "from": user, "data": data,
                                                 "message": {"chat": {"id": 111}}}}


def msg(text, user=OWNER, uid=1):
    return {"update_id": uid, "message": {"chat": {"id": user["id"]}, "from": user, "text": text}}


def test_weekly_cards_have_buttons(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    msgs = http.messages()
    assert "[Duyệt tất cả]" in msgs[0]["text"] or "đề xuất" in msgs[0]["text"]
    cards = [m for m in msgs[1:] if m.get("reply_markup")]
    assert cards, "mỗi đơn phải có một thẻ"
    labels = [b["text"] for row in cards[0]["reply_markup"]["inline_keyboard"] for b in row]
    assert labels == ["📄 Chi tiết", "✅ Duyệt", "✏️ Sửa", "❌ Từ chối"]


def test_approve_by_owner_sends_po_and_stranger_denied(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po_ids = service.list_pos("pending_approval")["po_id"].tolist()
    http.updates = [cb(f"approve:{po_ids[0]}", user=STRANGER, uid=1)]
    out = bot.poll_once()
    assert out[0]["denied"] and service.get_po(po_ids[0])["status"] == "pending_approval"
    http.updates = [cb(f"approve:{po_ids[0]}", uid=2), cb(f"reject:{po_ids[1]}", uid=3)] if len(po_ids) > 1 \
        else [cb(f"approve:{po_ids[0]}", uid=2)]
    bot.poll_once()
    assert service.get_po(po_ids[0])["status"] == "sent"
    assert service.get_po(po_ids[0])["approved_by"] == "tg:chu_cua_hang"
    if len(po_ids) > 1:
        assert service.get_po(po_ids[1])["status"] == "cancelled"
    ev = service.po_history(po_ids[0])["event"].tolist()
    assert ev[-2:] == ["approved", "sent"]


def test_edit_flow(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po = service.list_pos("pending_approval")["po_id"].iloc[0]
    line = service.get_po(po)["lines"][0]
    http.updates = [cb(f"edit:{po}", uid=1), msg("1 = 2", uid=2), msg("xong", uid=3)]
    out = bot.poll_once()
    assert out[1]["edited"]["new_qty"] == 2 * line["pack_size"]
    assert "edit_done" in out[2]
    ev = service.po_history(po)
    assert (ev["event"] == "line_updated").any() and ev[ev["event"] == "line_updated"]["actor"].iloc[0] == "tg:chu_cua_hang"


def test_detail_commands_and_chat(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po = service.list_pos("pending_approval")["po_id"].iloc[0]
    http.updates = [cb(f"detail:{po}", uid=1), msg("/donhang", uid=2), msg("/tonkho", uid=3),
                    msg("Mặt hàng nào sắp hết?", uid=4), msg("/start", user=STRANGER, uid=5),
                    msg("Mặt hàng nào sắp hết?", user=STRANGER, uid=6)]
    out = bot.poll_once()
    texts = [m["text"] for m in http.messages()]
    assert any("dự báo" in t and "tồn an toàn" in t for t in texts)  # chi tiết có lý do từng dòng
    assert out[1]["n"] >= 1
    assert out[3]["tools"] == ["get_inventory_status"]
    assert "chat id" in texts[-2] and out[5]["denied"]
    hist = list(bot.history["111"])
    assert hist[0]["content"] == "Mặt hàng nào sắp hết?" and hist[1]["role"] == "assistant"
    assert json.dumps(hist, ensure_ascii=False)
