"""Chạy từng màn hình dashboard headless bằng Streamlit AppTest – không được có exception."""
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Nhận hàng", "Dữ liệu", "Vận hành", "Cấu hình", "Nhật ký agent", "Đánh giá hệ thống", "Chat thử"]


def test_ui_notebook_python_cells_have_valid_syntax():
    import ast
    import json

    notebook = json.loads((ROOT / 'kaggle' / 'ui_notebook.ipynb').read_text(encoding='utf-8'))
    number = 0
    for cell in notebook['cells']:
        if cell['cell_type'] != 'code':
            continue
        number += 1
        # Notebook hiện dùng Python và dòng ! của IPython; không thực thi các lệnh shell khi kiểm tra.
        source = ''.join(line for line in cell['source'] if not line.lstrip().startswith('!'))
        ast.parse(source, filename=f'ui_notebook.ipynb:code_cell_{number}')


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


@pytest.mark.parametrize("label,applied", [("✅ Xác nhận", True), ("❌ Hủy phiếu", False)])
def test_dashboard_confirms_or_cancels_proposal(dash_env, label, applied):
    from streamlit.testing.v1 import AppTest

    po = dash_env.get_po(dash_env.list_pos("pending_approval")["po_id"].iloc[0])
    line = po["lines"][0]
    dash_env.propose_action("update_po_line", {"po_id": po["po_id"], "sku_id": line["sku_id"], "qty": 0})
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=120)
    at.run()
    at.sidebar.radio[0].set_value("Chat thử").run()
    [b for b in at.button if b.label == label][0].click().run()
    assert not at.exception
    assert dash_env.get_po(po["po_id"])["lines"][0]["final_qty"] == (0 if applied else line["final_qty"])
    assert not dash_env.pending_actions()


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


@given(st.sampled_from([0.25, 0.5]))
@settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_chart_history_refreshes_when_past_sales_change_same_day(dash_env, factor):
    import ast
    import pandas as pd
    import streamlit as streamlit
    from src.service import InventoryService

    # Nạp đúng helper cache của UI, không khởi động lại toàn bộ màn hình để đọc bảng đầu vào biểu đồ.
    file = ROOT / 'dashboard' / 'app.py'
    tree = ast.parse(file.read_text(encoding='utf-8'))
    helper = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'weekly_history')
    namespace = {'__name__': 'dashboard.history_property_test', 'st': streamlit, 'pd': pd,
                 'get_service': lambda path: InventoryService(path, dash_env.settings)}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), str(file), 'exec'), namespace)
    revision = lambda: dash_env.conn.execute("SELECT version FROM data_revisions WHERE name='forecast'").fetchone()[0]
    day = str(dash_env.as_of)
    before = namespace['weekly_history'](dash_env.db_path, day, revision())
    start = str(dash_env.as_of - pd.Timedelta(days=14))
    row = dash_env.conn.execute("SELECT s.id FROM sales s JOIN inventory_snapshots i "
                                "ON s.sku_id=i.sku_id AND s.sold_at=i.snapshot_date "
                                "WHERE s.sold_at>=? AND s.qty>0 AND i.on_hand>0 ORDER BY s.qty LIMIT 1", (start,)).fetchone()
    assert row is not None
    dash_env.conn.execute('UPDATE sales SET qty=qty*? WHERE id=?', (factor, row[0]))
    dash_env.conn.commit()
    assert str(dash_env.as_of) == day
    actual = namespace['weekly_history'](dash_env.db_path, day, revision())
    assert not actual.equals(before)
    pd.testing.assert_frame_equal(actual, dash_env.weekly_history())
