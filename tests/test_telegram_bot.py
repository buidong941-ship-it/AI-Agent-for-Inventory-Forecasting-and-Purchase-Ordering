import json

from src.agent.offline import RuleBasedLLM
from src.agent.runner import AgentResult, InventoryAgent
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
        return R({"ok": True, "result": {"message_id": len(self.sent)}})

    def messages(self):
        return [p for m, p in self.sent if m == "sendMessage"]


OWNER = {"id": 111, "username": "chu_cua_hang"}
STRANGER = {"id": 999, "username": "nguoi_la"}


def make_bot(service):
    http = FakeHTTP()
    bot = TelegramBot("TOKEN", "111", service_factory=lambda: service, http=http, close_service=False,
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
    assert labels == ["📄 Chi tiết", "✅ Duyệt", "✏️ Sửa", "❌ Từ chối", "📤 Gửi NCC"]


def test_approve_by_owner_sends_po_and_stranger_denied(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po_ids = service.list_pos("pending_approval")["po_id"].tolist()
    supplier = service.get_po(po_ids[0])["supplier_id"]
    service.conn.execute("UPDATE suppliers SET contact_channel='telegram',contact_value='-123' WHERE supplier_id=?", (supplier,))
    service.conn.commit()
    http.updates = [cb(f"approve:{po_ids[0]}", user=STRANGER, uid=1)]
    out = bot.poll_once()
    assert out[0]["denied"] and service.get_po(po_ids[0])["status"] == "pending_approval"
    http.updates = [cb(f"approve:{po_ids[0]}", uid=2), cb(f"reject:{po_ids[1]}", uid=3)] if len(po_ids) > 1 \
        else [cb(f"approve:{po_ids[0]}", uid=2)]
    bot.poll_once()
    assert service.get_po(po_ids[0])["status"] == "approved"
    http.updates = [cb(f"send:{po_ids[0]}", uid=4)]
    bot.poll_once()
    assert service.get_po(po_ids[0])["status"] == "sent"
    assert service.get_po(po_ids[0])["approved_by"] == "tg:111"
    if len(po_ids) > 1:
        assert service.get_po(po_ids[1])["status"] == "cancelled"
    ev = service.po_history(po_ids[0])["event"].tolist()
    assert ev[-2:] == ["approved", "sent"]


def test_edit_flow(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po = service.list_pos("pending_approval")["po_id"].iloc[0]
    line = service.get_po(po)["lines"][0]
    target_packs = max(0, int(line['final_qty'] / line['pack_size']) - 1)
    http.updates = [cb(f"edit:{po}", uid=1), msg(f"1 = {target_packs}", uid=2), msg("xong", uid=3)]
    out = bot.poll_once()
    assert out[1]["edited"]["new_qty"] == target_packs * line["pack_size"]
    assert "edit_done" in out[2]
    ev = service.po_history(po)
    assert (ev["event"] == "line_updated").any() and ev[ev["event"] == "line_updated"]["actor"].iloc[0] == "tg:111"


def test_chat_change_needs_authorised_button(service):
    bot, http = make_bot(service)
    run_weekly(service, client=RuleBasedLLM(), notifier=bot)
    po = service.get_po(service.list_pos("pending_approval")["po_id"].iloc[0])
    line = po["lines"][0]

    class Agent:
        def run(self, text, history=None):
            return AgentResult(text="Phiếu đang chờ xác nhận.", proposals=[service.propose_action(
                "update_po_line", {"po_id": po["po_id"], "sku_id": line["sku_id"], "qty": 0}, warnings=["đọc kỹ"])])

    bot.agent_factory = lambda s: Agent()
    http.updates = [msg("bỏ mặt hàng này nhé", uid=1)]
    bot.poll_once()
    card = http.messages()[-1]
    confirm, cancel = card["reply_markup"]["inline_keyboard"][0]
    assert line["name"] in card["text"] and "→ 0" in card["text"] and "⚠ đọc kỹ" in card["text"]
    assert cancel["callback_data"].startswith("cancel:")

    def qty():
        return service.get_po(po["po_id"])["lines"][0]["final_qty"]

    http.updates = [cb(confirm["callback_data"], user=STRANGER, uid=2)]
    assert bot.poll_once()[0]["denied"] and qty() == line["final_qty"]
    http.updates = [cb(confirm["callback_data"], uid=3), cb(confirm["callback_data"], uid=4)]  # bấm hai lần
    bot.poll_once()
    assert qty() == 0 and "không còn chờ" in http.messages()[-1]["text"]
    assert (service.po_history(po["po_id"])["event"] == "line_updated").sum() == 1
    assert [h["role"] for h in bot.history["111"]] == ["user", "assistant"] * 3


def test_long_proposal_is_never_truncated(service):
    bot, http = make_bot(service)
    summary = "\n".join(f"dòng {i}" for i in range(1500))
    bot.send_proposal("111", dict(proposal_id="CH-1", summary=summary, warnings=[]))
    sent = http.messages()
    assert summary in "".join(m["text"] for m in sent)
    assert [bool(m.get("reply_markup")) for m in sent] == [False] * (len(sent) - 1) + [True]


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
