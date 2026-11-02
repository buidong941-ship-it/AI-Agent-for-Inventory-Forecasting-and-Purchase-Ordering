"""Trình mô phỏng tồn kho: chạy lại lịch sử theo ngày để so sánh các chính sách đặt hàng.

Mỗi ngày: hàng về → trừ nhu cầu thật (mất doanh số nếu thiếu, không backorder) → vào ngày xem xét
thì chính sách quyết định lượng đặt; hàng về sau lead time ngẫu nhiên ~ N(L, σ_L).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..forecasting.engine import default_sigma, forecast_skus
from ..inventory.policy import compute_plan
from ..po_builder.builder import POConstraints, build_lines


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


def simulate(policy, inp: SimInputs, start: pd.Timestamp, n_days: int, review_weekday: int = 0,
             holding_rate: float = 0.25, seed: int = 7) -> dict:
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
    sales_hist = []
    served = np.zeros((len(days), N))
    dem = np.zeros((len(days), N))
    inv = np.zeros((len(days), N))
    n_orders = 0
    n_lines = 0
    for t, day in enumerate(days):
        on_hand += arrivals[t]
        on_order -= arrivals[t]
        d = D.iloc[i0 + t].to_numpy(dtype=float)
        s = np.minimum(d, on_hand)
        on_hand -= s
        served[t], dem[t], inv[t] = s, d, on_hand
        sales_hist.append(s)
        if day.weekday() == review_weekday:
            q = np.asarray(policy(day, on_hand.copy(), on_order.copy(), np.array(sales_hist)), dtype=float)
            q = np.maximum(q, 0)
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
    return dict(
        fill_rate=float(served.sum() / max(dem.sum(), 1e-9)),
        fill_rate_A=float(served[:, a].sum() / max(dem[:, a].sum(), 1e-9)) if a.any() else float("nan"),
        stockout_rate=float(((lost > 1e-9) & has_dem).sum() / max(has_dem.sum(), 1)),
        lost_units=float(lost.sum()),
        lost_sales_value=float((lost * inp.unit_cost).sum()),
        avg_inventory_units=float(inv.sum(1).mean()),
        avg_inventory_value=float(value.sum(1).mean()),
        days_of_inventory=float(value.sum(1).mean() / max(cogs, 1e-9)),
        holding_cost=float(value.sum() * holding_rate / 365.0),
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


class ForecastPolicy:
    """Chính sách (R, S) mới dùng dự báo + safety stock + ràng buộc PO (thùng, MOQ, hạn dùng)."""

    def __init__(self, name: str, Y_weekly: pd.DataFrame, classes: pd.DataFrame, selection: dict,
                 products: pd.DataFrame, supplier_products: pd.DataFrame, static: pd.DataFrame | None,
                 service_levels: dict, review_days: int = 7, horizon: int = 8, sigma: pd.Series | None = None):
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
        self.constraints = POConstraints(weekly_budget=0)

    def __call__(self, day, on_hand, on_order, sales_hist):
        hist = self.Y[self.Y.index + pd.Timedelta(days=7) <= day]
        ctx = {"static": self.static}
        fc = forecast_skus(hist, self.classes, self.selection, self.h, ctx)
        sig = self.sigma if self.sigma is not None else default_sigma(hist)
        wk = fc.pivot(index="sku_id", columns="horizon", values="yhat").reindex(self.Y.columns)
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
        lines = build_lines(plan, self.products, self.sp.reset_index(), None, self.constraints)
        q = pd.Series(0.0, index=self.Y.columns)
        for l in lines:
            q[l.sku_id] = l.suggested_qty
        return q.to_numpy()


def compare_policies(policies: list, inp: SimInputs, start, n_days: int, **kw) -> pd.DataFrame:
    rows = []
    for p in policies:
        r = simulate(p, inp, start, n_days, **kw)
        r["policy"] = getattr(p, "name", str(p))
        rows.append(r)
    cols = ["policy"] + [c for c in rows[0] if c != "policy"]
    return pd.DataFrame(rows)[cols]


def ceil_to_pack(q, pack):
    return np.array([math.ceil(a / b) * b if a > 0 else 0 for a, b in zip(q, pack)], dtype=float)
