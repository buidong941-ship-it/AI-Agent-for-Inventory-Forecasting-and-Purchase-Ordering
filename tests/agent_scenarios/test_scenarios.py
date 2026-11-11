"""10 kịch bản đánh giá agent (mục 13.1 của kế hoạch) với LLM offline theo luật.

Đặt RUN_LLM_SCENARIOS=deepseek (hoặc anthropic) cùng API key tương ứng để chạy thêm với LLM thật.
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


@pytest.mark.skipif(not os.getenv("RUN_LLM_SCENARIOS"), reason="đặt RUN_LLM_SCENARIOS=deepseek|anthropic + API key")
def test_scenarios_with_real_llm(tmp_path):
    from src.agent.runner import make_client

    provider = os.getenv("RUN_LLM_SCENARIOS")
    base = build_base_db(str(tmp_path / "base.db"))
    df = ScenarioRunner(base, client_factory=lambda: make_client(provider), workdir=str(tmp_path / "w")).run_all()
    assert df["passed"].mean() >= 0.8
