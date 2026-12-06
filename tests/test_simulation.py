import numpy as np
import pandas as pd

from src.simulation.simulator import BudgetedPolicy, NaivePolicy, SimInputs, compare_policies, simulate


def _inputs(demand_value=10.0, n=2, days=70):
    idx = pd.date_range("2026-01-05", periods=days)  # bắt đầu thứ Hai
    D = pd.DataFrame(demand_value, index=idx, columns=[f"S{i}" for i in range(n)])
    return SimInputs(demand=D, init_on_hand=np.full(n, 100.0), init_on_order=np.zeros(n),
                     lead_time=np.full(n, 2.0), lead_time_std=np.zeros(n), unit_cost=np.full(n, 1000.0),
                     pack_size=np.full(n, 10.0), abc=np.array(["A"] * n), supplier=np.array(["N1"] * n))


def test_no_orders_runs_out():
    inp = _inputs()
    r = simulate(lambda *a: np.zeros(2), inp, "2026-01-05", 30)
    # 100 tồn / 10 mỗi ngày → đủ 10 ngày, 20 ngày còn lại mất doanh số
    assert r["fill_rate"] == np.float64(100 * 2 / (300 * 2))
    assert r["n_orders"] == 0


def test_perfect_policy_full_fill():
    inp = _inputs()

    def pol(day, on_hand, on_order, hist):
        return np.maximum(0, 120 - on_hand - on_order)

    r = simulate(pol, inp, "2026-01-05", 56)
    assert r["fill_rate"] > 0.99
    assert r["stockout_rate"] < 0.02
    assert r["n_orders"] >= 7


def test_naive_policy_runs():
    inp = _inputs()
    r = simulate(NaivePolicy(inp.pack_size), inp, "2026-01-05", 56)
    assert 0 < r["fill_rate"] <= 1
    assert r["avg_inventory_value"] > 0


def test_stock_expires_first_in_first_out():
    inp = _inputs(demand_value=10.0, n=1)
    inp.shelf_life = np.array([5.0])
    detail = []
    r = simulate(lambda *a: np.zeros(1), inp, "2026-01-05", 10, detail=detail)
    # bán 5 ngày × 10, 50 còn lại hết hạn đầu ngày thứ 6
    assert r["expired_units"] == 50 and r["fill_rate"] == 0.5
    d = detail[0]
    assert d.loc[d["expired"] > 0, "date"].tolist() == [pd.Timestamp("2026-01-10")]

    inp = _inputs(demand_value=0.0, n=1)
    inp.shelf_life = np.array([5.0])
    # đặt 10 vào thứ Hai 5/1, về 7/1 (lead time 2) nên hết hạn 12/1; tồn đầu kỳ hết hạn 10/1
    detail = []
    simulate(lambda day, *a: np.full(1, 10.0 if day == pd.Timestamp("2026-01-05") else 0.0), inp, "2026-01-05", 10,
             detail=detail)
    d = detail[0].set_index("date")["expired"]
    assert d[d > 0].to_dict() == {pd.Timestamp("2026-01-10"): 100.0, pd.Timestamp("2026-01-12"): 10.0}


def test_policies_see_prior_sales_and_respect_budget():
    inp = _inputs()
    inp.prior_sales = np.full((90, 2), 10.0)
    first = []

    def spy(day, on_hand, on_order, hist):
        first.append(len(hist))
        return np.zeros(2)

    simulate(spy, inp, "2026-01-05", 7)
    assert first == [91]
    free = NaivePolicy(inp.pack_size)
    detail = []
    t = compare_policies([free, BudgetedPolicy(free, inp, 100_000)], inp, "2026-01-05", 28, detail=detail)
    assert t["max_weekly_purchase"].tolist() == [140_000, 100_000]
    assert len(detail) == 2 and len(detail[0]) == 28 * 2
    assert np.isclose(t["stockout_rate_A"], t["stockout_rate"]).all()
