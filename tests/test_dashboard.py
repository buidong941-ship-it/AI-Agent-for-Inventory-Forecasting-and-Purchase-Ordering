"""Chạy từng màn hình dashboard headless bằng Streamlit AppTest – không được có exception."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Cấu hình", "Nhật ký agent", "Đánh giá hệ thống", "Chat thử"]


@pytest.fixture()
def dash_env(service, monkeypatch, tmp_path):
    pytest.importorskip("streamlit")
    from src.agent.offline import RuleBasedLLM
    from src.workflows import run_weekly

    run_weekly(service, client=RuleBasedLLM())
    monkeypatch.setenv("DB_PATH", service.db_path)
    monkeypatch.setenv("RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    return service


@pytest.mark.parametrize("page", PAGES)
def test_dashboard_page(dash_env, page):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=120)
    at.run()
    assert not at.exception, at.exception
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
    if page == "Tổng quan tồn kho":
        assert len(at.metric) == 4
    if page == "Đơn đặt hàng":
        assert any("Lịch sử duyệt" in s.value for s in at.subheader)


def test_dashboard_approve_and_config(dash_env):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=120)
    at.run()
    at.sidebar.radio[0].set_value("Đơn đặt hàng").run()
    po = at.selectbox[0].value if at.selectbox else None
    btn = [b for b in at.button if b.label == "✅ Duyệt"][0]
    btn.click().run()
    assert not at.exception
    assert any(s["status"] == "approved" for s in dash_env.list_pos().to_dict("records"))
    at.sidebar.radio[0].set_value("Cấu hình").run()
    at.number_input[0].set_value(55_000_000.0)
    [b for b in at.button if "Lưu chính sách" in b.label][0].click().run()
    assert not at.exception
    from src.service import InventoryService

    fresh = InventoryService(dash_env.db_path, dash_env.settings)
    assert fresh.get_config()["weekly_budget"] == 55_000_000.0
    assert po is None or isinstance(po, str)
