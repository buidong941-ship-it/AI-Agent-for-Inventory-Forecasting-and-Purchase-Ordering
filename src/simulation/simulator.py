"""Trình mô phỏng tồn kho: chạy lại lịch sử theo ngày để so sánh các chính sách đặt hàng.

Mỗi ngày: hàng về → hủy hàng hết hạn (FIFO) → trừ nhu cầu thật (mất doanh số nếu thiếu, không backorder) → vào ngày xem xét
thì chính sách quyết định lượng đặt; hàng về sau lead time ngẫu nhiên ~ N(L, σ_L).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..forecasting.engine import default_sigma, forecast_skus
from ..inventory.policy import compute_plan
from ..po_builder.builder import Line, POConstraints, apply_budget, build_lines


@dataclass
class SimInputs:
    demand: pd.DataFrame          # ngày × SKU (nhu cầu thật)
    init_on_hand: np.ndarray
    init_on_order: np.ndarray
    lead_time: np.ndarray
    lead_time_std: np.ndarray
    unit_cost: np.ndarray
    pack_size: np.ndarray
    abc: np.ndarray
    supplier: np.ndarray
    shelf_life: np.ndarray | None = None   # số ngày dùng được kể từ ngày nhận; None = không hết hạn
    prior_sales: np.ndarray | None = None  # ngày × SKU đã bán ngay trước ngày bắt đầu


def simulate(policy, inp: SimInputs, start: pd.Timestamp, n_days: int, review_weekday: int = 0,
             holding_rate: float = 0.25, seed: int = 7, detail: list | None = None) -> dict:
    rng = np.random.default_rng(seed)
    D = inp.demand
    i0 = D.index.searchsorted(pd.Timestamp(start))
    days = D.index[i0:i0 + n_days]
    N = D.shape[1]
    on_hand = inp.init_on_hand.astype(float).copy()
    on_order = inp.init_on_order.astype(float).copy()
    arrivals = np.zeros((len(days) + 60, N))
    # hàng đang về lúc bắt đầu: giả định về trong L ngày đầu
    for j in range(N):
        if on_order[j] > 0:
            arrivals[int(max(1, round(inp.lead_time[j]) // 2)), j] += on_order[j]
    sales_hist = [] if inp.prior_sales is None else list(inp.prior_sales)
    # FIFO với hạn dùng cố định: hàng vào đến hết ngày t - hạn mà chưa ra khỏi kho thì đã hết hạn.
    # shortcut: không có dữ liệu tuổi hàng, coi tồn ban đầu là hàng mới; bổ sung khi có số lô/hạn dùng thật.
    cum_in = np.zeros((len(days) + 1, N))
    cum_in[0] = on_hand
    out = np.zeros(N)
    expired = np.zeros((len(days), N))
    ordered = np.zeros((len(days), N))
    served = np.zeros((len(days), N))
    dem = np.zeros((len(days), N))
    inv = np.zeros((len(days), N))
    n_orders = 0
    n_lines = 0
    for t, day in enumerate(days):
        on_hand += arrivals[t]
        on_order -= arrivals[t]
        cum_in[t + 1] = cum_in[t] + arrivals[t]
        if inp.shelf_life is not None:
            cut = t - inp.shelf_life
            idx = np.where(cut >= 0, cut + 1, 0).astype(int)
            expired[t] = np.where(cut >= 0, np.maximum(cum_in[idx, np.arange(N)] - out, 0.0), 0.0)
            on_hand -= expired[t]
            out += expired[t]
        d = D.iloc[i0 + t].to_numpy(dtype=float)
        s = np.minimum(d, on_hand)
        on_hand -= s
        out += s
        served[t], dem[t], inv[t] = s, d, on_hand
        sales_hist.append(s)
        if day.weekday() == review_weekday:
            q = np.asarray(policy(day, on_hand.copy(), on_order.copy(), np.array(sales_hist)), dtype=float)
            q = np.maximum(q, 0)
            ordered[t] = q
            if q.sum() > 0:
                lt = np.maximum(1, np.round(rng.normal(inp.lead_time, inp.lead_time_std))).astype(int)
                for sid in np.unique(inp.supplier[q > 0]):
                    mask = (inp.supplier == sid) & (q > 0)
                    lt_s = int(lt[mask].max())
                    arrivals[t + lt_s, mask] += q[mask]
                    on_order[mask] += q[mask]
                    n_orders += 1
                    n_lines += int(mask.sum())
    lost = dem - served
    has_dem = dem > 0
    value = inv * inp.unit_cost
    cogs = (served * inp.unit_cost).sum(1).mean()
    a = inp.abc == "A"
    short = (lost > 1e-9) & has_dem
    by_abc = {f"stockout_rate_{c}": float(short[:, m].sum() / max(has_dem[:, m].sum(), 1))
              for c in "ABC" for m in [inp.abc == c]}
    spend = (ordered * inp.unit_cost).sum(1)[[d.weekday() == review_weekday for d in days]]
    if detail is not None:
        detail.append(pd.DataFrame(dict(
            date=np.repeat(days, N), sku_id=np.tile(np.asarray(D.columns), len(days)), demand=dem.ravel(),
            served=served.ravel(), on_hand=inv.ravel(), expired=expired.ravel(), ordered=ordered.ravel())))
    return dict(
        fill_rate=float(served.sum() / max(dem.sum(), 1e-9)),
        fill_rate_A=float(served[:, a].sum() / max(dem[:, a].sum(), 1e-9)) if a.any() else float("nan"),
        stockout_rate=float(short.sum() / max(has_dem.sum(), 1)),
        **by_abc,
        lost_units=float(lost.sum()),
        lost_sales_value=float((lost * inp.unit_cost).sum()),
        avg_inventory_units=float(inv.sum(1).mean()),
        avg_inventory_value=float(value.sum(1).mean()),
        days_of_inventory=float(value.sum(1).mean() / max(cogs, 1e-9)),
        holding_cost=float(value.sum() * holding_rate / 365.0),
        expired_units=float(expired.sum()),
        expired_value=float((expired * inp.unit_cost).sum()),
        avg_weekly_purchase=float(spend.mean()) if len(spend) else 0.0,
        max_weekly_purchase=float(spend.max()) if len(spend) else 0.0,
        n_orders=n_orders,
        n_order_lines=n_lines,
    )


# ----------------------------------------------------------------------------- chính sách


class NaivePolicy:
    """Cách đặt hàng hiện tại: đặt lại bằng lượng bán tuần trước (làm tròn thùng)."""

    name = "naive_last_week"

    def __init__(self, pack_size: np.ndarray):
        self.pack = pack_size

    def __call__(self, day, on_hand, on_order, sales_hist):
        last7 = sales_hist[-7:].sum(0) if len(sales_hist) else np.zeros_like(on_hand)
        return np.ceil(last7 / self.pack) * self.pack


class HistoricalPolicy:
    """Quy tắc đã tạo ra dữ liệu lịch sử (etl/synthetic.py): có trừ tồn, đôi khi quên đặt."""

    name = "historical_rule"

    def __init__(self, inp: SimInputs, base_daily: np.ndarray, forget: float = 0.12, seed: int = 11):
        self.inp, self.base, self.forget = inp, base_daily, forget
        self.rng = np.random.default_rng(seed)

    def __call__(self, day, on_hand, on_order, sales_hist):
        last7 = sales_hist[-8:-1].sum(0)  # 7 ngày trước ngày đặt, giống bộ sinh dữ liệu
        target = 1.3 * last7 * (self.inp.lead_time + 7) / 7.0 + self.base * 2
        q = ceil_to_pack(target - on_hand - on_order, self.inp.pack_size)
        q[self.rng.random(len(q)) < self.forget] = 0
        return q


class BudgetedPolicy:
    """Áp ngân sách cho quy tắc đơn giản bằng đúng thứ tự ưu tiên của hệ thống, để không làm lợi cho chính sách mới."""

    def __init__(self, policy, inp: SimInputs, budget: float):
        self.policy, self.inp, self.budget, self.name = policy, inp, budget, policy.name

    def __call__(self, day, on_hand, on_order, sales_hist):
        q = self.policy(day, on_hand, on_order, sales_hist)
        daily = sales_hist[-28:].mean(0)
        i = self.inp
        lines = [Line(sku_id=j, name="", supplier_id=str(i.supplier[j]), abc_class=str(i.abc[j]),
                      pack_size=int(i.pack_size[j]), q_raw=q[j], suggested_qty=q[j], unit_cost=i.unit_cost[j],
                      days_of_cover=on_hand[j] / daily[j] if daily[j] > 0 else math.inf, lead_time=i.lead_time[j])
                 for j in np.flatnonzero(q > 0)]
        kept = np.zeros_like(q)
        for line in apply_budget(lines, self.budget)[0]:
            kept[line.sku_id] = line.suggested_qty
        return kept


class ForecastPolicy:
    """Chính sách (R, S) mới dùng dự báo + safety stock + ràng buộc PO (thùng, MOQ, hạn dùng)."""

    def __init__(self, name: str, Y_weekly: pd.DataFrame, classes: pd.DataFrame, selection: dict,
                 products: pd.DataFrame, supplier_products: pd.DataFrame, static: pd.DataFrame | None,
                 service_levels: dict, review_days: int = 7, horizon: int = 8, sigma: pd.Series | None = None,
                 constraints: POConstraints | None = None, live_caps: bool = False, cache: dict | None = None):
        self.name = name
        self.Y = Y_weekly
        self.classes = classes
        self.selection = selection
        self.products = products
        self.sp = supplier_products.drop_duplicates("sku_id").set_index("sku_id").reindex(Y_weekly.columns)
        self.static = static
        self.service_levels = service_levels
        self.review_days = review_days
        self.h = horizon
        self.sigma = sigma
        self.constraints = constraints or POConstraints(weekly_budget=0)
        self.live_caps = live_caps  # hạn mức theo doanh số 90 ngày, như InventoryService.monthly_avg_sales
        self.cache = {} if cache is None else cache  # dự báo không phụ thuộc tồn kho nên các chính sách dùng chung được
        self.blocked: list[dict] = []

    def __call__(self, day, on_hand, on_order, sales_hist):
        hist = self.Y[self.Y.index + pd.Timedelta(days=7) <= day]
        key = (day, self.h, tuple(sorted(self.selection.items())))
        if key not in self.cache:
            fc = forecast_skus(hist, self.classes, self.selection, self.h, {"static": self.static})
            self.cache[key] = fc.pivot(index="sku_id", columns="horizon", values="yhat").reindex(self.Y.columns)
        wk = self.cache[key]
        sig = self.sigma if self.sigma is not None else default_sigma(hist)
        items = pd.DataFrame(dict(
            sku_id=self.Y.columns,
            weekly_fc=list(wk.to_numpy()),
            sigma_week=sig.reindex(self.Y.columns).fillna(0).to_numpy(),
            on_hand=on_hand, on_order=on_order, reserved=0.0,
            lead_time=self.sp["lead_time_days"].to_numpy(dtype=float),
            lead_time_std=self.sp["lead_time_std_days"].to_numpy(dtype=float),
            abc_class=self.classes["abc_class"].reindex(self.Y.columns).fillna("C").to_numpy(),
        ))
        plan = compute_plan(items, self.review_days, self.service_levels)
        monthly = pd.Series(sales_hist[-90:].sum(0) / 3.0, index=self.Y.columns) if self.live_caps else None
        blocked: list[dict] = []
        lines = build_lines(plan, self.products, self.sp.reset_index(), monthly, self.constraints, blocked)
        self.blocked += [dict(day=day, sku_id=b["sku_id"], reasons=",".join(b["reasons"])) for b in blocked]
        lines, _ = apply_budget(lines, self.constraints.weekly_budget)
        q = pd.Series(0.0, index=self.Y.columns)
        for l in lines:
            q[l.sku_id] = l.suggested_qty
        return q.to_numpy()


def compare_policies(policies: list, inp: SimInputs, start, n_days: int, detail: list | None = None,
                     **kw) -> pd.DataFrame:
    rows = []
    for p in policies:
        r = simulate(p, inp, start, n_days, detail=detail, **kw)
        r["policy"] = getattr(p, "name", str(p))
        if detail is not None:
            detail[-1].insert(0, "policy", r["policy"])
        rows.append(r)
    cols = ["policy"] + [c for c in rows[0] if c != "policy"]
    return pd.DataFrame(rows)[cols]


def ceil_to_pack(q, pack):
    return np.array([math.ceil(a / b) * b if a > 0 else 0 for a, b in zip(q, pack)], dtype=float)
