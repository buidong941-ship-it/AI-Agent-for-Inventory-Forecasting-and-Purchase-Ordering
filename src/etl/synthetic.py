"""Sinh dữ liệu mô phỏng kiểu cửa hàng tạp hóa / mini mart Việt Nam.

Hiệu ứng được mô phỏng: ngày trong tuần, xu hướng, mùa vụ năm (nước giải khát mùa hè),
Tết Âm lịch (tăng mạnh 3 tuần trước Tết, giảm trong những ngày Tết), 30/4 – 1/5, 2/9,
ngày lương, mùa tựu trường, khuyến mãi, nhiễu (negative binomial), hàng bán chậm.

Ngoài nhu cầu thật (`demand_true`), bộ sinh còn mô phỏng lại cách đặt hàng "theo cảm tính"
(đặt lại bằng lượng bán tuần trước) để tạo ra tồn kho lịch sử và các ngày hết hàng
(doanh số bị che khuất – censored demand) giống thực tế.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import calendar_vn as cal

CATEGORY_SPECS = [
    dict(category="Sữa", supplier="S01", unit="hộp", packs=[48, 24, 12], shelf=(25, 180), price=(7, 250),
         tet=1.4, school=1.15, summer=0.05,
         items=["Sữa tươi Vinamilk 180ml", "Sữa tươi TH True Milk 180ml", "Sữa đặc Ông Thọ", "Sữa chua Vinamilk",
                "Sữa bột Dielac 400g", "Sữa đậu nành Fami", "Sữa Milo hộp 180ml"]),
    dict(category="Nước giải khát", supplier="S02", unit="chai", packs=[24], shelf=(180, 365), price=(5, 15),
         tet=1.9, school=1.0, summer=0.25,
         items=["Nước suối Aquafina 500ml", "Coca-Cola lon 330ml", "Pepsi lon 330ml", "Trà xanh Không Độ",
                "Sting dâu", "Nước cam Twister", "Red Bull lon", "Trà Ô Long Tea+"]),
    dict(category="Bia", supplier="S02", unit="lon", packs=[24], shelf=(270, 365), price=(12, 22),
         tet=2.8, school=1.0, summer=0.2, holiday=1.6,
         items=["Bia Tiger lon", "Bia Heineken lon", "Bia Sài Gòn Special", "Bia 333 lon"]),
    dict(category="Mì gói", supplier="S03", unit="gói", packs=[30], shelf=(150, 180), price=(4, 9),
         tet=1.2, school=1.05, summer=0.0,
         items=["Mì Hảo Hảo tôm chua cay", "Mì Omachi", "Phở Vifon", "Mì Kokomi", "Miến Phú Hương"]),
    dict(category="Bánh kẹo", supplier="S04", unit="hộp", packs=[12, 24], shelf=(120, 365), price=(10, 150),
         tet=2.5, school=1.1, summer=0.0,
         items=["Bánh Chocopie", "Kẹo Alpenliebe", "Bánh quy Cosy", "Snack Oishi", "Bánh Kinh Đô hộp thiếc",
                "Kẹo dẻo Chupa Chups"]),
    dict(category="Gia vị", supplier="S03", unit="chai", packs=[12, 24], shelf=(365, 730), price=(8, 60),
         tet=1.5, school=1.0, summer=0.0,
         items=["Nước mắm Nam Ngư", "Hạt nêm Knorr", "Bột ngọt Ajinomoto", "Dầu hào Maggi", "Tương ớt Chinsu",
                "Muối i-ốt"]),
    dict(category="Dầu ăn & Gạo", supplier="S05", unit="chai", packs=[6, 12], shelf=(270, 365), price=(45, 200),
         tet=1.6, school=1.0, summer=0.0,
         items=["Dầu ăn Neptune 1L", "Dầu ăn Simply 1L", "Gạo ST25 5kg", "Gạo Nàng Hương 5kg"]),
    dict(category="Hóa mỹ phẩm", supplier="S06", unit="chai", packs=[12, 24], shelf=(720, 1095), price=(15, 180),
         tet=1.3, school=1.0, summer=0.0,
         items=["Dầu gội Clear", "Sữa tắm Lifebuoy", "Kem đánh răng P/S", "Nước rửa chén Sunlight",
                "Bột giặt OMO", "Giấy vệ sinh Pulppy"]),
    dict(category="Văn phòng phẩm", supplier="S06", unit="cái", packs=[10, 20, 50], shelf=(3650, 3650),
         price=(3, 20), tet=0.8, school=4.0, summer=0.0,
         items=["Vở Campus 80 trang", "Bút bi Thiên Long", "Bút chì 2B", "Thước kẻ 20cm", "Bìa bao tập"]),
    dict(category="Đồ Tết", supplier="S04", unit="hộp", packs=[10, 20], shelf=(60, 365), price=(20, 250),
         tet=18.0, school=1.0, summer=0.0, seasonal_only=True,
         items=["Mứt Tết hộp", "Hạt dưa Bảo Ngọc", "Bánh chưng", "Hạt điều rang muối", "Bao lì xì"]),
]

SUPPLIERS = [
    # id, tên, kênh, liên hệ, ngày chốt đơn (0=Thứ Hai), lead time TB, độ lệch, giá trị đơn tối thiểu, ghi chú
    ("S01", "NPP Sữa Miền Nam", "email", "dathang@suamiennam.example", 0, 3, 0.5, 2_000_000, ""),
    ("S02", "NPP Nước giải khát Tân Hiệp", "zalo", "0901000002", 1, 2, 0.5, 3_000_000, ""),
    ("S03", "Đại lý Thực phẩm Hưng Phát", "telegram", "@hungphat_food", 0, 4, 1.0, 1_500_000, ""),
    ("S04", "Công ty Bánh kẹo Phương Nam", "email", "order@phuongnam.example", 2, 5, 1.5, 2_000_000, ""),
    ("S05", "NPP Gạo Dầu Mekong", "zalo", "0901000005", 1, 3, 1.0, 1_000_000, ""),
    ("S06", "Tổng kho Hóa phẩm & VPP Sài Gòn", "email", "kho@hoaphamsg.example", 3, 7, 2.0, 2_500_000, ""),
]

VARIANTS = ["", " (lốc 4)", " (loại lớn)", " (vị mới)", " (gói tiết kiệm)"]
WEEKDAY_MULT = np.array([0.9, 0.85, 0.9, 0.95, 1.1, 1.25, 1.2])


@dataclass
class SyntheticData:
    products: pd.DataFrame
    suppliers: pd.DataFrame
    supplier_products: pd.DataFrame
    sales: pd.DataFrame
    inventory_snapshots: pd.DataFrame
    calendar_events: pd.DataFrame
    deliveries: pd.DataFrame
    demand_true: pd.DataFrame  # ngày × SKU, nhu cầu thật (chỉ có trong dữ liệu mô phỏng)

    def tables(self) -> dict[str, pd.DataFrame]:
        return {
            "products": self.products,
            "suppliers": self.suppliers,
            "supplier_products": self.supplier_products,
            "sales": self.sales,
            "inventory_snapshots": self.inventory_snapshots,
            "calendar_events": self.calendar_events,
            "deliveries": self.deliveries,
        }


def _round_price(x: float) -> int:
    return int(round(x / 500.0) * 500)


def generate(
    n_skus: int = 150,
    start: str = "2023-01-02",
    end: str = "2026-11-01",
    seed: int = 42,
    late_supplier: str | None = "S04",
) -> SyntheticData:
    rng = np.random.default_rng(seed)
    days = pd.date_range(start, end, freq="D")
    T = len(days)

    # ---------- Danh mục sản phẩm ----------
    catalog = []
    v = 0
    while len(catalog) < n_skus:
        for spec in CATEGORY_SPECS:
            for item in spec["items"]:
                if len(catalog) >= n_skus:
                    break
                if v >= len(VARIANTS):
                    break
                catalog.append((spec, item + VARIANTS[v]))
        v += 1
        if v > len(VARIANTS):
            break
    n_skus = len(catalog)

    prod_rows, sp_rows = [], []
    base = np.zeros(n_skus)
    params = []
    for i, (spec, name) in enumerate(catalog):
        sku = f"SKU{i + 1:04d}"
        pack = int(rng.choice(spec["packs"]))
        shelf = int(rng.integers(spec["shelf"][0], spec["shelf"][1] + 1))
        price = _round_price(rng.uniform(*spec["price"]) * 1000)
        cost = _round_price(price * rng.uniform(0.7, 0.85))
        if spec.get("seasonal_only"):
            b = rng.uniform(0.05, 0.3)
        else:
            b = float(np.exp(rng.normal(0.6, 1.1)))
            b = float(np.clip(b, 0.08, 40))
        base[i] = b
        params.append(
            dict(
                spec=spec,
                trend=rng.normal(0.04, 0.08),
                phase=rng.uniform(0, 2 * np.pi),
                tet=spec["tet"] * rng.uniform(0.8, 1.2) if spec["tet"] > 1 else spec["tet"],
                school=spec["school"],
                summer=spec["summer"],
                holiday=spec.get("holiday", 1.15),
                promo_uplift=rng.uniform(1.3, 1.8),
            )
        )
        prod_rows.append(
            dict(sku_id=sku, name=name, category=spec["category"], unit=spec["unit"], pack_size=pack,
                 shelf_life_days=shelf, unit_price=price, abc_class=None, is_active=1)
        )
        sup = [s for s in SUPPLIERS if s[0] == spec["supplier"]][0]
        moq = pack * int(rng.choice([1, 1, 2])) if price > 20000 else pack * int(rng.choice([1, 2, 3]))
        sp_rows.append(
            dict(supplier_id=sup[0], sku_id=sku, cost_price=cost, moq=moq, lead_time_days=sup[5],
                 lead_time_std_days=sup[6], is_preferred=1)
        )
    products = pd.DataFrame(prod_rows)
    supplier_products = pd.DataFrame(sp_rows)
    suppliers = pd.DataFrame(
        [dict(supplier_id=s[0], name=s[1], contact_channel=s[2], contact_value=s[3], order_cutoff_day=s[4],
              min_order_value=s[7], note=s[8]) for s in SUPPLIERS]
    )

    # ---------- Nhu cầu thật ----------
    t_years = np.arange(T) / 365.0
    doy = np.asarray(days.dayofyear)
    wd = np.asarray(days.weekday)
    dtt = cal.days_to_tet(days)
    hol = cal.is_fixed_holiday(days)
    school = cal.is_school_season(days)
    pay = cal.is_payday(days)

    lam = np.zeros((T, n_skus))
    promo = np.zeros((T, n_skus), dtype=bool)
    for i, p in enumerate(params):
        m = base[i] * WEEKDAY_MULT[wd]
        m = m * np.maximum(0.3, 1 + p["trend"] * t_years)
        m = m * (1 + p["summer"] * np.sin(2 * np.pi * (doy - 80) / 365.0))
        m = m * (1 + 0.05 * np.sin(2 * np.pi * doy / 365.0 + p["phase"]))
        # Tết
        tet_mult = np.ones(T)
        ramp = (dtt >= -cal.TET_RAMP_DAYS) & (dtt < 0)
        frac = (cal.TET_RAMP_DAYS + dtt[ramp]) / cal.TET_RAMP_DAYS
        tet_mult[ramp] = 1 + (p["tet"] - 1) * frac ** 1.5
        tet_mult[(dtt >= 0) & (dtt <= 3)] = 0.35
        tet_mult[(dtt >= 4) & (dtt <= 10)] = 0.85
        m = m * tet_mult
        m = m * np.where(school, p["school"], 1.0)
        m = m * np.where(pay, 1.08, 1.0)
        m = m * np.where(hol, p["holiday"], 1.0)
        # khuyến mãi ngẫu nhiên ~4 lần / năm, mỗi lần 7 ngày
        n_promo = int(T / 365 * 4)
        for s0 in rng.integers(0, T - 7, size=n_promo):
            promo[s0:s0 + 7, i] = True
        m = m * np.where(promo[:, i], p["promo_uplift"], 1.0)
        lam[:, i] = m
    k = 2.5  # độ phân tán negative binomial
    gamma = rng.gamma(k, 1.0 / k, size=lam.shape)
    demand = rng.poisson(lam * gamma).astype(float)
    # một vài đơn sỉ bất thường (ngoại lai)
    n_out = max(3, n_skus // 10)
    oi = rng.integers(0, T, n_out)
    oj = rng.integers(0, n_skus, n_out)
    demand[oi, oj] += np.ceil(lam[oi, oj] * 7 * 6 + 20)

    # ---------- Mô phỏng cách đặt hàng cũ để có tồn kho lịch sử ----------
    pack = products["pack_size"].to_numpy()
    L = supplier_products["lead_time_days"].to_numpy().astype(float)
    Lstd = supplier_products["lead_time_std_days"].to_numpy().astype(float)
    sup_ids = supplier_products["supplier_id"].to_numpy()
    on_hand = np.ceil(base * 14)
    on_order = np.zeros(n_skus)
    arrivals = np.zeros((T + 40, n_skus))
    sales = np.zeros((T, n_skus))
    oh_end = np.zeros((T, n_skus))
    oo_end = np.zeros((T, n_skus))
    deliveries = []
    po_seq = 0
    for t in range(T):
        on_hand += arrivals[t]
        on_order -= arrivals[t]
        s = np.minimum(demand[t], on_hand)
        on_hand -= s
        sales[t] = s
        if wd[t] == 0 and t >= 7:
            last7 = sales[t - 7:t].sum(0)
            target = 1.3 * last7 * (L + 7) / 7.0 + base * 2
            q = np.maximum(0.0, target - on_hand - on_order)
            q = np.ceil(q / pack) * pack
            q[rng.random(n_skus) < 0.12] = 0  # quên đặt hàng
            lt = np.maximum(1, np.round(rng.normal(L, Lstd))).astype(int)
            if late_supplier is not None and t > T - 70:
                lt = np.where(sup_ids == late_supplier, lt + 3, lt)
            for sid in np.unique(sup_ids):
                mask = (sup_ids == sid) & (q > 0)
                if not mask.any():
                    continue
                po_seq += 1
                lt_s = int(np.max(lt[mask]))
                deliveries.append(
                    dict(po_ref=f"H{po_seq:05d}", supplier_id=sid, order_date=days[t].date(),
                         expected_date=(days[t] + pd.Timedelta(days=int(L[mask][0]))).date(),
                         received_date=(days[t] + pd.Timedelta(days=lt_s)).date() if t + lt_s < T else None)
                )
                idx = np.where(mask)[0]
                arrivals[t + lt_s, idx] += q[idx]
                on_order[idx] += q[idx]
        oh_end[t] = on_hand
        oo_end[t] = on_order

    # ---------- Đóng gói bảng ----------
    sku_ids = products["sku_id"].to_numpy()
    prices = products["unit_price"].to_numpy()
    ti, si = np.nonzero(sales > 0)
    sales_df = pd.DataFrame(
        dict(
            sku_id=sku_ids[si],
            sold_at=days[ti].date,
            qty=sales[ti, si].astype(int),
            unit_price=np.where(promo[ti, si], (prices[si] * 0.9).round(-2), prices[si]),
            promo_flag=promo[ti, si].astype(int),
            channel="store",
        )
    )
    sales_df.insert(0, "id", np.arange(1, len(sales_df) + 1))

    snap = pd.DataFrame(
        dict(
            sku_id=np.tile(sku_ids, T),
            snapshot_date=np.repeat(days.date, n_skus),
            on_hand=oh_end.reshape(-1).astype(int),
            on_order=oo_end.reshape(-1).astype(int),
            reserved=0,
        )
    )
    demand_true = pd.DataFrame(demand, index=days, columns=sku_ids)

    # Phân loại ABC theo doanh thu 52 tuần gần nhất
    rev = (sales[-364:] * prices).sum(0)
    order = np.argsort(-rev)
    cum = np.cumsum(rev[order]) / max(rev.sum(), 1)
    abc = np.empty(n_skus, dtype=object)
    abc[order] = np.where(cum <= 0.8, "A", np.where(cum <= 0.95, "B", "C"))
    products["abc_class"] = abc

    return SyntheticData(
        products=products,
        suppliers=suppliers,
        supplier_products=supplier_products,
        sales=sales_df,
        inventory_snapshots=snap,
        calendar_events=cal.build_calendar_events(days[0], days[-1] + pd.Timedelta(days=400)),
        deliveries=pd.DataFrame(deliveries),
        demand_true=demand_true,
    )
