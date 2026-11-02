"""Chỉ số đánh giá dự báo: WAPE, MAE, MASE, Bias."""
from __future__ import annotations

import numpy as np
import pandas as pd


def wape(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    d = np.abs(y).sum()
    return float(np.abs(y - yhat).sum() / d) if d > 0 else float("nan")


def bias(y, yhat) -> float:
    y, yhat = np.asarray(y, float), np.asarray(yhat, float)
    d = np.abs(y).sum()
    return float((yhat - y).sum() / d) if d > 0 else float("nan")


def mae(y, yhat) -> float:
    return float(np.mean(np.abs(np.asarray(y, float) - np.asarray(yhat, float))))


def mase_scale(Y_train: pd.DataFrame) -> pd.Series:
    """MAE của dự báo naive 1 bước trong mẫu, theo từng SKU."""
    d = Y_train.diff().abs().iloc[1:]
    s = d.mean()
    return s.where(s > 0, np.nan)


def summarize(df: pd.DataFrame, scale: pd.Series | None = None, by=None) -> pd.DataFrame:
    """df gồm cột: model, sku_id, y, yhat (+ các cột nhóm). Trả bảng chỉ số theo model (và nhóm)."""
    keys = ["model"] + ([by] if isinstance(by, str) else list(by or []))
    rows = []
    for k, g in df.groupby(keys):
        k = k if isinstance(k, tuple) else (k,)
        r = dict(zip(keys, k))
        r["wape"] = wape(g["y"], g["yhat"])
        r["bias"] = bias(g["y"], g["yhat"])
        r["mae"] = mae(g["y"], g["yhat"])
        if scale is not None:
            per = g.groupby("sku_id").apply(lambda x: np.mean(np.abs(x["y"] - x["yhat"])))
            m = (per / scale.reindex(per.index)).replace([np.inf, -np.inf], np.nan)
            r["mase"] = float(m.mean())
        r["n"] = len(g)
        rows.append(r)
    return pd.DataFrame(rows)
