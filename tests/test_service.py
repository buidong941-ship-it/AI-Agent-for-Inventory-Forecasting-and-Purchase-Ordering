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
    assert rec["status"] == "sent" and rec["discrepancies"]  # nhận thiếu giữ đơn còn mở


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


def test_plan_and_risk_use_observed_lead_time(service):
    service.conn.execute("UPDATE supplier_products SET lead_time_days = 0.5")
    service.conn.commit()
    eff = service.effective_supplier_products()
    assert (eff["lead_time_days"] > 0.5).all() and (eff["declared_lead_time_days"] == 0.5).all()
    res = _pipeline(service)
    plan = service.plan().set_index("sku_id")["lead_time"]
    assert (plan == eff["lead_time_days"].reindex(plan.index)).all()
    risk = {r["sku_id"]: r["lead_time_days"] for r in service.inventory_status()}
    assert all(risk[k] == eff.loc[k, "lead_time_days"] for k in risk)
    po = service.get_po(res["purchase_orders"][0]["po_id"])
    info = service.explain_line(po["po_id"], po["lines"][0]["sku_id"])["lead_time_info"]
    assert info["declared_days"] == 0.5 and info["used_days"] == info["observed_avg_days"]


def test_blocked_items_reach_agent_and_manager(service):
    assert service.blocked_lines() == []  # chưa có kế hoạch
    service.conn.execute("UPDATE products SET pack_size = 100000")
    service.conn.execute("UPDATE inventory_snapshots SET on_hand = 0, on_order = 0")
    service.conn.commit()
    blocked = _pipeline(service)["blocked_lines"]
    assert blocked and service.blocked_lines() == blocked
    assert service.detect_anomalies()["blocked_lines"] == blocked
    text = service.raw_summary()
    assert all(b["name"] in text and b["reasons"] for b in blocked)


def test_inventory_study_smoke(service, small_data):
    import pandas as pd

    from src.experiments.inventory_study import simulate_window
    from src.service import InventoryService

    start = pd.Timestamp(service.as_of) - pd.Timedelta(days=27)
    dev = InventoryService(service.db_path, service.settings, as_of=str((start - pd.Timedelta(days=1)).date()))
    cls = dev.classes(dev.weekly_history())
    budgets = {"khong_gioi_han": 0.0, "thap": 5_000_000.0}
    sel = {k: "tsb" for k in ["smooth", "erratic", "intermittent", "lumpy", "seasonal", "new"]}
    t, daily, blocked = simulate_window(small_data, dev, service.weekly_history(), cls, sel, start, 28, service.settings,
                                        budgets)
    assert len(t) == 2 * 8 and t.groupby("weekly_budget")["policy"].nunique().tolist() == [8, 8]
    assert (t.loc[t["weekly_budget"] > 0, "max_weekly_purchase"] <= 5_000_000).all()
    assert (t.loc[t["weekly_budget"] == 0, "max_weekly_purchase"] > 5_000_000).any()
    assert len(daily) == len(t) * 28 * 30 and t["fill_rate"].between(0, 1).all()
    assert t["blocked_share_of_stockouts"].between(0, 1).all() and {"budget_case", "policy", "day", "sku_id"} <= set(blocked)
    assert set(zip(t["budget_case"], t["weekly_budget"])) == set(budgets.items())


def test_formula_budget_uses_only_past_cost_of_goods(service):
    import pandas as pd

    from src.experiments.inventory_study import BUDGET_FACTOR, budget_cases
    from src.service import InventoryService

    start = pd.Timestamp(service.as_of) - pd.Timedelta(days=181)
    dev = InventoryService(service.db_path, service.settings, as_of=str((start - pd.Timedelta(days=1)).date()))
    cases = budget_cases(dev)
    s = service.q("SELECT SUM(s.qty * p.cost_price) v FROM sales s JOIN supplier_products p ON p.sku_id = s.sku_id "
                  "WHERE s.sold_at >= ? AND s.sold_at < ?",
                  (str((start - pd.Timedelta(days=364)).date()), str(start.date())))
    assert abs(cases["theo_cong_thuc"] - BUDGET_FACTOR * s["v"].iloc[0] / 52) <= 500_000 and cases["theo_cong_thuc"] > 0
    assert cases["khong_gioi_han"] == 0 and cases["thieu_tien"] == 150_000_000
    service.conn.execute("UPDATE sales SET qty = qty * 100 WHERE sold_at >= ?", (str(start.date()),))
    service.conn.commit()
    assert budget_cases(dev) == cases  # doanh số sau ngày bắt đầu không được ảnh hưởng
