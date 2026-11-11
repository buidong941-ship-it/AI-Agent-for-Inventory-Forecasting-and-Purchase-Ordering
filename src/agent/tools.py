"""Định nghĩa tool cho agent và bộ điều phối gọi tool (kèm guardrails + audit log)."""
from __future__ import annotations

import json
import uuid

from ..service import GuardrailError, InventoryService, dumps
from .guardrails import FORBIDDEN_TOOLS, collect_numbers, sanitize, verify_numbers


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


TOOL_SCHEMAS = [
    dict(name="get_inventory_status",
         description="Tồn kho hiện tại, hàng đang về, bán TB/ngày 28 ngày, số ngày đủ dùng, lead time và cờ at_risk "
                     "(ngày đủ dùng < lead time). Không truyền sku_ids để lấy tất cả.",
         input_schema=_obj({"sku_ids": {"type": "array", "items": {"type": "string"}},
                            "only_at_risk": {"type": "boolean"}})),
    dict(name="get_sales_history", description="Lịch sử bán của một SKU trong N ngày gần nhất.",
         input_schema=_obj({"sku_id": {"type": "string"}, "days": {"type": "integer"}}, ["sku_id"])),
    dict(name="search_products",
         description="Tìm SKU theo tên (tiếng Việt, có hoặc không dấu). Trả kèm các dòng đơn đang mở chứa SKU đó.",
         input_schema=_obj({"query": {"type": "string"}}, ["query"])),
    dict(name="run_forecast", description="Chạy dự báo nhu cầu theo tuần cho các SKU (mô hình chọn theo nhóm SKU).",
         input_schema=_obj({"sku_ids": {"type": "array", "items": {"type": "string"}},
                            "horizon": {"type": "integer", "description": "số tuần, mặc định 8"}})),
    dict(name="compute_reorder_plan",
         description="Tính tồn kho an toàn, điểm đặt hàng, mức tồn mục tiêu và số lượng cần đặt cho mọi SKU "
                     "từ dự báo mới nhất. Trả về plan_id.",
         input_schema=_obj({"policy_params": {"type": "object", "description": "tùy chọn: review_days, service_levels"}})),
    dict(name="build_purchase_orders",
         description="Tạo đơn hàng nháp theo nhà cung cấp từ plan_id, áp ràng buộc thùng, MOQ, hạn dùng, ngân sách tuần.",
         input_schema=_obj({"plan_id": {"type": "string"}})),
    dict(name="detect_anomalies",
         description="Tìm SKU bán tăng/giảm bất thường, NCC hay giao trễ, hàng sắp hết, dữ liệu khả nghi.",
         input_schema=_obj({})),
    dict(name="list_purchase_orders", description="Liệt kê đơn hàng theo trạng thái.",
         input_schema=_obj({"status": {"type": "string", "enum": ["draft", "pending_approval", "approved", "sent",
                                                                   "received", "cancelled"]}})),
    dict(name="explain_line", description="Dữ liệu giải thích một dòng đơn: dự báo, tồn, đang về, lead time, SS, công thức.",
         input_schema=_obj({"po_id": {"type": "string"}, "sku_id": {"type": "string"}}, ["po_id", "sku_id"])),
    dict(name="request_approval",
         description="Gửi đề xuất đơn hàng cho quản lý duyệt qua Telegram/Zalo kèm tin nhắn tóm tắt.",
         input_schema=_obj({"po_ids": {"type": "array", "items": {"type": "string"}},
                            "message": {"type": "string"}}, ["po_ids"])),
    dict(name="update_po_line",
         description="Sửa số lượng một dòng đơn theo yêu cầu của quản lý. unit='pack' nếu số lượng tính bằng thùng.",
         input_schema=_obj({"po_id": {"type": "string"}, "sku_id": {"type": "string"},
                            "qty": {"type": "number"}, "unit": {"type": "string", "enum": ["unit", "pack"]}},
                           ["po_id", "sku_id", "qty"])),
    dict(name="send_po_to_supplier", description="Gửi đơn ĐÃ ĐƯỢC DUYỆT cho nhà cung cấp.",
         input_schema=_obj({"po_id": {"type": "string"}}, ["po_id"])),
    dict(name="record_receipt", description="Ghi nhận số lượng thực nhận của một đơn (sku_id → số lượng).",
         input_schema=_obj({"po_id": {"type": "string"},
                            "lines": {"type": "object", "additionalProperties": {"type": "number"}}}, ["po_id"])),
]

TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}


class AgentToolkit:
    def __init__(self, service: InventoryService, notifier=None, sender=None, run_id: str | None = None):
        self.service = service
        self.notifier = notifier
        self.sender = sender
        self.run_id = run_id or "RUN-" + uuid.uuid4().hex[:8]
        self.calls: list[dict] = []
        self.seen_numbers: set = set()
        self.flagged_text: list = []

    # ------------------------------------------------------------------ thực thi
    def _exec(self, name: str, a: dict):
        s = self.service
        if name == "get_inventory_status":
            rows = s.inventory_status(a.get("sku_ids"))
            if a.get("only_at_risk"):
                rows = [r for r in rows if r.get("at_risk")]
            return rows[:60]
        if name == "get_sales_history":
            return s.sales_history(a["sku_id"], int(a.get("days", 28)))
        if name == "search_products":
            return s.search_products(a["query"])
        if name == "run_forecast":
            return s.run_forecast(a.get("sku_ids"), a.get("horizon"))
        if name == "compute_reorder_plan":
            return s.compute_reorder_plan(a.get("policy_params"))
        if name == "build_purchase_orders":
            return s.build_purchase_orders(a.get("plan_id"))
        if name == "detect_anomalies":
            return s.detect_anomalies()
        if name == "list_purchase_orders":
            df = s.list_pos(a.get("status"))
            sup = s.suppliers().set_index("supplier_id")["name"]
            df = df.assign(supplier_name=df["supplier_id"].map(sup))
            return dict(count=len(df), total_amount=round(float(df["total_amount"].sum())),
                        orders=df[["po_id", "supplier_id", "supplier_name", "status", "total_amount",
                                   "expected_delivery"]].to_dict("records"))
        if name == "explain_line":
            return s.explain_line(a["po_id"], a["sku_id"])
        if name == "request_approval":
            msg = a.get("message")
            warn = []
            if msg:
                # kiểm tra chéo số trong tin nhắn với dữ liệu PO trước khi gửi cho người quản lý
                bad = verify_numbers(msg, self.seen_numbers | self._po_numbers(a["po_ids"]))
                if bad:
                    warn = bad
                    msg = msg + "\n\n(Bảng đối chiếu từ hệ thống)\n" + s.raw_summary(a["po_ids"])
            res = s.request_approval(a["po_ids"], msg, self.notifier)
            res["unverified_numbers_in_message"] = warn
            return res
        if name == "update_po_line":
            return s.update_po_line(a["po_id"], a["sku_id"], a["qty"], a.get("unit", "unit"))
        if name == "send_po_to_supplier":
            return s.send_po_to_supplier(a["po_id"], self.sender)
        if name == "record_receipt":
            return s.record_receipt(a["po_id"], a.get("lines"))
        raise KeyError(name)

    def _po_numbers(self, po_ids) -> set:
        nums = set()
        for p in po_ids:
            try:
                collect_numbers(self.service.get_po(p), nums)
            except Exception:
                pass
        return nums

    def dispatch(self, name: str, tool_input: dict) -> tuple[str, bool]:
        """Trả về (nội dung JSON cho tool_result, is_error)."""
        tool_input = tool_input or {}
        if isinstance(tool_input, str):
            try:
                tool_input = json.loads(tool_input)
            except json.JSONDecodeError:
                tool_input = {}
        is_error = False
        if name in FORBIDDEN_TOOLS or name not in TOOL_NAMES:
            out = {"error": f"Tool '{name}' không tồn tại hoặc agent không có quyền dùng"}
            is_error = True
        else:
            try:
                out = sanitize(self._exec(name, tool_input), self.flagged_text)
            except GuardrailError as e:
                out = {"error": f"BỊ CHẶN BỞI GUARDRAIL: {e}"}
                is_error = True
            except (KeyError, ValueError, TypeError) as e:
                out = {"error": f"Lỗi khi chạy {name}: {e}"}
                is_error = True
        collect_numbers(out, self.seen_numbers)
        self.calls.append(dict(name=name, input=tool_input, output=out, is_error=is_error))
        self.service.log(self.run_id, "tool_call", name, tool_input, out)
        return dumps(out), is_error

    def called(self, name: str) -> list[dict]:
        return [c for c in self.calls if c["name"] == name]
