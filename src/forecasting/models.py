"""Các mô hình dự báo theo tuần.

Mỗi mô hình có chữ ký: ``fit_predict(Y_train, h, ctx) -> np.ndarray (h, N)``
- ``Y_train``: DataFrame (tuần × SKU), index là ngày đầu tuần (thứ Hai).
- ``ctx``: dict chứa thông tin phụ (``static``: DataFrame thuộc tính SKU, ``_cache``...).
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from ..etl.calendar_vn import days_to_tet, week_calendar_features

# ----------------------------------------------------------------------------- baseline


def seasonal_naive(Y: pd.DataFrame, h: int, ctx=None) -> np.ndarray:
    v = Y.to_numpy(dtype=float)
    T = len(v)
    if T >= 52 + h:
        return v[T - 52:T - 52 + h].copy()
    return np.repeat(v[-1:], h, axis=0)


def moving_average(Y: pd.DataFrame, h: int, ctx=None, k: int = 4) -> np.ndarray:
    v = Y.to_numpy(dtype=float)
    return np.repeat(v[-k:].mean(0, keepdims=True), h, axis=0)


def ma4(Y, h, ctx=None):
    return moving_average(Y, h, ctx, k=4)


# ----------------------------------------------------------------------------- thống kê tự cài


def ses(Y: pd.DataFrame, h: int, ctx=None) -> np.ndarray:
    """Simple exponential smoothing, chọn alpha theo SSE một bước cho từng SKU."""
    v = Y.to_numpy(dtype=float)
    alphas = np.array([0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5])[:, None]
    level = np.repeat(v[:4].mean(0, keepdims=True), len(alphas), axis=0)
    sse = np.zeros_like(level)
    for t in range(4, len(v)):
        err = v[t] - level
        sse += err ** 2
        level = level + alphas * err
    best = sse.argmin(0)
    f = level[best, np.arange(v.shape[1])]
    return np.repeat(f[None, :], h, axis=0)


def _croston_one(y: np.ndarray, alpha: float = 0.1, sba: bool = True) -> float:
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return 0.0
    z = y[nz[0]]
    p = float(nz[0] + 1)
    q = 1
    for t in range(nz[0] + 1, len(y)):
        if y[t] > 0:
            z += alpha * (y[t] - z)
            p += alpha * (q - p)
            q = 1
        else:
            q += 1
    f = z / max(p, 1.0)
    return f * (1 - alpha / 2) if sba else f


def croston_sba(Y: pd.DataFrame, h: int, ctx=None) -> np.ndarray:
    v = Y.to_numpy(dtype=float)
    f = np.array([_croston_one(v[:, j]) for j in range(v.shape[1])])
    return np.repeat(f[None, :], h, axis=0)


def _tsb_one(y: np.ndarray, a: float = 0.1, b: float = 0.1) -> float:
    nz = np.flatnonzero(y > 0)
    if len(nz) == 0:
        return 0.0
    z = y[nz].mean()
    p = len(nz) / len(y)
    for t in range(len(y)):
        if y[t] > 0:
            p += b * (1 - p)
            z += a * (y[t] - z)
        else:
            p += b * (0 - p)
    return p * z


def tsb(Y: pd.DataFrame, h: int, ctx=None) -> np.ndarray:
    v = Y.to_numpy(dtype=float)
    f = np.array([_tsb_one(v[:, j]) for j in range(v.shape[1])])
    return np.repeat(f[None, :], h, axis=0)


# ----------------------------------------------------------------------------- statsforecast


def _cache(ctx) -> dict:
    if ctx is None:
        return {}
    return ctx.setdefault("_cache", {})


def _key(name, Y, h):
    return (name, str(Y.index[-1]), Y.shape, h)


def _statsforecast(Y: pd.DataFrame, h: int, ctx) -> dict:
    """Chạy AutoETS + AutoARIMA một lần (có cache). Fallback về SES nếu không có thư viện."""
    cache = _cache(ctx)
    key = _key("sf", Y, h)
    if key in cache:
        return cache[key]
    out = {}
    try:
        from statsforecast import StatsForecast
        from statsforecast.models import AutoARIMA, AutoETS

        df = Y.copy()
        df.index.name = "ds"
        df.columns = [str(c) for c in df.columns]
        long = df.reset_index().melt(id_vars="ds", var_name="unique_id", value_name="y")
        models = [AutoETS(season_length=1, alias="AutoETS"), AutoARIMA(season_length=1, alias="AutoARIMA")]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                sf = StatsForecast(models=models, freq="W-MON", n_jobs=1)
                fc = sf.forecast(df=long, h=h)
            except TypeError:  # API cũ
                sf = StatsForecast(df=long, models=models, freq="W-MON", n_jobs=1)
                fc = sf.forecast(h=h)
        if "unique_id" not in fc.columns:
            fc = fc.reset_index()
        for col, name in [("AutoETS", "auto_ets"), ("AutoARIMA", "auto_arima")]:
            m = fc.pivot(index="ds", columns="unique_id", values=col).reindex(columns=df.columns)
            out[name] = np.clip(m.to_numpy(dtype=float)[:h], 0, None)
    except Exception as e:  # pragma: no cover - phụ thuộc môi trường
        if ctx is not None:
            ctx.setdefault("warnings", []).append(f"statsforecast unavailable/failed: {e!r}; dùng SES")
        f = ses(Y, h)
        out = {"auto_ets": f, "auto_arima": f}
    out = {k: np.nan_to_num(v, nan=0.0) for k, v in out.items()}
    cache[key] = out
    return out


def auto_ets(Y, h, ctx=None):
    return _statsforecast(Y, h, ctx if ctx is not None else {})["auto_ets"]


def auto_arima(Y, h, ctx=None):
    return _statsforecast(Y, h, ctx if ctx is not None else {})["auto_arima"]


# ----------------------------------------------------------------------------- LightGBM toàn cục

CAL_COLS = ["week_of_year", "weeks_to_tet", "holiday_days", "school_days", "pre_tet_days", "tet_days"]


def _calendar(index: pd.DatetimeIndex, h: int):
    ext = index.append(pd.date_range(index[-1] + pd.Timedelta(days=7), periods=h, freq="7D"))
    cal = week_calendar_features(ext)[CAL_COLS].to_numpy(dtype=float)
    mid = ext + pd.Timedelta(days=3)
    dtt = days_to_tet(mid)
    # chỉ số tuần "cùng vị trí so với Tết" của năm trước
    n = len(ext)
    aligned = np.full(n, -1)
    for t in range(n):
        lo, hi = t - 57, t - 47
        if lo < 0:
            continue
        cand = np.arange(lo, hi + 1)
        aligned[t] = cand[np.abs(dtt[cand] - dtt[t]).argmin()]
    return cal, aligned


def _origin_features(Yv: np.ndarray, o: int):
    def win(k):
        return Yv[max(0, o - k + 1):o + 1]

    scale = win(13).mean(0) + 0.1
    f = [Yv[o] / scale, Yv[o - 1] / scale, Yv[o - 2] / scale, Yv[o - 3] / scale,
         win(4).mean(0) / scale, win(8).mean(0) / scale, win(26).mean(0) / scale,
         win(8).std(0) / scale, (win(13) > 0).mean(0), np.log1p(scale)]
    return np.column_stack(f), scale


def _category_tet_index(Yv: np.ndarray, wtt: np.ndarray, codes: np.ndarray) -> np.ndarray:
    """Chỉ số mùa Tết theo nhóm hàng: bán tuần k (so với Tết) / mức nền 6–10 tuần trước Tết, TB các năm.
    Học được ngay cả khi lịch sử chỉ có 1 mùa Tết. Trả về ma trận (len(wtt), N)."""
    T = Yv.shape[0]
    out = np.ones((len(wtt), Yv.shape[1]))
    for c in np.unique(codes):
        cols = codes == c
        tot = Yv[:, cols].sum(1)
        ratios: dict[int, list] = {}
        for t0 in np.flatnonzero(wtt[:T] == 0):
            base_idx = [t0 + k for k in range(-10, -5) if 0 <= t0 + k < T]
            if len(base_idx) < 3:
                continue
            base = tot[base_idx].mean()
            if base <= 0:
                continue
            for k in range(-6, 3):
                if 0 <= t0 + k < T:
                    ratios.setdefault(k, []).append(tot[t0 + k] / base)
        for t in range(len(wtt)):
            k = int(wtt[t])
            if k in ratios:
                out[t, cols] = float(np.mean(ratios[k]))
    return out


def _rows(Yv, o, hs, cal, aligned, static, with_target, tet_idx=None):
    base, scale = _origin_features(Yv, o)
    N = Yv.shape[1]
    T = Yv.shape[0]
    Xs, ys, ws = [], [], []
    for h in hs:
        t = o + h
        seas = Yv[t - 52] / scale if 0 <= t - 52 <= o else np.full(N, np.nan)
        a = aligned[t]
        tet_al = Yv[a] / scale if 0 <= a <= o else np.full(N, np.nan)
        a2 = a - 1
        tet_al2 = Yv[a2] / scale if 0 <= a2 <= o else np.full(N, np.nan)
        calv = np.repeat(cal[t][None, :], N, axis=0)
        ti = tet_idx[t] if tet_idx is not None else np.ones(N)
        X = np.column_stack([base, seas, tet_al, tet_al2, np.full(N, h), calv, ti, static])
        Xs.append(X)
        ws.append(scale)
        if with_target:
            ys.append(Yv[t] / scale if t < T else np.full(N, np.nan))
    X = np.vstack(Xs)
    y = np.concatenate(ys) if with_target else None
    return X, y, np.concatenate(ws), np.tile(scale, len(hs))


def lightgbm_global(Y: pd.DataFrame, h: int, ctx=None, max_origins: int = 160) -> np.ndarray:
    ctx = ctx if ctx is not None else {}
    cache = _cache(ctx)
    key = _key("lgb", Y, h)
    if key in cache:
        return cache[key]
    import lightgbm as lgb

    Yv = Y.to_numpy(dtype=float)
    T, N = Yv.shape
    H = max(h, 8)
    cal, aligned = _calendar(Y.index, H)
    static_df = ctx.get("static")
    if static_df is not None and "category_code" in static_df:
        static = static_df.reindex(Y.columns)["category_code"].fillna(-1).to_numpy(dtype=float)[:, None]
    else:
        static = np.zeros((N, 1))
    cat_idx = 10 + 3 + 1 + len(CAL_COLS) + 1  # vị trí cột category_code
    wtt = cal[:, CAL_COLS.index("weeks_to_tet")]
    tet_idx = _category_tet_index(Yv, wtt, static[:, 0])

    first = max(26, T - 1 - max_origins)
    Xs, ys, ws = [], [], []
    for o in range(first, T - 1):
        hs = [k for k in range(1, H + 1) if o + k <= T - 1]
        X, y, w, _ = _rows(Yv, o, hs, cal, aligned, static, True, tet_idx)
        Xs.append(X)
        ys.append(y)
        ws.append(w)
    if not Xs:
        return ma4(Y, h)
    X = np.vstack(Xs)
    y = np.concatenate(ys)
    w = np.concatenate(ws)
    model = lgb.LGBMRegressor(
        objective="tweedie", tweedie_variance_power=1.2, n_estimators=500, learning_rate=0.05,
        num_leaves=31, min_child_samples=20, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
        reg_lambda=1.0, verbose=-1, n_jobs=4,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model.fit(X, y, sample_weight=w, categorical_feature=[cat_idx])
        Xp, _, _, sc = _rows(Yv, T - 1, list(range(1, h + 1)), cal, aligned, static, False, tet_idx)
        pred = model.predict(Xp)
    out = np.clip(pred * sc, 0, None).reshape(h, N)
    cache[key] = out
    ctx.setdefault("_models", {})["lightgbm"] = model
    return out


def ensemble(Y, h, ctx=None):
    ctx = ctx if ctx is not None else {}
    return (auto_ets(Y, h, ctx) + lightgbm_global(Y, h, ctx)) / 2.0


MODELS = {
    "seasonal_naive": seasonal_naive,
    "ma4": ma4,
    "ses": ses,
    "croston_sba": croston_sba,
    "tsb": tsb,
    "auto_ets": auto_ets,
    "auto_arima": auto_arima,
    "lightgbm": lightgbm_global,
    "ensemble": ensemble,
}

BASELINE_MODELS = ["seasonal_naive", "ma4"]
FAST_MODELS = ["seasonal_naive", "ma4", "ses", "croston_sba", "tsb", "lightgbm"]
ALL_MODELS = list(MODELS)
