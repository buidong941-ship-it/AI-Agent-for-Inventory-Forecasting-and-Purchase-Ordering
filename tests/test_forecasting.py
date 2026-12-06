import numpy as np
import pandas as pd
import pytest

from src.etl import calendar_vn as cal
from src.forecasting import backtest as B
from src.forecasting import models as M
from src.forecasting.classify import abc_classes, classify_skus, demand_class
from src.forecasting.engine import forecast_skus
from src.forecasting.metrics import bias, mase_scale, wape
from src.forecasting.preprocess import correct_censored, to_weekly


def test_metrics():
    assert wape([10, 10], [8, 12]) == pytest.approx(0.2)
    assert bias([10, 10], [12, 12]) == pytest.approx(0.2)
    Y = pd.DataFrame({"a": [1, 3, 2, 4]})
    assert mase_scale(Y)["a"] == pytest.approx((2 + 1 + 2) / 3)


def test_demand_class():
    assert demand_class(np.full(52, 10.0) + np.random.default_rng(0).normal(0, 1, 52))[0] == "smooth"
    y = np.zeros(52)
    y[::4] = 5
    assert demand_class(y)[0] == "intermittent"
    y2 = np.zeros(52)
    y2[::4] = [1, 30] * 6 + [1]
    assert demand_class(y2)[0] == "lumpy"
    assert demand_class(np.array([0, 0, 1, 2]))[0] == "new"


def test_abc():
    r = pd.Series({"a": 800, "b": 100, "c": 60, "d": 40})
    c = abc_classes(r)
    assert c["a"] == "A" and c["b"] == "B" and c["d"] == "C"


def test_tet_calendar():
    d = cal.days_to_tet(pd.to_datetime(["2026-02-10", "2026-02-17", "2026-02-20"]))
    assert list(d) == [-7, 0, 3]
    f = cal.week_calendar_features(pd.to_datetime(["2026-02-09", "2026-06-01"]))
    assert f["pre_tet_days"].iloc[0] == 7 and f["pre_tet_days"].iloc[1] == 0


def test_censored_correction():
    idx = pd.date_range("2025-01-01", periods=40)
    daily = pd.DataFrame({"x": [10.0] * 40}, index=idx)
    daily.iloc[35:, 0] = 2.0  # bán ít vì hết hàng
    so = pd.DataFrame({"x": [False] * 35 + [True] * 5}, index=idx)
    fixed = correct_censored(daily, so)
    assert fixed["x"].iloc[-1] == pytest.approx(10.0)
    assert fixed["x"].iloc[0] == 10.0


def test_to_weekly_full_weeks_only():
    idx = pd.date_range("2025-01-06", periods=17)  # thứ Hai, 2 tuần đủ + 3 ngày
    w = to_weekly(pd.DataFrame({"x": 1.0}, index=idx))
    assert len(w) == 2 and (w["x"] == 7).all()


def test_outlier_filter_does_not_use_future_sales():
    from src.forecasting.preprocess import remove_outliers

    # Thay đổi doanh số sau mốc cắt không được thay đổi lịch sử đã xử lý.
    idx = pd.date_range("2025-06-02", periods=150)
    daily = pd.DataFrame({"x": [10.0] * 80 + [500.0] * 70}, index=idx)
    cutoff = 90
    prefix = remove_outliers(daily.iloc[:cutoff])
    full = remove_outliers(daily)
    pd.testing.assert_frame_equal(prefix, full.iloc[:cutoff])
    assert prefix["x"].iloc[-1] < daily["x"].iloc[cutoff - 1]


def _weekly(small_data):
    from src.forecasting.preprocess import build_weekly

    Y, _ = build_weekly(small_data.sales, small_data.inventory_snapshots, small_data.products["sku_id"],
                        "2023-01-02", "2026-11-01", categories=small_data.products.set_index("sku_id")["category"])
    return Y


def test_category_censoring_correction():
    idx = pd.date_range("2025-01-01", periods=40)
    # 3 SKU cùng nhóm; nhóm tăng gấp đôi từ ngày 35; SKU c hết hàng đúng lúc đó
    daily = pd.DataFrame({"a": 10.0, "b": 10.0, "c": 10.0}, index=idx)
    daily.iloc[35:, :] = 20.0
    daily.iloc[35:, 2] = 3.0
    so = pd.DataFrame(False, index=idx, columns=daily.columns)
    so.iloc[35:, 2] = True
    fixed = correct_censored(daily, so, categories=pd.Series({"a": "g", "b": "g", "c": "g"}))
    assert fixed["c"].iloc[-1] > 15  # ≈ 10 × chỉ số nhóm (≈2), không chỉ 10


@pytest.mark.parametrize("name", ["seasonal_naive", "ma4", "ses", "croston_sba", "tsb"])
def test_simple_models_shape(small_data, name):
    Y = _weekly(small_data)
    f = M.MODELS[name](Y, 8, {})
    assert f.shape == (8, Y.shape[1]) and np.isfinite(f).all() and (f >= 0).all()


def test_lightgbm_and_tet_effect(small_data):
    Y = _weekly(small_data)
    static = pd.DataFrame({"category_code": small_data.products.set_index("sku_id")["category"]
                           .astype("category").cat.codes})
    # cắt dữ liệu đến ~4 tuần trước Tết 2026 → dự báo nhóm Bia + Bánh kẹo phải tăng so với 8 tuần trước đó
    cut = Y[Y.index <= "2026-01-19"]
    f = M.lightgbm_global(cut, 4, {"static": static})
    assert f.shape == (4, Y.shape[1]) and (f >= 0).all()
    tet = small_data.products.query("category in ['Bia', 'Bánh kẹo']")["sku_id"]
    cols = [list(Y.columns).index(s) for s in tet if s in Y.columns]
    assert cols
    recent = cut.iloc[-8:, cols].to_numpy().mean(0).sum() * 4
    assert f[:, cols].sum() > recent * 1.15


def test_backtest_and_selection(small_data):
    Y = _weekly(small_data)
    rev = (small_data.sales["qty"] * small_data.sales["unit_price"]).groupby(small_data.sales["sku_id"]).sum()
    cls = classify_skus(Y, rev)
    origins = B.default_origins(Y.index, 8, n_origins=2)
    bt = B.rolling_backtest(Y, ["ma4", "tsb", "seasonal_naive"], h=8, origins=origins)
    ev = B.evaluate(bt, Y, cls)
    assert set(ev["overall"]["model"]) == {"ma4", "tsb", "seasonal_naive"}
    assert (ev["overall"]["wape"] > 0).all()
    assert len(ev["tet_season"]) > 0  # có mốc mùa Tết
    sel = B.select_models(ev["by_class"], tet_by_class=ev["tet_by_class"])
    assert all(m in {"ma4", "tsb", "seasonal_naive"} for m, _ in sel.values())
    fc = forecast_skus(Y, cls, {k: v[0] for k, v in sel.items()}, 8)
    assert len(fc) == 8 * Y.shape[1]
    assert (fc["yhat_lower"] <= fc["yhat"]).all() and (fc["yhat"] <= fc["yhat_upper"]).all()


def test_holdout_is_never_seen_when_selecting(service):
    from src.service import InventoryService

    Y, h = service.weekly_history(), 8
    cutoff = pd.Timestamp(service.as_of) - pd.Timedelta(weeks=26)
    dev = InventoryService(service.db_path, service.settings, as_of=str(cutoff.date()))
    Y_dev = dev.weekly_history()
    pd.testing.assert_frame_equal(Y_dev, Y.iloc[:len(Y_dev)], check_freq=False)  # tiền xử lý không nhìn trước
    assert len(Y) - len(Y_dev) == 26
    assert all(o + h < len(Y_dev) for o in B.default_origins(Y_dev.index, h, n_origins=8))
    test = B.holdout_origins(len(Y), len(Y_dev), h)
    assert len(test) == 5 and min(test) + 1 >= len(Y_dev) and max(test) + h == len(Y) - 1
    assert B.holdout_origins(34, 26, h) == [25] and B.holdout_origins(33, 26, h) == []


def test_statsforecast_models(small_data):
    pytest.importorskip("statsforecast")
    Y = _weekly(small_data).iloc[:, :8]
    ctx = {}
    f = M.auto_ets(Y, 4, ctx)
    g = M.auto_arima(Y, 4, ctx)
    assert f.shape == (4, 8) and g.shape == (4, 8)
    assert not ctx.get("warnings")
