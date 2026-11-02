from types import SimpleNamespace

from src.agent.offline import RuleBasedLLM
from src.agent.runner import InventoryAgent
from src.agent.tools import TOOL_SCHEMAS, AgentToolkit
from src.notify.channels import ConsoleNotifier
from src.workflows import run_daily_alert, run_weekly


def test_tool_schemas_valid():
    names = [t["name"] for t in TOOL_SCHEMAS]
    assert len(names) == len(set(names))
    for t in TOOL_SCHEMAS:
        assert t["input_schema"]["type"] == "object"
        assert set(t["input_schema"]["required"]) <= set(t["input_schema"]["properties"])
    assert "approve" not in names  # agent không có quyền duyệt


def test_weekly_run_offline(service):
    n = ConsoleNotifier()
    out = run_weekly(service, client=RuleBasedLLM(), notifier=n)
    assert out["tool_calls"][:3] == ["run_forecast", "compute_reorder_plan", "build_purchase_orders"]
    assert "request_approval" in out["tool_calls"]
    assert out["pending"] and n.sent
    assert out["unverified_numbers"] == []
    assert "[Duyệt tất cả]" in out["message"]


def test_forbidden_and_unknown_tools(service):
    tk = AgentToolkit(service)
    out, err = tk.dispatch("approve", {"po_id": "x"})
    assert err
    out, err = tk.dispatch("send_po_to_supplier", {"po_id": "PO-NOPE"})
    assert err


class _BrokenClient:
    class messages:
        @staticmethod
        def create(**kw):
            raise TimeoutError("LLM timeout")


def test_llm_failure_falls_back_to_raw_table(service):
    out = run_weekly(service, client=_BrokenClient(), notifier=ConsoleNotifier())
    assert out["used_fallback"]
    assert out["pending"], "vẫn phải tạo và gửi đề xuất dạng thô"


class _ScriptedClient:
    """Giả lập Claude: gọi 1 tool rồi trả lời bằng con số bịa."""

    def __init__(self):
        self.messages = self
        self.n = 0

    def create(self, **kw):
        self.n += 1
        if self.n == 1:
            return SimpleNamespace(stop_reason="tool_use", content=[
                SimpleNamespace(type="tool_use", id="t1", name="get_inventory_status", input={"only_at_risk": True})])
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Có 987654 chai sắp hết.")])


def test_hallucinated_number_flagged(service):
    tk = AgentToolkit(service)
    res = InventoryAgent(tk, client=_ScriptedClient()).run("Mặt hàng nào sắp hết?")
    assert "987654" in res.unverified_numbers
    assert "chưa đối chiếu" in res.text


def test_daily_alert(service):
    n = ConsoleNotifier()
    out = run_daily_alert(service, n)
    assert out["alerts"] >= 0
