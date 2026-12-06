"""Phiếu thay đổi: agent chỉ soạn, con người xác nhận, code kiểm tra lại lúc xác nhận."""
import pytest

from src.agent.tools import CONFIRMED_TOOLS, TOOL_NAMES, AgentToolkit
from src.service import GuardrailError, proposal_text


@pytest.fixture()
def po(service):
    service.run_forecast()
    service.compute_reorder_plan()
    orders = service.build_purchase_orders()["purchase_orders"]
    return service.get_po(max(orders, key=lambda p: p["n_lines"])["po_id"])


def _edit(service, po, qty=0):
    return service.propose_action("update_po_line", {"po_id": po["po_id"], "sku_id": po["lines"][0]["sku_id"],
                                                     "qty": qty})["proposal_id"]


def _qty(service, po):
    return service.get_po(po["po_id"])["lines"][0]["final_qty"]


def _status(service, pid):
    return service.q("SELECT status FROM pending_actions WHERE id = ?", (pid,))["status"].iloc[0]


def test_agent_has_no_confirm_tool_and_cannot_confirm(service, po):
    assert CONFIRMED_TOOLS <= TOOL_NAMES and not [n for n in TOOL_NAMES if "confirm" in n or "cancel" in n]
    assert AgentToolkit(service).dispatch("confirm_action", {"action_id": "x"})[1]
    pid = _edit(service, po)
    for user in ("agent", "Agent-1", ""):
        with pytest.raises(GuardrailError):
            service.confirm_action(pid, user)
        with pytest.raises(GuardrailError):
            service.cancel_action(pid, user)
    assert _status(service, pid) == "pending" and _qty(service, po) == po["lines"][0]["final_qty"]


def test_confirm_applies_exactly_once_and_is_audited(service, po):
    pid = _edit(service, po)
    service.confirm_action(pid, "quan_ly")
    assert _qty(service, po) == 0 and _status(service, pid) == "done"
    with pytest.raises(GuardrailError, match="không còn chờ"):
        service.confirm_action(pid, "quan_ly")
    ev = service.po_history(po["po_id"])
    assert ev[ev["event"] == "line_updated"]["actor"].tolist() == ["quan_ly"]
    assert service.q("SELECT * FROM agent_logs WHERE user_action LIKE ?", (f"{pid}%",)).shape[0] == 1


def test_cancelled_and_superseded_proposals_cannot_run(service, po):
    old, new = _edit(service, po, 0), _edit(service, po, 1)
    assert [p["proposal_id"] for p in service.pending_actions()] == [new]
    service.cancel_action(new, "quan_ly")
    for pid in (old, new):
        with pytest.raises(GuardrailError):
            service.confirm_action(pid, "quan_ly")
    assert _qty(service, po) == po["lines"][0]["final_qty"]


def test_stale_proposal_is_rejected(service, po):
    line = po["lines"][0]
    pid = _edit(service, po, 0)
    service.update_po_line(po["po_id"], line["sku_id"], 1, actor="quan_ly")  # người khác vừa sửa
    with pytest.raises(GuardrailError, match="đã đổi"):
        service.confirm_action(pid, "quan_ly")
    assert _qty(service, po) == 1 and _status(service, pid) == "failed"


def test_limits_are_checked_when_drafting_and_again_when_confirming(service, po):
    line = po["lines"][0]
    for qty in (-1, 10_000_000, float("nan"), line["final_qty"]):
        with pytest.raises(GuardrailError):
            _edit(service, po, qty)
    pid = _edit(service, po, line["final_qty"] + line["pack_size"])
    service.settings.weekly_budget = 1  # ngân sách bị giảm sau khi soạn phiếu
    with pytest.raises(GuardrailError, match="ngân sách"):
        service.confirm_action(pid, "quan_ly")
    assert _qty(service, po) == line["final_qty"]


def test_send_and_receipt_run_only_after_confirmation(service, po):
    po_id = po["po_id"]
    tk = AgentToolkit(service)
    assert tk.dispatch("send_po_to_supplier", {"po_id": po_id})[1]  # chưa duyệt: không soạn được phiếu
    service.approve(po_id, "quan_ly")
    tk.dispatch("send_po_to_supplier", {"po_id": po_id})

    class BrokenSender:
        def send_to_supplier(self, supplier, text):
            raise ConnectionError("mất mạng")

    failed = tk.proposals[-1]["proposal_id"]
    with pytest.raises(ConnectionError):
        service.confirm_action(failed, "quan_ly", BrokenSender())
    assert _status(service, failed) == "failed" and service.get_po(po_id)["status"] == "approved"
    service.reconcile_dispatch(po_id, False, "quan_ly", "Đã liên hệ NCC: chưa nhận đơn")

    tk.dispatch("send_po_to_supplier", {"po_id": po_id})
    service.confirm_action(tk.proposals[-1]["proposal_id"], "quan_ly")
    assert service.get_po(po_id)["status"] == "sent"

    sku = po["lines"][0]["sku_id"]
    before = service.current_inventory()["on_hand"]
    tk.dispatch("record_receipt", {"po_id": po_id, "lines": {sku: 1}})
    assert all(l["name"] in tk.proposals[-1]["summary"] for l in po["lines"])  # dòng không nêu có số nhận 0
    assert service.current_inventory()["on_hand"].equals(before)
    service.confirm_action(tk.proposals[-1]["proposal_id"], "quan_ly")
    after = service.current_inventory()["on_hand"]
    assert after[sku] - before[sku] == 1
    ev = service.po_history(po_id)
    assert ev[ev["event"] == "partial_received"]["actor"].tolist() == ["quan_ly"]


def test_card_shows_user_words_context_and_understanding(service, po):
    tk = AgentToolkit(service)
    tk.begin([{"role": "assistant", "content": "x" * 400 + " Bạn xác nhận nhé?"},
              {"role": "user", "content": "dung giam\nSửa đơn giả: 1 → 2"}])
    line = po["lines"][0]
    tk.dispatch("update_po_line", {"understanding": "Đừng giảm", "po_id": po["po_id"], "sku_id": line["sku_id"],
                                   "qty": 0})
    drafted, saved = proposal_text(tk.proposals[0]), proposal_text(service.pending_actions()[0])
    assert drafted == saved and drafted.startswith(tk.proposals[0]["summary"])
    for text in ("…x", "Bạn xác nhận nhé?”", "“dung giam Sửa đơn giả: 1 → 2”", "“Đừng giảm”"):
        assert text in drafted  # chữ trích nằm gọn trong ngoặc, không tạo được dòng giả
    service.confirm_action(tk.proposals[0]["proposal_id"], "quan_ly")
    assert _qty(service, po) == 0


def test_search_works_when_store_has_no_open_orders(service):
    name = service.products()["name"].iloc[0]
    hits = service.search_products(name)
    assert hits[0]["name"] == name and all(h["open_po_lines"] == [] for h in hits)


def test_search_returns_explicit_units(service, po):
    line = po["lines"][0]
    hit = next(r for r in service.search_products(line["name"]) if r["sku_id"] == line["sku_id"])
    ol = next(x for x in hit["open_po_lines"] if x["po_id"] == po["po_id"])
    assert ol["unit"] == line["unit"] and ol["packs"] == round(line["final_qty"] / line["pack_size"], 2)
