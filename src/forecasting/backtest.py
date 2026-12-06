"""Backtest kiểu rolling origin."""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from ..etl.calendar_vn import TET_DATES
from . import models as M
from .metrics import mase_scale, summarize


def default_origins(index: pd.DatetimeIndex, h: int, n_origins: int = 6, step: int = 4,
                    tet_origins: bool = True) -> list[int]:
    """Chỉ số tuần làm mốc dự báo: n mốc cuối + 2 mốc trước Tết gần nhất (để đánh giá mùa Tết)."""
    T = len(index)
    origins = [T - 1 - h - step * k for k in range(n_origins)]
    if tet_origins:
        tets = [pd.Timestamp(d) for d in TET_DATES.values() if pd.Timestamp(d) < index[-1] - pd.Timedelta(weeks=h)]
        if tets:
            tet = tets[-1]
            for weeks_before in (6, 3):
                pos = index.searchsorted(tet - pd.Timedelta(weeks=weeks_before)) - 1
                if 60 <= pos < T - h:
                    origins.append(int(pos))
    return sorted({o for o in origins if o >= 60})


def holdout_origins(n_total: int, n_dev: int, h: int, step: int = 4) -> list[int]:
    """Các mốc có toàn bộ tuần được dự báo nằm sau `n_dev` tuần dùng để chọn mô hình."""
    return sorted(range(n_total - 1 - h, n_dev - 2, -step))


def rolling_backtest(Y: pd.DataFrame, model_names, h: int = 8, origins=None, ctx=None,
                     verbose: bool = False) -> pd.DataFrame:
    """Trả về bảng dài: origin, origin_date, model, sku_id, h, week, y, yhat."""
    origins = origins if origins is not None else default_origins(Y.index, h)
    ctx = ctx if ctx is not None else {}
    out = []
    for o in origins:
        train = Y.iloc[:o + 1]
        test = Y.iloc[o + 1:o + 1 + h]
        hh = len(test)
        if hh == 0:
            continue
        local_ctx = dict(ctx)
        local_ctx["_cache"] = {}
        for name in model_names:
            t0 = time.time()
            pred = M.MODELS[name](train, hh, local_ctx)
            if verbose:
                print(f"  origin {Y.index[o].date()} {name:15s} {time.time() - t0:5.1f}s")
            df = pd.DataFrame(pred, index=test.index, columns=Y.columns)
            long = df.stack().rename("yhat").to_frame()
            long["y"] = test.stack()
            long = long.reset_index()
            long.columns = ["week", "sku_id", "yhat", "y"]
            long["h"] = long["week"].map({w: i + 1 for i, w in enumerate(test.index)})
            long["model"] = name
            long["origin"] = o
            long["origin_date"] = Y.index[o]
            out.append(long)
    return pd.concat(out, ignore_index=True)


def tet_segment(origin_dates: pd.Series) -> pd.Series:
    """'tet_season' nếu mốc dự báo nằm trong 7 tuần trước Tết, ngược lại 'normal'."""
    od = pd.to_datetime(origin_dates)
    tets = [pd.Timestamp(d) for d in TET_DATES.values()]
    flags = {}
    for d in od.drop_duplicates():
        flags[d] = any(pd.Timedelta(0) < (t - d) <= pd.Timedelta(weeks=7) for t in tets)
    return od.map(flags).map({True: "tet_season", False: "normal"})


def evaluate(bt: pd.DataFrame, Y: pd.DataFrame, classes: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Bảng chỉ số tổng, theo ABC, theo kiểu nhu cầu và cho mốc mùa Tết."""
    first_origin = int(bt["origin"].min())
    scale = mase_scale(Y.iloc[:first_origin + 1])
    bt = bt.merge(classes[["demand_class", "abc_class"]], left_on="sku_id", right_index=True, how="left")
    bt["segment"] = tet_segment(bt["origin_date"])
    res = {
        "overall": summarize(bt[bt["segment"] == "normal"], scale),
        "by_abc": summarize(bt[bt["segment"] == "normal"], scale, by="abc_class"),
        "by_class": summarize(bt[bt["segment"] == "normal"], scale, by="demand_class"),
        "tet_season": summarize(bt[bt["segment"] == "tet_season"], scale),
        "tet_by_class": summarize(bt[bt["segment"] == "tet_season"], scale, by="demand_class"),
    }
    return res


def select_models(by_class: pd.DataFrame, candidates=None,
                  tet_by_class: pd.DataFrame | None = None) -> dict[str, tuple[str, float]]:
    """Chọn mô hình tốt nhất (WAPE thấp nhất) cho từng kiểu nhu cầu.
    Nhóm 'seasonal' (hàng Tết) được chọn theo kết quả các mốc mùa Tết."""
    df = by_class if candidates is None else by_class[by_class["model"].isin(candidates)]
    sel = {}
    for c, g in df.groupby("demand_class"):
        g = g.dropna(subset=["wape"])
        if len(g):
            r = g.sort_values("wape").iloc[0]
            sel[c] = (r["model"], float(r["wape"]))
    if tet_by_class is not None and len(tet_by_class):
        g = tet_by_class[tet_by_class["demand_class"] == "seasonal"].dropna(subset=["wape"])
        if candidates is not None:
            g = g[g["model"].isin(candidates)]
        if len(g):
            r = g.sort_values("wape").iloc[0]
            sel["seasonal"] = (r["model"], float(r["wape"]))
    return sel


def residual_sigma(bt: pd.DataFrame, selection: dict, classes: pd.DataFrame) -> pd.Series:
    """Độ lệch chuẩn sai số tuần của mô hình được chọn, theo từng SKU."""
    cls = classes["demand_class"]
    chosen = cls.map(lambda c: selection.get(c, ("ma4", 0))[0])
    df = bt[tet_segment(bt["origin_date"]) == "normal"]
    m = df.merge(chosen.rename("chosen"), left_on="sku_id", right_index=True)
    m = m[m["model"] == m["chosen"]]
    return (m["y"] - m["yhat"]).groupby(m["sku_id"]).apply(lambda e: float(np.sqrt(np.mean(e ** 2))))
