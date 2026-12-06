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

st.set_page_config(page_title="Trợ lý tồn kho", page_icon="🛒", layout="wide")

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
    st.title("Đăng nhập cửa hàng")
    with st.form("login", clear_on_submit=True):
        username = st.text_input("Tài khoản")
        password = st.text_input("Mật khẩu", type="password")
        if st.form_submit_button("Đăng nhập"):
            identity = authenticate(username, password) if allow_attempt('login:' + username, 10) else None
            if identity:
                users = json.loads(os.getenv("AUTH_USERS", "{}"))
                st.session_state.login = {"name": username, "credential": users[username]["password_hash"],
                                          "created": time.time()}
                st.rerun()
            st.error("Tài khoản hoặc mật khẩu không đúng")
    st.stop()

S = svc()
st.sidebar.title("🛒 " + S.settings.store_name)
st.sidebar.caption(f"Dữ liệu đến {S.as_of}")
AI = ai_stack()
if AI.startswith("none"):
    st.sidebar.warning("Chưa cấu hình LLM: chat chưa dùng được, đơn hàng vẫn được tính bằng code.")
elif AI == "offline":
    st.sidebar.warning("Chế độ test offline theo luật, KHÔNG dùng LLM.")
else:
    st.sidebar.caption(f"AI: {AI}")
allowed_pages = [p for p in PAGES if (p not in ("Cấu hình", "Dữ liệu", "Vận hành", "Nhật ký agent") or identity.can("config"))
                 and (p != "Nhận hàng" or identity.can("receive"))
                 and (p != "Chat thử" or identity.can("chat"))]
page = st.sidebar.radio("Màn hình", allowed_pages)
user = identity.name
st.sidebar.caption(f"Người thao tác: {user} · {identity.role}")
if demo_identity():
    st.sidebar.warning("Dữ liệu demo; gửi đơn chỉ mô phỏng khi chưa có kênh thật.")
elif st.sidebar.button("Đăng xuất"):
    st.session_state.pop("login", None)
    S.close()
    st.rerun()


# ============================================================================ 1. tổng quan tồn kho
def page_inventory():
    st.header("Tổng quan tồn kho")
    inv = pd.DataFrame(S.inventory_status())
    if inv.empty:
        st.info("Chưa có hàng hóa. Quản lý cần nhập danh mục và CSV tồn kho/bán hàng tại Dữ liệu.")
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


def page_forecast():
    st.header("Dự báo nhu cầu")
    if S.products().empty:
        st.info("Chưa có danh mục để dự báo; hãy nhập dữ liệu trước")
        return
    prods = S.products()
    label = prods["sku_id"] + " – " + prods["name"]
    choice = st.selectbox("Mặt hàng", label)
    sku = choice.split(" – ")[0]
    revision = S.conn.execute("SELECT version FROM data_revisions WHERE name='forecast'").fetchone()[0]
    Y = weekly_history(DB_PATH, str(S.as_of), revision)
    hist = Y[sku].iloc[-52:].rename("y").reset_index()
    hist.columns = ["week", "value"]
    hist["series"] = "Lịch sử nhu cầu (đã hiệu chỉnh hết hàng)"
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
    if st.button("▶ Chạy quy trình đặt hàng tuần ngay", disabled=not identity.can("run")):
        from src.workflows import run_weekly

        with st.spinner("Đang dự báo và lập đơn…"):
            try:
                out = run_weekly(S, job_key="manual:" + uuid.uuid4().hex)
            except (GuardrailError, ValueError) as exc:
                st.error(str(exc))
                return
        st.success(out["message"])
        pos = S.list_pos()
    view = pos[pos["status"].isin(statuses)] if statuses else pos
    sup = S.suppliers().set_index("supplier_id")["name"]
    show = view.assign(ncc=view["supplier_id"].map(sup), trạng_thái=view["status"].map(STATUS_VI),
                       tổng=view["total_amount"].map(fmt_vnd))
    st.dataframe(show[["po_id", "ncc", "trạng_thái", "tổng", "expected_delivery", "approved_by", "approved_at",
                       "created_at"]], hide_index=True, use_container_width=True)
    blocked = S.blocked_lines()
    if blocked:
        with st.expander(f"⚠ {len(blocked)} mặt hàng cần đặt nhưng chưa có trong đơn, cần bạn quyết định"):
            st.dataframe(pd.DataFrame(blocked).assign(
                reasons=["; ".join(BLOCK_REASONS[x] for x in b["reasons"]) for b in blocked]),
                hide_index=True, use_container_width=True)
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
    editable = po["status"] in ("draft", "pending_approval") and identity.can("edit")
    if editable:
        with st.expander("✏️ Sửa số lượng"):
            names = {l["sku_id"]: l["name"] for l in po["lines"]}
            sku = st.selectbox("Dòng", list(names), format_func=lambda s: names[s])
            current = next(l for l in po["lines"] if l["sku_id"] == sku)
            packs = st.number_input("Số thùng", min_value=0.0, step=1.0,
                                    value=float(current["final_qty"] / current["pack_size"]),
                                    key=f"packs:{po_id}:{sku}:{po['version']}")
            if st.button("Lưu"):
                try:
                    r = S.update_po_line(po_id, sku, packs, "pack", actor=user)
                    st.session_state.flash = f"{r['name']}: {r['old_qty']:.0f} → {r['new_qty']:.0f}"
                    st.rerun()
                except GuardrailError as e:
                    st.error(str(e))
    c1, c2, c3 = st.columns(3)
    if c1.button("✅ Duyệt", disabled=not editable or not identity.can("approve")):
        try:
            S.approve(po_id, user, expected_version=int(po['version']))
            st.session_state.flash = "Đã duyệt; đơn chưa được gửi nhà cung cấp"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    if c2.button("❌ Từ chối", disabled=not identity.can("approve") or po["status"] in ("sent", "received", "cancelled")):
        try:
            S.reject(po_id, user)
            st.session_state.flash = "Đã từ chối"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    if c3.button("📤 Gửi NCC", disabled=po["status"] != "approved" or not identity.can("send")):
        try:
            from src.notify.channels import make_notifier
            result = S.send_po_to_supplier(po_id, make_notifier(S.settings), actor=user)
            st.session_state.flash = "Đã gửi đơn" if result["status"] == "sent" else "Đã xuất file; chưa gửi cho nhà cung cấp"
            st.rerun()
        except GuardrailError as e:
            st.error(str(e))
    st.subheader("Lịch sử duyệt")
    h = S.po_history(po_id)
    st.dataframe(pd.DataFrame({'Thời điểm': h['ts'], 'Thao tác': h['event'].map(EVENT_VI).fillna(h['event']),
                              'Người thực hiện': h['actor']}), hide_index=True, use_container_width=True)
    with st.expander('Chi tiết đối soát và số liệu trước/sau'):
        st.dataframe(h[['ts', 'detail_json']], hide_index=True, use_container_width=True)


def page_receipts():
    st.header("Nhận hàng")
    orders = S.list_pos("sent")
    if orders.empty:
        st.info("Chưa có đơn đang chờ nhận")
        return
    po_id = st.selectbox("Đơn đang giao", orders['po_id'])
    po = S.get_po(po_id)
    rows = [{"SKU": l['sku_id'], "Tên hàng": l['name'], "Đơn vị": l['unit'], "Đã đặt": l['final_qty'],
             "Đã nhận": float(l['received_qty']) if pd.notna(l['received_qty']) else 0, "Nhận lần này": 0.0}
            for l in po['lines']]
    st.caption("Nhập lượng nhận trong lần giao này. Dòng để 0 sẽ tiếp tục chờ giao.")
    with st.form(f"receive:{po_id}:{po['version']}"):
        edited = st.data_editor(pd.DataFrame(rows), hide_index=True, use_container_width=True,
                               disabled=["SKU", "Tên hàng", "Đơn vị", "Đã đặt", "Đã nhận"],
                               column_config={"Nhận lần này": st.column_config.NumberColumn(min_value=0)})
        if st.form_submit_button("Xác nhận nhập kho"):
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
                     ("backtest_tet_season.csv", "Mùa Tết (giai đoạn chọn mô hình, không độc lập)")]:
            d = _csv(n)
            if d is not None:
                st.write(f"**{t}**")
                st.dataframe(d.round(3), hide_index=True)
    with t2:
        sim = _csv("simulation_results.csv")
        if sim is not None:
            st.dataframe(sim.round(4), hide_index=True, use_container_width=True)
            for budget, g in sim.groupby(sim.get("weekly_budget", pd.Series(0.0, index=sim.index))):
                st.write("**Ngân sách/tuần:** " + (fmt_vnd(budget) if budget else "không giới hạn"))
                m = g.melt(id_vars="policy", value_vars=["fill_rate", "stockout_rate", "days_of_inventory"])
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
    if 'flash' in st.session_state:
        st.success(st.session_state.pop('flash'))
    {"Tổng quan tồn kho": page_inventory, "Dự báo": page_forecast, "Đơn đặt hàng": page_orders,
     "Nhận hàng": page_receipts, "Dữ liệu": page_data, "Vận hành": page_operations, "Cấu hình": page_config,
     "Nhật ký agent": page_logs, "Đánh giá hệ thống": page_eval, "Chat thử": page_chat}[page]()
finally:
    S.close()
