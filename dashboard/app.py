"""Dashboard Streamlit: tồn kho, dự báo, đơn hàng (duyệt / sửa), kết quả thực nghiệm, chat với agent.

Chạy: streamlit run dashboard/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agent.runner import InventoryAgent  # noqa: E402
from src.agent.tools import AgentToolkit  # noqa: E402
from src.config import get_settings  # noqa: E402
from src.service import GuardrailError, InventoryService, fmt_vnd  # noqa: E402
from src.workflows import run_weekly  # noqa: E402

st.set_page_config(page_title="Inventory AI Agent", layout="wide")
settings = get_settings()


@st.cache_resource
def get_service():
    return InventoryService(settings=settings)


svc = get_service()
st.title(f"🛒 {settings.store_name} – Trợ lý tồn kho")
st.caption(f"Dữ liệu đến ngày {svc.as_of}")

tab_inv, tab_fc, tab_po, tab_chat, tab_res = st.tabs(["Tồn kho", "Dự báo", "Đơn hàng", "Chat với trợ lý", "Thực nghiệm"])

with tab_inv:
    inv = pd.DataFrame(svc.inventory_status())
    risk = inv[inv["at_risk"]]
    c1, c2, c3 = st.columns(3)
    c1.metric("Số SKU", len(inv))
    c2.metric("SKU sắp hết", len(risk))
    c3.metric("Đơn chờ duyệt", len(svc.list_pos("pending_approval")))
    st.subheader("Hàng có nguy cơ hết trước khi hàng về")
    st.dataframe(risk.sort_values("days_of_cover"), use_container_width=True)
    st.subheader("Toàn bộ tồn kho")
    st.dataframe(inv, use_container_width=True)

with tab_fc:
    prods = svc.products()
    choice = st.selectbox("Chọn mặt hàng", prods["sku_id"] + " – " + prods["name"])
    sku = choice.split(" – ")[0]
    Y = svc.weekly_history()
    hist = Y[sku].iloc[-52:].rename("Bán thực tế (tuần)")
    fc = svc.forecasts()
    f = fc[fc["sku_id"] == sku].set_index(pd.to_datetime(fc[fc["sku_id"] == sku]["period_start"]))
    chart = pd.concat([hist, f[["yhat", "yhat_lower", "yhat_upper"]]], axis=1)
    st.line_chart(chart)
    if len(f):
        st.caption(f"Mô hình: {f['model_name'].iloc[0]}")

with tab_po:
    if st.button("▶ Chạy quy trình tuần ngay"):
        out = run_weekly(svc)
        st.success(out["message"])
    pos = svc.list_pos()
    pos = pos[pos["status"].isin(["draft", "pending_approval", "approved", "sent"])]
    for r in pos.itertuples():
        with st.expander(f"{r.po_id} · {r.supplier_id} · {fmt_vnd(r.total_amount)} · {r.status}"):
            po = svc.get_po(r.po_id)
            lines = pd.DataFrame(po["lines"])[["sku_id", "name", "suggested_qty", "final_qty", "pack_size", "unit_cost",
                                               "flags_json"]]
            st.dataframe(lines, use_container_width=True)
            c1, c2, c3 = st.columns(3)
            user = c1.text_input("Người duyệt", key=f"u{r.po_id}", value="quan_ly")
            if c2.button("✅ Duyệt", key=f"a{r.po_id}"):
                try:
                    svc.approve(r.po_id, user)
                    st.rerun()
                except GuardrailError as e:
                    st.error(str(e))
            if c3.button("📤 Gửi NCC", key=f"s{r.po_id}"):
                try:
                    st.info(svc.send_po_to_supplier(r.po_id))
                except GuardrailError as e:
                    st.error(str(e))

with tab_chat:
    if "history" not in st.session_state:
        st.session_state.history = []
    for role, text in st.session_state.history:
        st.chat_message(role).write(text)
    q = st.chat_input("Ví dụ: Mặt hàng nào sắp hết? / Vì sao đặt nhiều nước suối?")
    if q:
        st.chat_message("user").write(q)
        res = InventoryAgent(AgentToolkit(svc)).run(q)
        st.chat_message("assistant").write(res.text)
        st.session_state.history += [("user", q), ("assistant", res.text)]

with tab_res:
    res_dir = ROOT / "docs" / "report" / "results"
    if (res_dir / "REPORT.md").exists():
        st.markdown((res_dir / "REPORT.md").read_text(encoding="utf-8"))
        for img in sorted(res_dir.glob("*.png")):
            st.image(str(img), caption=img.name)
    else:
        st.info("Chưa có kết quả thực nghiệm. Chạy: python -m src.experiments.run_all")
