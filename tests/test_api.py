import importlib

import pytest


def test_api_endpoints(service, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    import src.api.main as api

    importlib.reload(api)
    api.app.dependency_overrides[api.svc] = lambda: service
    c = TestClient(api.app)
    assert c.get("/health").json() == {"status": "ok"}
    assert isinstance(c.get("/inventory?at_risk=true").json(), list)
    r = c.post("/jobs/weekly").json()
    assert r["pending"]
    po_id = r["pending"][0]
    assert c.post(f"/purchase-orders/{po_id}/send").status_code == 400  # chưa duyệt
    # X-User không còn là nguồn danh tính; chế độ demo dùng tài khoản demo đã xác định.
    assert c.post(f"/purchase-orders/{po_id}/approve", headers={"X-User": "quan_ly"}).json()["status"] == "approved"
    assert c.post(f"/purchase-orders/{po_id}/send").json()["status"] == "sent"
    chat = c.post("/chat", json={"message": "Mặt hàng nào sắp hết?"}).json()
    assert "reply" in chat and chat["proposals"] == []
    assert not [r.path for r in api.app.routes if "confirm" in r.path]  # API chưa đăng nhập: không cho xác nhận
