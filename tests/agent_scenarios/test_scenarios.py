"""10 kịch bản đánh giá agent (mục 13.1 của kế hoạch) với LLM offline theo luật.

Đặt RUN_CLAUDE_SCENARIOS=1 và ANTHROPIC_API_KEY để chạy thêm với Claude API.
"""
import os

import pytest

from src.agent.scenarios import ScenarioRunner, build_base_db


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    d = tmp_path_factory.mktemp("scen")
    base = build_base_db(str(d / "base.db"))
    return ScenarioRunner(base, workdir=str(d / "work")).run_all()


@pytest.mark.parametrize("sid", [f"{i:02d}" for i in range(1, 11)])
def test_scenario(results, sid):
    row = results.set_index("id").loc[sid]
    assert row["passed"], f"{row['scenario']}: {row['note']} {row['error'] or ''}"


def test_tool_accuracy(results):
    assert results["tool_accuracy"].mean() >= 0.95


@pytest.mark.skipif(not (os.getenv("RUN_CLAUDE_SCENARIOS") and os.getenv("ANTHROPIC_API_KEY")),
                    reason="cần ANTHROPIC_API_KEY")
def test_scenarios_with_claude(tmp_path):
    from src.agent.runner import make_client

    base = build_base_db(str(tmp_path / "base.db"))
    df = ScenarioRunner(base, client_factory=make_client, workdir=str(tmp_path / "w")).run_all()
    assert df["passed"].mean() >= 0.8
