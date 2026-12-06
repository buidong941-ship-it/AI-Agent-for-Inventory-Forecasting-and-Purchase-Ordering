"""Chính sách tồn kho (deterministic): Safety Stock, ROP, Order-up-to (R,S), EOQ.

Ký hiệu như kế hoạch mục 8:
  d̄ nhu cầu TB/ngày, σ_d độ lệch chuẩn nhu cầu/ngày, L lead time, σ_L độ lệch lead time,
  R chu kỳ xem xét, z hệ số mức phục vụ.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd


def effective_lead_times(sp: pd.DataFrame, deliveries: pd.DataFrame, as_of, window: int = 26,
                         min_deliveries: int = 8) -> pd.DataFrame:
    """Thay lead time khai báo bằng lead time thực tế của NCC khi thực tế dài hơn.

    Chỉ dùng `window` lần giao gần nhất đã nhận đến hết `as_of`. Giữ số khai báo nếu chưa đủ dữ liệu hoặc số khai
    báo dài hơn (vd NCC báo trước sẽ giao chậm).
    shortcut: NCC giao nhanh hơn khai báo thì vẫn dùng số khai báo; người quản lý tự sửa khi muốn giảm tồn.
    """
    d = deliveries.assign(order_date=pd.to_datetime(deliveries["order_date"]),
                          received_date=pd.to_datetime(deliveries["received_date"]))
    d = d[d["received_date"] <= pd.Timestamp(as_of)]
    d = d.assign(days=(d["received_date"] - d["order_date"]).dt.days)
    d = d[d["days"] >= 0].sort_values("order_date").groupby("supplier_id").tail(window)
    seen = d.groupby("supplier_id")["days"].agg(["mean", "std", "count"]).reindex(sp["supplier_id"].to_numpy())
    mean, std, n = (seen[c].to_numpy(dtype=float) for c in ("mean", "std", "count"))
    declared = sp["lead_time_days"].to_numpy(dtype=float)
    use = (np.nan_to_num(n) >= min_deliveries) & (np.nan_to_num(mean) > declared)
    return sp.assign(
        declared_lead_time_days=declared, observed_lead_time_days=np.round(mean, 1),
        n_deliveries=np.nan_to_num(n).astype(int), lead_time_days=np.where(use, np.round(mean, 1), declared),
        lead_time_std_days=np.where(use, np.round(std, 2), sp["lead_time_std_days"].to_numpy(dtype=float)))


def z_value(service_level: float) -> float:
    if not 0.5 <= service_level < 1:
        raise ValueError("service_level phải trong [0.5, 1)")
    return NormalDist().inv_cdf(service_level)


def safety_stock(z: float, lead_time: float, review: float, sigma_d: float, d_bar: float = 0.0,
                 sigma_lt: float = 0.0) -> float:
    """SS = z × √((L + R)·σ_d² + d̄²·σ_L²)."""
    if lead_time < 0 or review < 0 or sigma_d < 0 or sigma_lt < 0:
        raise ValueError("tham số không được âm")
    return z * math.sqrt((lead_time + review) * sigma_d ** 2 + (d_bar ** 2) * sigma_lt ** 2)


def reorder_point(d_bar: float, lead_time: float, ss: float) -> float:
    """ROP = d̄ × L + SS (xem xét liên tục)."""
    return d_bar * lead_time + ss


def inventory_position(on_hand: float, on_order: float, reserved: float = 0.0) -> float:
    return on_hand + on_order - reserved


def order_up_to(demand_over_lr: float, ss: float) -> float:
    """S = Tổng dự báo trong (L + R) ngày + SS."""
    return demand_over_lr + ss


def order_quantity(S: float, ip: float) -> float:
    return max(0.0, S - ip)


def eoq(annual_demand: float, order_cost: float, holding_cost_per_unit_year: float) -> float:
    """EOQ = √(2·D·S_order / H)."""
    if holding_cost_per_unit_year <= 0:
        raise ValueError("H phải > 0")
    return math.sqrt(2 * annual_demand * order_cost / holding_cost_per_unit_year)


def demand_over_days(weekly_fc, days: float) -> float:
    """Tổng nhu cầu dự báo trong `days` ngày tới từ chuỗi dự báo tuần (chia đều trong tuần)."""
    weekly_fc = np.asarray(weekly_fc, dtype=float)
    total, remaining = 0.0, float(days)
    for w in weekly_fc:
        if remaining <= 0:
            break
        take = min(7.0, remaining)
        total += w * take / 7.0
        remaining -= take
    if remaining > 0 and len(weekly_fc):  # vượt tầm dự báo → kéo dài tuần cuối
        total += weekly_fc[-1] * remaining / 7.0
    return total


def compute_plan(items: pd.DataFrame, review_days: float = 7, service_levels: dict | None = None) -> pd.DataFrame:
    """Tính kế hoạch cho mọi SKU.

    `items` cần các cột: sku_id, weekly_fc (list), sigma_week, on_hand, on_order, reserved,
    lead_time, lead_time_std, abc_class. Có thể truyền `service_level` riêng từng dòng.
    """
    service_levels = service_levels or {"A": 0.98, "B": 0.95, "C": 0.90}
    rows = []
    for r in items.itertuples(index=False):
        L = float(r.lead_time)
        sl = float(getattr(r, "service_level", None) or service_levels.get(r.abc_class, 0.95))
        z = z_value(sl)
        fc = np.asarray(r.weekly_fc, dtype=float)
        n_weeks = max(1, math.ceil((L + review_days) / 7.0))
        d_bar = float(fc[:n_weeks].mean() / 7.0) if len(fc) else 0.0
        sigma_d = float(r.sigma_week) / math.sqrt(7.0)
        ss = safety_stock(z, L, review_days, sigma_d, d_bar, float(r.lead_time_std))
        demand_lr = demand_over_days(fc, L + review_days)
        S = order_up_to(demand_lr, ss)
        ip = inventory_position(r.on_hand, r.on_order, r.reserved)
        q = order_quantity(S, ip)
        rows.append(dict(
            sku_id=r.sku_id, d_bar=d_bar, sigma_d=sigma_d, lead_time=L, lead_time_std=float(r.lead_time_std),
            review_days=review_days, service_level=sl, z=z, safety_stock=ss,
            reorder_point=reorder_point(d_bar, L, ss), order_up_to=S, on_hand=float(r.on_hand),
            on_order=float(r.on_order), reserved=float(r.reserved), inventory_position=ip, q_raw=q,
            demand_lr=demand_lr, days_of_cover=(float(r.on_hand) / d_bar) if d_bar > 0 else float("inf"),
        ))
    return pd.DataFrame(rows)
