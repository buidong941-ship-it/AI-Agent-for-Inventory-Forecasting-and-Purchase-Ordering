import datetime as dt

import pandas as pd

from src.po_builder.builder import POConstraints, apply_budget, build_lines, build_purchase_orders


def _plan(rows):
    base = dict(d_bar=10.0, sigma_d=1.0, lead_time=3.0, lead_time_std=0.0, review_days=7.0, service_level=0.95,
                z=1.65, safety_stock=10.0, reorder_point=40.0, order_up_to=110.0, on_hand=0.0, on_order=0.0,
                reserved=0.0, inventory_position=0.0, demand_lr=100.0, days_of_cover=1.0)
    return pd.DataFrame([{**base, **r} for r in rows])


PRODUCTS = pd.DataFrame([
    dict(sku_id="S1", name="Nước suối", category="NGK", pack_size=24, shelf_life_days=365, abc_class="A"),
    dict(sku_id="S2", name="Sữa chua", category="Sữa", pack_size=12, shelf_life_days=10, abc_class="B"),
    dict(sku_id="S3", name="Bút bi", category="VPP", pack_size=50, shelf_life_days=3650, abc_class="C"),
])
SP = pd.DataFrame([
    dict(supplier_id="N1", sku_id="S1", cost_price=4000, moq=48, lead_time_days=3, lead_time_std_days=0, is_preferred=1),
    dict(supplier_id="N2", sku_id="S2", cost_price=6000, moq=12, lead_time_days=2, lead_time_std_days=0, is_preferred=1),
    dict(supplier_id="N1", sku_id="S3", cost_price=2000, moq=100, lead_time_days=3, lead_time_std_days=0, is_preferred=1),
])
SUP = pd.DataFrame([dict(supplier_id="N1", name="NCC 1", min_order_value=1_000_000),
                    dict(supplier_id="N2", name="NCC 2", min_order_value=0)])


def test_pack_rounding_and_moq():
    lines = {l.sku_id: l for l in build_lines(_plan([dict(sku_id="S1", q_raw=50), dict(sku_id="S3", q_raw=10)]),
                                              PRODUCTS, SP)}
    assert lines["S1"].suggested_qty == 72  # 50 → 3 thùng × 24
    assert lines["S3"].suggested_qty == 100  # nâng lên MOQ
    assert "below_moq" in lines["S3"].flags  # 10 < 50% MOQ → gắn cờ


def test_shelf_life_cap():
    # d̄ = 2/ngày, hạn 10 ngày, hệ số 0.8 → tối đa 16, trừ tồn 0 → làm tròn xuống 12
    lines = build_lines(_plan([dict(sku_id="S2", q_raw=60, d_bar=2.0)]), PRODUCTS, SP)
    assert lines[0].suggested_qty == 12
    assert "shelf_life_cap" in lines[0].flags


def test_max_qty_guardrail():
    lines = build_lines(_plan([dict(sku_id="S1", q_raw=5000, order_up_to=200)]), PRODUCTS, SP,
                        monthly_avg=pd.Series({"S1": 100.0}))
    assert lines[0].suggested_qty <= 400 and "capped_max_qty" in lines[0].flags


def test_blocked_items_are_reported_not_ordered():
    blocked = []
    plan = _plan([dict(sku_id="S2", q_raw=5, d_bar=0.5),  # hạn 10 ngày × 0.8 × 0.5 = 4 < 1 thùng 12
                  dict(sku_id="S3", q_raw=5, d_bar=0.1, order_up_to=6.0),  # hạn mức 2 × 6 = 12 < 1 thùng 50
                  dict(sku_id="S1", q_raw=0)])
    assert build_lines(plan, PRODUCTS, SP, blocked=blocked) == []
    assert {b["sku_id"]: b["reasons"] for b in blocked} == {"S2": ["shelf_life_cap"], "S3": ["capped_max_qty"]}
    assert blocked[0]["days_to_sell_one_pack"] == 24.0
    # có doanh số 90 ngày như hệ thống thật thì hạn mức đủ cho 1 thùng
    assert [l.sku_id for l in build_lines(plan.iloc[1:2], PRODUCTS, SP, pd.Series({"S3": 40.0}))] == ["S3"]


def test_zero_q_skipped():
    assert build_lines(_plan([dict(sku_id="S1", q_raw=0)]), PRODUCTS, SP) == []


def test_budget_prioritizes_A():
    plan = _plan([dict(sku_id="S1", q_raw=240, days_of_cover=5), dict(sku_id="S3", q_raw=500, days_of_cover=0.5)])
    lines = build_lines(plan, PRODUCTS, SP)
    total = sum(l.amount for l in lines)  # S1: 240*4000=960k, S3: 500*2000=1.0M
    kept, cut = apply_budget(lines, 1_000_000)
    assert sum(l.amount for l in kept) <= 1_000_000
    assert [l.sku_id for l in kept][0] == "S1"  # hàng A giữ trước
    assert cut and cut[0]["sku_id"] == "S3"
    assert total > 1_000_000


def test_group_by_supplier_and_min_order_value():
    res = build_purchase_orders(_plan([dict(sku_id="S1", q_raw=24), dict(sku_id="S2", q_raw=12, d_bar=5.0),
                                       dict(sku_id="S3", q_raw=100)]),
                                PRODUCTS, SP, SUP, constraints=POConstraints(weekly_budget=0), today=dt.date(2026, 11, 2))
    pos = {p["supplier_id"]: p for p in res["purchase_orders"]}
    assert set(pos) == {"N1", "N2"}
    assert len(pos["N1"]["lines"]) == 2
    assert pos["N1"]["total_amount"] == 48 * 4000 + 100 * 2000
    assert "below_min_order_value" in pos["N1"]["flags"]
    assert pos["N2"]["expected_delivery"] == "2026-11-05"
