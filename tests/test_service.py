import pytest

from src.etl.connectors import FailingConnector
from src.service import GuardrailError


def _pipeline(service):
    service.run_forecast()
    plan = service.compute_reorder_plan()
    return service.build_purchase_orders(plan["plan_id"])


def test_pipeline_end_to_end(service):
    res = _pipeline(service)
    assert res["purchase_orders"], "phải có ít nhất 1 đơn"
    for po in res["purchase_orders"]:
        d = service.get_po(po["po_id"])
        assert d["status"] == "draft"
        for l in d["lines"]:
            assert l["final_qty"] > 0 and l["final_qty"] % l["pack_size"] == 0
    assert res["total_amount"] <= service.settings.weekly_budget


def test_approval_flow_and_guardrails(service):
    res = _pipeline(service)
    po_id = res["purchase_orders"][0]["po_id"]
    with pytest.raises(GuardrailError):
        service.send_po_to_supplier(po_id)  # chưa duyệt
    with pytest.raises(GuardrailError):
        service.approve(po_id, "agent")  # agent không được tự duyệt
    service.request_approval([po_id])
    line = service.get_po(po_id)["lines"][0]
    with pytest.raises(GuardrailError):
        service.update_po_line(po_id, line["sku_id"], -5)
    with pytest.raises(GuardrailError):
        service.update_po_line(po_id, line["sku_id"], 10_000_000)
    with pytest.raises(GuardrailError):
        service.update_po_line(po_id, "SKU9999", 5)
    upd = service.update_po_line(po_id, line["sku_id"], 1, unit="pack")
    assert upd["new_qty"] == line["pack_size"]
    service.approve(po_id, "chu_cua_hang")
    sent = service.send_po_to_supplier(po_id)
    assert sent["status"] == "sent"
    rec = service.record_receipt(po_id, {line["sku_id"]: line["pack_size"] - 1})
    assert rec["status"] == "received" and rec["discrepancies"]


def test_pos_failure_keeps_old_data(service):
    st = service.sync_data(FailingConnector())
    assert st["status"] == "stale" and "504" in st["error"]
    assert _pipeline(service)["data_status"]["status"] == "stale"


def test_detect_anomalies_and_explain(service):
    res = _pipeline(service)
    an = service.detect_anomalies()
    assert set(an) >= {"sales_spikes", "late_suppliers", "stockout_risk", "suspicious_text"}
    po = service.get_po(res["purchase_orders"][0]["po_id"])
    ex = service.explain_line(po["po_id"], po["lines"][0]["sku_id"])
    for k in ["forecast_daily", "safety_stock", "on_hand", "on_order", "lead_time_days", "order_up_to"]:
        assert k in ex["calculation"]
