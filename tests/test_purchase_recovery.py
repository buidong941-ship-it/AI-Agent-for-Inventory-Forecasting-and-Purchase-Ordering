"""Luồng xử lý đơn sau sự cố, chỉ với SQLite và nhà cung cấp giả lập."""

import json
from contextlib import closing

import pandas as pd
import pytest

from src.service import GuardrailError, InventoryService
from src.workflows import run_weekly


@pytest.fixture
def approved_order(service):
    pending = run_weekly(service)["pending"]
    order = next((po for po in map(service.get_po, pending) if len(po["lines"]) >= 2), None)
    assert order is not None, "Dữ liệu kiểm thử cần ít nhất một đơn có nhiều SKU"
    service.approve(order["po_id"], "quan_ly", expected_version=order["version"])
    return order["po_id"]


class RecordedSender:
    """Thay cho kênh gửi, chỉ đếm lần gọi, không truy cập mạng."""

    def __init__(self, *, timeout=False):
        self.timeout = timeout
        self.attempts = 0

    def send_to_supplier(self, supplier, text):
        self.attempts += 1
        if self.timeout:
            raise TimeoutError("Không xác định được NCC đã tiếp nhận đơn hay chưa")
        return {"accepted": True, "provider_id": "fixture-receipt"}


def _stocks(service, order):
    ids = [line["sku_id"] for line in order["lines"]]
    return service.current_inventory().loc[ids, ["on_hand", "on_order"]].copy()


@pytest.mark.parametrize("received_by_supplier", [True, False], ids=["found-delivered", "found-not-delivered"])
def test_dispatch_timeout_survives_restart_without_duplicate_order(service, approved_order, received_by_supplier):
    po_id = approved_order
    order = service.get_po(po_id)
    initial = _stocks(service, order)
    sender = RecordedSender(timeout=True)
    with pytest.raises(TimeoutError):
        service.send_po_to_supplier(po_id, sender, actor="quan_ly")
    assert sender.attempts == 1
    assert service.get_po(po_id)["status"] == "approved"
    pd.testing.assert_frame_equal(_stocks(service, order), initial)

    path, settings = service.db_path, service.settings
    service.close()
    with closing(InventoryService(path, settings)) as restarted:
        row, = restarted.conn.execute("SELECT status FROM dispatches WHERE po_id=?", (po_id,))
        assert row["status"] == "unknown"
        retry = RecordedSender()
        with pytest.raises(GuardrailError, match="cần đối soát"):
            restarted.send_po_to_supplier(po_id, retry, actor="quan_ly")
        assert retry.attempts == 0
        pd.testing.assert_frame_equal(_stocks(restarted, order), initial)

        evidence = "Kết quả đối chiếu với nhà cung cấp giả lập"
        restarted.reconcile_dispatch(po_id, received_by_supplier, "quan_ly", evidence)
        if not received_by_supplier:
            assert restarted.get_po(po_id)["status"] == "approved"
            pd.testing.assert_frame_equal(_stocks(restarted, order), initial)
            restarted.send_po_to_supplier(po_id, retry, actor="quan_ly")
        assert retry.attempts == int(not received_by_supplier)
        assert restarted.get_po(po_id)["status"] == "sent"

        expected = initial.copy()
        for line in order["lines"]:
            expected.loc[line["sku_id"], "on_order"] += line["final_qty"]
        pd.testing.assert_frame_equal(_stocks(restarted, order), expected)
        events = restarted.po_history(po_id)
        assert len(events[events["event"] == "sent"]) == 1
        reconciled, = events.loc[events["event"] == "dispatch_reconciled", "detail_json"]
        assert json.loads(reconciled) == {"delivered": received_by_supplier, "evidence": evidence}


def test_multiline_receipt_is_atomic_and_completion_is_not_counted_twice(service, approved_order):
    po_id = approved_order
    service.send_po_to_supplier(po_id, RecordedSender(), actor="quan_ly")
    order = service.get_po(po_id)
    initial = _stocks(service, order)
    first, second = order["lines"][:2]
    sku_a, sku_b = first["sku_id"], second["sku_id"]
    count = lambda table, column, key: service.conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE {column}=?", (key,)
    ).fetchone()[0]

    # Nếu một dòng vượt phần đang giao, cả phiếu không được áp dụng.
    with pytest.raises(GuardrailError, match=sku_b):
        service.record_receipt(po_id, {sku_a: first["final_qty"], sku_b: second["final_qty"] + 1},
                               actor="thu_kho", receipt_id="giao-1")
    assert service.get_po(po_id) == order
    pd.testing.assert_frame_equal(_stocks(service, order), initial)
    assert count("receipts", "po_id", po_id) == 0
    assert count("inventory_events", "reference", "giao-1") == 0

    # Có thể sửa nội dung phiếu chưa được lưu, và trạng thái chờ giao được giữ.
    first_delivery = {sku_a: first["final_qty"]}
    assert service.record_receipt(po_id, first_delivery, actor="thu_kho", receipt_id="giao-1")["status"] == "sent"
    assert count("deliveries", "po_ref", po_id) == 0
    assert _stocks(service, order).loc[sku_a, "on_order"] == pytest.approx(
        initial.loc[sku_a, "on_order"] - first["final_qty"]
    )
    with pytest.raises(GuardrailError, match="Mã phiếu nhận"):
        service.record_receipt(po_id, {sku_b: second["final_qty"]}, actor="thu_kho", receipt_id="giao-1")

    rest = {line["sku_id"]: line["final_qty"] for line in order["lines"][1:]}
    assert service.record_receipt(po_id, rest, actor="thu_kho", receipt_id="giao-2")["status"] == "received"
    assert service.record_receipt(po_id, rest, actor="thu_kho", receipt_id="giao-2")["replayed"]
    assert count("deliveries", "po_ref", po_id) == 1
    assert count("receipts", "po_id", po_id) == 2
    assert count("inventory_events", "reference", "giao-2") == len(rest)
    expected = initial.copy()
    for line in order["lines"]:
        expected.loc[line["sku_id"], "on_hand"] += line["final_qty"]
        expected.loc[line["sku_id"], "on_order"] -= line["final_qty"]
    pd.testing.assert_frame_equal(_stocks(service, order), expected)
