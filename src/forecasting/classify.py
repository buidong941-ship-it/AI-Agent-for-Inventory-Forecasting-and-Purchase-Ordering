"""Phân nhóm SKU: ABC theo doanh thu và kiểu nhu cầu theo ADI / CV²."""
from __future__ import annotations

import numpy as np
import pandas as pd


def abc_classes(revenue: pd.Series, a: float = 0.8, b: float = 0.95) -> pd.Series:
    r = revenue.sort_values(ascending=False)
    cum = r.cumsum() / max(r.sum(), 1e-9)
    # SKU đẩy tổng lũy kế vượt ngưỡng vẫn thuộc nhóm cao hơn
    prev = cum.shift(1).fillna(0)
    cls = np.where(prev < a, "A", np.where(prev < b, "B", "C"))
    return pd.Series(cls, index=r.index).reindex(revenue.index)


def demand_class(y: np.ndarray, min_weeks: int = 8) -> tuple[str, float, float]:
    """Syntetos–Boylan: smooth / intermittent / erratic / lumpy (+ 'new' nếu ít lịch sử)."""
    y = np.asarray(y, dtype=float)
    nz_idx = np.flatnonzero(y > 0)
    if len(nz_idx) == 0:
        return "new", np.inf, 0.0
    hist = y[nz_idx[0]:]
    if len(hist) < min_weeks:
        return "new", np.inf, 0.0
    nz = hist[hist > 0]
    adi = len(hist) / len(nz)
    cv2 = (nz.std() / nz.mean()) ** 2 if len(nz) > 1 else 0.0
    if adi < 1.32 and cv2 < 0.49:
        c = "smooth"
    elif adi >= 1.32 and cv2 < 0.49:
        c = "intermittent"
    elif adi < 1.32:
        c = "erratic"
    else:
        c = "lumpy"
    return c, float(adi), float(cv2)


def tet_seasonality(Y: pd.DataFrame) -> pd.Series:
    """Tỷ lệ bán TB các tuần trước Tết / TB cả chuỗi (≥ 2.5 → hàng mùa Tết)."""
    from ..etl.calendar_vn import week_calendar_features

    cal = week_calendar_features(Y.index)
    pre = (cal["pre_tet_days"] >= 3).to_numpy()
    if pre.sum() == 0:
        return pd.Series(1.0, index=Y.columns)
    overall = Y.mean() + 1e-9
    return Y[pre].mean() / overall


def classify_skus(Y: pd.DataFrame, revenue: pd.Series, lookback_weeks: int = 52,
                  seasonal_threshold: float = 2.5) -> pd.DataFrame:
    rows = []
    for sku in Y.columns:
        c, adi, cv2 = demand_class(Y[sku].to_numpy()[-lookback_weeks:])
        rows.append(dict(sku_id=sku, demand_class=c, adi=adi, cv2=cv2))
    out = pd.DataFrame(rows).set_index("sku_id")
    out["tet_ratio"] = tet_seasonality(Y).reindex(out.index).fillna(1.0)
    out.loc[(out["tet_ratio"] >= seasonal_threshold) & (out["demand_class"] != "new"), "demand_class"] = "seasonal"
    out["abc_class"] = abc_classes(revenue.reindex(Y.columns).fillna(0))
    return out
