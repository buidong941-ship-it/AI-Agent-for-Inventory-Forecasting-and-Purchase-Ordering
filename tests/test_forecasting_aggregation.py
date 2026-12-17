"""Hand-computable forecasting scores for heterogeneous SKU volumes and scales."""
import pandas as pd
import pytest

from src.forecasting.metrics import mase_scale, summarize


def test_aggregate_wape_weights_demand_and_mase_weights_each_defined_sku():
    # Different volume and naive scale per SKU. Zero-demand SKU still has false-positive forecast units.
    train = pd.DataFrame({"high": [5, 10, 15], "low": [1, 3, 5], "flat": [0, 0, 0]})
    scores = pd.DataFrame({
        "model": ["candidate"] * 6,
        "sku_id": ["high", "high", "low", "low", "flat", "flat"],
        "abc": ["A", "A", "C", "C", "C", "C"],
        "y": [90, 0, 6, 4, 0, 0],
        "yhat": [75, 10, 11, 4, 3, 1],
    })
    scales = mase_scale(train)
    total = summarize(scores, scales).set_index("model").loc["candidate"]
    assert total["n"] == 6
    assert total["wape"] == pytest.approx(34 / 100)
    assert total["bias"] == pytest.approx(4 / 100)
    assert total["mae"] == pytest.approx(34 / 6)
    # Flat demand lacks a positive naive scale, but is not discarded from WAPE or bias.
    assert total["mase"] == pytest.approx((12.5 / 5 + 2.5 / 2) / 2)

    groups = summarize(scores, scales, by="abc").set_index("abc")
    assert groups.loc["A", "wape"] == pytest.approx(25 / 90)
    assert groups.loc["A", "bias"] == pytest.approx(-5 / 90)
    assert groups.loc["C", "wape"] == pytest.approx(9 / 10)
    assert groups.loc["C", "mase"] == pytest.approx(2.5 / 2)


def test_zero_demand_keeps_absolute_error_but_undefined_relative_scores():
    rows = pd.DataFrame({"model": ["zero", "positive"], "sku_id": ["flat", "flat"],
                         "y": [0, 0], "yhat": [0, 4]})
    result = summarize(rows, mase_scale(pd.DataFrame({"flat": [0, 0]}))).set_index("model")
    assert result[["wape", "bias", "mase"]].isna().all().all()
    assert result["mae"].to_dict() == {"positive": 4.0, "zero": 0.0}
    assert result["n"].to_dict() == {"positive": 1, "zero": 1}
