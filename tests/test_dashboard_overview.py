"""Read-only overview interactions use real Streamlit widgets and isolated SQLite data."""
import json
import time
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from src.auth import password_hash

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"


def test_search_counts_and_reset(service, monkeypatch):
    monkeypatch.setenv("DB_PATH", service.db_path)
    # A known synthetic label makes the accent-insensitive check independent of the generator.
    sku = service.products()["sku_id"].iloc[0]
    service.conn.execute("UPDATE products SET name=? WHERE sku_id=?", ("Đậu đỏ thử nghiệm", sku))
    service.conn.commit()
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    before = [m.value for m in at.metric]
    total = len(at.dataframe[0].value)
    at.text_input(key="stock_query").set_value("  DAU  do thu nghiem ").run()
    assert list(at.dataframe[0].value["sku_id"]) == [sku]
    assert [m.value for m in at.metric] == before
    at.text_input(key="stock_query").set_value("...[").run()
    assert not at.exception and not at.dataframe
    assert any("Không tìm thấy" in n.value for n in at.info)
    at.button(key="stock_reset").click().run()
    assert not at.exception and len(at.dataframe[0].value) == total
    at.button(key="stock_open_orders").click().run()
    assert not at.exception and at.sidebar.radio[0].value == "Đơn đặt hàng"


def test_empty_manager_and_restricted_session(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "empty.db"))
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception
    assert any("Chưa có mặt hàng" in n.value for n in at.info)
    at.button(key="stock_open_data").click().run()
    assert not at.exception and at.sidebar.radio[0].value == "Dữ liệu"

    monkeypatch.delenv("DEMO_NO_AUTH")
    digest = password_hash("test-only")
    monkeypatch.setenv("AUTH_USERS", json.dumps({"reader": {"password_hash": digest, "role": "viewer"}}))
    at.session_state["login"] = {"name": "reader", "credential": digest, "created": time.time()}
    at.run()
    assert not at.exception
    assert at.sidebar.radio[0].value == "Tổng quan tồn kho"
    assert "Dữ liệu" not in at.sidebar.radio[0].options
    assert "stock_open_data" not in {b.key for b in at.button}
    assert any("nhờ quản lý" in n.value for n in at.info)


def test_login_and_logout_without_demo_bypass(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "signin.db"))
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("DEMO_NO_AUTH", "0")
    monkeypatch.setenv("AUTH_USERS", json.dumps({
        "reader": {"password_hash": password_hash("local-ui-test"), "role": "viewer"},
    }))
    at = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception and not at.sidebar.radio
    at.text_input[0].set_value("reader")
    at.text_input[1].set_value("local-ui-test")
    next(b for b in at.button if b.label == "Đăng nhập").click().run()
    assert not at.exception
    assert at.sidebar.radio[0].value == "Tổng quan tồn kho"
    assert "Cấu hình" not in at.sidebar.radio[0].options
    next(b for b in at.sidebar.button if b.label == "Đăng xuất").click().run()
    assert not at.exception and not at.sidebar.radio
    assert any(b.label == "Đăng nhập" for b in at.button)
