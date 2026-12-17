"""Verify what rolling-origin evaluation actually trains and scores."""
import pandas as pd
import pytest

from src.forecasting.backtest import rolling_backtest


def test_origin_reads_only_observed_prefix_and_labels_each_target_week():
    weeks = pd.date_range("2024-06-03", periods=8, freq="W-MON")
    demand = pd.DataFrame({"a": [2, 4, 6, 8, 100, 200, 300, 400],
                           "b": [20, 40, 60, 80, 7, 9, 11, 13]}, index=weeks)
    scored = rolling_backtest(demand, ["ma4"], h=3, origins=[3, 6, 7])
    # Origin 7 has no target. Origin 6 contributes both SKUs but only one available horizon.
    assert scored.groupby(["origin", "h"]).size().to_dict() == {(3, 1): 2, (3, 2): 2, (3, 3): 2, (6, 1): 2}
    assert not scored.duplicated(["origin", "model", "sku_id", "h"]).any()
    for row in scored.itertuples():
        assert row.origin_date == weeks[row.origin]
        assert row.week == weeks[row.origin + row.h]
        assert row.y == demand.loc[row.week, row.sku_id]
        # Forecast is based on the four observations through the origin, not on scored rows.
        assert row.yhat == pytest.approx(demand[row.sku_id].iloc[row.origin - 3:row.origin + 1].mean())

    changed = demand.copy()
    changed.iloc[4:] *= 100
    rescored = rolling_backtest(changed, ["ma4"], h=3, origins=[3])
    first = scored[scored["origin"] == 3].reset_index(drop=True)
    pd.testing.assert_series_equal(rescored["yhat"], first["yhat"])
    assert (rescored["y"] == first["y"] * 100).all()
