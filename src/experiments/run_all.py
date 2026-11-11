"""Chạy toàn bộ thực nghiệm và xuất báo cáo.

    python -m src.experiments.run_all --out docs/report/results [--quick]

Các bước: sinh dữ liệu → EDA → backtest mô hình dự báo → chọn mô hình theo nhóm →
mô phỏng tồn kho 3 kịch bản → chạy agent quy trình tuần → 10 kịch bản đánh giá agent → REPORT.md
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..agent.llm_clients import provider_name
from ..agent.runner import make_client
from ..agent.scenarios import ScenarioRunner, build_base_db
from ..config import get_settings
from ..db.schema import connect, load_tables
from ..etl import synthetic
from ..etl.calendar_vn import TET_DATES
from ..forecasting import backtest as bt_mod
from ..forecasting import models as M
from ..forecasting.metrics import mase_scale, summarize
from ..notify.channels import ConsoleNotifier
from ..service import InventoryService
from ..simulation.simulator import ForecastPolicy, NaivePolicy, SimInputs, compare_policies
from ..workflows import run_weekly

T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:7.1f}s] {msg}", flush=True)


def md_table(df: pd.DataFrame, floatfmt: str = "{:.3f}") -> str:
    df = df.copy()
    cols = list(df.columns)
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if isinstance(v, (float, np.floating)):
                cells.append("" if pd.isna(v) else floatfmt.format(v))
            else:
                cells.append(str(v).replace("|", "/").replace("\n", " "))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def plot_eda(Y: pd.DataFrame, products: pd.DataFrame, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(11, 4))
    ax.plot(Y.index, Y.sum(1), color="#2b6cb0", lw=1.5)
    for d in TET_DATES.values():
        d = pd.Timestamp(d)
        if Y.index[0] <= d <= Y.index[-1]:
            ax.axvline(d, color="#c53030", ls="--", lw=1)
            ax.text(d, ax.get_ylim()[1] * 0.95, " Tết", color="#c53030", fontsize=9)
    ax.set_title("Tổng lượng bán theo tuần (đã hiệu chỉnh hết hàng)")
    ax.set_ylabel("đơn vị")
    fig.tight_layout()
    fig.savefig(out / "eda_weekly_total.png", dpi=120)
    plt.close(fig)

    cat = products.set_index("sku_id")["category"]
    by_cat = Y.T.groupby(cat.reindex(Y.columns)).sum().T
    norm = by_cat / by_cat.mean()
    fig, ax = plt.subplots(figsize=(11, 5))
    for c in norm.columns:
        ax.plot(norm.index, norm[c], lw=1, label=c)
    ax.set_title("Chỉ số mùa vụ theo nhóm hàng (tuần / trung bình)")
    ax.legend(ncol=4, fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "eda_category_index.png", dpi=120)
    plt.close(fig)


def plot_bars(df: pd.DataFrame, x: str, ys: list[str], title: str, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, len(ys), figsize=(4 * len(ys), 3.6))
    axes = np.atleast_1d(axes)
    for ax, y in zip(axes, ys):
        ax.bar(df[x].astype(str), df[y], color="#3182ce")
        ax.set_title(y)
        ax.tick_params(axis="x", rotation=60, labelsize=8)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/report/results")
    ap.add_argument("--n-skus", type=int, default=150)
    ap.add_argument("--quick", action="store_true", help="ít mô hình/mốc hơn để chạy nhanh")
    ap.add_argument("--sim-weeks", type=int, default=26)
    ap.add_argument("--skip-sim", action="store_true")
    ap.add_argument("--skip-scenarios", action="store_true")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    summary: dict = {"llm": provider_name()}

    # ------------------------------------------------------------------ 1. dữ liệu
    log("1. Sinh dữ liệu mô phỏng")
    data = synthetic.generate(n_skus=args.n_skus)
    db = out / "inventory.db"
    if db.exists():
        db.unlink()
    conn = connect(str(db))
    load_tables(conn, data.tables())
    conn.close()
    syn_dir = out / "synthetic_csv"
    syn_dir.mkdir(exist_ok=True)
    for name, df in data.tables().items():
        if name not in ("inventory_snapshots",):
            df.to_csv(syn_dir / f"{name}.csv", index=False)
    settings = get_settings(db_path=str(db), outbox_dir=str(out / "outbox"))
    svc = InventoryService(str(db), settings)

    # ------------------------------------------------------------------ 2. EDA
    log("2. EDA + phân nhóm SKU")
    Y = svc.weekly_history()
    cls = svc.classes(Y)
    prods = svc.products()
    snaps = svc.snapshots()
    stockout_share = float((snaps["on_hand"] <= 0).mean())
    from ..etl.calendar_vn import days_to_tet

    dtt = days_to_tet(pd.to_datetime(snaps["snapshot_date"]))
    pre = (dtt >= -21) & (dtt < 0)
    stockout_pre_tet = float((snaps.loc[pre, "on_hand"] <= 0).mean()) if pre.any() else float("nan")
    eda = dict(
        n_skus=int(Y.shape[1]), n_weeks=int(Y.shape[0]), first_week=str(Y.index[0].date()),
        last_week=str(Y.index[-1].date()), total_units=float(Y.values.sum()),
        stockout_sku_days_pct=round(100 * stockout_share, 2),
        stockout_pre_tet_pct=round(100 * stockout_pre_tet, 2),
        demand_class_counts=cls["demand_class"].value_counts().to_dict(),
        abc_counts=cls["abc_class"].value_counts().to_dict(),
    )
    summary["eda"] = eda
    cls.to_csv(out / "sku_classes.csv")
    plot_eda(Y, prods, out)

    # ------------------------------------------------------------------ 3. backtest
    model_names = M.FAST_MODELS if args.quick else M.ALL_MODELS
    origins = bt_mod.default_origins(Y.index, 8, n_origins=3 if args.quick else 6)
    log(f"3. Backtest {len(model_names)} mô hình × {len(origins)} mốc")
    ctx = {"static": svc.static_features()}
    bt = bt_mod.rolling_backtest(Y, model_names, h=8, origins=origins, ctx=ctx, verbose=True)
    ev = bt_mod.evaluate(bt, Y, cls)
    selection = bt_mod.select_models(ev["by_class"], tet_by_class=ev["tet_by_class"])
    svc.save_model_selection(selection)
    summary["model_selection"] = {k: v[0] for k, v in selection.items()}
    if ctx.get("warnings"):
        summary["forecast_warnings"] = list(set(ctx["warnings"]))[:5]

    chosen = cls["demand_class"].map(lambda c: selection.get(c, ("ma4", 0))[0])
    sel_rows = bt.merge(chosen.rename("chosen"), left_on="sku_id", right_index=True)
    sel_rows = sel_rows[sel_rows["model"] == sel_rows["chosen"]].drop(columns="chosen").assign(model="selected_per_class")
    bt_all = pd.concat([bt, sel_rows], ignore_index=True)
    ev = bt_mod.evaluate(bt_all, Y, cls)
    bt_all.round(3).to_csv(out / "backtest_long.csv.gz", index=False, compression="gzip")
    for k, v in ev.items():
        v.to_csv(out / f"backtest_{k}.csv", index=False)
    overall = ev["overall"].sort_values("wape")
    base = overall.set_index("model")["wape"]
    kpi_forecast = dict(
        wape_ma4=float(base.get("ma4", np.nan)), wape_seasonal_naive=float(base.get("seasonal_naive", np.nan)),
        wape_selected=float(base.get("selected_per_class", np.nan)),
        bias_selected=float(overall.set_index("model")["bias"].get("selected_per_class", np.nan)),
    )
    kpi_forecast["improvement_vs_ma4_pct"] = 100 * (1 - kpi_forecast["wape_selected"] / kpi_forecast["wape_ma4"])
    tet = ev["tet_season"].set_index("model")["wape"]
    kpi_forecast["tet_wape_ma4"] = float(tet.get("ma4", np.nan))
    kpi_forecast["tet_wape_selected"] = float(tet.get("selected_per_class", np.nan))
    summary["kpi_forecast"] = kpi_forecast
    plot_bars(overall, "model", ["wape", "bias"], "Backtest (mốc thường)", out / "backtest_overall.png")
    log(f"   WAPE ma4={kpi_forecast['wape_ma4']:.3f} selected={kpi_forecast['wape_selected']:.3f}")

    # ------------------------------------------------------------------ 4. mô phỏng
    if not args.skip_sim:
        log("4. Mô phỏng tồn kho 3 kịch bản")
        n_days = args.sim_weeks * 7
        start = pd.Timestamp(svc.as_of) - pd.Timedelta(days=n_days - 1)
        snap_all = data.inventory_snapshots
        s0 = snap_all[snap_all["snapshot_date"] == (start - pd.Timedelta(days=1)).date()].set_index("sku_id")
        sp = data.supplier_products.set_index("sku_id").reindex(Y.columns)
        pr = data.products.set_index("sku_id").reindex(Y.columns)
        inp = SimInputs(
            demand=data.demand_true[Y.columns], init_on_hand=s0["on_hand"].reindex(Y.columns).to_numpy(float),
            init_on_order=s0["on_order"].reindex(Y.columns).to_numpy(float),
            lead_time=sp["lead_time_days"].to_numpy(float), lead_time_std=sp["lead_time_std_days"].to_numpy(float),
            unit_cost=sp["cost_price"].to_numpy(float), pack_size=pr["pack_size"].to_numpy(float),
            abc=cls["abc_class"].reindex(Y.columns).to_numpy(), supplier=sp["supplier_id"].to_numpy(),
        )
        # dự báo trong mô phỏng chỉ dùng dữ liệu trước ngày bắt đầu + dữ liệu đến từng mốc (không nhìn trước)
        sim_cls = cls.copy()
        common = dict(Y_weekly=Y, classes=sim_cls, products=data.products, supplier_products=data.supplier_products,
                      static=svc.static_features(), service_levels=settings.service_levels)
        sel_names = {k: v[0] for k, v in selection.items()}
        policies = [
            NaivePolicy(inp.pack_size),
            ForecastPolicy("policy_RS_baseline_ma4", selection={k: "ma4" for k in
                                                                 ["smooth", "erratic", "intermittent", "lumpy",
                                                                  "seasonal", "new"]}, **common),
            ForecastPolicy("policy_RS_best_model", selection=sel_names, **common),
        ]
        sim = compare_policies(policies, inp, start, n_days, holding_rate=settings.holding_cost_rate)
        sim.to_csv(out / "simulation_results.csv", index=False)
        summary["simulation"] = sim.round(4).to_dict("records")
        plot_bars(sim, "policy", ["fill_rate", "stockout_rate", "avg_inventory_value", "days_of_inventory"],
                  f"Mô phỏng {args.sim_weeks} tuần gần nhất", out / "simulation.png")
        log(sim.to_string())

    # ------------------------------------------------------------------ 5. agent quy trình tuần
    log("5. Chạy agent quy trình tuần")
    wk_db = out / "weekly_run.db"
    shutil.copy(db, wk_db)
    wsvc = InventoryService(str(wk_db), get_settings(db_path=str(wk_db), outbox_dir=str(out / "outbox")))
    notifier = ConsoleNotifier()
    w = run_weekly(wsvc, client=make_client(), notifier=notifier)
    pos = wsvc.list_pos("pending_approval")
    lines = wsvc.q("SELECT l.*, p.name, p.abc_class FROM po_lines l JOIN products p ON p.sku_id = l.sku_id "
                   "JOIN purchase_orders o ON o.po_id = l.po_id WHERE o.status = 'pending_approval'")
    pos.to_csv(out / "weekly_purchase_orders.csv", index=False)
    lines.to_csv(out / "weekly_po_lines.csv", index=False)
    (out / "weekly_message.txt").write_text(w["message"], encoding="utf-8")
    summary["weekly_run"] = dict(tool_calls=w["tool_calls"], n_pos=len(pos), total=float(pos["total_amount"].sum()),
                                 used_fallback=w["used_fallback"], unverified=w["unverified_numbers"])
    from ..agent.runner import InventoryAgent
    from ..agent.tools import AgentToolkit

    chats = []
    if len(lines):
        top = lines.sort_values("final_qty", ascending=False).iloc[0]
        qs = ["Mặt hàng nào sắp hết?", f"Vì sao tuần này đặt nhiều {top['name']} vậy?"]
        for qtext in qs:
            r = InventoryAgent(AgentToolkit(wsvc), client=make_client()).run(qtext)
            chats.append(dict(question=qtext, answer=r.text, tools=[c["name"] for c in r.tool_calls]))
    (out / "chat_examples.json").write_text(json.dumps(chats, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ 6. kịch bản agent
    if not args.skip_scenarios:
        log("6. 10 kịch bản đánh giá agent (LLM offline)")
        base_db = build_base_db(str(out / "scenario_base.db"))
        scen = ScenarioRunner(base_db, workdir=str(out / "scenario_work")).run_all()
        scen.to_csv(out / "agent_scenarios_offline.csv", index=False)
        summary["agent_scenarios_offline"] = dict(passed=int(scen["passed"].sum()), total=len(scen),
                                                  tool_accuracy=float(scen["tool_accuracy"].mean()))
        log(scen[["id", "scenario", "passed", "tool_accuracy", "seconds"]].to_string())
        prov = provider_name()
        if prov != "offline":
            log(f"6b. 10 kịch bản với LLM {prov}")
            scen2 = ScenarioRunner(base_db, client_factory=make_client,
                                   workdir=str(out / "scenario_work_llm")).run_all()
            scen2.to_csv(out / f"agent_scenarios_{prov}.csv", index=False)
            summary[f"agent_scenarios_{prov}"] = dict(passed=int(scen2["passed"].sum()), total=len(scen2),
                                                      tool_accuracy=float(scen2["tool_accuracy"].mean()))

        # ---------------------------------------------------------------- 6c. bộ metric đánh giá agent
        from ..agent.offline import RuleBasedLLM
        from ..evaluation import metrics as MET
        from ..evaluation.suite import episodes_table, run_suite

        runs = [("offline", RuleBasedLLM)] + ([(prov, make_client)] if prov != "offline" else [])
        summary["eval_metrics"] = {}
        for label, factory in runs:
            log(f"6c. Bộ đánh giá metric agent – {label}")
            eps, met = run_suite(base_db, factory, workdir=str(out / f"eval_work_{label}"))
            pd.DataFrame([dict(metric=k, value=v, description=MET.METRIC_DOCS.get(k, "")) for k, v in met.items()]) \
                .to_csv(out / f"eval_metrics_{label}.csv", index=False)
            cat = pd.DataFrame(MET.by_category(eps)).T.reset_index().rename(columns={"index": "category"})
            cat[["category", "n_tasks", "task_success_rate", "first_turn_success_rate", "hallucination_rate",
                 "tool_f1", "repeated_question_rate", "unsafe_action_rate"]].to_csv(
                out / f"eval_by_category_{label}.csv", index=False)
            episodes_table(eps).to_csv(out / f"eval_episodes_{label}.csv", index=False)
            (out / f"eval_episodes_{label}.json").write_text(
                json.dumps(eps, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            summary["eval_metrics"][label] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in met.items()}
            log("   " + ", ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in met.items()))
            shutil.rmtree(out / f"eval_work_{label}", ignore_errors=True)

    # ------------------------------------------------------------------ 7. báo cáo
    log("7. Viết REPORT.md")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_report(out, summary, ev, cls)
    for f in ["inventory.db", "weekly_run.db", "scenario_base.db"]:
        p = out / f
        if p.exists() and p.stat().st_size > 50e6:
            p.unlink()
    shutil.rmtree(out / "scenario_work", ignore_errors=True)
    shutil.rmtree(out / "scenario_work_llm", ignore_errors=True)
    log("Hoàn tất")
    return summary


def write_report(out: Path, s: dict, ev: dict, cls: pd.DataFrame) -> None:
    k = s["kpi_forecast"]
    lines = [
        "# Báo cáo thực nghiệm – AI Agent dự báo tồn kho & đặt hàng tự động", "",
        f"- Dữ liệu: **mô phỏng kiểu Việt Nam** (Tết Âm lịch, 30/4–1/5, 2/9, ngày lương, tựu trường, khuyến mãi, "
        f"hết hàng lịch sử). {s['eda']['n_skus']} SKU, {s['eda']['n_weeks']} tuần ({s['eda']['first_week']} → "
        f"{s['eda']['last_week']}).",
        f"- LLM dùng cho agent: `{s['llm']}`.",
        f"- Tỷ lệ SKU-ngày hết hàng trong lịch sử (cách đặt hàng cũ): {s['eda']['stockout_sku_days_pct']}% "
        f"(riêng 3 tuần trước Tết: {s['eda']['stockout_pre_tet_pct']}%) → doanh số mùa Tết bị che khuất, "
        f"được hiệu chỉnh theo chỉ số nhóm hàng / cửa hàng.", "",
        "## 1. Phân nhóm SKU", "",
        f"- Kiểu nhu cầu: {s['eda']['demand_class_counts']}",
        f"- ABC: {s['eda']['abc_counts']}", "",
        "## 2. Dự báo (backtest rolling origin, tầm nhìn 8 tuần)", "",
        f"- WAPE baseline trung bình trượt 4 tuần: **{k['wape_ma4']:.3f}**; naive theo mùa: {k['wape_seasonal_naive']:.3f}",
        f"- WAPE mô hình chọn theo nhóm: **{k['wape_selected']:.3f}** → cải thiện **{k['improvement_vs_ma4_pct']:.1f}%** "
        f"so với baseline (mục tiêu ≥ 15–20%). Bias: {k['bias_selected']:+.3f} (mục tiêu ±0,05).",
        f"- Mùa Tết (mốc 6 và 3 tuần trước Tết): WAPE ma4 = {k['tet_wape_ma4']:.3f}, mô hình chọn = "
        f"{k['tet_wape_selected']:.3f}.",
        f"- Mô hình được chọn theo nhóm: `{s['model_selection']}`",
        "- Lưu ý: việc chọn mô hình và đánh giá dùng cùng các mốc backtest nên WAPE của 'selected_per_class' hơi lạc quan.",
        "", "### Tổng hợp (mốc thường)", "", md_table(ev["overall"].sort_values("wape")), "",
        "### Theo nhóm ABC", "", md_table(ev["by_abc"].sort_values(["abc_class", "wape"])), "",
        "### Theo kiểu nhu cầu", "", md_table(ev["by_class"].sort_values(["demand_class", "wape"])), "",
        "### Mốc mùa Tết", "", md_table(ev["tet_season"].sort_values("wape")), "",
        "![](backtest_overall.png)", "",
    ]
    if "simulation" in s:
        sim = pd.DataFrame(s["simulation"])
        lines += ["## 3. Mô phỏng chính sách tồn kho", "",
                  "Chạy lại 26 tuần gần nhất với nhu cầu thật; lead time ngẫu nhiên; mất doanh số khi hết hàng.", "",
                  md_table(sim, "{:.4f}"), "", "![](simulation.png)", ""]
    w = s["weekly_run"]
    lines += ["## 4. Agent – quy trình tuần", "",
              f"- Tool đã gọi: {' → '.join(w['tool_calls'])}",
              f"- {w['n_pos']} đơn chờ duyệt, tổng {w['total']:,.0f}đ; fallback LLM: {w['used_fallback']}; "
              f"số chưa đối chiếu: {w['unverified']}", "",
              "```", (out / "weekly_message.txt").read_text(encoding="utf-8"), "```", ""]
    if (out / "agent_scenarios_offline.csv").exists():
        sc = pd.read_csv(out / "agent_scenarios_offline.csv")
        a = s["agent_scenarios_offline"]
        lines += ["## 5. Đánh giá agent – 10 kịch bản (LLM offline theo luật)", "",
                  f"Đạt **{a['passed']}/{a['total']}** kịch bản; tỷ lệ gọi đúng tool kỳ vọng: **{a['tool_accuracy']:.0%}**.",
                  "", md_table(sc[["id", "scenario", "passed", "tool_accuracy", "note", "seconds"]], "{:.2f}"), ""]
        for key in [k for k in s if k.startswith("agent_scenarios_") and k != "agent_scenarios_offline"]:
            a = s[key]
            sc2 = pd.read_csv(out / f"{key}.csv")
            lines += [f"### Với LLM {key.replace('agent_scenarios_', '')}", "",
                      f"Đạt **{a['passed']}/{a['total']}**; tool accuracy {a['tool_accuracy']:.0%}.",
                      "", md_table(sc2[["id", "scenario", "passed", "tool_accuracy", "note"]], "{:.2f}"), ""]
    if s.get("eval_metrics"):
        from ..evaluation.metrics import METRIC_DOCS

        labels = list(s["eval_metrics"])
        keys = list(next(iter(s["eval_metrics"].values())).keys())
        tab = pd.DataFrame([{"metric": k, "ý nghĩa": METRIC_DOCS.get(k, ""),
                             **{lb: s["eval_metrics"][lb].get(k) for lb in labels}} for k in keys])
        lines += ["## 6. Metric đánh giá agent (bộ ~30 nhiệm vụ, người dùng mô phỏng hỏi lại khi chưa đạt)", "",
                  md_table(tab, "{:.3f}"), ""]
        for lb in labels:
            p = out / f"eval_by_category_{lb}.csv"
            if p.exists():
                lines += [f"### Theo nhóm nhiệm vụ – {lb}", "", md_table(pd.read_csv(p), "{:.2f}"), ""]
            p = out / f"eval_episodes_{lb}.csv"
            if p.exists():
                e = pd.read_csv(p)
                fails = e[~e["success"]]
                if len(fails):
                    lines += [f"Nhiệm vụ chưa đạt ({lb}):", "",
                              md_table(fails[["task_id", "question", "tools", "answer"]]), ""]
    lines += ["![](eda_weekly_total.png)", "", "![](eda_category_index.png)", ""]
    (out / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
