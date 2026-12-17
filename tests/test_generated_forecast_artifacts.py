"""Exercise the real offline experiment CLI against a temporary output directory."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_minimum_holdout_cli_keeps_development_rows_out_of_reported_wape(tmp_path):
    out = tmp_path / "experiment"
    env = {
        **{key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ},
        "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PYTHONUTF8": "1",
        "APP_MODE": "demo", "LLM_PROVIDER": "offline", "TYPESAFE_API_KEY": "", "AUTO_APPROVE_BELOW": "0",
        "DEEPSEEK_API_KEY": "", "ANTHROPIC_API_KEY": "", "TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": "",
        "MPLCONFIGDIR": str(tmp_path / "matplotlib"), "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
    }
    cli = subprocess.run(
        [sys.executable, "-m", "src.experiments.run_all", "--out", str(out),
         "--n-skus", "8", "--sim-weeks", "8", "--quick", "--skip-sim", "--skip-scenarios"],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert cli.returncode == 0, cli.stdout + cli.stderr

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["llm"] == "offline" and summary["judge"] == "regex"
    split = summary["split"]
    cut = pd.Timestamp(split["selection_until"])
    # A forecast origin can be the last week seen during model selection.
    # Membership in the holdout is defined by the dates actually predicted.
    assert split["holdout_origins"] == [split["selection_until"]]

    rows = pd.read_csv(out / "backtest_long.csv.gz", parse_dates=["week", "origin_date"])
    development, holdout = rows[rows["week"] <= cut], rows[rows["week"] > cut]
    assert len(development) and development["origin_date"].nunique() == split["selection_origins"]
    assert holdout["origin_date"].drop_duplicates().tolist() == [cut]
    assert holdout["week"].min() == pd.Timestamp(split["holdout_from"]) == cut + pd.Timedelta(days=7)
    assert holdout["week"].max() == pd.Timestamp(split["holdout_to"])
    assert (holdout.groupby(["model", "sku_id"])["h"].apply(set) == set(range(1, 9))).all()
    assert not rows.duplicated(["model", "sku_id", "origin_date", "h"]).any()
    assert (rows["week"] == rows["origin_date"] + pd.to_timedelta(rows["h"] * 7, unit="D")).all()

    overview = pd.read_csv(out / "backtest_overall.csv").set_index("model")
    assert overview["n"].to_dict() == holdout.groupby("model").size().to_dict()
    for model, model_rows in holdout.groupby("model"):
        score = (model_rows["y"] - model_rows["yhat"]).abs().sum() / model_rows["y"].abs().sum()
        # The detailed export is rounded to three decimals; the report aggregates unrounded predictions.
        assert overview.loc[model, "wape"] == pytest.approx(score, abs=0.0002)
    for model, kpi in (("ma4", "wape_ma4"), ("seasonal_naive", "wape_seasonal_naive"),
                       ("selected_per_class", "wape_selected")):
        assert summary["kpi_forecast"][kpi] == pytest.approx(overview.loc[model, "wape"])
