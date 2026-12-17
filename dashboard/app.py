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
import time
import uuid
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent.llm_clients import ai_stack  # noqa: E402
from src.config import get_settings  # noqa: E402
from src.po_builder.builder import BLOCK_REASONS  # noqa: E402
from src.service import GuardrailError, InventoryService, fmt_vnd, proposal_text  # noqa: E402
from src.auth import authenticate, demo_identity, session_valid, allow_attempt  # noqa: E402

from dashboard.presentation import (  # noqa: E402
    apply_style, banner, group_navigation, layout_anchor, login_intro, priority_summary,
    search_key, session_label, stock_distribution, store_label, workspace_context,
)

st.set_page_config(page_title="Trợ lý tồn kho", page_icon="📦", layout="wide")
apply_style()

DB_PATH = os.getenv("DB_PATH") or get_settings().db_path
RESULTS_DIR = Path(os.getenv("RESULTS_DIR") or get_settings().results_dir)
PAGES = ["Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Nhận hàng", "Dữ liệu", "Vận hành", "Cấu hình", "Nhật ký agent", "Đánh giá hệ thống", "Chat thử"]
STATUS_VI = {"draft": "Nháp", "pending_approval": "Chờ duyệt", "approved": "Đã duyệt", "sent": "Đã gửi NCC",
             "received": "Đã nhận", "cancelled": "Đã hủy"}
EVENT_VI = {'created': 'Tạo đơn', 'line_updated': 'Sửa số lượng', 'approval_requested': 'Yêu cầu duyệt',
            'approved': 'Đã duyệt', 'rejected': 'Từ chối', 'sent': 'Kênh gửi đã tiếp nhận',
            'exported': 'Xuất file, chưa gửi', 'received': 'Đã nhận đủ', 'partial_received': 'Nhận một phần',
            'dispatch_reconciled': 'Đối soát gửi', 'change_proposed': 'Soạn phiếu thay đổi', 'send_blocked': 'Chặn gửi'}


def get_service(db_path: str) -> InventoryService:
    return InventoryService(db_path, get_settings(db_path=db_path))


def svc() -> InventoryService:
    s = get_service(DB_PATH)
    s.apply_config()
    return s


identity = demo_identity() or session_valid(st.session_state.get("login", {}))
if identity is None:
    identity_intro, login_panel = st.columns([.95, 1.05], gap="large")
    with identity_intro:
        login_intro()
    with login_panel:
        banner("Trợ lý tồn kho", "Đăng nhập cửa hàng",
               "Đăng nhập bằng tài khoản nội bộ để mở các màn hình theo vai trò của bạn.")
        with st.form("inventory_signin_form", clear_on_submit=True):
            username = st.text_input("Tài khoản")
            password = st.text_input("Mật khẩu", type="password")
            if st.form_submit_button("Đăng nhập", type="primary", use_container_width=True):
                identity = authenticate(username, password) if allow_attempt('login:' + username, 10) else None
                if identity:
                    users = json.loads(os.getenv("AUTH_USERS", "{}"))
                    st.session_state.login = {"name": username, "credential": users[username]["password_hash"],
                                              "created": time.time()}
                    st.rerun()
                st.error("Tài khoản hoặc mật khẩu không đúng")
    st.stop()

S = svc()
store_label(S.settings.store_name)
allowed_pages = [p for p in PAGES if (p not in ("Cấu hình", "Dữ liệu", "Vận hành", "Nhật ký agent") or identity.can("config"))
                 and (p != "Nhận hàng" or identity.can("receive"))
                 and (p != "Chat thử" or identity.can("chat"))]
# A stored shortcut must never reopen a screen removed after a role change.
if st.session_state.get("inventory_screen", allowed_pages[0]) not in allowed_pages:
    st.session_state["inventory_screen"] = allowed_pages[0]
group_navigation(allowed_pages)
page = st.sidebar.radio("Màn hình", allowed_pages, key="inventory_screen")
user = identity.name
st.sidebar.divider()
role_name = {"manager": "Quản lý", "buyer": "Nhân viên mua hàng", "warehouse": "Thủ kho",
             "viewer": "Người xem"}.get(identity.role, identity.role)
session_label(user, role_name)
AI = ai_stack()
if AI.startswith("none"):
    st.sidebar.info("Chưa cấu hình LLM. Bạn vẫn có thể xem tồn kho và tính đơn bằng code.")
elif AI.startswith("offline"):
    st.sidebar.caption("AI: mô phỏng theo luật (offline), không sử dụng LLM.")
else:
    st.sidebar.text(f"AI: {AI}")
if demo_identity():
    st.sidebar.warning("Phiên demo. Gửi đơn chỉ mô phỏng khi chưa có kênh gửi thật.")
elif st.sidebar.button("Đăng xuất"):
    st.session_state.pop("login", None)
    S.close()
    st.rerun()


def _open_screen(target: str) -> None:
    # Shortcuts are read-only navigation and cannot select a page hidden from this role.
    if target in allowed_pages:
        st.session_state["inventory_screen"] = target


def _clear_stock_filters() -> None:
    for key, default in (("stock_query", ""), ("stock_categories", []), ("stock_levels", [])):
        st.session_state[key] = default


def _focus_stock_risk() -> None:
    # A navigation convenience only: re-use the existing classification and filter.
    _clear_stock_filters()
    st.session_state["stock_levels"] = ["🔴 Sắp hết"]


# ============================================================================ 1. tổng quan tồn kho
def page_inventory():
    banner("Trung tâm vận hành", "Tổng quan tồn kho",
           "Theo dõi nguy cơ hết hàng, kiểm tra đơn mua và tra cứu nhanh theo mã SKU.")
    inv = pd.DataFrame(S.inventory_status())
    if inv.empty:
        if identity.can("config"):
            st.info("Chưa có mặt hàng để hiển thị. Mở Dữ liệu để nhập danh mục và CSV tồn kho, bán hàng.")
            st.button("Mở Dữ liệu", on_click=_open_screen, args=("Dữ liệu",), key="stock_open_data")
        else:
            st.info("Chưa có mặt hàng để hiển thị. Hãy nhờ quản lý kiểm tra danh mục và dữ liệu nhập kho.")
        return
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
    labels = ("🔴 Sắp hết", "🟡 Cần theo dõi", "🟢 Đủ hàng", "⚪ Không bán")
    totals = inv["trạng thái"].value_counts()
    counts = [int(totals.get(label, 0)) for label in labels]
    pending_orders = len(S.list_pos("pending_approval"))
    st.subheader("Ưu tiên xử lý")
    risk, orders, forecast = st.columns(3)
    with risk:
        with st.container(border=True):
            priority_summary("risk", "Nguy cơ hết hàng", "Mức đủ bán ngắn hơn thời gian chờ giao.",
                             counts[0], "SKU sắp hết")
            st.button("Lọc hàng sắp hết", on_click=_focus_stock_risk, key="stock_focus_risk",
                      disabled=counts[0] == 0, type="primary", use_container_width=True)
    with orders:
        with st.container(border=True):
            priority_summary("orders", "Đơn mua chờ xử lý", "Đối chiếu các đề xuất trước khi gửi nhà cung cấp.",
                             pending_orders, "đơn chờ duyệt")
            st.button("Mở danh sách đơn đặt hàng", on_click=_open_screen,
                      args=("Đơn đặt hàng",), key="stock_open_orders", use_container_width=True)
    with forecast:
        with st.container(border=True):
            priority_summary("forecast", "Kế hoạch bổ sung", "Đối chiếu nhu cầu đã hiệu chỉnh và dự báo đã lưu.",
                             review, "ngày mỗi chu kỳ đặt")
            st.button("Xem dự báo nhu cầu", on_click=_open_screen,
                      args=("Dự báo",), key="stock_open_forecast", use_container_width=True)

    with st.container():
        st.subheader("Tình hình toàn cửa hàng")
        layout_anchor("overview")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Số SKU", len(inv), help="Số mã hàng đang hoạt động trong danh mục.")
        c2.metric("Sắp hết", counts[0], help="Số ngày đủ bán ngắn hơn thời gian chờ nhà cung cấp giao hàng.")
        c3.metric("Cần theo dõi", counts[1], help="Chưa sắp hết, nhưng có thể thiếu trước lần đặt kế tiếp.")
        c4.metric("Đơn chờ duyệt", pending_orders, help="Đếm đơn ở trạng thái chờ duyệt, không phải số dòng hàng.")
        stock_distribution(counts)

    with st.container(border=True):
        st.subheader("Tra cứu mặt hàng")
        st.caption("Bộ lọc chỉ áp dụng cho danh sách bên dưới. Các chỉ số phía trên luôn tính cho toàn cửa hàng.")
        f0, f1, f2 = st.columns([1.4, 1, 1])
        query = f0.text_input("Tìm mã hoặc tên hàng", key="stock_query", placeholder="Nhập mã SKU hoặc tên hàng…")
        cats = f1.multiselect("Nhóm hàng", sorted(inv["category"].dropna().unique()),
                              key="stock_categories", placeholder="Tất cả nhóm")
        levels = f2.multiselect("Trạng thái", [label for label in labels if label in totals.index],
                                key="stock_levels", placeholder="Tất cả trạng thái")
        view = inv
        if needle := search_key(query):
            skus = view["sku_id"].map(search_key)
            names = view["name"].map(search_key)
            view = view[skus.str.contains(needle, regex=False) | names.str.contains(needle, regex=False)]
        if cats:
            view = view[view["category"].isin(cats)]
        if levels:
            view = view[view["trạng thái"].isin(levels)]
        view = view.sort_values("days_of_cover", na_position="last")
        if query or cats or levels:
            st.button("Xóa bộ lọc", on_click=_clear_stock_filters, key="stock_reset")
        if view.empty:
            st.info("Không tìm thấy mặt hàng khớp với bộ lọc. Thử tên ngắn hơn hoặc xóa bộ lọc.")
        else:
            st.caption(f"Hiển thị {len(view)}/{len(inv)} SKU · Xếp theo số ngày đủ bán, ít nhất trước.")
            cols = ["trạng thái", "sku_id", "name", "category", "abc", "on_hand", "on_order", "avg_daily_sales_28d",
                    "days_of_cover", "lead_time_days"]
            st.dataframe(view[cols], use_container_width=True, hide_index=True, height=430,
                         column_config={"trạng thái": "Trạng thái", "sku_id": "Mã SKU", "name": "Tên hàng",
                                        "category": "Nhóm hàng", "abc": "Hạng ABC", "on_hand": "Tồn",
                                        "on_order": "Đang về", "avg_daily_sales_28d": "Bán TB/ngày (28 ngày)",
                                        "days_of_cover": "Số ngày đủ bán", "lead_time_days": "Thời gian giao (ngày)"})
        with st.expander("Cách đọc cảnh báo tồn kho"):
            st.markdown(
                f"**Sắp hết:** số ngày đủ bán ngắn hơn thời gian giao hàng. "
                f"**Cần theo dõi:** chưa sắp hết, nhưng số ngày đủ bán thấp hơn thời gian giao "
                f"cộng chu kỳ đặt ({review} ngày). **Đủ hàng:** đạt hoặc vượt ngưỡng này. "
                "**Không bán:** không tính được số ngày đủ bán vì mức bán trung bình trong 28 ngày bằng 0."
            )


# ============================================================================ 2. dự báo
@st.cache_data(show_spinner=False)
def weekly_history(db_path: str, as_of: str, revision: int) -> pd.DataFrame:
    service = get_service(db_path)
    try:
        return service.weekly_history()
    finally:
        service.close()


@st.cache_data(show_spinner=False)
def backtest_long(path: str) -> pd.DataFrame | None:
    p = Path(path)
    return pd.read_csv(p, parse_dates=["week", "origin_date"]) if p.exists() else None


def _workbench_style():
    css = Path(__file__).with_name("workbench.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def _order_flow(status):
    # Only fixed UI phrases enter HTML; customer/supplier data are rendered as plain text.
    steps = (("draft", "Lập đơn"), ("approved", "Duyệt đơn"), ("sent", "Gửi NCC"), ("received", "Nhận đủ"))
    if status == "cancelled":
        st.caption("Luồng xử lý đơn · Đã hủy. Xem lịch sử để biết các bước đã thực hiện.")
        return
    current = {"draft": 0, "pending_approval": 1, "approved": 2, "sent": 3, "received": 3}.get(status)
    if current is None:
        return
    items = []
    for i, (stage, label) in enumerate(steps):
        completed = i < current or status == "received"
        if status == "pending_approval" and stage == "approved":
            label = "Chờ duyệt"
        if status == "approved" and stage == "sent":
            label = "Chờ gửi"
        if status == "sent" and stage == "received":
            label = "Chờ nhận đủ"
        attr = ' aria-current="step"' if i == current else ""
        attr += " data-complete" if completed else ""
        display = f"✓ {label}" if completed else f"{i + 1:02d} {label}"
        items.append(f"<li{attr}>{display}</li>")
    st.caption("Luồng xử lý đơn")
    st.markdown('<ol class="inventory-flow" aria-label="Luồng xử lý đơn">' + "".join(items) + "</ol>",
                unsafe_allow_html=True)


def page_forecast():
    _workbench_style()
    st.header("Dự báo nhu cầu")
    st.caption("Chọn SKU, đọc tín hiệu nhu cầu và xem khoảng dao động trước khi quyết định bổ sung hàng.")
    prods = S.products()
    if prods.empty:
        st.info("Chưa có mặt hàng. Người quản lý có thể nhập danh mục ở màn hình Dữ liệu.")
        return
    label = prods["sku_id"] + " – " + prods["name"]
    choice = st.selectbox("Mặt hàng", label, help="Tìm theo mã SKU hoặc tên hàng trong danh mục.")
    product = prods.loc[label == choice].iloc[0]
    sku, unit = product["sku_id"], product["unit"]
    revision = S.conn.execute("SELECT version FROM data_revisions WHERE name='forecast'").fetchone()[0]
    Y = weekly_history(DB_PATH, str(S.as_of), revision)
    hist = Y[sku].iloc[-52:].rename("value").rename_axis("week").reset_index()
    fc = S.forecasts()
    f = fc[fc["sku_id"] == sku].sort_values("horizon").copy()
    with st.container(border=True):
        st.markdown('<div class="inventory-pane-label">Dữ liệu cửa hàng</div>', unsafe_allow_html=True)
        st.subheader("Nhu cầu theo tuần")
        unit = unit if pd.notna(unit) and unit else "đơn vị"
        st.caption(f"Dữ liệu đến {S.as_of} · Đơn vị: {unit}/tuần")
        if f.empty:
            message = "Chưa có dự báo đã lưu cho mặt hàng này. Biểu đồ chỉ hiển thị lịch sử nếu có."
            if identity.can("run"):
                message += " Chạy quy trình tuần tại Đơn đặt hàng để lập dự báo."
            st.info(message)
        chart_slot = st
        if not f.empty:
            layout_anchor("workbench")
            chart_slot, signals = st.columns([2.8, 1.25])
            with signals:
                first = f.iloc[0]
                st.write("**Kỳ dự báo đầu tiên**")
                st.caption(f"Tuần bắt đầu {first['period_start']} · Mô hình: {first['model_name']}")
                st.metric("Dự báo kỳ đầu", f"{first['yhat']:.1f}")
                st.metric("Khoảng 10–90%", f"{first['yhat_lower']:.1f} – {first['yhat_upper']:.1f}")
                st.metric("Số tuần dự báo", len(f))

        x = alt.X("week:T", title="Tuần bắt đầu", axis=alt.Axis(format="%m/%Y", tickCount=5, labelOverlap=True))
        y_title = f"Nhu cầu ({unit}/tuần)"
        y = alt.Y("value:Q", title=y_title, scale=alt.Scale(zero=True))
        t_week = alt.Tooltip("week:T", title="Tuần bắt đầu", format="%d/%m/%Y")
        history = alt.Chart(hist).mark_line(color="#275db4", strokeWidth=2.75, point={"size": 27, "filled": True, "color": "#275db4"}).encode(
            x=x, y=y, tooltip=[t_week, alt.Tooltip("value:Q", title=f"Lịch sử ({unit})", format=".1f")])
        layers = [history]
        if not f.empty:
            f["week"] = pd.to_datetime(f["period_start"])
            band = alt.Chart(f).mark_area(opacity=0.20, color="#cf8733").encode(
                x=x, y=alt.Y("yhat_lower:Q", title=y_title), y2="yhat_upper:Q")
            line = alt.Chart(f).mark_line(color="#ad6c22", strokeWidth=3, strokeDash=[7, 4],
                                          point={"size": 34, "filled": True, "color": "#ad6c22"}).encode(
                x=x, y=alt.Y("yhat:Q", title=y_title),
                tooltip=[t_week, alt.Tooltip("yhat:Q", title=f"Dự báo ({unit})", format=".1f"),
                         alt.Tooltip("yhat_lower:Q", title="Cận dưới", format=".1f"),
                         alt.Tooltip("yhat_upper:Q", title="Cận trên", format=".1f")])
            layers += [band, line]
        chart = alt.layer(*layers).properties(
            height=280, description="Nhu cầu theo tuần. Lịch sử là đường liền, dự báo là đường đứt."
        ).interactive()
        chart_slot.altair_chart(chart, use_container_width=True)
        legend = "Đường liền: lịch sử tối đa 52 tuần, có hiệu chỉnh khi hết hàng."
        if not f.empty:
            legend += " Đường đứt: dự báo điểm. Vùng tô: khoảng 10–90%, không phải lượng cần mua."
        chart_slot.caption(legend)
    if not f.empty:
        st.subheader("Bảng dự báo theo tuần")
        st.dataframe(f[["period_start", "yhat", "yhat_lower", "yhat_upper"]].round(1), hide_index=True,
                     use_container_width=True, column_config={"period_start": "Tuần bắt đầu", "yhat": f"Dự báo ({unit})",
                                                              "yhat_lower": "Cận dưới", "yhat_upper": "Cận trên"})
    with st.expander("Số liệu lịch sử theo tuần"):
        st.dataframe(hist, hide_index=True, use_container_width=True,
                     column_config={"week": "Tuần bắt đầu", "value": f"Nhu cầu đã hiệu chỉnh ({unit})"})
    bt = backtest_long(str(RESULTS_DIR / "backtest_long.csv.gz"))
    if bt is not None:
        b = bt[bt["sku_id"] == sku]
        with st.expander("Backtest trong bộ kết quả thực nghiệm"):
            st.markdown('<div class="inventory-pane-label" data-mode="archive">Tệp thực nghiệm</div>', unsafe_allow_html=True)
            st.caption("Nguồn: backtest_long.csv.gz. Biểu đồ riêng theo SKU trong tệp, không ghép với dữ liệu "
                       "cửa hàng. Các mốc có thể thuộc cả giai đoạn chọn mô hình và giai đoạn đánh giá.")
            models = sorted(b["model"].unique())
            if not models:
                st.info("Không tìm thấy mã hàng này trong bộ backtest.")
            else:
                sel = st.multiselect("So sánh dự báo backtest (quá khứ)", models)
                if sel:
                    b = b[b["model"].isin(sel) & (b["h"] <= 4)]
                    if b.empty:
                        st.info("Không có dự báo ở bốn bước đầu cho lựa chọn này.")
                    else:
                        st.altair_chart(alt.Chart(b).mark_line(point=True).encode(
                            x=x, y=alt.Y("yhat:Q", title="Nhu cầu / tuần trong bộ thực nghiệm"),
                            color=alt.Color("model:N", title="Mô hình"), detail="origin:N",
                            tooltip=[t_week, alt.Tooltip("origin_date:T", title="Mốc backtest", format="%d/%m/%Y"),
                                     alt.Tooltip("model:N", title="Mô hình"),
                                     alt.Tooltip("yhat:Q", title="Backtest", format=".1f")]),
                            use_container_width=True)
    sel_path = RESULTS_DIR / "backtest_overall.csv"
    if sel_path.is_file():
        with st.expander("Sai số backtest toàn bộ SKU"):
            st.caption("Nguồn: backtest_overall.csv. WAPE nhỏ hơn là tốt hơn; đây là kết quả toàn bộ SKU, không riêng mặt hàng trên.")
            st.dataframe(pd.read_csv(sel_path).sort_values("wape").round(3), hide_index=True, use_container_width=True)


# ============================================================================ 3. đơn đặt hàng
def page_orders():
    _workbench_style()
    st.header("Đơn đặt hàng")
    pos = S.list_pos()
    st.caption("Kiểm tra đề xuất theo nhà cung cấp, đối chiếu lý do mua rồi mới duyệt và gửi đơn.")
    with st.container(border=True):
        st.subheader("Hàng đợi bổ sung")
        st.caption("Ba nhóm dưới đây tính trên toàn cửa hàng. Bộ lọc chỉ áp dụng cho danh sách đơn.")
        if st.button("▶ Chạy quy trình đặt hàng tuần ngay", disabled=not identity.can("run"),
                     help="Lập dự báo và đề xuất để duyệt; chưa gửi đơn mua cho nhà cung cấp."):
            from src.workflows import run_weekly

            with st.spinner("Đang dự báo và lập đơn…"):
                try:
                    out = run_weekly(S, job_key="manual:" + uuid.uuid4().hex)
                except (GuardrailError, ValueError) as exc:
                    st.error(str(exc))
                    return
            st.success(out["message"])
            pos = S.list_pos()
        layout_anchor("workbench")
        a, b, c = st.columns(3)
        a.metric("Đơn chờ duyệt", int((pos["status"] == "pending_approval").sum()))
        b.metric("Đã duyệt, chưa gửi", int((pos["status"] == "approved").sum()))
        c.metric("Đã gửi, chờ nhận đủ", int((pos["status"] == "sent").sum()))
    st.subheader("Danh sách đơn")
    statuses = st.multiselect("Trạng thái", list(STATUS_VI), default=["pending_approval", "approved", "draft"],
                              format_func=STATUS_VI.get, placeholder="Không lọc theo trạng thái")
    view = pos[pos["status"].isin(statuses)] if statuses else pos
    sup = S.suppliers().set_index("supplier_id")["name"]
    if view.empty:
        if pos.empty:
            st.info("Chưa có đơn. Người có quyền có thể chạy quy trình tuần để lập đề xuất từ dữ liệu của cửa hàng.")
        else:
            st.info("Không có đơn khớp bộ lọc. Xóa lựa chọn Trạng thái để xem tất cả các đơn.")
    else:
        st.caption(f"Đang hiển thị {len(view)}/{len(pos)} đơn.")
        show = view.assign(ncc=view["supplier_id"].map(sup).fillna(view["supplier_id"]),
                           state=view["status"].map(STATUS_VI).fillna(view["status"]),
                           amount=view["total_amount"].map(fmt_vnd))
        st.dataframe(show[["po_id", "ncc", "state", "amount", "expected_delivery", "approved_by", "approved_at",
                           "created_at"]], hide_index=True, use_container_width=True, height=min(260, 38 * len(show) + 40),
                     column_config={"po_id": "Mã đơn", "ncc": "Nhà cung cấp", "state": "Trạng thái",
                                    "amount": "Giá trị đơn", "expected_delivery": "Dự kiến giao",
                                    "approved_by": "Người duyệt", "approved_at": "Duyệt lúc", "created_at": "Tạo lúc"})
    blocked = S.blocked_lines()
    if blocked:
        with st.expander(f"⚠ {len(blocked)} mặt hàng cần đặt nhưng chưa có trong đơn, cần bạn quyết định"):
            st.caption("Các dòng vướng giới hạn trong kế hoạch gần nhất, không chỉ của đơn đang chọn.")
            st.dataframe(pd.DataFrame(blocked).assign(
                reasons=["; ".join(BLOCK_REASONS.get(x, x) for x in b["reasons"]) for b in blocked]),
                hide_index=True, use_container_width=True,
                column_config={"sku_id": "SKU", "name": "Tên hàng", "reasons": "Lý do chưa đặt",
                               "q_raw": "Lượng cần (trước ràng buộc)", "on_hand": "Tồn kho", "on_order": "Đang về",
                               "pack_size": "Quy cách thùng", "shelf_life_days": "Hạn dùng (ngày)",
                               "forecast_daily": "Dự báo/ngày", "days_to_sell_one_pack": "Ngày bán hết một thùng"})
    if view.empty:
        return
    po_id = st.selectbox("Xem chi tiết đơn", view["po_id"])
    po = S.get_po(po_id)
    with st.container(border=True):
        st.subheader("Chi tiết đơn")
        st.text(f"{po_id}  ·  {sup.get(po['supplier_id'], po['supplier_id'])}")
        _order_flow(po["status"])
        layout_anchor("workbench")
        a, b, c = st.columns(3)
        a.metric("Trạng thái đơn", STATUS_VI.get(po["status"], po["status"]))
        b.metric("Giá trị đơn", fmt_vnd(po["total_amount"]))
        due = po["expected_delivery"]
        c.metric("Dự kiến giao", due if pd.notna(due) and due else "Chưa xác định")
    rows = []
    details = []
    flags_vi = {"below_moq": "Nhu cầu thấp so với mức mua tối thiểu", "shelf_life_cap": "Giới hạn hạn dùng",
                "shelf_life_vs_moq": "Hạn dùng xung đột mức mua tối thiểu", "capped_max_qty": "Chạm hạn mức số lượng",
                "reduced_by_budget": "Giảm theo ngân sách"}
    for line in po["lines"]:
        r = json.loads(line["reason_json"] or "{}")
        sku = line["sku_id"]
        flags = [flags_vi.get(x, x) for x in json.loads(line["flags_json"] or "[]")]
        rows.append({"SKU": sku, "Tên hàng": line["name"], "Đơn vị": line["unit"], "Đề xuất": line["suggested_qty"],
                     "Số lượng chốt": line["final_qty"], "Số thùng": line["final_qty"] / max(line["pack_size"], 1),
                     "Đơn giá (₫)": line["unit_cost"], "Lưu ý": "; ".join(flags)})
        details.append({"SKU": sku, "Đơn vị": line["unit"], "Dự báo/ngày": r.get("forecast_daily"),
                        "Nhu cầu trong kỳ bảo vệ": r.get("demand_lead_review"), "Tồn kho": r.get("on_hand"),
                        "Đang về": r.get("on_order"), "Thời gian giao (ngày)": r.get("lead_time_days"),
                        "Tồn an toàn": r.get("safety_stock"), "Mức mục tiêu (S)": r.get("order_up_to"),
                        "Vị thế tồn kho (IP)": r.get("inventory_position"), "Lượng cần trước ràng buộc": r.get("q_raw"),
                        "Mức mua tối thiểu": r.get("moq")})
    st.subheader("Dòng hàng cần kiểm tra")
    flagged = sum(bool(row["Lưu ý"]) for row in rows)
    st.caption(f"{len(rows)} dòng · {flagged} dòng có lưu ý. Đối chiếu cột Đề xuất và Số lượng chốt trước khi duyệt.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                 column_config={"Tên hàng": st.column_config.TextColumn(width="medium"),
                                "Số lượng chốt": st.column_config.NumberColumn(),
                                "Lưu ý": st.column_config.TextColumn(width="large")})
    with st.expander("Vì sao đề xuất số lượng này?"):
        st.write("Lượng cần trước ràng buộc dựa trên chênh lệch giữa mức tồn mục tiêu (S) và vị thế tồn kho (IP). "
                 "Mức mục tiêu gồm nhu cầu trong thời gian chờ giao và chu kỳ đặt hàng, cộng tồn an toàn. "
                 "Số lượng đề xuất còn phụ thuộc quy cách thùng, mức mua tối thiểu, hạn dùng, hạn mức và ngân sách.")
        st.dataframe(pd.DataFrame(details), hide_index=True, use_container_width=True)
    st.subheader("Xử lý đơn")
    st.caption({"draft": "Đơn nháp chưa được duyệt. Kiểm tra lượng chốt trước khi duyệt.",
                "pending_approval": "Kiểm tra lượng chốt và lý do mua. Duyệt đơn không đồng nghĩa với gửi nhà cung cấp.",
                "approved": "Đã duyệt. Xuất file đơn chưa phải là xác nhận nhà cung cấp đã nhận đơn.",
                "sent": "Đơn đã gửi; ghi nhận từng đợt giao ở màn hình Nhận hàng nếu bạn có quyền.",
                "received": "Đơn đã nhận đủ; xem lịch sử bên dưới.",
                "cancelled": "Đơn đã hủy; xem lịch sử bên dưới."}.get(po["status"], po["status"]))
    editable = po["status"] in ("draft", "pending_approval") and identity.can("edit")
    if not any(identity.can(perm) for perm in ("edit", "approve", "send")):
        st.info("Vai trò hiện tại chỉ được xem đơn. Không thể sửa, duyệt hay gửi tại màn hình này.")
    if editable and po["lines"]:
        with st.expander("✏️ Sửa số lượng"):
            names = {l["sku_id"]: l["name"] for l in po["lines"]}
            sku = st.selectbox("Dòng", list(names), format_func=lambda s: names[s])
            current = next(l for l in po["lines"] if l["sku_id"] == sku)
            packs = st.number_input("Số thùng", min_value=0.0, step=1.0,
                                    value=float(current["final_qty"] / current["pack_size"]),
                                    key=f"packs:{po_id}:{sku}:{po['version']}")
            st.caption(f"1 thùng = {current['pack_size']} {current['unit'] or 'đơn vị'}.")
            if st.button("Lưu"):
                try:
                    r = S.update_po_line(po_id, sku, packs, "pack", actor=user)
                    st.session_state.flash = f"{r['name']}: {r['old_qty']:.0f} → {r['new_qty']:.0f}"
                    st.rerun()
                except GuardrailError as e:
                    st.error(str(e))
    c1, c2, c3 = st.columns(3)
    if c1.button("✅ Duyệt", type="primary", use_container_width=True,
                 disabled=not editable or not identity.can("approve"), help="Duyệt nội bộ; chưa gửi nhà cung cấp."):
        try:
            S.approve(po_id, user, expected_version=int(po['version']))
            st.session_state.flash = "Đã duyệt; đơn chưa được gửi nhà cung cấp"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    if c2.button("❌ Từ chối", use_container_width=True,
                 disabled=not identity.can("approve") or po["status"] in ("sent", "received", "cancelled")):
        try:
            S.reject(po_id, user)
            st.session_state.flash = "Đã từ chối"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    if c3.button("📤 Gửi NCC", type="primary" if po["status"] == "approved" else "secondary",
                 use_container_width=True, disabled=po["status"] != "approved" or not identity.can("send")):
        try:
            from src.notify.channels import make_notifier
            result = S.send_po_to_supplier(po_id, make_notifier(S.settings), actor=user)
            st.session_state.flash = "Đã gửi đơn" if result["status"] == "sent" else "Đã xuất file; chưa gửi cho nhà cung cấp"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    if po["status"] == "sent" and identity.can("receive"):
        st.button("Mở màn hình Nhận hàng", on_click=_open_screen, args=("Nhận hàng",), key="order_open_receipts")
    st.subheader("Lịch sử duyệt")
    h = S.po_history(po_id)
    st.dataframe(pd.DataFrame({'Thời điểm': h['ts'], 'Thao tác': h['event'].map(EVENT_VI).fillna(h['event']),
                              'Người thực hiện': h['actor']}), hide_index=True, use_container_width=True)
    with st.expander('Chi tiết đối soát và số liệu trước/sau'):
        st.dataframe(h[['ts', 'detail_json']], hide_index=True, use_container_width=True)


def page_receipts():
    _workbench_style()
    st.header("Nhận hàng")
    st.caption("Đối chiếu lượng đã đặt và lượng đã nhận trước khi ghi nhận một đợt giao.")
    orders = S.list_pos("sent")
    if orders.empty:
        st.info("Không có đơn đã gửi đang chờ nhận. Đơn chỉ mới duyệt hoặc xuất file chưa xuất hiện ở đây.")
        return
    po_id = st.selectbox("Đơn đang giao", orders['po_id'])
    po = S.get_po(po_id)
    rows = [{"SKU": l['sku_id'], "Tên hàng": l['name'], "Đơn vị": l['unit'], "Đã đặt": l['final_qty'],
             "Đã nhận": float(l['received_qty']) if pd.notna(l['received_qty']) else 0, "Nhận lần này": 0.0}
            for l in po['lines']]
    for row in rows:
        row["Còn phải nhận"] = max(0.0, row["Đã đặt"] - row["Đã nhận"])
    with st.container(border=True):
        st.subheader("Tiến độ nhận hàng")
        st.text(f"Mã đơn: {po_id}")
        due = po["expected_delivery"]
        st.caption(f"Ngày dự kiến giao: {due}" if pd.notna(due) and due else "Chưa có ngày giao dự kiến.")
        open_lines = sum(row["Còn phải nhận"] > 0 for row in rows)
        delivered_lines = len(rows) - open_lines
        a, b = st.columns(2)
        a.metric("Dòng đã nhận đủ", f"{delivered_lines} / {len(rows)}")
        b.metric("Dòng còn chờ", open_lines)
        if rows:
            st.progress(delivered_lines / len(rows), text="Tiến độ theo số dòng, không cộng chung các đơn vị.")
    st.subheader("Phiếu nhận theo đợt")
    st.caption("Chỉ nhập số lượng thực nhận trong đợt này, theo đơn vị của từng mặt hàng. "
               "Dòng để 0 không thay đổi; phần còn thiếu tiếp tục chờ giao.")
    with st.form(f"receive:{po_id}:{po['version']}"):
        edited = st.data_editor(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                               disabled=["SKU", "Tên hàng", "Đơn vị", "Đã đặt", "Đã nhận", "Còn phải nhận"],
                               column_order=["SKU", "Tên hàng", "Đơn vị", "Đã đặt", "Đã nhận", "Còn phải nhận", "Nhận lần này"],
                               column_config={"Nhận lần này": st.column_config.NumberColumn(min_value=0)})
        if st.form_submit_button("Xác nhận nhập kho", type="primary", use_container_width=True):
            token = st.session_state.setdefault(f"receipt:{po_id}:{po['version']}", "RC-" + uuid.uuid4().hex)
            try:
                values = {r['SKU']: float(r['Nhận lần này']) for r in edited.to_dict('records')}
                result = S.record_receipt(po_id, values, actor=user, receipt_id=token)
                st.session_state.flash = "Đã nhận đủ đơn" if result['status'] == 'received' else "Đã nhập kho; phần thiếu tiếp tục chờ giao"
                st.rerun()
            except GuardrailError as exc:
                st.error(str(exc))


def page_data():
    from src.etl.connectors import ConnectorError, import_rows, validate_rows
    st.header("Nhập CSV")
    table = st.selectbox("Loại dữ liệu", ['sales', 'inventory_snapshots', 'products', 'suppliers', 'supplier_products'])
    st.caption("sales cần id giao dịch ổn định, sku_id, sold_at, qty, unit_price. Tồn kho cần sku_id, snapshot_date, on_hand; on_order do PO quản lý.")
    upload = st.file_uploader("Chọn CSV UTF-8 (tối đa 10 MB)", type=['csv'])
    if upload is None:
        return
    if upload.size > 10 * 1024 * 1024:
        st.error("File vượt giới hạn 10 MB")
        return
    try:
        frame = pd.read_csv(upload, dtype={'id': str, 'sku_id': str, 'supplier_id': str})
        st.write(f"{len(frame)} dòng; xem trước tối đa 30 dòng")
        st.dataframe(frame.head(30), hide_index=True, use_container_width=True)
        confirm = st.checkbox("Tôi đã kiểm tra nguồn và nội dung; cập nhật theo khóa, không xóa dữ liệu khác")
        if st.button("Kiểm tra và nhập", disabled=not confirm):
            if table in ('sales', 'inventory_snapshots'):
                validate_rows(S.conn, {table: frame})
                count = import_rows(S.conn, {table: frame})
                S.log('manual', 'csv_import', None, {'table': table, 'rows': count}, user_action=user)
            else:
                count = S.update_master_data(table, frame, user, create=True)
            st.success(f"Đã cập nhật {count} dòng")
    except (ValueError, ConnectorError, GuardrailError) as exc:
        st.error(str(exc))


def page_operations():
    st.header("Vận hành và đối soát")
    st.subheader("Các lần chạy")
    st.dataframe(S.q("SELECT job_key,status,started_at,finished_at,error FROM jobs ORDER BY started_at DESC LIMIT 100"), hide_index=True)
    st.subheader("Đồng bộ dữ liệu")
    st.dataframe(S.q("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 100"), hide_index=True)
    st.subheader("Xử lý Telegram")
    st.dataframe(S.q("SELECT * FROM telegram_updates ORDER BY update_id DESC LIMIT 100"), hide_index=True)
    st.subheader("Gửi đơn")
    dispatches = S.q("SELECT po_id,status,channel,updated_at,provider_id,error FROM dispatches ORDER BY updated_at DESC LIMIT 100")
    st.dataframe(dispatches, hide_index=True)
    pending = dispatches[dispatches['status'].isin(['exported', 'sending', 'unknown'])]
    if not pending.empty:
        with st.form('reconcile'):
            po_id = st.selectbox("Đơn cần đối soát", pending['po_id'])
            delivered = st.radio("Kết quả đã kiểm tra với NCC", ['Chưa nhận được đơn', 'Đã nhận được đơn'])
            evidence = st.text_input("Bằng chứng hoặc ghi chú liên hệ NCC")
            if st.form_submit_button("Lưu kết quả đối soát"):
                try:
                    S.reconcile_dispatch(po_id, delivered == 'Đã nhận được đơn', user, evidence)
                    st.session_state.flash = "Đã đối soát; vui lòng xem trạng thái đơn mới"
                    st.rerun()
                except GuardrailError as exc:
                    st.error(str(exc))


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
    st.caption("Các bảng dưới đây đọc từ bộ kết quả thực nghiệm, không phải số liệu vận hành trực tiếp. "
               "Chỉ so sánh kết quả có cùng tập dữ liệu, thời kỳ và điều kiện chạy.")
    st.text(f"Thư mục kết quả: {RESULTS_DIR.name or RESULTS_DIR}")
    forecast_files = [("backtest_overall.csv", "Tất cả SKU"), ("backtest_by_abc.csv", "Theo nhóm ABC"),
                      ("backtest_by_class.csv", "Theo kiểu nhu cầu"),
                      ("backtest_tet_season.csv", "Mùa Tết · giai đoạn chọn mô hình, không độc lập")]
    agent_groups = [("eval_metrics_", "Chỉ số tổng hợp"), ("eval_by_category_", "Theo nhóm nhiệm vụ"),
                    ("eval_episodes_", "Chi tiết từng nhiệm vụ")]
    agent_files = [(p, prefix, label) for prefix, label in agent_groups
                   for p in sorted(RESULTS_DIR.glob(prefix + "*.csv"))]
    scenario_files = sorted(RESULTS_DIR.glob("agent_scenarios_*.csv"))
    images = sorted(RESULTS_DIR.glob("*.png"))
    has_forecast = any((RESULTS_DIR / name).is_file() for name, _ in forecast_files)
    has_sim = (RESULTS_DIR / "simulation_results.csv").is_file()
    if not any((has_forecast, has_sim, agent_files, scenario_files, images)):
        st.info("Chưa có kết quả để hiển thị. Trỏ RESULTS_DIR đến thư mục chứa các tệp của lần chạy "
                "(ví dụ backtest_overall.csv hoặc simulation_results.csv), rồi khởi động lại dashboard. "
                "Cách tạo và đối chiếu bộ kết quả: docs/REPRODUCIBILITY.md.")
        return

    t1, t2, t3, t4 = st.tabs(["Dự báo", "Mô phỏng tồn kho", "Metric agent", "Kịch bản agent"])
    with t1:
        st.subheader("Sai số dự báo")
        st.caption("WAPE = tổng sai số tuyệt đối / tổng nhu cầu thực; thấp hơn là tốt hơn. "
                   "Biểu đồ hiển thị %, bảng giữ nguyên tỷ số trong tệp (0,25 tương ứng 25%).")
        if not has_forecast:
            st.info("Bộ kết quả này chưa có bảng backtest.")
        for name, title in forecast_files:
            frame = _csv(name)
            if frame is None:
                continue
            st.write(f"**{title}**")
            st.caption(f"Nguồn: {name}")
            if name == "backtest_overall.csv" and {"wape", "model"}.issubset(frame):
                frame = frame.sort_values("wape")
                st.altair_chart(alt.Chart(frame).mark_bar().encode(
                    x=alt.X("wape:Q", title="WAPE", axis=alt.Axis(format=".0%")),
                    y=alt.Y("model:N", sort="x", title="Mô hình"),
                    color=alt.condition(alt.datum.model == "selected_per_class",
                                        alt.value("#247a75"), alt.value("#77869c")),
                    tooltip=[alt.Tooltip("model:N", title="Mô hình"), alt.Tooltip("wape:Q", title="WAPE", format=".1%")]),
                    use_container_width=True)
            st.dataframe(frame.round(3), hide_index=True, use_container_width=True)
    with t2:
        st.subheader("Kết quả theo chính sách đặt hàng")
        sim = _csv("simulation_results.csv")
        if sim is None:
            st.info("Chưa có simulation_results.csv trong bộ kết quả này.")
        else:
            st.caption("Nguồn: simulation_results.csv. Lọc cùng mức ngân sách trước khi so sánh chính sách. "
                       "Bảng giữ nguyên đơn vị gốc của tệp.")
            if "weekly_budget" in sim and not sim.empty:
                choices = sorted(sim["weekly_budget"].dropna().unique())
                if choices:
                    budget = st.selectbox("Ngân sách mô phỏng mỗi tuần", choices,
                                          format_func=lambda n: fmt_vnd(n) if n else "Không giới hạn")
                    sim = sim[sim["weekly_budget"] == budget]
            rates = {"fill_rate": "Nhu cầu được đáp ứng", "stockout_rate": "Ngày–SKU thiếu hàng khi có nhu cầu"}
            if {"policy", *rates}.issubset(sim):
                rates_long = sim.melt(id_vars="policy", value_vars=list(rates), var_name="metric", value_name="value")
                rates_long["metric"] = rates_long["metric"].map(rates)
                st.altair_chart(alt.Chart(rates_long).mark_point(filled=True, size=100).encode(
                    x=alt.X("value:Q", title="Tỷ lệ", axis=alt.Axis(format=".0%"), scale=alt.Scale(domain=[0, 1])),
                    y=alt.Y("policy:N", title="Chính sách"),
                    color=alt.Color("metric:N", title=None, legend=alt.Legend(orient="bottom")),
                    shape=alt.Shape("metric:N", title=None, legend=alt.Legend(orient="bottom")),
                    tooltip=[alt.Tooltip("policy:N", title="Chính sách"), alt.Tooltip("metric:N", title="Chỉ số"),
                             alt.Tooltip("value:Q", title="Tỷ lệ", format=".1%")]), use_container_width=True)
            if {"policy", "days_of_inventory"}.issubset(sim):
                st.altair_chart(alt.Chart(sim).mark_bar(color="#247a75").encode(
                    x=alt.X("days_of_inventory:Q", title="Số ngày tồn kho"),
                    y=alt.Y("policy:N", title="Chính sách"),
                    tooltip=[alt.Tooltip("policy:N", title="Chính sách"),
                             alt.Tooltip("days_of_inventory:Q", title="Số ngày", format=".1f")]), use_container_width=True)
            st.dataframe(sim.round(4), hide_index=True, use_container_width=True)
    with t3:
        st.subheader("Đánh giá nhiệm vụ của agent")
        st.caption("Các tệp có hậu tố offline dùng bộ giả lập theo luật, không đo chất lượng LLM thật. "
                   "Tỷ lệ trong bảng là số từ 0 đến 1; độ trễ có hậu tố _s tính bằng giây.")
        if not agent_files:
            st.info("Chưa có tệp chỉ số, nhóm nhiệm vụ hoặc lượt đánh giá của agent.")
        for name, prefix, label in agent_files:
            mode = name.stem[len(prefix):]
            with st.expander(f"{label} · {mode}", expanded=(prefix == "eval_metrics_")):
                st.caption(f"Nguồn: {name.name}")
                st.dataframe(pd.read_csv(name), hide_index=True, use_container_width=True)
    with t4:
        st.subheader("Kiểm tra theo kịch bản")
        st.caption("Mỗi dòng là một kịch bản của bộ đánh giá; kết quả trong bộ test không đảm bảo cho mọi tình huống.")
        if not scenario_files:
            st.info("Chưa có tệp agent_scenarios_*.csv trong bộ kết quả này.")
        for path in scenario_files:
            st.caption(f"Nguồn: {path.name}")
            st.dataframe(pd.read_csv(path), hide_index=True, use_container_width=True)
    if images:
        with st.expander("Biểu đồ xuất từ lần chạy"):
            for img in images:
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
    pending = S.pending_actions()
    if pending:
        st.subheader("Phiếu chờ xác nhận")
    for p in pending:
        pid = p["proposal_id"]
        with st.container(border=True):
            st.write(f"📝 Phiếu {pid} – chưa thực hiện")
            st.text(proposal_text(p))  # st.text: tên hàng không được hiểu là Markdown
            for w in p["warnings"]:
                st.warning(w)
            c1, c2 = st.columns(2)
            required = {"record_receipt": "receive", "send_po_to_supplier": "send", "update_po_line": "edit"}[p["tool"]]
            confirm = c1.button("✅ Xác nhận", key=f"confirm_{pid}", disabled=not identity.can(required))
            if c2.button("❌ Hủy phiếu", key=f"cancel_{pid}", disabled=not identity.can(required)) or confirm:
                try:
                    if confirm:
                        S.confirm_action(pid, user)
                        result = f"✅ Đã thực hiện phiếu {pid}."
                    else:
                        S.cancel_action(pid, user)
                        result = f"❌ Đã hủy phiếu {pid}, dữ liệu không đổi."
                except Exception as e:
                    result = f"⚠ Không thực hiện được phiếu {pid}: {e}"
                st.session_state.history += [
                    {"role": "user", "content": f"(Bấm {'Xác nhận' if confirm else 'Hủy'} phiếu {pid})"},
                    {"role": "assistant", "content": result}]
                st.rerun()


try:
    workspace_context(page, f"{S.as_of:%d/%m/%Y}", S.settings.app_mode == "demo")
    if 'flash' in st.session_state:
        st.success(st.session_state.pop('flash'))
    {"Tổng quan tồn kho": page_inventory, "Dự báo": page_forecast, "Đơn đặt hàng": page_orders,
     "Nhận hàng": page_receipts, "Dữ liệu": page_data, "Vận hành": page_operations, "Cấu hình": page_config,
     "Nhật ký agent": page_logs, "Đánh giá hệ thống": page_eval, "Chat thử": page_chat}[page]()
finally:
    S.close()
