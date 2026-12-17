"""Kiểm tra giao diện của tài khoản thử theo vai trò, trên SQLite cô lập."""
import json
from pathlib import Path

import pytest

from src.auth import password_hash

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
COMMON_SCREENS = {"Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Đánh giá hệ thống"}
MANAGER_SCREENS = {"Nhận hàng", "Dữ liệu", "Vận hành", "Cấu hình", "Nhật ký agent", "Chat thử"}


@pytest.fixture
def open_dashboard(monkeypatch, service, tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DB_PATH", service.db_path)
    monkeypatch.setenv("RESULTS_DIR", str(tmp_path / "no_results"))
    monkeypatch.setenv("DEMO_NO_AUTH", "0")

    def open_for_role(role):
        username, password = f"ui_test_{role}", "local-test-password"
        monkeypatch.setenv("AUTH_USERS", json.dumps({
            username: {"password_hash": password_hash(password), "role": role},
        }))
        at = AppTest.from_file(str(APP), default_timeout=30).run()
        assert not at.exception and not at.sidebar.radio
        at.text_input[0].set_value(username)
        at.text_input[1].set_value(password)
        next(button for button in at.button if button.label == "Đăng nhập").click().run()
        assert not at.exception
        return at

    return open_for_role


@pytest.mark.parametrize(
    "role,additional_screens,can_edit,can_approve",
    [
        ("viewer", set(), False, False),
        ("warehouse", {"Nhận hàng"}, False, False),
        ("buyer", {"Chat thử"}, True, False),
        ("manager", MANAGER_SCREENS, True, True),
    ],
)
def test_po_screens_and_controls_follow_signed_in_role(
    open_dashboard, service, role, additional_screens, can_edit, can_approve,
):
    supplier = service.suppliers().iloc[0]["supplier_id"]
    sku = service.products().iloc[0]
    for po_id, status in (("PO-PENDING-UI", "pending_approval"), ("PO-APPROVED-UI", "approved")):
        service.conn.execute(
            "INSERT INTO purchase_orders(po_id,supplier_id,status,total_amount) VALUES (?,?,?,?)",
            (po_id, supplier, status, 20_000),
        )
        service.conn.execute(
            "INSERT INTO po_lines(po_id,sku_id,final_qty,received_qty,unit_cost) VALUES (?,?,?,?,?)",
            (po_id, sku["sku_id"], float(sku["pack_size"]), 0, 1_000),
        )
    service.conn.commit()
    at = open_dashboard(role)
    navigation = at.sidebar.radio[0]
    assert set(navigation.options) == COMMON_SCREENS | additional_screens
    navigation.set_value("Đơn đặt hàng").run()
    assert not at.exception

    order_picker = next(box for box in at.selectbox if box.label == "Xem chi tiết đơn")
    order_picker.set_value("PO-PENDING-UI").run()
    assert not at.exception
    assert any(subheader.value == "Chi tiết đơn" for subheader in at.subheader)
    buttons = {button.label: button for button in at.button}
    assert buttons["▶ Chạy quy trình đặt hàng tuần ngay"].disabled == (not can_edit)
    assert ("Lưu" in buttons) == can_edit
    assert buttons["✅ Duyệt"].disabled == (not can_approve)
    assert buttons["❌ Từ chối"].disabled == (not can_approve)
    assert buttons["📤 Gửi NCC"].disabled

    order_picker.set_value("PO-APPROVED-UI").run()
    assert not at.exception
    buttons = {button.label: button for button in at.button}
    assert "Lưu" not in buttons and buttons["✅ Duyệt"].disabled
    assert buttons["📤 Gửi NCC"].disabled == (not can_approve)
    assert service.get_po("PO-PENDING-UI")["status"] == "pending_approval"
    assert service.get_po("PO-APPROVED-UI")["status"] == "approved"
    assert service.po_history().empty


def test_stale_ui_session_returns_to_sign_in(open_dashboard):
    at = open_dashboard("warehouse")
    at.sidebar.radio[0].set_value("Nhận hàng").run()
    assert not at.exception
    assert any(header.value == "Nhận hàng" for header in at.header)

    # Simulate advancing beyond the session's documented one-hour lifetime.
    at.session_state["login"] = {**at.session_state["login"], "created": 0}
    at.run()
    assert not at.exception and not at.sidebar.radio
    assert not any(header.value == "Nhận hàng" for header in at.header)
    assert any(button.label == "Đăng nhập" for button in at.button)
