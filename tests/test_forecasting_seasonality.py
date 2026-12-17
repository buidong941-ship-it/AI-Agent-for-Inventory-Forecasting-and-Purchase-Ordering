"""Protect the holiday boundary and keep Tết results out of ordinary scores."""
import pandas as pd
import pytest

from src.forecasting.backtest import evaluate, rolling_backtest, select_models, tet_segment


def test_tet_segment_includes_49_days_before_tet_but_not_tet_itself():
    dates = pd.Series(pd.to_datetime(["2025-12-29", "2025-12-30", "2026-02-16", "2026-02-17", "2026-02-18"]),
                      index=["outside", "first", "last", "tet", "after"])
    assert tet_segment(dates).to_dict() == {"outside": "normal", "first": "tet_season",
                                          "last": "tet_season", "tet": "normal", "after": "normal"}


def test_seasonal_scores_separate_and_mase_scale_only_uses_first_training_set():
    weeks = pd.date_range("2025-12-08", periods=6, freq="W-MON")
    demand = pd.DataFrame({"sku": [0, 2, 4, 6, 106, 206]}, index=weeks)
    classes = pd.DataFrame({"abc_class": ["A"], "demand_class": ["seasonal"]}, index=["sku"])
    scores = evaluate(rolling_backtest(demand, ["ma4"], h=1, origins=[2, 4]), demand, classes)

    normal = scores["overall"].iloc[0]
    holiday = scores["tet_season"].iloc[0]
    assert normal["n"] == holiday["n"] == 1
    assert normal["wape"] == pytest.approx(4 / 6)
    assert holiday["wape"] == pytest.approx(176.5 / 206)
    assert normal["mase"] == pytest.approx(4 / 2)
    # The much larger final weeks must not inflate this SKU's naive training error (2 units/week).
    assert holiday["mase"] == pytest.approx(176.5 / 2)


def test_tet_can_override_seasonal_winner_but_not_candidate_allowlist_or_other_classes():
    normal = pd.DataFrame([("smooth", "ma4", 0.1), ("smooth", "tsb", 0.3),
                           ("seasonal", "ma4", 0.2), ("seasonal", "tsb", 0.4),
                           ("no_score", "ma4", float("nan"))],
                          columns=["demand_class", "model", "wape"])
    tet = pd.DataFrame([("smooth", "tsb", 0.01), ("seasonal", "ma4", 0.2),
                        ("seasonal", "tsb", 0.1), ("seasonal", "not_available", 0.0)],
                       columns=normal.columns)
    assert select_models(normal, candidates=["ma4", "tsb"], tet_by_class=tet) == {
        "smooth": ("ma4", 0.1), "seasonal": ("tsb", 0.1),
    }
    assert select_models(normal, candidates=["ma4"], tet_by_class=tet)["seasonal"] == ("ma4", 0.2)
