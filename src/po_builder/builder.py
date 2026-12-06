"""PO Builder: áp ràng buộc (thùng, MOQ, hạn dùng, hạn mức, ngân sách) và gộp đơn theo nhà cung cấp."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import pandas as pd

# cờ có thể làm lượng đặt về 0 khi giới hạn nhỏ hơn 1 thùng
BLOCK_REASONS = {"shelf_life_cap": "1 thùng nhiều hơn lượng được phép đặt theo hạn sử dụng",
                 "capped_max_qty": "1 thùng vượt hạn mức số lượng của mặt hàng"}
ABC_RANK = {"A": 0, "B": 1, "C": 2}


@dataclass
class POConstraints:
    weekly_budget: float = 215_000_000
    max_qty_multiple_of_monthly: float = 3.0
    shelf_life_safety: float = 0.8
    moq_flag_ratio: float = 0.5  # Q < 50% MOQ → gắn cờ cho người duyệt


@dataclass
class Line:
    sku_id: str
    name: str
    supplier_id: str
    abc_class: str
    pack_size: int
    q_raw: float
    suggested_qty: float
    unit_cost: float
    days_of_cover: float
    lead_time: float
    flags: list = field(default_factory=list)
    reason: dict = field(default_factory=dict)

    @property
    def amount(self) -> float:
        return self.suggested_qty * self.unit_cost

    def priority(self):
        # nhóm A trước, rồi hàng có nguy cơ hết sớm nhất (ngày đủ dùng / lead time nhỏ)
        risk = self.days_of_cover / max(self.lead_time, 1.0)
        return (ABC_RANK.get(self.abc_class, 3), risk)

    def to_dict(self) -> dict:
        return dict(sku_id=self.sku_id, name=self.name, abc_class=self.abc_class, pack_size=self.pack_size,
                    q_raw=round(self.q_raw, 2), suggested_qty=self.suggested_qty, unit_cost=self.unit_cost,
                    amount=self.amount, flags=self.flags, reason=self.reason)


def _ceil_pack(q: float, pack: int) -> float:
    return float(math.ceil(q / pack - 1e-9) * pack) if q > 0 else 0.0


def _floor_pack(q: float, pack: int) -> float:
    return float(math.floor(q / pack + 1e-9) * pack) if q > 0 else 0.0


def build_lines(plan: pd.DataFrame, products: pd.DataFrame, supplier_products: pd.DataFrame,
                monthly_avg: pd.Series | None = None, c: POConstraints | None = None,
                blocked: list | None = None) -> list[Line]:
    """Trả các dòng đặt được. SKU cần đặt nhưng giới hạn không đủ 1 thùng được ghi vào `blocked` để người xem xét."""
    c = c or POConstraints()
    prod = products.set_index("sku_id")
    sp = supplier_products.sort_values("is_preferred", ascending=False).drop_duplicates("sku_id").set_index("sku_id")
    monthly_avg = monthly_avg if monthly_avg is not None else pd.Series(dtype=float)
    lines = []
    for r in plan.itertuples(index=False):
        if r.q_raw <= 0 or r.sku_id not in prod.index or r.sku_id not in sp.index:
            continue
        p, s = prod.loc[r.sku_id], sp.loc[r.sku_id]
        pack = int(p["pack_size"] or 1)
        flags = []
        q = _ceil_pack(r.q_raw, pack)
        moq = float(s["moq"] or 0)
        if q < moq:
            if r.q_raw < c.moq_flag_ratio * moq:
                flags.append("below_moq")
            q = _ceil_pack(moq, pack)
        # hạn sử dụng: không đặt quá lượng bán được trước khi hết hạn
        shelf = p.get("shelf_life_days")
        if shelf is not None and pd.notna(shelf) and float(shelf) > 0 and r.d_bar > 0:
            cap = r.d_bar * float(shelf) * c.shelf_life_safety - r.on_hand - r.on_order
            cap = _floor_pack(max(cap, 0.0), pack)
            if q > cap:
                flags.append("shelf_life_cap")
                if cap < moq:
                    flags.append("shelf_life_vs_moq")
                q = cap
        # hạn mức số lượng / SKU (guardrail chống số quá lớn)
        mavg = float(monthly_avg.get(r.sku_id, 0.0))
        max_q = max(c.max_qty_multiple_of_monthly * mavg, 2.0 * r.order_up_to)
        if max_q > 0 and q > max_q:
            flags.append("capped_max_qty")
            q = _floor_pack(max_q, pack)
        if q <= 0:
            if blocked is not None:
                blocked.append(dict(
                    sku_id=r.sku_id, name=str(p["name"]), reasons=[f for f in flags if f in BLOCK_REASONS],
                    q_raw=round(r.q_raw, 1), on_hand=r.on_hand, on_order=r.on_order, pack_size=pack,
                    shelf_life_days=None if shelf is None or pd.isna(shelf) else float(shelf),
                    forecast_daily=round(r.d_bar, 3),
                    days_to_sell_one_pack=round(pack / r.d_bar, 1) if r.d_bar > 0 else None))
            continue
        reason = dict(
            forecast_daily_raw=float(r.d_bar),
            forecast_daily=round(r.d_bar, 3), demand_lead_review=round(r.demand_lr, 1),
            safety_stock=round(r.safety_stock, 1), order_up_to=round(r.order_up_to, 1),
            on_hand=r.on_hand, on_order=r.on_order, reserved=r.reserved,
            inventory_position=r.inventory_position, lead_time_days=r.lead_time,
            lead_time_std_days=r.lead_time_std, review_days=r.review_days, service_level=r.service_level,
            q_raw=round(r.q_raw, 1), pack_size=pack, moq=moq,
            days_of_cover=None if math.isinf(r.days_of_cover) else round(r.days_of_cover, 1),
        )
        lines.append(Line(sku_id=r.sku_id, name=str(p["name"]), supplier_id=str(s["supplier_id"]),
                          abc_class=str(getattr(r, "abc_class", p.get("abc_class") or "C")), pack_size=pack, q_raw=float(r.q_raw),
                          suggested_qty=q, unit_cost=float(s["cost_price"]), days_of_cover=float(r.days_of_cover),
                          lead_time=float(r.lead_time), flags=flags, reason=reason))
    return lines


def apply_budget(lines: list[Line], budget: float) -> tuple[list[Line], list[dict]]:
    """Giữ các dòng ưu tiên cao trong ngân sách; dòng không vừa thì giảm theo thùng hoặc cắt."""
    total = sum(l.amount for l in lines)
    if budget is None or budget <= 0 or total <= budget:
        return lines, []
    kept, cut = [], []
    remaining = budget
    for l in sorted(lines, key=lambda x: x.priority()):
        if l.amount <= remaining:
            kept.append(l)
            remaining -= l.amount
            continue
        moq = float(l.reason.get("moq", 0) or 0)
        n_packs = math.floor(remaining / (l.unit_cost * l.pack_size)) if l.unit_cost > 0 else 0
        q_fit = n_packs * l.pack_size
        if q_fit > 0 and q_fit >= moq:
            cut.append(dict(sku_id=l.sku_id, name=l.name, abc_class=l.abc_class, original_qty=l.suggested_qty,
                            new_qty=q_fit, reason="reduced_by_budget"))
            l.suggested_qty = float(q_fit)
            l.flags.append("reduced_by_budget")
            kept.append(l)
            remaining -= l.amount
        else:
            cut.append(dict(sku_id=l.sku_id, name=l.name, abc_class=l.abc_class, original_qty=l.suggested_qty,
                            new_qty=0, amount=l.amount, reason="cut_by_budget"))
    return kept, cut


def group_by_supplier(lines: list[Line], suppliers: pd.DataFrame, today: dt.date) -> list[dict]:
    sup = suppliers.set_index("supplier_id")
    pos = []
    for sid in sorted({l.supplier_id for l in lines}):
        ls = [l for l in lines if l.supplier_id == sid]
        total = sum(l.amount for l in ls)
        info = sup.loc[sid] if sid in sup.index else {}
        flags = []
        mov = float(info.get("min_order_value", 0) or 0) if len(info) else 0.0
        if total < mov:
            flags.append("below_min_order_value")
        lt = max(l.lead_time for l in ls)
        pos.append(dict(
            supplier_id=sid, supplier_name=str(info.get("name", sid)) if len(info) else sid,
            expected_delivery=str(today + dt.timedelta(days=int(math.ceil(lt)))), total_amount=total,
            min_order_value=mov, flags=flags, lines=[l.to_dict() for l in ls],
        ))
    return pos


def build_purchase_orders(plan: pd.DataFrame, products: pd.DataFrame, supplier_products: pd.DataFrame,
                          suppliers: pd.DataFrame, monthly_avg: pd.Series | None = None,
                          constraints: POConstraints | None = None, today: dt.date | None = None) -> dict:
    c = constraints or POConstraints()
    today = today or dt.date.today()
    blocked: list[dict] = []
    lines = build_lines(plan, products, supplier_products, monthly_avg, c, blocked)
    total_before = sum(l.amount for l in lines)
    kept, cut = apply_budget(lines, c.weekly_budget)
    pos = group_by_supplier(kept, suppliers, today)
    return dict(purchase_orders=pos, cut_lines=cut, blocked_lines=blocked, total_before_budget=total_before,
                total_amount=sum(p["total_amount"] for p in pos), budget=c.weekly_budget)
