"""Forecast engine contracts at the cold-start and uncertainty boundaries."""
import numpy as np
import pandas as pd
import pytest

from src.forecasting.engine import forecast_skus, weekly_sigma_from_interval


def test_only_zero_history_sku_borrows_from_established_category_peers():
    demand = pd.DataFrame({"peer1": 10, "peer2": 30, "new_zero": 0, "new_known": 4,
                           "other_category": 200, "no_peers": 0},
                          index=pd.date_range("2025-07-07", periods=6, freq="W-MON"))
    # new_zero is missing from classifications and must be treated as new.
    classes = pd.DataFrame({"demand_class": {"peer1": "smooth", "peer2": "smooth", "new_known": "new",
                                             "other_category": "smooth", "no_peers": "new"}})
    categories = pd.Series({"peer1": "A", "peer2": "A", "new_zero": "A",
                            "new_known": "A", "other_category": "B", "no_peers": "C"})
    forecast = forecast_skus(demand, classes, selection={"smooth": "ma4"}, h=3, categories=categories)
    points = forecast.pivot(index="horizon", columns="sku_id", values="yhat")
    assert points.to_dict("list") == {
        "new_known": [4] * 3, "new_zero": [20] * 3, "no_peers": [0] * 3,
        "other_category": [200] * 3, "peer1": [10] * 3, "peer2": [30] * 3,
    }


def test_interval_keeps_horizon_alignment_and_recovers_sigma_when_lower_bound_clipped():
    weeks = pd.date_range("2025-07-07", periods=6, freq="W-MON")
    demand = pd.DataFrame({"clip": 2.0, "positive": 20.0, "absent_sigma": 4.0, "negative_sigma": 8.0}, index=weeks)
    classes = pd.DataFrame({"demand_class": "smooth"}, index=demand.columns)
    # Intentionally differently ordered; absent and negative uncertainties must not cause NaN or inversion.
    sigma = pd.Series({"negative_sigma": -2, "positive": 2, "clip": 6})
    forecast = forecast_skus(demand, classes, selection={"smooth": "ma4"}, h=4, sigma=sigma)
    assert len(forecast) == len(demand.columns) * 4
    assert not forecast.duplicated(["sku_id", "horizon"]).any()
    expected_dates = pd.date_range(weeks[-1] + pd.Timedelta(days=7), periods=4, freq="W-MON")
    for sku, rows in forecast.groupby("sku_id"):
        assert rows["horizon"].tolist() == [1, 2, 3, 4]
        assert pd.to_datetime(rows["period_start"]).tolist() == expected_dates.tolist()
        assert np.isfinite(rows[["yhat_lower", "yhat", "yhat_upper"]].to_numpy()).all()
        assert (0 <= rows["yhat_lower"]).all()
        assert (rows["yhat_lower"] <= rows["yhat"]).all()
        assert (rows["yhat"] <= rows["yhat_upper"]).all()
        if sigma.get(sku, 0) > 0:
            assert ((rows["yhat_upper"] - rows["yhat"]).diff().dropna() > 0).all()
        else:
            assert (rows["yhat_lower"] == rows["yhat"]).all() and (rows["yhat_upper"] == rows["yhat"]).all()
    assert forecast.loc[forecast["sku_id"] == "clip", "yhat_lower"].eq(0).all()
    restored = weekly_sigma_from_interval(forecast.iloc[::-1])
    assert restored.to_dict() == pytest.approx({"clip": 6, "positive": 2, "absent_sigma": 0, "negative_sigma": 0})
