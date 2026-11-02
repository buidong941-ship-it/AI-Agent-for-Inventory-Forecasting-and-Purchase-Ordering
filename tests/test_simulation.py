import numpy as np
import pandas as pd

from src.simulation.simulator import NaivePolicy, SimInputs, simulate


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
