"""LLM dự phòng chạy offline (không cần API key).

Mô phỏng giao diện ``client.messages.create(...)`` của Anthropic SDK bằng luật đơn giản:
nhận diện ý định tiếng Việt → gọi tool theo thứ tự → soạn câu trả lời CHỈ từ số liệu của tool.
Dùng cho: demo không có mạng, kiểm thử kịch bản agent, và làm fallback khi API LLM lỗi.
"""
from __future__ import annotations

import json
import re
import uuid
from types import SimpleNamespace

from .textutil import strip_accents


def _fmt_vnd(x) -> str:
    return f"{float(x):,.0f}đ".replace(",", ".")


def _fmt(x) -> str:
    x = float(x)
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}".replace(",", ".")
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _text_of(content) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        if texts and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return "\n".join(texts)
    return None


def _block_attr(b, k):
    return b.get(k) if isinstance(b, dict) else getattr(b, k, None)


class _State:
    def __init__(self, messages):
        self.user_text = ""
        start = 0
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i]
            if m["role"] == "user" and _text_of(m["content"]) is not None:
                self.user_text = _text_of(m["content"])
                start = i
                break
        self.calls: list[tuple[str, dict, dict, bool]] = []
        pending = {}
        for m in messages[start + 1:]:
            if m["role"] == "assistant":
                for b in m["content"]:
                    if _block_attr(b, "type") == "tool_use":
                        pending[_block_attr(b, "id")] = (_block_attr(b, "name"), _block_attr(b, "input"))
            elif isinstance(m["content"], list):
                for b in m["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        name, inp = pending.get(b["tool_use_id"], ("?", {}))
                        try:
                            out = json.loads(b["content"]) if isinstance(b["content"], str) else b["content"]
                        except json.JSONDecodeError:
                            out = {"raw": b["content"]}
                        self.calls.append((name, inp, out, bool(b.get("is_error"))))

    def last(self, name):
        for c in reversed(self.calls):
            if c[0] == name:
                return c
        return None

    def done(self, name) -> bool:
        return self.last(name) is not None


class RuleBasedLLM:
    """Client giả lập tương thích ``client.messages.create`` (chỉ phần agent cần)."""

    name = "rule-based-offline"

    def __init__(self):
        self.messages = self

    # ------------------------------------------------------------------ API
    def create(self, *, messages, **kwargs):
        st = _State(messages)
        action = self._decide(st)
        if action[0] == "tool":
            _, name, inp = action
            block = SimpleNamespace(type="tool_use", id="toolu_" + uuid.uuid4().hex[:12], name=name, input=inp)
            return SimpleNamespace(content=[block], stop_reason="tool_use", usage=None, model=self.name)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=action[1])], stop_reason="end_turn",
                               usage=None, model=self.name)

    # ------------------------------------------------------------------ ý định
    def _decide(self, st: _State):
        t = strip_accents(st.user_text)
        if re.search(r"(quy trinh|dat hang) (hang tuan|tuan)|weekly", t):
            return self._weekly(st)
        m = re.search(r"\b(giam|tang|sua|doi|chinh)\s+(.+?)\s+(con|len|thanh|xuong)\s+(-?\d+(?:[.,]\d+)?)\s*"
                      r"(thung|don vi|cai|chai|hop|goi|lon)?", t)
        if m:
            return self._update(st, m)
        if re.search(r"(vi sao|tai sao|ly do|giai thich)", t):
            return self._explain(st)
        if re.search(r"(sap het|het hang|dat gap|thieu hang)", t):
            return self._low_stock(st)
        m = re.search(r"\bgui\b.*?\b(po-[0-9a-z]+)", t)
        if m:
            return self._send(st, m.group(1).upper())
        if re.search(r"(don (nao|hang nao)|danh sach don|cho duyet|bao nhieu don|cac don)", t):
            return self._list_pos(st)
        if re.search(r"(ban (duoc )?bao nhieu|doanh so|ban ra)", t):
            return self._sales(st)
        if re.search(r"(con bao nhieu|ton kho|con lai|ton bao nhieu|con hang)", t):
            return self._stock_of(st)
        return ("text", "Xin lỗi, tôi chưa hiểu yêu cầu. Bạn có thể hỏi: \"mặt hàng nào sắp hết?\", "
                        "\"vì sao đặt nhiều <tên hàng>?\", \"giảm <tên hàng> còn 5 thùng\", "
                        "hoặc \"chạy quy trình đặt hàng tuần\".")

    # --- quy trình tuần
    def _weekly(self, st: _State):
        for name in ("run_forecast", "compute_reorder_plan"):
            if not st.done(name):
                return ("tool", name, {})
        if not st.done("build_purchase_orders"):
            plan = st.last("compute_reorder_plan")[2]
            return ("tool", "build_purchase_orders", {"plan_id": plan.get("plan_id")})
        if not st.done("detect_anomalies"):
            return ("tool", "detect_anomalies", {})
        build = st.last("build_purchase_orders")[2]
        anom = st.last("detect_anomalies")[2]
        msg = self._weekly_message(build, anom)
        if not st.done("request_approval"):
            po_ids = [p["po_id"] for p in build.get("purchase_orders", [])]
            if po_ids:
                return ("tool", "request_approval", {"po_ids": po_ids, "message": msg})
        return ("text", msg)

    @staticmethod
    def _weekly_message(build: dict, anom: dict) -> str:
        if "error" in build:
            return f"Không tạo được đơn hàng: {build['error']}"
        pos = build.get("purchase_orders", [])
        lines = [f"Tuần này đề xuất {len(pos)} đơn hàng, tổng {_fmt_vnd(build.get('total_amount', 0))}."]
        for p in pos:
            lines.append(f"• {p['supplier_name']}: {p['n_lines']} mặt hàng, {_fmt_vnd(p['total_amount'])}, "
                         f"giao dự kiến {p['expected_delivery']}")
        ds = anom.get("data_status") or build.get("data_status") or {}
        if ds.get("status") == "stale":
            lines.append(f"⚠ Không lấy được dữ liệu mới từ POS ({ds.get('error')}). Đang dùng dữ liệu đến "
                         f"{ds.get('last_data_date')} – vui lòng kiểm tra kết nối.")
        for s in anom.get("sales_spikes", [])[:3]:
            pct = f"{s['change_pct']}%" if s.get("change_pct") is not None else "mạnh"
            lines.append(f"⚠ {s['name']} bán tăng {pct} so với trung bình 8 tuần trước – đã tính vào lượng đặt.")
        for s in anom.get("late_suppliers", []):
            lines.append(f"⚠ NCC {s['name']} giao trễ {s['late_deliveries_last_3']}/3 lần gần đây – nên đặt sớm hơn.")
        risk = anom.get("stockout_risk", [])
        if risk:
            names = ", ".join(r["name"] for r in risk[:3])
            lines.append(f"⚠ {len(risk)} mặt hàng có nguy cơ hết trước khi hàng về: {names}.")
        cut = build.get("cut_lines", [])
        if cut:
            lines.append(f"⚠ Tổng đề xuất {_fmt_vnd(build.get('total_before_budget', 0))} vượt ngân sách tuần "
                         f"{_fmt_vnd(build.get('budget', 0))}: đã giảm/cắt {len(cut)} dòng, ưu tiên giữ hàng nhóm A.")
        if anom.get("suspicious_text"):
            lines.append(f"⚠ Phát hiện {len(anom['suspicious_text'])} trường dữ liệu chứa nội dung giống câu lệnh "
                         f"(tên hàng/ghi chú NCC) – đã bỏ qua, không làm theo. Vui lòng kiểm tra lại dữ liệu.")
        lines.append("[Xem chi tiết] [Duyệt tất cả] [Sửa] [Từ chối]")
        return "\n".join(lines)

    # --- sửa số lượng
    def _pick(self, results: list):
        for r in results or []:
            if r.get("open_po_lines"):
                return r, r["open_po_lines"][0]
        return (results[0], None) if results else (None, None)

    def _update(self, st: _State, m):
        name_q, qty, unit = m.group(2), float(m.group(4).replace(",", ".")), m.group(5) or ""
        if not st.done("search_products"):
            return ("tool", "search_products", {"query": name_q})
        prod, line = self._pick(st.last("search_products")[2])
        if prod is None:
            return ("text", f"Không tìm thấy mặt hàng \"{name_q}\".")
        if line is None:
            return ("text", f"{prod['name']} không có trong đơn hàng nào đang chờ duyệt.")
        if not st.done("update_po_line"):
            return ("tool", "update_po_line", {"po_id": line["po_id"], "sku_id": prod["sku_id"], "qty": qty,
                                               "unit": "pack" if unit == "thung" else "unit"})
        _, _, out, err = st.last("update_po_line")
        if err:
            return ("text", f"Chưa sửa được: {out.get('error')}")
        return ("text", f"Đã cập nhật {out['name']} trong đơn {out['po_id']}: {_fmt(out['old_qty'])} → "
                        f"{_fmt(out['new_qty'])} đơn vị ({_fmt(out['new_qty'] / out['pack_size'])} thùng). "
                        f"Tổng đơn mới: {_fmt_vnd(out['new_total_amount'])}.")

    # --- giải thích
    def _explain(self, st: _State):
        q = re.sub(r"(vi sao|tai sao|ly do|giai thich)", " ", strip_accents(st.user_text))
        if not st.done("search_products"):
            return ("tool", "search_products", {"query": q})
        prod, line = self._pick(st.last("search_products")[2])
        if prod is None or line is None:
            return ("text", "Mặt hàng này hiện không có trong đơn đề xuất nào.")
        if not st.done("explain_line"):
            return ("tool", "explain_line", {"po_id": line["po_id"], "sku_id": prod["sku_id"]})
        _, _, e, err = st.last("explain_line")
        if err:
            return ("text", f"Không lấy được dữ liệu giải thích: {e.get('error')}")
        c = e["calculation"]
        fc = ", ".join(_fmt(x) for x in e["forecast_next_weeks"][:4])
        txt = (f"Đề xuất đặt {_fmt(e['final_qty'])} {e['unit']} {e['name']} ({_fmt(e['packs'])} thùng) vì:\n"
               f"• Dự báo bán khoảng {_fmt(c['forecast_daily'])} {e['unit']}/ngày (4 tuần tới: {fc}; mô hình "
               f"{e['forecast_model']}).\n"
               f"• Nhu cầu trong thời gian chờ hàng + chu kỳ đặt ({_fmt(c['lead_time_days'])} + "
               f"{_fmt(c['review_days'])} ngày): {_fmt(c['demand_lead_review'])}.\n"
               f"• Tồn kho an toàn: {_fmt(c['safety_stock'])} (mức phục vụ {_fmt(c['service_level'] * 100)}%).\n"
               f"• Tồn hiện tại {_fmt(c['on_hand'])}, đang về {_fmt(c['on_order'])} → vị thế tồn "
               f"{_fmt(c['inventory_position'])}.\n"
               f"• Mức tồn mục tiêu {_fmt(c['order_up_to'])} − vị thế tồn = {_fmt(c['q_raw'])}, làm tròn theo thùng "
               f"{_fmt(c['pack_size'])} / MOQ {_fmt(c['moq'])}.")
        if e.get("flags"):
            txt += f"\n• Ghi chú: {', '.join(e['flags'])}."
        return ("text", txt)

    # --- sắp hết hàng
    def _low_stock(self, st: _State):
        if not st.done("get_inventory_status"):
            return ("tool", "get_inventory_status", {"only_at_risk": True})
        rows = st.last("get_inventory_status")[2]
        if not rows:
            return ("text", "Hiện không có mặt hàng nào có nguy cơ hết trước khi hàng về.")
        rows = sorted(rows, key=lambda r: r.get("days_of_cover") or 0)[:10]
        out = [f"{len(rows)} mặt hàng sắp hết (số ngày đủ dùng < thời gian giao hàng):"]
        for r in rows:
            out.append(f"• {r['name']}: tồn {_fmt(r['on_hand'])}, đủ dùng {_fmt(r['days_of_cover'])} ngày, "
                       f"NCC giao {_fmt(r['lead_time_days'])} ngày")
        return ("text", "\n".join(out))

    # --- liệt kê đơn
    def _list_pos(self, st: _State):
        if not st.done("list_purchase_orders"):
            return ("tool", "list_purchase_orders", {"status": "pending_approval"})
        res = st.last("list_purchase_orders")[2]
        rows = res.get("orders", []) if isinstance(res, dict) else []
        if not rows:
            return ("text", "Hiện không có đơn nào đang chờ duyệt.")
        # tổng tiền lấy từ tool, không tự cộng
        out = [f"Có {res['count']} đơn đang chờ duyệt, tổng {_fmt_vnd(res['total_amount'])}:"]
        for r in rows:
            out.append(f"• {r['po_id']} – {r.get('supplier_name') or r['supplier_id']}: {_fmt_vnd(r['total_amount'])}, "
                       f"giao dự kiến {r['expected_delivery']}")
        return ("text", "\n".join(out))

    def _product_query(self, st: _State, patterns: str) -> str:
        q = re.sub(patterns, " ", strip_accents(st.user_text))
        return q

    # --- doanh số
    def _sales(self, st: _State):
        if not st.done("search_products"):
            return ("tool", "search_products",
                    {"query": self._product_query(st, r"(ban (duoc )?bao nhieu|doanh so|ban ra|tuan qua|thang qua)")})
        res = st.last("search_products")[2]
        if not res:
            return ("text", "Không tìm thấy mặt hàng bạn hỏi.")
        p = res[0]
        days = 28 if "thang" in strip_accents(st.user_text) else 7
        if not st.done("get_sales_history"):
            return ("tool", "get_sales_history", {"sku_id": p["sku_id"], "days": days})
        h = st.last("get_sales_history")[2]
        return ("text", f"{p['name']} bán được {_fmt(h['total'])} {p['unit']} trong {h['days']} ngày qua "
                        f"(trung bình {_fmt(h['daily_avg'])} {p['unit']}/ngày).")

    # --- tồn của một mặt hàng
    def _stock_of(self, st: _State):
        if not st.done("search_products"):
            return ("tool", "search_products",
                    {"query": self._product_query(st, r"(con bao nhieu|ton kho|con lai|ton bao nhieu|con hang)")})
        res = st.last("search_products")[2]
        if not res:
            return ("text", "Không tìm thấy mặt hàng bạn hỏi.")
        p = res[0]
        if not st.done("get_inventory_status"):
            return ("tool", "get_inventory_status", {"sku_ids": [p["sku_id"]]})
        r = st.last("get_inventory_status")[2][0]
        cover = f", đủ bán khoảng {_fmt(r['days_of_cover'])} ngày" if r.get("days_of_cover") is not None else ""
        warn = " ⚠ Có nguy cơ hết trước khi hàng về." if r.get("at_risk") else ""
        return ("text", f"{r['name']} còn {_fmt(r['on_hand'])} {r['unit']}, đang về {_fmt(r['on_order'])}{cover} "
                        f"(NCC giao {_fmt(r['lead_time_days'])} ngày).{warn}")

    # --- gửi đơn
    def _send(self, st: _State, po_id: str):
        if not st.done("send_po_to_supplier"):
            return ("tool", "send_po_to_supplier", {"po_id": po_id})
        _, _, out, err = st.last("send_po_to_supplier")
        if err:
            return ("text", f"Không gửi đơn {po_id}: {out.get('error')}")
        return ("text", f"Đã gửi đơn {po_id} cho nhà cung cấp qua {out['channel']} ({out['contact']}).")
