"""Kiểm thử danh sách đơn và nhận hàng từ dữ liệu tổng hợp, không thực hiện giao dịch."""
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"


@pytest.fixture
def open_orders_screen(monkeypatch, service, tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DB_PATH", service.db_path)
    monkeypatch.setenv("RESULTS_DIR", str(tmp_path / "no_results"))

    def navigate(screen):
        at = AppTest.from_file(str(APP), default_timeout=30).run()
        assert not at.exception
        at.sidebar.radio[0].set_value(screen).run()
        assert not at.exception
        return at

    return navigate


def add_fixture_order(service, po_id, status):
    """Add a synthetic order state without invoking approval, sending or receiving."""
    supplier = service.suppliers().iloc[0]["supplier_id"]
    sku = service.products().iloc[0]["sku_id"]
    service.conn.execute(
        "INSERT INTO purchase_orders(po_id,supplier_id,status,total_amount) VALUES (?,?,?,?)",
        (po_id, supplier, status, 20_000),
    )
    service.conn.execute(
        "INSERT INTO po_lines(po_id,sku_id,final_qty,received_qty,unit_cost) VALUES (?,?,?,?,?)",
        (po_id, sku, 2, 2 if status == "received" else 0, 10_000),
    )
    service.conn.commit()


def test_no_orders_differs_from_no_filter_match(open_orders_screen, service):
    at = open_orders_screen("Đơn đặt hàng")
    assert any("Chưa có đơn." in notice.value for notice in at.info)
    assert not at.selectbox

    add_fixture_order(service, "PO-ONLY-SENT", "sent")
    at.run()
    assert not at.exception
    assert any("Không có đơn khớp bộ lọc." in notice.value for notice in at.info)
    assert not at.selectbox
    summary = {m.label: m.value for m in at.metric}
    assert summary["Đã gửi, chờ nhận đủ"] == "1"

    at.multiselect[0].set_value([]).run()
    assert not at.exception
    assert at.selectbox[0].options == ["PO-ONLY-SENT"]
    assert {m.label: m.value for m in at.metric[:3]} == summary


def test_receipt_queue_only_includes_already_sent_orders(open_orders_screen, service):
    add_fixture_order(service, "PO-APPROVED", "approved")
    add_fixture_order(service, "PO-RECEIVED", "received")
    at = open_orders_screen("Nhận hàng")
    assert any("Không có đơn đã gửi" in notice.value for notice in at.info)
    assert not at.selectbox
    assert not any(button.label == "Xác nhận nhập kho" for button in at.button)

    add_fixture_order(service, "PO-SENT", "sent")
    at.run()
    assert not at.exception
    assert at.selectbox[0].options == ["PO-SENT"]
    assert any(button.label == "Xác nhận nhập kho" for button in at.button)
    assert service.get_po("PO-SENT")["lines"][0]["received_qty"] == 0
    assert service.po_history().empty
