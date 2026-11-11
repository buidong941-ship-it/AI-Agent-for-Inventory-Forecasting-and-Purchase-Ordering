"""Tiền xử lý: ma trận nhu cầu ngày/tuần, hiệu chỉnh nhu cầu bị che khuất do hết hàng, loại ngoại lai."""
from __future__ import annotations

import numpy as np
import pandas as pd


def daily_sales_matrix(sales: pd.DataFrame, sku_ids, start, end) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    if len(sales) == 0:
        return pd.DataFrame(0.0, index=days, columns=list(sku_ids))
    s = sales.copy()
    s["sold_at"] = pd.to_datetime(s["sold_at"])
    m = s.pivot_table(index="sold_at", columns="sku_id", values="qty", aggfunc="sum")
    return m.reindex(index=days, columns=list(sku_ids)).fillna(0.0).astype(float)


def stockout_matrix(snapshots: pd.DataFrame, sku_ids, start, end) -> pd.DataFrame:
    """True nếu cuối ngày tồn = 0 (doanh số ngày đó có thể bị che khuất)."""
    days = pd.date_range(start, end, freq="D")
    if snapshots is None or len(snapshots) == 0:
        return pd.DataFrame(False, index=days, columns=list(sku_ids))
    s = snapshots[["sku_id", "snapshot_date", "on_hand"]].copy()
    s["snapshot_date"] = pd.to_datetime(s["snapshot_date"])
    m = s.pivot_table(index="snapshot_date", columns="sku_id", values="on_hand", aggfunc="last")
    m = m.reindex(index=days, columns=list(sku_ids))
    return (m.fillna(1.0) <= 0).astype(bool)


def correct_censored(daily: pd.DataFrame, stockout: pd.DataFrame, window: int = 28,
                     categories: pd.Series | None = None) -> pd.DataFrame:
    """Ngày hết hàng: ước lượng nhu cầu = mức nền (TB các ngày không hết hàng trong `window` ngày trước)
    × chỉ số tăng/giảm cùng ngày của các SKU cùng nhóm hàng còn hàng (bắt được mùa Tết, khuyến mãi nhóm).
    Kết quả = max(doanh số thực, ước lượng)."""
    clean = daily.where(~stockout)
    ref = clean.rolling(window, min_periods=7).mean().shift(1)
    mult = pd.DataFrame(1.0, index=daily.index, columns=daily.columns)
    if categories is not None:
        cats = categories.reindex(daily.columns)
        ratio = (clean / ref.where(ref > 0.2)).clip(0.2, 10)
        # chỉ số chung cả cửa hàng – dùng khi cả nhóm hàng cùng hết hàng (vd cao điểm Tết)
        store = ratio.median(axis=1).where(ratio.notna().sum(axis=1) >= 3).fillna(1.0)
        for c in cats.dropna().unique():
            cols = cats.index[cats == c]
            r = ratio[cols]
            med = r.median(axis=1).where(r.notna().sum(axis=1) >= 2)
            med = med.fillna(store)
            mult[cols] = np.repeat(med.to_numpy()[:, None], len(cols), axis=1)
    est = np.maximum(daily, (ref * mult).fillna(daily))
    return daily.where(~stockout, est)


def remove_outliers(daily: pd.DataFrame, k: float = 6.0, window: int = 56) -> pd.DataFrame:
    """Cắt ngoại lai bằng cửa sổ quá khứ, không dùng dữ liệu sau ngày đang xử lý."""
    med = daily.rolling(window, min_periods=14).median().shift(1)
    mad = (daily - med).abs().rolling(window, min_periods=14).median().shift(1)
    cap = med + k * (mad + 1.0) + 3.0
    cap = cap.fillna(np.inf)
    # không cắt trong mùa Tết / lễ: đó là mùa vụ thật, không phải ngoại lai
    from ..etl.calendar_vn import days_to_tet, is_fixed_holiday

    dtt = days_to_tet(daily.index)
    protect = ((dtt >= -28) & (dtt <= 0)) | is_fixed_holiday(daily.index)
    cap.loc[protect] = np.inf
    return daily.where(daily <= cap, cap)


def to_weekly(daily: pd.DataFrame) -> pd.DataFrame:
    """Gộp theo tuần (bắt đầu thứ Hai), chỉ giữ tuần đủ 7 ngày."""
    idx = daily.index
    week_start = idx - pd.to_timedelta(idx.weekday, unit="D")
    g = daily.groupby(week_start)
    w = g.sum()
    n = g.size()
    return w[n.values == 7]


def build_weekly(sales, snapshots, sku_ids, start, end, correct=True,
                 categories: pd.Series | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Trả về (Y_tuần_đã_hiệu_chỉnh, ma_trận_ngày_đã_hiệu_chỉnh)."""
    daily = daily_sales_matrix(sales, sku_ids, start, end)
    if correct:
        so = stockout_matrix(snapshots, sku_ids, start, end)
        daily = correct_censored(daily, so, categories=categories)
        daily = remove_outliers(daily)
    return to_weekly(daily), daily
