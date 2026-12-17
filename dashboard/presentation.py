"""Presentation helpers for the operations dashboard; do not access services or session state."""
from __future__ import annotations

import unicodedata
from html import escape
from pathlib import Path

import streamlit as st


_NAV_GROUPS = (
    ("Kho & mua hàng", ("Tổng quan tồn kho", "Dự báo", "Đơn đặt hàng", "Nhận hàng")),
    ("Quản trị", ("Dữ liệu", "Vận hành", "Cấu hình", "Nhật ký agent")),
    ("Phân tích & trợ lý", ("Đánh giá hệ thống", "Chat thử")),
)

_STYLE = Path(__file__).with_suffix(".css").read_text(encoding="utf-8")


def apply_style() -> None:
    st.markdown(f"<style>{_STYLE}</style>", unsafe_allow_html=True)


def layout_anchor(group: str) -> None:
    """Identify the next column row without relying on keyed containers (Streamlit 1.35)."""
    st.markdown(f'<span class="inv-grid-anchor" data-grid="{escape(group)}" aria-hidden="true"></span>',
                unsafe_allow_html=True)


def banner(title: str, description: str) -> None:
    st.markdown(
        f'<header class="inv-banner"><h1 class="inv-title">{escape(title)}</h1>'
        f'<p class="inv-description">{escape(description)}</p></header>',
        unsafe_allow_html=True,
    )


def signin_header() -> None:
    st.markdown('<div class="inv-signin"><p class="inv-signin-store">Inventory Ops</p></div>',
                unsafe_allow_html=True)
    banner("Đăng nhập cửa hàng", "Dùng tài khoản nội bộ của bạn để tiếp tục.")


def store_label(name: str) -> None:
    st.sidebar.markdown(
        '<div class="inv-rail"><p class="inv-system">Inventory Ops</p>'
        f'<p class="inv-store">{escape(name)}</p></div>', unsafe_allow_html=True,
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
        rules.append(f'{current},{legacy}{{margin-top:1.27rem}}'
                     f'{current}::before,{legacy}::before{{content:"{group}" / "";position:absolute;'
                     'inset-inline-start:.48rem;top:-1.19rem;font-size:.72rem;font-weight:620;'
                     'color:var(--inv-muted);pointer-events:none}')
    st.markdown("<style>" + "".join(rules) + "</style>", unsafe_allow_html=True)


def workspace_context(page: str, date_label: str, demo: bool) -> None:
    group = next((label for label, pages in _NAV_GROUPS if page in pages), "Màn hình")
    demo_text = '<span aria-hidden="true">·</span><span class="inv-demo">Chế độ demo</span>' if demo else ""
    st.markdown(
        '<section class="inv-shellbar" aria-label="Thông tin màn hình và dữ liệu">'
        f'<div class="inv-trail"><span>{escape(group)}</span><span aria-hidden="true">/</span>'
        f'<b>{escape(page)}</b></div><div class="inv-environment">'
        f'<span>Ngày tham chiếu: {escape(date_label)}</span>{demo_text}</div></section>',
        unsafe_allow_html=True,
    )


def session_label(user: str, role_name: str) -> None:
    st.sidebar.markdown(
        '<div class="inv-session"><p>Người thao tác</p>'
        f'<p><strong>{escape(user)}</strong> · {escape(role_name)}</p></div>',
        unsafe_allow_html=True,
    )


def priority_summary(title: str, description: str, count: int, unit: str, *, alert: bool = False) -> None:
    status_class = "inv-work-status inv-work-status--risk" if alert else "inv-work-status"
    st.markdown(
        f'<div class="inv-work-item"><div><p class="inv-work-title">{escape(title)}</p>'
        f'<p class="inv-work-copy">{escape(description)}</p></div>'
        f'<p class="{status_class}"><b>{count:d}</b> {escape(unit)}</p></div>',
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
