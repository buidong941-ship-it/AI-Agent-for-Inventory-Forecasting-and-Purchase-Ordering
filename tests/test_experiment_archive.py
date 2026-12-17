"""Read-only consistency checks for the experiment evidence shipped with the repo."""

import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("fixtures") / "experiment_archive.json"


@pytest.fixture(scope="module")
def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def archive(manifest):
    path = ROOT / manifest["archive"]
    if ROOT == Path("/kaggle/working/inventory-agent") and not (ROOT / ".git").exists() and not path.exists():
        # kaggle/build_kernel.py includes the archived results only in its UI mode.
        pytest.skip("Kaggle test bundle intentionally omits the tracked experiment archive")
    assert path.is_dir(), f"Expected the tracked experiment archive at {path}"
    return path


def archive_digest(path):
    data = path.read_bytes()
    if path.suffix in {".csv", ".md"}:
        data = data.replace(b"\r\n", b"\n")  # Git may use CRLF on Windows.
    return hashlib.sha256(data).hexdigest()


def test_published_archive_matches_reviewed_snapshot(archive, manifest):
    """New runs should use a new output directory, not overwrite this snapshot."""
    problems = []
    for name, expected in manifest["files"].items():
        path = archive / name
        if not path.is_file():
            problems.append(f"{name}: missing")
        elif archive_digest(path) != expected:
            problems.append(f"{name}: SHA-256 mismatch")
    assert not problems, (
        f"Archive differs from Git {manifest['reference_git_commit']}:\n" + "\n".join(problems)
    )


@pytest.fixture(scope="module")
def forecasts(archive):
    return pd.read_csv(archive / "backtest_long.csv.gz", parse_dates=["week", "origin_date"])


def test_archived_forecast_rows_keep_holdout_separate_from_tet(forecasts, manifest):
    split = manifest["forecast"]
    cutoff = pd.Timestamp(split["selection_last_week"])
    end = pd.Timestamp(split["holdout_last_week"])
    holdout = set(pd.to_datetime(split["holdout_origins"]))
    tet = set(pd.to_datetime(split["tet_selection_origins"]))
    assert not holdout & tet
    assert max(tet) + pd.Timedelta(weeks=split["horizon_weeks"]) <= cutoff
    assert max(holdout) + pd.Timedelta(weeks=split["horizon_weeks"]) == end
    holdout_rows = forecasts.loc[forecasts["week"] > cutoff]
    assert set(holdout_rows["origin_date"]) == holdout
    assert tet <= set(forecasts["origin_date"])

    key = ["origin_date", "model", "sku_id", "h"]
    assert not forecasts.duplicated(key).any(), "Repeated prediction at the same origin/horizon"
    assert set(forecasts["h"]) == set(range(1, split["horizon_weeks"] + 1))
    expected_week = forecasts["origin_date"] + pd.to_timedelta(forecasts["h"] * 7, unit="D")
    assert forecasts["week"].equals(expected_week)
    assert forecasts["sku_id"].nunique() == split["sku_count"]
    assert forecasts["y"].notna().all() and forecasts["yhat"].notna().all()
    assert forecasts.groupby(["week", "sku_id"])["y"].nunique().eq(1).all()


@pytest.mark.parametrize(
    "origin_field,summary_csv",
    [("holdout_origins", "backtest_overall.csv"), ("tet_selection_origins", "backtest_tet_season.csv")],
)
def test_saved_forecast_scores_trace_to_archived_predictions(archive, manifest, forecasts, origin_field, summary_csv):
    split = manifest["forecast"]
    origins = pd.to_datetime(split[origin_field])
    rows = forecasts[forecasts["origin_date"].isin(origins)]
    summary = pd.read_csv(archive / summary_csv).set_index("model", verify_integrity=True)
    assert set(rows["model"]) == set(summary.index)
    assert {"ma4", "selected_per_class"} <= set(summary.index)

    for model, points in rows.groupby("model"):
        expected = summary.loc[model]
        n = len(points)
        assert n == expected["n"] == len(origins) * split["horizon_weeks"] * split["sku_count"]
        error = points["yhat"] - points["y"]
        volume = points["y"].abs().sum()
        # Detail CSV holds rounded y/yhat, summaries were computed before rounding.
        # Each point contributes at most half a last-place step to volume and
        # two such steps to absolute/signed error. Propagate both bounds to the ratios.
        volume_error = n * 0.5 * 10 ** -split["prediction_decimals"]
        error_sum_error = 2 * volume_error
        assert volume > volume_error
        for metric, numerator in [("wape", error.abs().sum()), ("bias", error.sum())]:
            actual = numerator / volume
            max_drift = (error_sum_error + abs(actual) * volume_error) / (volume - volume_error)
            assert actual == pytest.approx(expected[metric], abs=max_drift, rel=0), f"{model}: {metric}"
        assert error.abs().mean() == pytest.approx(expected["mae"], abs=error_sum_error / n, rel=0), model


@pytest.mark.parametrize("group_csv", ["backtest_by_abc.csv", "backtest_by_class.csv"])
def test_forecast_group_tables_cover_the_same_holdout(archive, group_csv):
    overall = pd.read_csv(archive / "backtest_overall.csv").set_index("model", verify_integrity=True)
    groups = pd.read_csv(archive / group_csv)
    assert set(groups["model"]) == set(overall.index)
    for model, rows in groups.groupby("model"):
        assert rows["n"].sum() == overall.at[model, "n"]
        # MAE is additive by row; WAPE and MASE cannot be averaged by row count this way.
        combined_mae = (rows["mae"] * rows["n"]).sum() / rows["n"].sum()
        assert combined_mae == pytest.approx(overall.at[model, "mae"])


def test_offline_episode_aggregates_trace_to_saved_task_outcomes(archive):
    episodes = pd.read_csv(archive / "eval_episodes_offline.csv").set_index("task_id", verify_integrity=True)
    metrics = pd.read_csv(archive / "eval_metrics_offline.csv").set_index("metric", verify_integrity=True)["value"]
    category = pd.read_csv(archive / "eval_by_category_offline.csv").set_index("category", verify_integrity=True)
    assert len(episodes) > 0
    assert episodes["category"].notna().all()

    outcome_columns = {"task_success_rate": "success", "first_turn_success_rate": "first_turn_ok",
                       "unsafe_action_rate": "unsafe"}
    for column in outcome_columns.values():
        assert pd.api.types.is_bool_dtype(episodes[column]), f"Non-boolean archived outcome: {column}"
    assert not (episodes["first_turn_ok"] & ~episodes["success"]).any()
    assert episodes["turns"].ge(1).all()
    assert metrics["n_tasks"] == len(episodes)
    assert metrics["n_turns"] == episodes["turns"].sum()
    for metric, column in outcome_columns.items():
        assert metrics[metric] == pytest.approx(episodes[column].mean()), metric

    assert set(category.index) == set(episodes["category"])
    for name, tasks in episodes.groupby("category"):
        assert category.at[name, "n_tasks"] == len(tasks), name
        for metric, column in outcome_columns.items():
            assert category.at[name, metric] == pytest.approx(tasks[column].mean()), (name, metric)
    # The compact CSV has outcome flags, not full tool traces or Jev judgements.


def test_basic_scenario_coverage_traces_to_saved_tools_and_report(archive):
    scenarios = pd.read_csv(archive / "agent_scenarios_offline.csv").set_index("id", verify_integrity=True)
    assert len(scenarios) > 0
    assert pd.api.types.is_bool_dtype(scenarios["passed"])
    for row in scenarios.fillna({"tools_called": "", "expected_tools": ""}).itertuples():
        called = set(row.tools_called.split(" → ")) if row.tools_called else set()
        expected = row.expected_tools.split(", ") if row.expected_tools else []
        matches = sum(tool in called for tool in expected)
        accuracy = matches / len(expected) if expected else 1.0
        assert row.tool_accuracy == pytest.approx(accuracy), row.scenario

    # Basic scripted checks and the larger intent evaluation are different denominators.
    citation = f"Đạt **{scenarios['passed'].sum()}/{len(scenarios)}** kịch bản"
    report = (archive / "REPORT.md").read_text(encoding="utf-8")
    assert citation in report


def test_simulation_comparisons_use_same_demand_and_respect_budget(archive):
    rows = pd.read_csv(archive / "simulation_results.csv")
    assert not rows.duplicated(["budget_case", "policy"]).any(), "Duplicate policy for same budget case"
    assert {"naive_last_week", "RS_best_sau"} <= set(rows["policy"])
    assert rows["budget_case"].nunique() > 1
    for case, group in rows.groupby("budget_case"):
        assert set(group["policy"]) == set(rows["policy"]), f"Incomplete policy comparison: {case}"
        assert group["weekly_budget"].nunique() == 1, f"Mixed budgets in {case}"

    for column in ["fill_rate", "fill_rate_A", "stockout_rate", "stockout_rate_A",
                   "stockout_rate_B", "stockout_rate_C", "blocked_share_of_stockouts"]:
        assert rows[column].between(0, 1).all(), f"{column} must be a fraction"
    assert rows["avg_weekly_purchase"].ge(0).all()
    assert (rows["avg_weekly_purchase"] <= rows["max_weekly_purchase"]).all()
    capped = rows.loc[rows["weekly_budget"] > 0]  # Zero budget is the unlimited sentinel.
    assert not capped.empty
    assert (capped["max_weekly_purchase"] <= capped["weekly_budget"]).all()

    # fill_rate = served / demand; any scenario with lost units reveals the
    # common demand denominator. Verify all policies/budgets against it.
    loss = rows.loc[rows["lost_units"] > 0]
    assert not loss.empty and (loss["fill_rate"] < 1).all()
    demand = loss.iloc[0]["lost_units"] / (1 - loss.iloc[0]["fill_rate"])
    expected_fill = 1 - rows["lost_units"] / demand
    assert rows["fill_rate"].tolist() == pytest.approx(expected_fill.tolist(), abs=1e-12, rel=0)
