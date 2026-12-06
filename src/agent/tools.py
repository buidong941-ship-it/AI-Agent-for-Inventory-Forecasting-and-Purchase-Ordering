"""Định nghĩa tool cho agent và bộ điều phối gọi tool (kèm guardrails + audit log)."""
from __future__ import annotations

import json
import uuid

from ..service import GuardrailError, InventoryService, _jsonable, dumps
from .guardrails import FORBIDDEN_TOOLS, collect_numbers, sanitize, verify_numbers
from .jev import (CLAIM_LABELS, CLAIM_QUESTIONS, WRITE_QUESTIONS, YES, JevError, make_jev, noul,
                  scan_data_texts, intent_clear)

# Thao tác ghi qua chat: agent chỉ soạn phiếu, người quản lý bấm xác nhận thì mới thực hiện
CONFIRMED_TOOLS = {"update_po_line", "send_po_to_supplier", "record_receipt"}
MAX_CONTEXT_CHARS = 300  # phần cuối câu trả lời trước đó, thường chứa câu hỏi mà người dùng đang đáp lại
UNDERSTANDING = {"type": "string", "description":
                 "Viết TRƯỚC các tham số khác: một câu tiếng Việt có dấu diễn lại điều người dùng muốn theo câu mới "
                 "nhất và ngữ cảnh. Giữ nguyên ý phủ định, hoãn, hỏi hoặc giả định nếu có. Câu này hiện trên phiếu để "
                 "người quản lý đối chiếu; nếu câu này không yêu cầu thay đổi thì đừng gọi tool."}
MAX_STATE_CHARS = 50_000  # giữ dưới giới hạn 32k token mỗi câu hỏi của Jev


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
         description="Tạo đơn hàng nháp theo nhà cung cấp từ plan_id, áp ràng buộc thùng, MOQ, hạn dùng, ngân sách tuần. "
                     "cut_lines: bị giảm/cắt do ngân sách; blocked_lines: cần đặt nhưng giới hạn không đủ 1 thùng.",
         input_schema=_obj({"plan_id": {"type": "string"}})),
    dict(name="detect_anomalies",
         description="Tìm SKU bán tăng/giảm bất thường, NCC hay giao trễ, hàng sắp hết, dữ liệu khả nghi, "
                     "và mặt hàng cần đặt nhưng bị chặn vì giới hạn không đủ 1 thùng (blocked_lines).",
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
         description="Soạn phiếu sửa số lượng một dòng đơn theo yêu cầu của quản lý. unit='pack' nếu tính bằng "
                     "thùng. Chỉ soạn phiếu chờ người quản lý xác nhận, chưa sửa đơn.",
         input_schema=_obj({"understanding": UNDERSTANDING, "po_id": {"type": "string"}, "sku_id": {"type": "string"},
                            "qty": {"type": "number"}, "unit": {"type": "string", "enum": ["unit", "pack"]}},
                           ["understanding", "po_id", "sku_id", "qty"])),
    dict(name="send_po_to_supplier", description="Soạn phiếu gửi đơn ĐÃ ĐƯỢC DUYỆT cho nhà cung cấp. Chỉ soạn phiếu chờ người quản lý xác nhận, "
                     "chưa gửi.",
         input_schema=_obj({"understanding": UNDERSTANDING, "po_id": {"type": "string"}},
                           ["understanding", "po_id"])),
    dict(name="record_receipt",
          description="Soạn phiếu nhập kho với số lượng thực nhận lần này (sku_id → số lượng theo đơn vị lẻ; SKU không nêu "
                      "là chưa nhận). Hỗ trợ nhận nhiều đợt. Chỉ soạn phiếu chờ người quản lý xác nhận.",
         input_schema=_obj({"understanding": UNDERSTANDING, "po_id": {"type": "string"},
                            "lines": {"type": "object", "additionalProperties": {"type": "number"}}},
                            ["understanding", "po_id", "lines"])),
]

TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}


class AgentToolkit:
    def __init__(self, service: InventoryService, notifier=None, run_id: str | None = None, jev=None):
        self.service = service
        self.notifier = notifier
        self.run_id = run_id or "RUN-" + uuid.uuid4().hex[:8]
        self.calls: list[dict] = []
        self.seen_numbers: set = set()
        self.flagged_text: list = []
        self.jev = jev or make_jev()
        self.conversation: list[dict] = []
        self.proposals: list[dict] = []  # phiếu soạn trong lượt này, giao diện hiện nút xác nhận

    # ------------------------------------------------------------------ lớp kiểm tra Jev
    def begin(self, messages: list) -> None:
        """Gọi ở đầu mỗi lượt: ghi nhận hội thoại và chấm injection cho dữ liệu mới."""
        self.conversation = [{"role": m["role"], "content": m["content"]} for m in messages[-7:]
                             if isinstance(m["content"], str)]
        if self.jev:
            try:
                scan_data_texts(self.service, self.jev)
            except JevError as e:  # vẫn còn lớp regex trong sanitize()
                self.service.log(self.run_id, "jev_error", None, {"check": "scan_data"}, {"reason": str(e)})

    def _ask_jev(self, check: str, state: dict, questions: dict) -> dict | None:
        try:
            out = self.jev.ask(_jsonable(state), questions)
        except JevError as e:
            self.service.log(self.run_id, "jev_error", None, {"check": check}, {"reason": str(e)})
            return None
        self.service.log(self.run_id, "jev_check", None, {"check": check, "action": state.get("action")}, out)
        return out

    def _check_intent(self, name: str, a: dict) -> tuple[dict | None, list[str]]:
        """Jev đọc lại ý định để cảnh báo trên phiếu; người bấm xác nhận mới là người quyết định."""
        if not self.jev:
            return None, []
        action = {"tool": name, **a}
        if name != "send_po_to_supplier":  # Jev cần tên hàng, không chỉ mã SKU
            skus = [a["sku_id"]] if name == "update_po_line" else list(a.get("lines") or {})
            action["products"] = {l["sku_id"]: l["name"] for l in self.service.get_po(a["po_id"])["lines"]
                                  if l["sku_id"] in skus}
        p = self._ask_jev("write_intent", {"conversation": self.conversation, "action": action}, WRITE_QUESTIONS)
        if p is None:
            return None, ["Chưa kiểm tra được ý định vì dịch vụ Jev lỗi – hãy đọc kỹ phiếu"]
        return p, [] if intent_clear(p) else ["Có thể trợ lý đã hiểu sai ý bạn – hãy đọc kỹ trước khi xác nhận"]

    def unsupported_claims(self, text: str) -> list[str]:
        """Khẳng định không phải con số mà dữ liệu tool không chứng minh được (số đã có verify_numbers lo)."""
        if not self.jev or not text:
            return []
        s = self.service
        store = dict(name=s.settings.store_name, today=s.today, sales_data_until=s.as_of)
        state = dict(store=store, conversation=self.conversation, reply=text, tool_results=[
            dict(tool=c["name"], input=c["input"], success=not c["is_error"], output=c["output"]) for c in self.calls])
        if len(dumps(state)) > MAX_STATE_CHARS:  # cắt bớt bằng chứng sẽ gây báo sai → bỏ qua và ghi log
            self.service.log(self.run_id, "jev_error", None, {"check": "claims"}, {"reason": "dữ liệu quá dài"})
            return []
        p = self._ask_jev("claims", state, CLAIM_QUESTIONS) or {}
        return [CLAIM_LABELS[k] for k, v in p.items() if v >= YES]

    def _search(self, query: str) -> list[dict]:
        """Khớp tên theo từ trước; kết quả trống/yếu (gõ sai, viết tắt) thì nhờ Jev chọn trong danh mục."""
        found = self.service.search_products(query)
        if not self.jev or (found and found[0]["match_score"] >= YES):
            return found
        names = self.service.products().set_index("sku_id")["name"].to_dict()
        if not 0 < len(names) <= 255:  # giới hạn số lựa chọn của Jev
            return found
        ans = self._ask_jev("search", {"query": query, "products": list(names.values())}, {
            "pick": {"type": "choice", "instructions": "Which product does `query` refer to?", "criteria": names},
            "exists": noul("Does `query` refer to one of `products`, allowing for typos, missing Vietnamese diacritics "
                           "and abbreviations?")})
        if not ans or ans["exists"] < YES or ans["pick"]["confidence"] < YES:
            return found
        sku = ans["pick"]["choice"]
        hit = [r for r in self.service.search_products(names[sku]) if r["sku_id"] == sku]
        return hit + [r for r in found if r["sku_id"] != sku]

    # ------------------------------------------------------------------ thực thi
    def _exec(self, name: str, a: dict):
        s = self.service
        if name == "get_inventory_status":
            rows = s.inventory_status(a.get("sku_ids"))
            if a.get("only_at_risk"):
                rows = [r for r in rows if r.get("at_risk")]
            return rows
        if name == "get_sales_history":
            return s.sales_history(a["sku_id"], int(a.get("days", 28)))
        if name == "search_products":
            return self._search(a["query"])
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
            claims = []
            if msg:
                # kiểm tra chéo số trong tin nhắn với dữ liệu PO trước khi gửi cho người quản lý
                bad = verify_numbers(msg, self.seen_numbers | self._po_numbers(a["po_ids"]))
                claims = self.unsupported_claims(msg)
                if claims:
                    msg += "\n\n⚠ Tin nhắn này " + "; ".join(claims) + "."
                if bad or claims:
                    warn = bad
                    msg = msg + "\n\n(Bảng đối chiếu từ hệ thống)\n" + s.raw_summary(a["po_ids"])
            res = s.request_approval(a["po_ids"], msg, self.notifier)
            res["unverified_numbers_in_message"] = warn
            res["unsupported_claims_in_message"] = claims
            return res
        if name in CONFIRMED_TOOLS:
            # ý hiểu chỉ để người đọc: không đưa cho Jev (dễ làm lệch điểm), không trả lại LLM (số trong đó chưa đối chiếu)
            args = {k: v for k, v in a.items() if k != "understanding"}
            check, warnings = self._check_intent(name, args)
            proposal = s.propose_action(name, args, self.run_id, warnings, check, self._request(a.get("understanding")))
            self.proposals.append(proposal)
            # bỏ danh sách cảnh báo rỗng để trợ lý không nói "không có cảnh báo"
            return {k: v for k, v in proposal.items() if k != "request" and (k != "warnings" or v)}
        raise KeyError(name)

    def _request(self, understanding) -> dict:
        """Câu gốc, câu trợ lý nói ngay trước đó và ý hiểu của trợ lý, để hiện trên phiếu."""
        said = self.conversation[-1]["content"] if self.conversation else ""
        prev = self.conversation[-2] if len(self.conversation) > 1 else None
        context = " ".join(prev["content"].split()) if prev and prev["role"] == "assistant" else ""
        if len(context) > MAX_CONTEXT_CHARS:
            context = "…" + context[-MAX_CONTEXT_CHARS:]
        return dict(said=said, context=context, understanding=str(understanding or "")[:500])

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
                out = sanitize(self._exec(name, tool_input), self.flagged_text, self.service.flagged_texts())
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
