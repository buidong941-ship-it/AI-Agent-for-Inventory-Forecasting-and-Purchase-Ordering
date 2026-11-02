"""Lịch sự kiện kiểu Việt Nam: Tết Âm lịch, ngày lễ, ngày lương, mùa tựu trường."""
from __future__ import annotations

import numpy as np
import pandas as pd

# Mùng 1 Tết Nguyên đán (dương lịch)
TET_DATES = {
    2020: "2020-01-25",
    2021: "2021-02-12",
    2022: "2022-02-01",
    2023: "2023-01-22",
    2024: "2024-02-10",
    2025: "2025-01-29",
    2026: "2026-02-17",
    2027: "2027-02-06",
    2028: "2028-01-26",
}

FIXED_HOLIDAYS = {
    (1, 1): "Tết Dương lịch",
    (4, 30): "Ngày Giải phóng miền Nam",
    (5, 1): "Quốc tế Lao động",
    (9, 2): "Quốc khánh",
}

TET_RAMP_DAYS = 21  # nhu cầu tăng dần trong 3 tuần trước Tết


def tet_dates() -> pd.DatetimeIndex:
    return pd.to_datetime(list(TET_DATES.values()))


def days_to_tet(dates) -> np.ndarray:
    """Số ngày (có dấu) so với mùng 1 Tết gần nhất: âm = trước Tết, dương = sau Tết."""
    d = np.asarray(pd.to_datetime(dates).values.astype("datetime64[D]"))
    t = tet_dates().values.astype("datetime64[D]")
    diff = (d[:, None] - t[None, :]).astype(int)
    idx = np.abs(diff).argmin(axis=1)
    return diff[np.arange(len(d)), idx]


def is_fixed_holiday(dates) -> np.ndarray:
    dates = pd.to_datetime(dates)
    keys = set(FIXED_HOLIDAYS)
    return np.array([(x.month, x.day) in keys for x in dates], dtype=bool)


def is_school_season(dates) -> np.ndarray:
    dates = pd.to_datetime(dates)
    md = np.asarray(dates.month * 100 + dates.day)
    return (md >= 810) & (md <= 910)


def is_payday(dates) -> np.ndarray:
    dates = pd.to_datetime(dates)
    return np.isin(np.asarray(dates.day), [1, 2, 3, 15, 16])


def build_calendar_events(start, end) -> pd.DataFrame:
    """Bảng calendar_events(date, event_name, event_type)."""
    days = pd.date_range(start, end, freq="D")
    rows = []
    dtt = days_to_tet(days)
    hol = is_fixed_holiday(days)
    school = is_school_season(days)
    pay = is_payday(days)
    for i, d in enumerate(days):
        if -TET_RAMP_DAYS <= dtt[i] < 0:
            rows.append((d.date(), f"Trước Tết ({-dtt[i]} ngày)", "pre_tet"))
        elif 0 <= dtt[i] <= 4:
            rows.append((d.date(), f"Tết Nguyên đán (mùng {dtt[i] + 1})", "tet"))
        if hol[i]:
            rows.append((d.date(), FIXED_HOLIDAYS[(d.month, d.day)], "holiday"))
        if school[i]:
            rows.append((d.date(), "Mùa tựu trường", "school"))
        if pay[i]:
            rows.append((d.date(), "Ngày lương", "payday"))
    return pd.DataFrame(rows, columns=["date", "event_name", "event_type"])


def week_calendar_features(week_starts) -> pd.DataFrame:
    """Đặc trưng lịch cho từng tuần (bắt đầu thứ Hai)."""
    ws = pd.to_datetime(pd.Index(week_starts))
    mid = ws + pd.Timedelta(days=3)
    out = pd.DataFrame(index=ws)
    out["week_of_year"] = np.asarray(mid.isocalendar().week).astype(int)
    out["month"] = np.asarray(mid.month)
    out["weeks_to_tet"] = np.clip(np.round(days_to_tet(mid) / 7.0), -12, 12)
    hol = np.zeros(len(ws))
    school = np.zeros(len(ws))
    pre_tet = np.zeros(len(ws))
    tet = np.zeros(len(ws))
    for k in range(7):
        days = ws + pd.Timedelta(days=k)
        dtt = days_to_tet(days)
        hol += is_fixed_holiday(days)
        school += is_school_season(days)
        pre_tet += (dtt >= -TET_RAMP_DAYS) & (dtt < 0)
        tet += (dtt >= 0) & (dtt <= 4)
    out["holiday_days"] = hol
    out["school_days"] = school
    out["pre_tet_days"] = pre_tet
    out["tet_days"] = tet
    return out
