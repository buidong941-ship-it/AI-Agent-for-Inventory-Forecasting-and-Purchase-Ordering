"""FastAPI backend: tồn kho, dự báo, đơn hàng, duyệt, chat với agent.

Chạy: uvicorn src.api.main:app --reload
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from ..agent.runner import InventoryAgent
from ..agent.tools import AgentToolkit
from ..config import get_settings
from ..notify.channels import make_notifier
from ..service import GuardrailError, InventoryService, _jsonable
from ..workflows import run_daily_alert, run_weekly

app = FastAPI(title="Inventory AI Agent", version="1.0.0")
_settings = get_settings()


def svc() -> InventoryService:
    return InventoryService(settings=_settings)


class ChatIn(BaseModel):
    message: str


class LineUpdate(BaseModel):
    sku_id: str
    qty: float
    unit: str = "unit"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/inventory")
def inventory(at_risk: bool = False, s: InventoryService = Depends(svc)):
    rows = s.inventory_status()
    return _jsonable([r for r in rows if r.get("at_risk")] if at_risk else rows)


@app.get("/forecasts")
def forecasts(sku_id: str | None = None, s: InventoryService = Depends(svc)):
    fc = s.forecasts()
    if sku_id:
        fc = fc[fc["sku_id"] == sku_id]
    return _jsonable(fc.to_dict("records"))


@app.get("/purchase-orders")
def list_pos(status: str | None = None, s: InventoryService = Depends(svc)):
    return _jsonable(s.list_pos(status).to_dict("records"))


@app.get("/purchase-orders/{po_id}")
def get_po(po_id: str, s: InventoryService = Depends(svc)):
    try:
        return _jsonable(s.get_po(po_id))
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.post("/purchase-orders/{po_id}/approve")
def approve(po_id: str, x_user: str = Header(...), s: InventoryService = Depends(svc)):
    """Duyệt đơn – yêu cầu header X-User (người quản lý)."""
    try:
        return s.approve(po_id, x_user)
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/purchase-orders/{po_id}/reject")
def reject(po_id: str, x_user: str = Header(...), s: InventoryService = Depends(svc)):
    return s.reject(po_id, x_user)


@app.patch("/purchase-orders/{po_id}/lines")
def update_line(po_id: str, body: LineUpdate, s: InventoryService = Depends(svc)):
    try:
        return _jsonable(s.update_po_line(po_id, body.sku_id, body.qty, body.unit))
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/purchase-orders/{po_id}/send")
def send(po_id: str, s: InventoryService = Depends(svc)):
    try:
        return _jsonable(s.send_po_to_supplier(po_id, make_notifier(_settings)))
    except GuardrailError as e:
        raise HTTPException(400, str(e))


@app.post("/chat")
def chat(body: ChatIn, s: InventoryService = Depends(svc)):
    agent = InventoryAgent(AgentToolkit(s, notifier=make_notifier(_settings)))
    res = agent.run(body.message)
    return {"reply": res.text, "tools": [c["name"] for c in res.tool_calls], "fallback": res.used_fallback}


@app.post("/jobs/weekly")
def weekly(s: InventoryService = Depends(svc)):
    out = run_weekly(s, notifier=make_notifier(_settings))
    out.pop("result", None)
    return _jsonable(out)


@app.post("/jobs/daily-alert")
def daily(s: InventoryService = Depends(svc)):
    return run_daily_alert(s, make_notifier(_settings))
