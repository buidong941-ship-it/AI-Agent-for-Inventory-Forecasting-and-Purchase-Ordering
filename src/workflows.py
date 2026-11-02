"""Quy trình chạy định kỳ: hằng tuần (đề xuất đơn) và hằng ngày (cảnh báo hết hàng)."""
from __future__ import annotations

from .agent.prompts import WEEKLY_TASK
from .agent.runner import InventoryAgent
from .agent.tools import AgentToolkit
from .service import InventoryService


def run_weekly(service: InventoryService, client=None, connector=None, notifier=None, sender=None) -> dict:
    status = service.sync_data(connector)
    toolkit = AgentToolkit(service, notifier=notifier, sender=sender)
    agent = InventoryAgent(toolkit, client=client)
    task = WEEKLY_TASK
    if status.get("status") == "stale":
        task += (f" Lưu ý: đồng bộ dữ liệu POS thất bại ({status.get('error')}); dữ liệu mới nhất đến "
                 f"{status.get('last_data_date')}.")
    res = agent.run(task)
    # Lưới an toàn: nếu agent/LLM không gửi duyệt thì hệ thống tự gửi bảng thô
    drafts = service.list_pos("draft")
    if res.used_fallback and not toolkit.called("build_purchase_orders"):
        try:
            service.run_forecast()
            service.compute_reorder_plan()
            service.build_purchase_orders()
            drafts = service.list_pos("draft")
        except Exception as e:  # pragma: no cover
            res.text += f"\n(Lỗi khi tạo đơn: {e})"
    if len(drafts):
        service.request_approval(drafts["po_id"].tolist(), res.text if not res.unverified_numbers else None, notifier)
    return dict(run_id=toolkit.run_id, data_status=status, message=res.text, tool_calls=[c["name"] for c in res.tool_calls],
                used_fallback=res.used_fallback, unverified_numbers=res.unverified_numbers,
                pending=service.list_pos("pending_approval")["po_id"].tolist(), result=res)


def run_daily_alert(service: InventoryService, notifier=None) -> dict:
    """Cảnh báo khẩn: SKU có số ngày đủ dùng < lead time."""
    risk = [r for r in service.inventory_status() if r.get("at_risk")]
    if not risk:
        return {"alerts": 0}
    lines = [f"🚨 {len(risk)} mặt hàng có nguy cơ hết trước khi hàng về:"]
    for r in sorted(risk, key=lambda x: x["days_of_cover"] or 0)[:15]:
        lines.append(f"• {r['name']}: còn {r['on_hand']:.0f}, đủ ~{r['days_of_cover']} ngày, NCC giao "
                     f"{r['lead_time_days']:.0f} ngày")
    lines.append("Trả lời 'chạy quy trình đặt hàng tuần' để tạo đơn gấp.")
    msg = "\n".join(lines)
    if notifier is not None:
        notifier.send_alert(msg)
    return {"alerts": len(risk), "message": msg}
