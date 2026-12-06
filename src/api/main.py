"""FastAPI backend: tồn kho, dự báo, đơn hàng, duyệt, chat với agent.

Chạy: uvicorn src.api.main:app --reload
"""
from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Query
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from ..agent.llm_clients import ai_stack
from ..agent.runner import InventoryAgent
from ..agent.tools import AgentToolkit
from ..config import get_settings
from ..notify.channels import make_notifier
from ..service import GuardrailError, InventoryService, _jsonable
from ..workflows import run_daily_alert, run_weekly
from ..auth import authenticate, demo_identity, allow_attempt

app = FastAPI(title="Inventory AI Agent", version="1.0.0")
_settings = get_settings()


def svc():
    service = InventoryService(settings=get_settings())
    try:
        yield service
    finally:
        service.close()


security = HTTPBasic(auto_error=False)


def permission(name):
    def check(request: Request, credentials: HTTPBasicCredentials | None = Depends(security)):
        if not allow_attempt('api:' + (request.client.host if request.client else 'unknown')):
            raise HTTPException(429, "Quá nhiều yêu cầu; vui lòng thử lại sau", headers={'Retry-After': '60'})
        identity = authenticate(credentials.username, credentials.password) if credentials else demo_identity()
        if identity is None:
            raise HTTPException(401, "Cần đăng nhập", headers={"WWW-Authenticate": "Basic"})
        if not identity.can(name):
            raise HTTPException(403, "Bạn không có quyền thực hiện thao tác này")
        return identity
    return check


@app.exception_handler(GuardrailError)
async def guardrail_error(request: Request, exc: GuardrailError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(KeyError)
async def missing_error(request: Request, exc: KeyError):
    return JSONResponse(status_code=404, content={"detail": "Không tìm thấy dữ liệu"})


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class LineUpdate(BaseModel):
    sku_id: str
    qty: float = Field(ge=0, allow_inf_nan=False)
    unit: Literal["unit", "pack"] = "unit"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/inventory")
def inventory(at_risk: bool = False, s: InventoryService = Depends(svc), user=Depends(permission("read"))):
    rows = s.inventory_status()
    return _jsonable([r for r in rows if r.get("at_risk")] if at_risk else rows)


@app.get('/ready')
def ready(s: InventoryService = Depends(svc), user=Depends(permission('read'))):
    s.conn.execute('SELECT 1').fetchone()
    return {'database': 'ok', 'sales_until': str(s.as_of), 'today': str(s.today),
            'data_age_days': (s.today - s.as_of).days}


class ReceiptIn(BaseModel):
    receipt_id: str = Field(min_length=1, max_length=80)
    lines: dict[str, float]


@app.post('/purchase-orders/{po_id}/receipts')
def receive(po_id: str, body: ReceiptIn, s: InventoryService = Depends(svc), user=Depends(permission('receive'))):
    return s.record_receipt(po_id, body.lines, actor=user.name, receipt_id=body.receipt_id)


@app.get("/forecasts")
def forecasts(sku_id: str | None = None, s: InventoryService = Depends(svc), user=Depends(permission("read"))):
    fc = s.forecasts()
    if sku_id:
        fc = fc[fc["sku_id"] == sku_id]
    return _jsonable(fc.to_dict("records"))


@app.get("/purchase-orders")
def list_pos(status: str | None = None, s: InventoryService = Depends(svc), user=Depends(permission("read"))):
    return _jsonable(s.list_pos(status).to_dict("records"))


@app.get("/purchase-orders/{po_id}")
def get_po(po_id: str, s: InventoryService = Depends(svc), user=Depends(permission("read"))):
    try:
        return _jsonable(s.get_po(po_id))
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.post("/purchase-orders/{po_id}/approve")
def approve(po_id: str, expected_version: int | None = Query(None, ge=0),
            s: InventoryService = Depends(svc), user=Depends(permission("approve"))):
    """Duyệt đơn bằng danh tính đã xác thực và có quyền quản lý."""
    try:
        return s.approve(po_id, user.name, expected_version)
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/purchase-orders/{po_id}/reject")
def reject(po_id: str, s: InventoryService = Depends(svc), user=Depends(permission("approve"))):
    return s.reject(po_id, user.name)


@app.patch("/purchase-orders/{po_id}/lines")
def update_line(po_id: str, body: LineUpdate, s: InventoryService = Depends(svc), user=Depends(permission("edit"))):
    try:
        return _jsonable(s.update_po_line(po_id, body.sku_id, body.qty, body.unit, actor=user.name))
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/purchase-orders/{po_id}/send")
def send(po_id: str, s: InventoryService = Depends(svc), user=Depends(permission("send"))):
    try:
        return _jsonable(s.send_po_to_supplier(po_id, make_notifier(s.settings), actor=user.name))
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/chat")
def chat(body: ChatIn, s: InventoryService = Depends(svc), user=Depends(permission("chat"))):
    agent = InventoryAgent(AgentToolkit(s, notifier=make_notifier(_settings)))
    res = agent.run(body.message)
    return {"reply": res.text, "tools": [c["name"] for c in res.tool_calls], "fallback": res.used_fallback,
            "model": res.model, "ai": ai_stack(),
            # API chưa có đăng nhập nên chỉ trả phiếu; xác nhận trên Telegram hoặc dashboard
            "proposals": res.proposals}


@app.post("/jobs/weekly")
def weekly(s: InventoryService = Depends(svc), user=Depends(permission("run"))):
    out = run_weekly(s, notifier=make_notifier(_settings))
    out.pop("result", None)
    return _jsonable(out)


@app.post("/jobs/daily-alert")
def daily(s: InventoryService = Depends(svc), user=Depends(permission("run"))):
    return run_daily_alert(s, make_notifier(_settings))
