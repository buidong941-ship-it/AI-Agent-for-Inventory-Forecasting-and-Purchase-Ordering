"""Forecasting Engine: chọn mô hình theo nhóm SKU, sinh dự báo điểm + khoảng dự báo."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import models as M

DEFAULT_SELECTION = {
    "smooth": "lightgbm",
    "erratic": "lightgbm",
    "intermittent": "tsb",
    "lumpy": "tsb",
    "seasonal": "lightgbm",
    "new": "ma4",
}

Z90 = 1.2816  # phân vị 10%–90%


def default_sigma(Y: pd.DataFrame, weeks: int = 26) -> pd.Series:
    """RMSE sai số 1 bước của trung bình trượt 4 tuần (dùng khi chưa có backtest)."""
    pred = Y.rolling(4).mean().shift(1)
    err = (Y - pred).iloc[-weeks:]
    return np.sqrt((err ** 2).mean()).fillna(0.0)


def forecast_skus(Y: pd.DataFrame, classes: pd.DataFrame, selection: dict | None = None, h: int = 8,
                  ctx: dict | None = None, sigma: pd.Series | None = None,
                  categories: pd.Series | None = None) -> pd.DataFrame:
    ctx = ctx if ctx is not None else {}
    selection = {**DEFAULT_SELECTION, **(selection or {})}
    cls = classes["demand_class"].reindex(Y.columns).fillna("new")
    chosen = cls.map(lambda c: selection.get(c, "ma4"))
    preds = {m: M.MODELS[m](Y, h, ctx) for m in sorted(set(chosen))}
    col = {s: i for i, s in enumerate(Y.columns)}
    idx = pd.date_range(Y.index[-1] + pd.Timedelta(days=7), periods=h, freq="7D")
    out = np.zeros((h, len(Y.columns)))
    for s in Y.columns:
        out[:, col[s]] = preds[chosen[s]][:, col[s]]
    # Hàng mới không có lịch sử: dùng trung vị dự báo của các SKU cùng nhóm hàng
    if categories is not None:
        cats = categories.reindex(Y.columns)
        for s in Y.columns:
            if cls[s] == "new" and Y[s].sum() == 0:
                peers = [p for p in Y.columns if cats[p] == cats[s] and cls[p] != "new"]
                if peers:
                    out[:, col[s]] = np.median(out[:, [col[p] for p in peers]], axis=1)
    sig = (sigma if sigma is not None else default_sigma(Y)).reindex(Y.columns).fillna(0.0)
    sig = np.maximum(sig.to_numpy(), 0.0)
    rows = []
    for j, s in enumerate(Y.columns):
        for k in range(h):
            yhat = float(max(out[k, j], 0.0))
            spread = Z90 * sig[j] * np.sqrt(1 + 0.1 * k)
            rows.append((s, idx[k].date(), k + 1, yhat, max(0.0, yhat - spread), yhat + spread, chosen[s]))
    return pd.DataFrame(rows, columns=["sku_id", "period_start", "horizon", "yhat", "yhat_lower", "yhat_upper",
                                       "model_name"])


def weekly_sigma_from_interval(fc: pd.DataFrame) -> pd.Series:
    """Khôi phục σ tuần (h=1) từ khoảng dự báo đã lưu."""
    f1 = fc[fc["horizon"] == 1].set_index("sku_id")
    return (f1["yhat_upper"] - f1["yhat"]) / Z90
