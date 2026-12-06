"""Quy trình chạy định kỳ: hằng tuần (đề xuất đơn) và hằng ngày (cảnh báo hết hàng)."""
from __future__ import annotations

import json

from .agent.prompts import WEEKLY_TASK
from .agent.runner import AgentResult, InventoryAgent
from .agent.tools import AgentToolkit
from .service import GuardrailError, InventoryService, _now, dumps


def run_weekly(service: InventoryService, client=None, connector=None, notifier=None, job_key=None) -> dict:
    job_key = job_key or f"weekly:{service.budget_week}"
    with service.transaction():
        previous = service.conn.execute("SELECT * FROM jobs WHERE job_key=?", (job_key,)).fetchone()
        if previous:
            if previous['status'] == 'done':
                out = json.loads(previous['result_json'])
                out['result'] = AgentResult(text=out['message'], used_fallback=out['used_fallback'])
                out['replayed'] = True
                return out
            raise GuardrailError("Lần chạy này đang xử lý hoặc cần kiểm tra lỗi; xem màn hình Vận hành")
        service.conn.execute("INSERT INTO jobs(job_key,status,started_at) VALUES (?,'running',?)", (job_key, _now()))
    try:
        out = _run_weekly(service, client, connector, notifier)
        with service.transaction():
            saved = {k: v for k, v in out.items() if k != 'result'}
            service.conn.execute("UPDATE jobs SET status='done',finished_at=?,result_json=? WHERE job_key=?",
                                 (_now(), dumps(saved), job_key))
        return {**out, 'replayed': False}
    except BaseException as exc:
        with service.transaction():
            service.conn.execute("UPDATE jobs SET status='failed',finished_at=?,error=? WHERE job_key=?",
                                 (_now(), str(exc)[:1000], job_key))
        raise


def _run_weekly(service: InventoryService, client=None, connector=None, notifier=None) -> dict:
    status = service.sync_data(connector)
    service.check_freshness()
    toolkit = AgentToolkit(service, notifier=notifier)
    agent = InventoryAgent(toolkit, client=client)
    task = WEEKLY_TASK
    if status.get("status") == "stale":
        task += (f" Lưu ý: đồng bộ dữ liệu POS thất bại ({status.get('error')}); dữ liệu mới nhất đến "
                 f"{status.get('last_data_date')}.")
    res = agent.run(task)
    # Lưới an toàn: LLM lỗi hoặc kết thúc mà chưa tạo đơn → code tự tạo; chưa gửi duyệt → hệ thống tự gửi
    built = any(not c["is_error"] for c in toolkit.called("build_purchase_orders"))
    if not built:
        try:
            service.run_forecast()
            service.compute_reorder_plan()
            service.build_purchase_orders()
        except Exception as e:  # pragma: no cover
            res.text += f"\n(Lỗi khi tạo đơn: {e})"
    drafts = service.list_pos("draft")
    if not built or res.used_fallback:
        res.text += "\n" + service.raw_summary(drafts["po_id"].tolist())
    if len(drafts):
        trusted = not (res.unverified_numbers or res.unsupported_claims)
        service.request_approval(drafts["po_id"].tolist(), res.text if trusted else None, notifier)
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
