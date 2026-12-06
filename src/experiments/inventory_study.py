"""So sánh chính sách đặt hàng: bật từng thay đổi một, ba mức ngân sách, có tính hàng hết hạn.

    python -m src.experiments.inventory_study --stage dev   --out <thư mục>   # tìm nguyên nhân, chốt cấu hình
    python -m src.experiments.inventory_study --stage final --out <thư mục>   # chạy MỘT lần sau khi đã chốt

`dev` dùng dữ liệu seed 42 ở 26 tuần TRƯỚC giai đoạn giữ riêng (có Tết). `final` dùng các seed chưa từng xem,
mỗi seed hai giai đoạn 26 tuần. Không chỉnh hệ thống theo kết quả `final`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from ..config import Settings, get_settings
from ..db.schema import connect, load_tables
from ..etl import synthetic
from ..forecasting import backtest as B
from ..forecasting import models as M
from ..forecasting.engine import DEFAULT_SELECTION
from ..forecasting.preprocess import daily_sales_matrix
from ..po_builder.builder import POConstraints
from ..service import InventoryService
from ..simulation.simulator import (BudgetedPolicy, ForecastPolicy, HistoricalPolicy, NaivePolicy, SimInputs,
                                    compare_policies)

WEEKS = 26
FINAL_SEEDS = (101, 102, 103)
BUDGET_FACTOR = 1.25  # chốt trước khi chạy `final`; không tăng dần đến khi đạt KPI
STRESS_BUDGET = 150_000_000.0


def budget_cases(dev: InventoryService) -> dict[str, float]:
    """Ba mức ngân sách/tuần; 0 = không giới hạn. Mức theo công thức chỉ dùng 52 tuần bán trước ngày bắt đầu."""
    s = dev.sales(364)
    cost = dev.effective_supplier_products()["cost_price"]
    weekly_cogs = float((s["qty"] * s["sku_id"].map(cost)).sum()) / 52
    return {"khong_gioi_han": 0.0, "theo_cong_thuc": float(round(BUDGET_FACTOR * weekly_cogs, -6)),
            "thieu_tien": STRESS_BUDGET}


def simulate_window(data, dev: InventoryService, Y: pd.DataFrame, classes: pd.DataFrame, selection: dict,
                    start: pd.Timestamp, n_days: int, settings: Settings, budgets: dict[str, float] | None = None):
    """Trả (chỉ số, kết quả SKU × ngày, dòng bị chặn). `dev` có as_of là ngày ngay trước `start`; mọi thứ được
    chốt trước `start` (nhóm SKU, mô hình, lead time) đều lấy từ đó. Y chỉ được dùng đến từng ngày đặt hàng."""
    skus = Y.columns
    declared = data.supplier_products.drop_duplicates("sku_id")
    observed = dev.effective_supplier_products().reset_index()
    sp = declared.set_index("sku_id").reindex(skus)
    products = data.products.assign(abc_class=data.products["sku_id"].map(classes["abc_class"]))
    pr = products.set_index("sku_id").reindex(skus)
    before = start - pd.Timedelta(days=1)
    snap = data.inventory_snapshots
    s0 = snap[snap["snapshot_date"] == before.date()].set_index("sku_id").reindex(skus)
    prior = daily_sales_matrix(dev.sales(90), skus, start - pd.Timedelta(days=90), before)
    year = daily_sales_matrix(dev.sales(364), skus, start - pd.Timedelta(days=364), before)
    inp = SimInputs(
        demand=data.demand_true[skus], init_on_hand=s0["on_hand"].to_numpy(float),
        init_on_order=s0["on_order"].to_numpy(float), lead_time=sp["lead_time_days"].to_numpy(float),
        lead_time_std=sp["lead_time_std_days"].to_numpy(float), unit_cost=sp["cost_price"].to_numpy(float),
        pack_size=pr["pack_size"].to_numpy(float), abc=pr["abc_class"].to_numpy(), supplier=sp["supplier_id"].to_numpy(),
        shelf_life=pr["shelf_life_days"].to_numpy(float), prior_sales=prior.to_numpy(),
    )
    ma4 = {k: "ma4" for k in DEFAULT_SELECTION}
    cache: dict = {}
    # tên: (mô hình, lead time, dùng hạn mức theo doanh số 90 ngày như hệ thống thật)
    variants = {
        "RS_ma4_truoc": (ma4, declared, False), "RS_best_truoc": (selection, declared, False),
        "RS_best_chi_sua_han_muc": (selection, declared, True), "RS_best_chi_sua_lead_time": (selection, observed, False),
        "RS_ma4_sau": (ma4, observed, True), "RS_best_sau": (selection, observed, True),
    }
    tables, details, blocked = [], [], []
    for case, budget in (budgets or budget_cases(dev)).items():
        c = POConstraints(weekly_budget=budget, max_qty_multiple_of_monthly=settings.max_qty_multiple_of_monthly,
                          shelf_life_safety=settings.shelf_life_safety)
        simple = [NaivePolicy(inp.pack_size), HistoricalPolicy(inp, year.mean().to_numpy())]
        smart = [ForecastPolicy(name, Y, classes, sel, products, lead, dev.static_features(), settings.service_levels,
                                review_days=settings.review_period_days, horizon=settings.horizon_weeks,
                                constraints=c, live_caps=caps, cache=cache)
                 for name, (sel, lead, caps) in variants.items()]
        rows: list[pd.DataFrame] = []
        t = compare_policies([BudgetedPolicy(p, inp, budget) for p in simple] + smart, inp, start, n_days,
                             holding_rate=settings.holding_cost_rate, detail=rows)
        d = pd.concat(rows, ignore_index=True)
        b = pd.DataFrame([dict(policy=p.name, **x) for p in smart for x in p.blocked],
                         columns=["policy", "day", "sku_id", "reasons"])
        b["day"] = pd.to_datetime(b["day"])  # bảng rỗng có kiểu object, không ghép được với cột ngày
        # tỷ lệ lượt thiếu hàng rơi vào SKU bị chặn ở kỳ đặt gần nhất (mối liên hệ, chưa phải quan hệ nhân quả)
        short = d[d["demand"] > d["served"]]
        short = short.assign(day=short["date"] - pd.to_timedelta(short["date"].dt.weekday, unit="D"))
        hit = short.merge(b[["policy", "day", "sku_id"]], on=["policy", "day", "sku_id"])
        share = hit.groupby("policy").size() / short.groupby("policy").size()
        t["blocked_share_of_stockouts"] = t["policy"].map(share).fillna(0.0)
        for df, acc in ((t, tables), (d, details), (b, blocked)):
            df.insert(0, "weekly_budget", budget)
            df.insert(0, "budget_case", case)
            acc.append(df)
    return tuple(pd.concat(x, ignore_index=True) for x in (tables, details, blocked))


def run_window(data, db: str, settings: Settings, start: pd.Timestamp):
    """Phân nhóm và chọn mô hình bằng dữ liệu trước `start`, rồi mô phỏng WEEKS tuần."""
    dev = InventoryService(db, settings, as_of=str((start - pd.Timedelta(days=1)).date()))
    Y_dev = dev.weekly_history()
    cls = dev.classes(Y_dev)
    bt = B.rolling_backtest(Y_dev, M.ALL_MODELS, h=8, origins=B.default_origins(Y_dev.index, 8, n_origins=8),
                            ctx={"static": dev.static_features()})
    ev = B.evaluate(bt, Y_dev, cls)
    selection = {k: v[0] for k, v in B.select_models(ev["by_class"], tet_by_class=ev["tet_by_class"]).items()}
    full = InventoryService(db, settings)
    out = simulate_window(data, dev, full.weekly_history(), cls, selection, start, WEEKS * 7, settings)
    dev.conn.close()
    full.conn.close()
    return out, selection


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["dev", "final"], required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", type=int, nargs="+", choices=FINAL_SEEDS, default=list(FINAL_SEEDS),
                    help="final: chia seed cho nhiều job; mỗi seed chỉ chạy một lần")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tables, selections = [], {}
    for seed in (42,) if args.stage == "dev" else args.seeds:
        data = synthetic.generate(seed=seed)
        db = out / f"study_{seed}.db"
        db.unlink(missing_ok=True)
        conn = connect(str(db))
        load_tables(conn, data.tables())
        conn.close()
        settings = get_settings(db_path=str(db), outbox_dir=str(out / "outbox"))
        last = data.demand_true.index[-1] - pd.Timedelta(days=WEEKS * 7 - 1)
        earlier = last - pd.Timedelta(days=WEEKS * 7)
        for start in (earlier,) if args.stage == "dev" else (earlier, last):
            (t, d, b), selection = run_window(data, str(db), settings, start)
            name = f"{args.stage}_{seed}_{start.date()}"
            d.to_csv(out / f"inventory_daily_{name}.csv.gz", index=False, compression="gzip")
            b.to_csv(out / f"inventory_blocked_{name}.csv", index=False)
            t.insert(0, "start", str(start.date()))
            t.insert(0, "seed", seed)
            tables.append(t)
            selections[name] = selection
            # ghi sau từng giai đoạn để job dừng giữa chừng vẫn giữ được phần đã xong
            pd.concat(tables).to_csv(out / f"inventory_study_{args.stage}.csv", index=False)
            (out / f"inventory_selection_{args.stage}.json").write_text(json.dumps(selections, indent=2), encoding="utf-8")
            print(f"\n== {name} | {selection}\n{t.to_string()}", flush=True)
        db.unlink()


if __name__ == "__main__":
    main()
