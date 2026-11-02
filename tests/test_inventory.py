import math

import numpy as np
import pandas as pd
import pytest

from src.inventory import policy as P


def test_z_values():
    assert P.z_value(0.95) == pytest.approx(1.645, abs=1e-3)
    assert P.z_value(0.98) == pytest.approx(2.054, abs=1e-3)
    assert P.z_value(0.99) == pytest.approx(2.326, abs=1e-3)
    with pytest.raises(ValueError):
        P.z_value(1.0)


def test_safety_stock_formula():
    # SS = z * sqrt((L+R) σd² + d̄² σL²)
    ss = P.safety_stock(z=1.65, lead_time=3, review=7, sigma_d=2.0, d_bar=10, sigma_lt=1.0)
    assert ss == pytest.approx(1.65 * math.sqrt(10 * 4 + 100 * 1))
    # không có biến động lead time
    assert P.safety_stock(2.0, 4, 0, 3.0) == pytest.approx(2.0 * math.sqrt(4 * 9))
    with pytest.raises(ValueError):
        P.safety_stock(1.65, -1, 7, 1)


def test_rop_ip_q():
    assert P.reorder_point(10, 3, 5) == 35
    assert P.inventory_position(20, 10, 5) == 25
    assert P.order_quantity(100, 25) == 75
    assert P.order_quantity(10, 25) == 0


def test_eoq():
    assert P.eoq(1200, 50, 2) == pytest.approx(math.sqrt(2 * 1200 * 50 / 2))
    with pytest.raises(ValueError):
        P.eoq(100, 10, 0)


def test_demand_over_days():
    assert P.demand_over_days([70, 140], 7) == pytest.approx(70)
    assert P.demand_over_days([70, 140], 10) == pytest.approx(70 + 60)
    # vượt tầm dự báo → kéo dài tuần cuối
    assert P.demand_over_days([70], 14) == pytest.approx(140)


def test_compute_plan():
    items = pd.DataFrame([
        dict(sku_id="A1", weekly_fc=np.array([70.0] * 8), sigma_week=14.0, on_hand=20, on_order=0, reserved=0,
             lead_time=3, lead_time_std=0.0, abc_class="A"),
        dict(sku_id="C1", weekly_fc=np.array([7.0] * 8), sigma_week=0.0, on_hand=500, on_order=0, reserved=0,
             lead_time=3, lead_time_std=0.0, abc_class="C"),
    ])
    plan = P.compute_plan(items, review_days=7).set_index("sku_id")
    a = plan.loc["A1"]
    assert a["d_bar"] == pytest.approx(10)
    assert a["demand_lr"] == pytest.approx(100)
    exp_ss = P.z_value(0.98) * math.sqrt(10 * (14 / math.sqrt(7)) ** 2)
    assert a["safety_stock"] == pytest.approx(exp_ss)
    assert a["q_raw"] == pytest.approx(100 + exp_ss - 20)
    assert plan.loc["C1", "q_raw"] == 0  # tồn dư thừa → không đặt
    assert plan.loc["C1", "days_of_cover"] == pytest.approx(500)
