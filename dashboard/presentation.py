"""Presentation helpers for the operations dashboard; do not access services or session state."""
from __future__ import annotations

import unicodedata
from html import escape

import streamlit as st


_NAV_GROUPS = (
    ("Kho & mua hàng", ("Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Nhận hàng")),
    ("Quản trị", ("Dữ liệu", "Vận hành", "Cấu hình", "Nhật ký agent")),
    ("Phân tích & trợ lý", ("Đánh giá hệ thống", "Chat thử")),
)

_STYLE = """
<style>
:root { --inv-ink:#14243a; --inv-navy:#17345a; --inv-blue:#275db4;
  --inv-rule:rgba(112,127,147,.38); --inv-soft:rgba(88,126,186,.08); }
[data-testid="stMainBlockContainer"] {
  padding-top:4.3rem; padding-bottom:3rem;
  max-width:min(119rem,100%);
}
[data-testid="stSidebarContent"] { border-inline-end:1px solid var(--inv-rule); }
[data-testid="stSidebarUserContent"] { padding-top:.75rem; }
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap:.75rem; }
.inv-rail { background:linear-gradient(120deg,#14243a,#1a3b62); color:#f6fbff; padding:.88rem;
  display:flex; gap:.7rem; align-items:center; border-radius:.74rem; }
.inv-mark { display:grid; place-items:center; flex:none; width:2rem; height:2rem;
  color:#112941; background:#9cddd9; border-radius:.52rem; font-weight:800; font-size:.95rem; }
.inv-rail .inv-system { color:#fff; font-weight:760; font-size:1rem; line-height:1.2; margin:0; }
.inv-rail .inv-store { color:#c7d8ec; font-size:.76rem; line-height:1.35; margin:.16rem 0 0;
  overflow-wrap:anywhere; }
.inv-shellbar { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between;
  gap:.4rem 1rem; padding:.15rem 0 .65rem; border-bottom:1px solid var(--inv-rule); }
.inv-trail { display:flex; align-items:center; flex-wrap:wrap; gap:.42rem; font-size:.82rem; }
.inv-trail b { font-weight:720; }
.inv-trail span { font-size:.77rem; }
.inv-mode-list { display:flex; flex-wrap:wrap; gap:.36rem; }
.inv-tag { border:1px solid var(--inv-rule); border-radius:2rem; padding:.26rem .57rem;
  background:var(--inv-soft); font-size:.74rem; font-weight:670; overflow-wrap:anywhere; }
.inv-tag--demo { background:#f9e8cc; color:#5b3812; border-color:#cda66f; }
.inv-banner { padding:.14rem 0 .45rem; min-width:0; }
.inv-banner .inv-eyebrow, .inv-login-aside .inv-eyebrow { font-size:.7rem; font-weight:760;
  letter-spacing:.105em; text-transform:uppercase; margin:0; }
.inv-banner .inv-title { padding:0; margin:.22rem 0 .45rem;
  font-size:clamp(1.83rem,3vw,2.72rem); line-height:1.14; font-weight:770; letter-spacing:-.025em; }
.inv-banner .inv-description { font-size:.95rem; max-width:57rem; margin:0; }
.inv-login-aside { padding:clamp(1rem,3vw,2.2rem); border-radius:.9rem;
  background:linear-gradient(127deg,#14243a,#1b416b); color:#f3f8fd; }
.inv-login-aside .inv-eyebrow { color:#a9dedd; }
.inv-login-aside h2 { color:#fff; font-size:clamp(1.5rem,3vw,2.45rem); line-height:1.2; padding:0; margin:.6rem 0; }
.inv-login-aside p { color:#dce7f5; }
.inv-login-steps { list-style:none; padding:0; margin:1.1rem 0 0; }
.inv-login-steps li { padding:.6rem .3rem; border-top:1px solid #496681; font-size:.87rem; }
.inv-session-label { margin:0; font-size:.73rem; font-weight:750; letter-spacing:.08em; text-transform:uppercase; }
.inv-session-name { margin:0; font-size:.91rem; overflow-wrap:anywhere; }
.st-key-inventory_screen [role="radiogroup"] { gap:.12rem; }
.st-key-inventory_screen [role="radiogroup"] > div { width:100%; }
.st-key-inventory_screen [role="radiogroup"] label { position:relative; box-sizing:border-box;
  min-height:2.1rem; width:100%; border-radius:.48rem; padding:.23rem .48rem; margin:0;
  border:1px solid transparent; }
.st-key-inventory_screen [role="radiogroup"] label:has(input:checked) {
  background:var(--inv-soft); border-color:var(--inv-rule); font-weight:720;
}
.st-key-inventory_screen [role="radiogroup"] label:hover { background:var(--inv-soft); }
.st-key-inventory_screen [role="radiogroup"] label:has(input:focus-visible) {
  outline:2px solid #6595df; outline-offset:2px;
}
.inv-priority-label { margin:0; font-size:.77rem; font-weight:720; letter-spacing:.04em; }
div[class^="inv-priority--"] p.inv-priority-number { margin:.15rem 0 .2rem; font-size:1.48rem; line-height:1.2; font-weight:790; }
div[class^="inv-priority--"] .inv-priority-number span { font-size:.81rem; font-weight:620; padding-inline-start:.3rem; }
div[class^="inv-priority--"] p.inv-priority-copy { margin:0 0 .38rem; font-size:.81rem; line-height:1.38; }
.inv-priority--risk { border-inline-start:3px solid #bd6336; padding-inline-start:.63rem; }
.inv-priority--orders { border-inline-start:3px solid #4d79b9; padding-inline-start:.63rem; }
.inv-priority--forecast { border-inline-start:3px solid #3b9499; padding-inline-start:.63rem; }
.inv-distribution { margin:.05rem 0 .2rem; }
.inv-track { display:flex; height:.58rem; border-radius:1rem; overflow:hidden; }
.inv-legend { display:flex; flex-wrap:wrap; gap:.25rem 1.15rem; font-size:.8rem; margin-top:.36rem; }
.inv-legend span { display:inline-flex; gap:.34rem; align-items:center; }
.inv-dot { display:inline-block; width:.59rem; height:.59rem; border-radius:.14rem; }
.inv-risk { background:#bb503c; } .inv-watch { background:#b47a19; }
.inv-ok { background:#1d827c; } .inv-quiet { background:#7c899c; }
button[data-testid="stBaseButton-primary"]:not(:disabled) {
  color:#fff; background:#275db4; border-color:#275db4;
}
button[data-testid="stBaseButton-primary"]:hover:not(:disabled) {
  color:#fff; background:#1d4689; border-color:#1d4689;
}
button[data-testid="stBaseButton-primary"]:focus-visible { outline:2px solid #6595df; outline-offset:3px; }
.element-container:has(.inv-grid-anchor) { display:none; }
[data-testid="stMetric"] { border:1px solid var(--inv-rule);
  border-radius:.62rem; padding:.56rem .78rem; height:100%; }
:is(.element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stHorizontalBlock"],
    .element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"]) [data-testid="stMetricValue"] { font-size:1.42rem; }
@media (max-width:43rem) {
  [data-testid="stMainBlockContainer"] { padding-top:3.23rem; }
  .inv-banner { padding-bottom:.15rem; }
  /* The status and primary numeric detail remain visible; copy repeats what the task screen explains. */
  div[class^="inv-priority--"] p.inv-priority-copy { display:none; }
  div[class^="inv-priority--"] p.inv-priority-number { margin:.1rem 0; }
  [data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .inv-priority-number) {
    padding:.58rem .7rem; gap:.35rem;
  }
  :is(.st-key-stock_focus_risk,.st-key-stock_open_orders,.st-key-stock_open_forecast) button {
    min-height:44px; line-height:1.1;
  }
  .inv-legend { gap:.2rem .7rem; }
  .st-key-inventory_screen [role="radiogroup"] label { min-height:2.55rem; }
  :is(.element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stHorizontalBlock"],
    .element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"]) {
    display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.5rem;
  }
  :is(.element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stHorizontalBlock"],
    .element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"]) > :is([data-testid="stColumn"], [data-testid="column"]) { width:auto; min-width:0; }
  :is(.element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stHorizontalBlock"],
    .element-container:has(.inv-grid-anchor[data-grid="overview"]) + [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"]) [data-testid="stMetric"] { padding:.42rem .55rem; }
}
@media (forced-colors:active) {
  .inv-rail, .inv-login-aside, .inv-tag, .inv-track { border:1px solid CanvasText; }
}
</style>
"""


def apply_style() -> None:
    st.markdown(_STYLE, unsafe_allow_html=True)


def layout_anchor(group: str) -> None:
    """Identify the next column row without relying on keyed containers (Streamlit 1.35)."""
    st.markdown(f'<span class="inv-grid-anchor" data-grid="{escape(group)}" aria-hidden="true"></span>',
                unsafe_allow_html=True)


def banner(eyebrow: str, title: str, description: str) -> None:
    st.markdown(
        f'<header class="inv-banner"><p class="inv-eyebrow">{escape(eyebrow)}</p>'
        f'<h1 class="inv-title">{escape(title)}</h1><p class="inv-description">{escape(description)}</p></header>',
        unsafe_allow_html=True,
    )


def login_intro() -> None:
    st.markdown(
        '<section class="inv-login-aside"><p class="inv-eyebrow">Inventory Ops</p>'
        '<h2>Trung tâm vận hành cửa hàng</h2>'
        '<p>Theo dõi hàng có nguy cơ thiếu và xử lý đơn mua trong một nơi.</p>'
        '<ul class="inv-login-steps"><li>Tồn kho &amp; dự báo nhu cầu</li>'
        '<li>Đề xuất mua &amp; duyệt đơn</li><li>Đối chiếu hàng về theo đợt</li></ul></section>',
        unsafe_allow_html=True,
    )


def store_label(name: str) -> None:
    st.sidebar.markdown(
        '<div class="inv-rail"><span class="inv-mark" aria-hidden="true">IO</span>'
        '<div><p class="inv-system">Inventory Ops</p>'
        f'<p class="inv-store">{escape(name)}</p></div></div>', unsafe_allow_html=True,
    )


def group_navigation(allowed_pages: list[str]) -> None:
    """Add visual group captions without replacing native radio labels or keyboard behavior."""
    starts = []
    for group, pages in _NAV_GROUPS:
        first = next((i for i, page in enumerate(allowed_pages, start=1) if page in pages), None)
        if first is not None:
            starts.append((first, group))
    root = '.st-key-inventory_screen [role="radiogroup"]'
    rules = []
    for i, group in starts:
        # Streamlit 1.68 wraps each label; earlier versions could use immediate labels.
        current = f'{root} > div:nth-child({i}) > label'
        legacy = f'{root} > label:nth-of-type({i})'
        rules.append(f'{current},{legacy}{{margin-top:1.17rem}}'
                     f'{current}::before,{legacy}::before{{content:"{group}";position:absolute;'
                     'inset-inline-start:.46rem;top:-1.22rem;font-size:.69rem;font-weight:720;'
                     'letter-spacing:.06em;text-transform:uppercase;pointer-events:none}')
    st.markdown("<style>" + "".join(rules) + "</style>", unsafe_allow_html=True)


def workspace_context(page: str, date_label: str, demo: bool) -> None:
    group = next((label for label, pages in _NAV_GROUPS if page in pages), "Màn hình")
    demo_tag = '<span class="inv-tag inv-tag--demo">Chế độ demo</span>' if demo else ""
    st.markdown(
        '<section class="inv-shellbar" aria-label="Thông tin màn hình và dữ liệu">'
        f'<div class="inv-trail"><span>{escape(group)}</span><span aria-hidden="true">›</span>'
        f'<b>{escape(page)}</b></div><div class="inv-mode-list">'
        f'<span class="inv-tag">Ngày tham chiếu: {escape(date_label)}</span>{demo_tag}</div></section>',
        unsafe_allow_html=True,
    )


def session_label(user: str, role_name: str) -> None:
    st.sidebar.markdown(
        '<p class="inv-session-label">Người thao tác</p>'
        f'<p class="inv-session-name"><strong>{escape(user)}</strong> · {escape(role_name)}</p>',
        unsafe_allow_html=True,
    )


def priority_summary(kind: str, title: str, description: str, count: int | None = None,
                     unit: str = "") -> None:
    # Kinds are internal design tokens (never labels supplied by users or imported fixtures).
    modifier = kind if kind in {"risk", "orders", "forecast"} else "forecast"
    value = (f'<p class="inv-priority-number">{count:d}<span>{escape(unit)}</span></p>'
             if count is not None else "")
    st.markdown(
        f'<div class="inv-priority--{modifier}"><p class="inv-priority-label">{escape(title)}</p>'
        f'{value}<p class="inv-priority-copy">{escape(description)}</p></div>',
        unsafe_allow_html=True,
    )


def stock_distribution(counts: list[int]) -> None:
    """A visual summary; each segment also has a text label and count."""
    labels = ("Sắp hết", "Cần theo dõi", "Đủ hàng", "Không bán")
    colors = ("inv-risk", "inv-watch", "inv-ok", "inv-quiet")
    segments, legend = [], []
    for label, color, count in zip(labels, colors, counts):
        n = int(count)
        if n:
            segments.append(f'<span class="{color}" style="flex:{n}"></span>')
        legend.append(f'<span><i aria-hidden="true" class="inv-dot {color}"></i>{label}: {n}</span>')
    st.markdown(
        '<div class="inv-distribution" role="group" aria-label="Phân bố trạng thái toàn cửa hàng">'
        '<div class="inv-track" aria-hidden="true">' + "".join(segments)
        + '</div><div class="inv-legend">' + "".join(legend) + "</div></div>",
        unsafe_allow_html=True,
    )


def search_key(value: object) -> str:
    """Treat Vietnamese accents and đ/Đ as optional while searching SKU codes or names."""
    text = unicodedata.normalize("NFD", str(value).casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in text if not unicodedata.combining(ch)).split())
