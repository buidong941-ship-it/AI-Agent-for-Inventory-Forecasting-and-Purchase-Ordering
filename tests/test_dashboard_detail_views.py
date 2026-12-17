"""Kiểm thử màn hình trên dữ liệu tổng hợp, không gọi LLM hoặc liên hệ nhà cung cấp."""
from pathlib import Path

import pandas as pd
import pytest


APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"


@pytest.fixture
def dashboard(monkeypatch, service, tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    results = tmp_path / "results"
    results.mkdir()
    monkeypatch.setenv("DB_PATH", service.db_path)
    monkeypatch.setenv("RESULTS_DIR", str(results))
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    assert not at.exception

    def navigate(page):
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception
        return at

    return navigate, results


def test_current_forecast_separate_from_optional_artifact(dashboard, service):
    navigate, results = dashboard
    sku = service.products().iloc[0]["sku_id"]
    service.run_forecast(horizon=2)
    # An archived backtest can share a SKU identifier without belonging to today's DB.
    pd.DataFrame([{"sku_id": sku, "week": "2021-02-08", "origin": 1, "origin_date": "2021-02-01",
                   "model": "ma4", "h": 1, "yhat": 997}]).to_csv(results / "backtest_long.csv.gz", index=False)
    at = navigate("Dự báo")
    assert at.metric[2].value == "2"
    assert at.multiselect[0].value == []
    assert any("không ghép" in c.value for c in at.caption)
    current = next(f.value for f in at.dataframe if "yhat" in f.value)
    assert len(current) == 2 and 997 not in current["yhat"].to_list()
    def charts():
        # Streamlit >=1.35 has used both names for its Vega-Lite test element.
        return [e for e in at if e.type in {"vega_lite_chart", "arrow_vega_lite_chart"}]
    assert len(charts()) == 1
    at.multiselect[0].set_value(["ma4"]).run()
    assert not at.exception and len(charts()) == 2


def test_receipt_balance_by_sku_not_mixed_units(dashboard, service):
    navigate, _ = dashboard
    supplier = service.suppliers().iloc[0]["supplier_id"]
    skus = service.products().iloc[:2]["sku_id"].tolist()
    # Read-only UI fixture: seed an already-sent demo PO; no dispatch or receipt is performed.
    service.conn.execute("INSERT INTO purchase_orders(po_id,supplier_id,status,total_amount) VALUES ('demo',?,'sent',10)", (supplier,))
    service.conn.executemany("INSERT INTO po_lines(po_id,sku_id,final_qty,received_qty,unit) VALUES ('demo',?,?,?,?)",
                             [(skus[0], 8, 3, "chai"), (skus[1], 2, 2, "hộp")])
    service.conn.commit()
    at = navigate("Nhận hàng")
    assert {m.label: m.value for m in at.metric} == {"Dòng đã nhận đủ": "1 / 2", "Dòng còn chờ": "1"}
    rows = at.dataframe[0].value.set_index("SKU")
    assert rows.loc[skus[0], "Còn phải nhận"] == 5 and rows.loc[skus[1], "Còn phải nhận"] == 0
    assert rows.loc[skus[0], "Đơn vị"] == "chai" and rows.loc[skus[1], "Đơn vị"] == "hộp"


def test_eval_missing_files_and_budget_selection(dashboard):
    navigate, results = dashboard
    (results / "misc.txt").write_text("not an experiment result", encoding="utf-8")
    at = navigate("Đánh giá hệ thống")
    assert any("Chưa có kết quả" in notice.value for notice in at.info)
    pd.DataFrame([{"weekly_budget": b, "policy": "example", "fill_rate": 0.75,
                   "stockout_rate": 0.18, "days_of_inventory": 12}
                  for b in (0, 1000)]).to_csv(results / "simulation_results.csv", index=False)
    at.run()
    assert not at.exception and any("chưa có bảng backtest" in notice.value for notice in at.info)
    budgets = at.selectbox[0]
    budgets.set_value(1000).run()
    assert not at.exception
    assert at.dataframe[0].value["weekly_budget"].tolist() == [1000]
