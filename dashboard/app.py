"""Dashboard Streamlit – bổ trợ cho Telegram (xem bảng dài, cấu hình, log, kết quả đánh giá).

Màn hình:
  1. Tổng quan tồn kho   – danh sách SKU, tồn, số ngày đủ bán, cảnh báo đỏ/vàng
  2. Dự báo              – doanh số thực tế vs dự báo (kèm dự báo backtest quá khứ)
  3. Đơn đặt hàng        – chi tiết PO, lý do từng dòng, duyệt/sửa/từ chối, lịch sử duyệt
  4. Cấu hình            – NCC, lead time, MOQ, quy cách thùng, mức phục vụ, ngân sách
  5. Nhật ký agent       – các lần chạy, tool đã gọi, hành động người dùng, bằng chứng guardrail
  6. Đánh giá hệ thống   – backtest, mô phỏng tồn kho, metric agent (dùng khi bảo vệ)
  7. Chat thử            – hỏi agent ngay trên web

Chạy: streamlit run dashboard/app.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import get_settings  # noqa: E402
from src.service import GuardrailError, InventoryService, fmt_vnd  # noqa: E402

st.set_page_config(page_title="Trợ lý tồn kho", page_icon="🛒", layout="wide")

DB_PATH = os.getenv("DB_PATH") or get_settings().db_path
RESULTS_DIR = Path(os.getenv("RESULTS_DIR") or get_settings().results_dir)
PAGES = ["Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Cấu hình", "Nhật ký agent", "Đánh giá hệ thống", "Chat thử"]
STATUS_VI = {"draft": "Nháp", "pending_approval": "Chờ duyệt", "approved": "Đã duyệt", "sent": "Đã gửi NCC",
             "received": "Đã nhận", "cancelled": "Đã hủy"}


@st.cache_resource
def get_service(db_path: str) -> InventoryService:
    return InventoryService(db_path, get_settings(db_path=db_path))


def svc() -> InventoryService:
    s = get_service(DB_PATH)
    s.apply_config()
    return s


S = svc()
st.sidebar.title("🛒 " + S.settings.store_name)
st.sidebar.caption(f"Dữ liệu đến {S.as_of}")
page = st.sidebar.radio("Màn hình", PAGES)
user = st.sidebar.text_input("Người thao tác", value="quan_ly")


# ============================================================================ 1. tổng quan tồn kho
def page_inventory():
    st.header("Tổng quan tồn kho")
    inv = pd.DataFrame(S.inventory_status())
    prods = S.products().set_index("sku_id")
    inv["category"] = inv["sku_id"].map(prods["category"])
    inv["abc"] = inv["sku_id"].map(prods["abc_class"])
    review = S.settings.review_period_days

    def level(r):
        c = r["days_of_cover"]
        if c is None or pd.isna(c):
            return "⚪ Không bán"
        if c < r["lead_time_days"]:
            return "🔴 Sắp hết"
        if c < r["lead_time_days"] + review:
            return "🟡 Cần theo dõi"
        return "🟢 Đủ hàng"

    inv["trạng thái"] = inv.apply(level, axis=1)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Số SKU", len(inv))
    c2.metric("🔴 Sắp hết", int((inv["trạng thái"] == "🔴 Sắp hết").sum()))
    c3.metric("🟡 Cần theo dõi", int((inv["trạng thái"] == "🟡 Cần theo dõi").sum()))
    c4.metric("Đơn chờ duyệt", len(S.list_pos("pending_approval")))
    f1, f2 = st.columns(2)
    cats = f1.multiselect("Nhóm hàng", sorted(inv["category"].dropna().unique()))
    levels = f2.multiselect("Trạng thái", sorted(inv["trạng thái"].unique()))
    view = inv
    if cats:
        view = view[view["category"].isin(cats)]
    if levels:
        view = view[view["trạng thái"].isin(levels)]
    view = view.sort_values("days_of_cover", na_position="last")
    cols = ["trạng thái", "sku_id", "name", "category", "abc", "on_hand", "on_order", "avg_daily_sales_28d",
            "days_of_cover", "lead_time_days"]

    def color(row):
        bg = {"🔴": "#fde2e1", "🟡": "#fff4cc"}.get(str(row["trạng thái"])[:1], "")
        return [f"background-color: {bg}" if bg else "" for _ in row]

    st.dataframe(view[cols].style.apply(color, axis=1), use_container_width=True, hide_index=True,
                 column_config={"name": "Tên hàng", "on_hand": "Tồn", "on_order": "Đang về",
                                "avg_daily_sales_28d": "Bán TB/ngày", "days_of_cover": "Số ngày đủ bán",
                                "lead_time_days": "Lead time (ngày)"})
    st.caption("🔴 số ngày đủ bán < lead time · 🟡 < lead time + chu kỳ đặt hàng")


# ============================================================================ 2. dự báo
@st.cache_data(show_spinner=False)
def weekly_history(db_path: str, as_of: str) -> pd.DataFrame:
    return get_service(db_path).weekly_history()


@st.cache_data(show_spinner=False)
def backtest_long(path: str) -> pd.DataFrame | None:
    p = Path(path)
    return pd.read_csv(p, parse_dates=["week", "origin_date"]) if p.exists() else None


def page_forecast():
    st.header("Dự báo nhu cầu")
    prods = S.products()
    label = prods["sku_id"] + " – " + prods["name"]
    choice = st.selectbox("Mặt hàng", label)
    sku = choice.split(" – ")[0]
    Y = weekly_history(DB_PATH, str(S.as_of))
    hist = Y[sku].iloc[-52:].rename("y").reset_index()
    hist.columns = ["week", "value"]
    hist["series"] = "Thực tế"
    fc = S.forecasts()
    f = fc[fc["sku_id"] == sku].copy()
    layers = []
    base = alt.Chart(hist).mark_line(point=True).encode(x=alt.X("week:T", title="Tuần"),
                                                         y=alt.Y("value:Q", title="Số lượng / tuần"),
                                                         color=alt.Color("series:N", title=""))
    layers.append(base)
    if len(f):
        f["week"] = pd.to_datetime(f["period_start"])
        band = alt.Chart(f).mark_area(opacity=0.2, color="#f58518").encode(x="week:T", y="yhat_lower:Q",
                                                                           y2="yhat_upper:Q")
        line = alt.Chart(f.assign(series="Dự báo")).mark_line(strokeDash=[5, 3], point=True).encode(
            x="week:T", y="yhat:Q", color="series:N")
        layers += [band, line]
    bt = backtest_long(str(RESULTS_DIR / "backtest_long.csv.gz"))
    model_used = f["model_name"].iloc[0] if len(f) else None
    if bt is not None:
        b = bt[(bt["sku_id"] == sku)]
        models = sorted(b["model"].unique())
        sel = st.multiselect("So sánh dự báo backtest (quá khứ)", models,
                             default=[m for m in [model_used, "ma4"] if m in models])
        if sel:
            b = b[b["model"].isin(sel) & (b["h"] <= 4)].copy()
            b["series"] = "Backtest " + b["model"]
            layers.append(alt.Chart(b).mark_line(opacity=0.8).encode(x="week:T", y="yhat:Q", color="series:N",
                                                                      detail="origin:N"))
    st.altair_chart(alt.layer(*layers).interactive(), use_container_width=True)
    c1, c2 = st.columns(2)
    if len(f):
        c1.write(f"**Mô hình:** `{model_used}` · khoảng dự báo 10–90%")
        c1.dataframe(f[["period_start", "yhat", "yhat_lower", "yhat_upper"]].round(1), hide_index=True)
    sel_path = RESULTS_DIR / "backtest_overall.csv"
    if sel_path.exists():
        c2.write("**Sai số backtest toàn bộ SKU (mốc thường)**")
        c2.dataframe(pd.read_csv(sel_path).sort_values("wape").round(3), hide_index=True)


# ============================================================================ 3. đơn đặt hàng
def page_orders():
    st.header("Đơn đặt hàng")
    pos = S.list_pos()
    if pos.empty:
        st.info("Chưa có đơn nào. Bấm nút để chạy quy trình tuần.")
    statuses = st.multiselect("Trạng thái", list(STATUS_VI), default=["pending_approval", "approved", "draft"],
                              format_func=STATUS_VI.get)
    if st.button("▶ Chạy quy trình đặt hàng tuần ngay"):
        from src.workflows import run_weekly

        with st.spinner("Đang dự báo và lập đơn…"):
            out = run_weekly(S)
        st.success(out["message"])
        pos = S.list_pos()
    view = pos[pos["status"].isin(statuses)] if statuses else pos
    sup = S.suppliers().set_index("supplier_id")["name"]
    show = view.assign(ncc=view["supplier_id"].map(sup), trạng_thái=view["status"].map(STATUS_VI),
                       tổng=view["total_amount"].map(fmt_vnd))
    st.dataframe(show[["po_id", "ncc", "trạng_thái", "tổng", "expected_delivery", "approved_by", "approved_at",
                       "created_at"]], hide_index=True, use_container_width=True)
    if view.empty:
        return
    po_id = st.selectbox("Xem chi tiết đơn", view["po_id"])
    po = S.get_po(po_id)
    st.subheader(f"{po_id} · {sup.get(po['supplier_id'], po['supplier_id'])} · {fmt_vnd(po['total_amount'])} · "
                 f"{STATUS_VI.get(po['status'])}")
    rows = []
    for l in po["lines"]:
        r = json.loads(l["reason_json"] or "{}")
        rows.append(dict(sku_id=l["sku_id"], tên=l["name"], đề_xuất=l["suggested_qty"], chốt=l["final_qty"],
                         thùng=l["final_qty"] / max(l["pack_size"], 1), giá_nhập=l["unit_cost"],
                         dự_báo_ngày=r.get("forecast_daily"), nhu_cầu_L_R=r.get("demand_lead_review"),
                         tồn=r.get("on_hand"), đang_về=r.get("on_order"), lead_time=r.get("lead_time_days"),
                         tồn_an_toàn=r.get("safety_stock"), mức_mục_tiêu_S=r.get("order_up_to"),
                         vị_thế_IP=r.get("inventory_position"), Q_thô=r.get("q_raw"), MOQ=r.get("moq"),
                         cờ=", ".join(json.loads(l["flags_json"] or "[]"))))
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("Q thô = S − IP; S = nhu cầu dự báo trong (lead time + chu kỳ) + tồn an toàn; sau đó làm tròn thùng, MOQ, hạn dùng, ngân sách.")
    editable = po["status"] in ("draft", "pending_approval")
    if editable:
        with st.expander("✏️ Sửa số lượng"):
            names = {l["sku_id"]: l["name"] for l in po["lines"]}
            sku = st.selectbox("Dòng", list(names), format_func=lambda s: names[s])
            packs = st.number_input("Số thùng", min_value=0.0, step=1.0)
            if st.button("Lưu"):
                try:
                    r = S.update_po_line(po_id, sku, packs, "pack", actor=user)
                    st.success(f"{r['name']}: {r['old_qty']:.0f} → {r['new_qty']:.0f}")
                except GuardrailError as e:
                    st.error(str(e))
    c1, c2, c3 = st.columns(3)
    if c1.button("✅ Duyệt", disabled=not editable):
        try:
            S.approve(po_id, user)
            st.success("Đã duyệt")
        except GuardrailError as e:
            st.error(str(e))
    if c2.button("❌ Từ chối", disabled=po["status"] in ("sent", "received", "cancelled")):
        try:
            S.reject(po_id, user)
            st.warning("Đã từ chối")
        except GuardrailError as e:
            st.error(str(e))
    if c3.button("📤 Gửi NCC", disabled=po["status"] != "approved"):
        try:
            st.info(S.send_po_to_supplier(po_id, actor=user))
        except GuardrailError as e:
            st.error(str(e))
    st.subheader("Lịch sử duyệt")
    h = S.po_history(po_id)
    st.dataframe(h[["ts", "event", "actor", "detail_json"]], hide_index=True, use_container_width=True)


# ============================================================================ 4. cấu hình
def page_config():
    st.header("Cấu hình")
    cfg = S.get_config()
    with st.form("policy"):
        st.subheader("Chính sách đặt hàng")
        c1, c2, c3 = st.columns(3)
        budget = c1.number_input("Ngân sách tuần (VNĐ)", value=float(cfg["weekly_budget"]), step=1_000_000.0)
        review = c2.number_input("Chu kỳ đặt hàng (ngày)", value=int(cfg["review_period_days"]), min_value=1)
        mult = c3.number_input("Hạn mức SL / SKU (× bán TB tháng)", value=float(cfg["max_qty_multiple_of_monthly"]),
                               min_value=0.5, step=0.5)
        a, b, c = st.columns(3)
        sla = a.slider("Mức phục vụ nhóm A", 0.80, 0.995, float(cfg["service_level_A"]), 0.005)
        slb = b.slider("Mức phục vụ nhóm B", 0.80, 0.995, float(cfg["service_level_B"]), 0.005)
        slc = c.slider("Mức phục vụ nhóm C", 0.80, 0.995, float(cfg["service_level_C"]), 0.005)
        shelf = st.slider("Hệ số an toàn hạn sử dụng", 0.3, 1.0, float(cfg["shelf_life_safety"]), 0.05)
        if st.form_submit_button("💾 Lưu chính sách"):
            try:
                ch = S.set_config(dict(weekly_budget=budget, review_period_days=review, max_qty_multiple_of_monthly=mult,
                                       service_level_A=sla, service_level_B=slb, service_level_C=slc,
                                       shelf_life_safety=shelf), user)
                st.success(f"Đã lưu: {list(ch) or 'không có thay đổi'}")
            except GuardrailError as e:
                st.error(str(e))

    st.subheader("Nhà cung cấp")
    sup = S.suppliers()
    ed = st.data_editor(sup, disabled=["supplier_id"], hide_index=True, use_container_width=True, key="sup")
    if st.button("💾 Lưu nhà cung cấp"):
        st.success(f"Đã cập nhật {S.update_master_data('suppliers', ed, user)} dòng")

    st.subheader("Hàng hóa theo NCC: lead time, MOQ, quy cách thùng, giá nhập")
    sp = S.q("SELECT sp.supplier_id, sp.sku_id, p.name, p.pack_size, sp.moq, sp.lead_time_days, "
             "sp.lead_time_std_days, sp.cost_price, p.shelf_life_days FROM supplier_products sp "
             "JOIN products p ON p.sku_id = sp.sku_id ORDER BY sp.supplier_id, sp.sku_id")
    f = st.selectbox("Lọc NCC", ["(tất cả)"] + sup["supplier_id"].tolist())
    view = sp if f == "(tất cả)" else sp[sp["supplier_id"] == f]
    ed2 = st.data_editor(view, disabled=["supplier_id", "sku_id", "name"], hide_index=True,
                         use_container_width=True, key="sp")
    if st.button("💾 Lưu hàng hóa"):
        try:
            n1 = S.update_master_data("supplier_products", ed2[["supplier_id", "sku_id", "moq", "lead_time_days",
                                                                  "lead_time_std_days", "cost_price"]], user)
            n2 = S.update_master_data("products", ed2[["sku_id", "pack_size", "shelf_life_days"]], user)
            st.success(f"Đã cập nhật {n1} dòng NCC–hàng, {n2} dòng hàng hóa")
        except GuardrailError as e:
            st.error(str(e))


# ============================================================================ 5. nhật ký agent
def page_logs():
    st.header("Nhật ký agent")
    logs = S.q("SELECT * FROM agent_logs ORDER BY id DESC LIMIT 5000")
    if logs.empty:
        st.info("Chưa có log.")
        return
    logs["blocked"] = logs["output_json"].fillna("").str.contains("GUARDRAIL")
    logs["error"] = logs["output_json"].fillna("").str.contains('"error"')
    runs = logs.groupby("run_id").agg(bắt_đầu=("ts", "min"), kết_thúc=("ts", "max"),
                                      tool_calls=("tool_name", lambda x: x.notna().sum()),
                                      lỗi=("error", "sum"), guardrail_chặn=("blocked", "sum")).reset_index()
    first_msg = logs[logs["step"] == "user_message"].groupby("run_id")["input_json"].last()
    runs["yêu_cầu"] = runs["run_id"].map(first_msg).fillna("").str.slice(0, 80)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Số lần chạy", len(runs))
    c2.metric("Tool calls", int(runs["tool_calls"].sum()))
    c3.metric("Bị guardrail chặn", int(logs["blocked"].sum()))
    c4.metric("Hành động người dùng", int(logs["user_action"].notna().sum()))
    st.subheader("Các lần chạy")
    st.dataframe(runs.sort_values("bắt_đầu", ascending=False), hide_index=True, use_container_width=True)
    rid = st.selectbox("Chi tiết lần chạy", runs.sort_values("bắt_đầu", ascending=False)["run_id"])
    d = logs[logs["run_id"] == rid].sort_values("id")
    st.dataframe(d[["ts", "step", "tool_name", "input_json", "output_json", "blocked"]], hide_index=True,
                 use_container_width=True)
    st.subheader("🛡 Bằng chứng guardrail (hành động bị chặn)")
    st.dataframe(logs[logs["blocked"]][["ts", "run_id", "tool_name", "input_json", "output_json"]], hide_index=True,
                 use_container_width=True)
    st.subheader("👤 Hành động người dùng & sự kiện đơn hàng")
    st.dataframe(S.po_history(), hide_index=True, use_container_width=True)
    st.dataframe(logs[logs["user_action"].notna()][["ts", "step", "user_action", "input_json"]], hide_index=True,
                 use_container_width=True)


# ============================================================================ 6. đánh giá hệ thống
def _csv(name):
    p = RESULTS_DIR / name
    return pd.read_csv(p) if p.exists() else None


def page_eval():
    st.header("Đánh giá hệ thống")
    if not RESULTS_DIR.exists():
        st.info(f"Chưa có kết quả trong {RESULTS_DIR}. Chạy thực nghiệm trên Kaggle rồi tải về.")
        return
    t1, t2, t3, t4 = st.tabs(["Dự báo", "Mô phỏng tồn kho", "Metric agent", "Kịch bản agent"])
    with t1:
        ov = _csv("backtest_overall.csv")
        if ov is not None:
            ov = ov.sort_values("wape")
            st.altair_chart(alt.Chart(ov).mark_bar().encode(x=alt.X("wape:Q", title="WAPE"),
                                                            y=alt.Y("model:N", sort="x", title=""),
                                                            color=alt.condition(alt.datum.model == "selected_per_class",
                                                                                alt.value("#e45756"),
                                                                                alt.value("#4c78a8"))),
                            use_container_width=True)
            st.dataframe(ov.round(3), hide_index=True)
        for n, t in [("backtest_by_abc.csv", "Theo ABC"), ("backtest_by_class.csv", "Theo kiểu nhu cầu"),
                     ("backtest_tet_season.csv", "Mùa Tết")]:
            d = _csv(n)
            if d is not None:
                st.write(f"**{t}**")
                st.dataframe(d.round(3), hide_index=True)
    with t2:
        sim = _csv("simulation_results.csv")
        if sim is not None:
            st.dataframe(sim.round(4), hide_index=True, use_container_width=True)
            m = sim.melt(id_vars="policy", value_vars=["fill_rate", "stockout_rate", "days_of_inventory"])
            st.altair_chart(alt.Chart(m).mark_bar().encode(x="policy:N", y="value:Q", color="policy:N",
                                                           column="variable:N"))
    with t3:
        for name in sorted(RESULTS_DIR.glob("eval_metrics_*.csv")):
            st.write(f"**{name.stem.replace('eval_metrics_', 'LLM: ')}**")
            st.dataframe(pd.read_csv(name), hide_index=True, use_container_width=True)
        for name in sorted(RESULTS_DIR.glob("eval_by_category_*.csv")):
            st.write(f"**Theo nhóm nhiệm vụ – {name.stem.replace('eval_by_category_', '')}**")
            st.dataframe(pd.read_csv(name).round(3), hide_index=True, use_container_width=True)
        for name in sorted(RESULTS_DIR.glob("eval_episodes_*.csv")):
            with st.expander(f"Chi tiết từng nhiệm vụ – {name.stem.replace('eval_episodes_', '')}"):
                st.dataframe(pd.read_csv(name), hide_index=True, use_container_width=True)
    with t4:
        for name in sorted(RESULTS_DIR.glob("agent_scenarios_*.csv")):
            st.write(f"**{name.stem}**")
            st.dataframe(pd.read_csv(name), hide_index=True, use_container_width=True)
    for img in sorted(RESULTS_DIR.glob("*.png")):
        st.image(str(img), caption=img.name)


# ============================================================================ 7. chat thử
def page_chat():
    st.header("Chat thử với trợ lý")
    st.caption("Kênh chính là Telegram; màn hình này để demo / kiểm thử nhanh.")
    from src.agent.runner import InventoryAgent
    from src.agent.tools import AgentToolkit

    if "history" not in st.session_state:
        st.session_state.history = []
    for m in st.session_state.history:
        st.chat_message(m["role"]).write(m["content"])
    q = st.chat_input("Ví dụ: Mặt hàng nào sắp hết? / Vì sao đặt nhiều nước suối?")
    if q:
        st.chat_message("user").write(q)
        res = InventoryAgent(AgentToolkit(S)).run(q, history=st.session_state.history[-8:])
        st.chat_message("assistant").write(res.text)
        st.caption("Tool: " + " → ".join(c["name"] for c in res.tool_calls))
        st.session_state.history += [{"role": "user", "content": q}, {"role": "assistant", "content": res.text}]


{"Tổng quan tồn kho": page_inventory, "Dự báo": page_forecast, "Đơn đặt hàng": page_orders, "Cấu hình": page_config,
 "Nhật ký agent": page_logs, "Đánh giá hệ thống": page_eval, "Chat thử": page_chat}[page]()
