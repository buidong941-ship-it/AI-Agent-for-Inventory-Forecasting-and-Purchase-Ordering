"""Read-only presentation helpers for the Streamlit dashboard (no service or session access)."""
from __future__ import annotations

import unicodedata
from html import escape

import streamlit as st


# Only the presentation helpers below emit HTML. Dynamic labels are escaped before insertion.
_STYLE = """
<style>
.inv-banner, .inv-rail { box-sizing:border-box; color:#f3fcf8; background:#133e3d;
  background-image:linear-gradient(112deg,#113a37 4%,#194f4c 100%); }
.inv-banner { min-width:0; display:flex; gap:1rem; flex-wrap:wrap; align-items:end;
  justify-content:space-between; border-radius:1rem; padding:clamp(1.05rem,3vw,2.1rem);
  margin-bottom:.4rem; border-inline-start:.32rem solid #7ed6b7; }
.inv-banner .inv-title { padding:0; margin:.32rem 0 .35rem; color:#fff;
  font-size:clamp(1.7rem,3.2vw,2.7rem); line-height:1.16; font-weight:730; }
.inv-banner p, .inv-rail p { margin:0; color:#e3f2eb; }
.inv-banner .inv-eyebrow, .inv-rail .inv-eyebrow { color:#a7e7d0; font-size:.74rem;
  font-weight:720; letter-spacing:.11em; text-transform:uppercase; }
.inv-stamp { font-size:.85rem; padding:.43rem .65rem; border:1px solid #8bb0a6;
  border-radius:.45rem; color:#f6fff9; overflow-wrap:anywhere; }
.inv-rail { border-radius:.7rem; padding:.8rem .95rem; margin-bottom:.2rem; }
.inv-rail .inv-store { font-size:1.13rem; font-weight:700; margin-top:.15rem;
  color:#fff; overflow-wrap:anywhere; }
.inv-distribution { margin:.15rem 0 .4rem; }
.inv-track { display:flex; height:.65rem; gap:0; border-radius:1rem; overflow:hidden; }
.inv-legend { display:flex; flex-wrap:wrap; gap:.25rem 1.1rem; font-size:.86rem; margin-top:.4rem; }
.inv-legend span { display:inline-flex; gap:.36rem; align-items:center; }
.inv-dot { display:inline-block; width:.65rem; height:.65rem; border-radius:.15rem; }
.inv-risk { background:#c54e44; } .inv-watch { background:#b57813; }
.inv-ok { background:#168061; } .inv-quiet { background:#738295; }
[data-testid="stMetric"] { border:1px solid var(--st-border-color,rgba(121,133,143,.43));
  border-radius:.8rem; padding:.66rem .82rem; height:100%; }
@media (max-width:38rem) {
  .inv-banner { align-items:start; gap:.65rem; }
  .inv-legend { gap:.2rem .7rem; }
}
</style>
"""


def apply_style() -> None:
    st.markdown(_STYLE, unsafe_allow_html=True)


def banner(eyebrow: str, title: str, description: str, stamp: str = "") -> None:
    badge = f'<div class="inv-stamp">{escape(stamp)}</div>' if stamp else ""
    st.markdown(
        f'<header class="inv-banner"><div><p class="inv-eyebrow">{escape(eyebrow)}</p>'
        f'<h1 class="inv-title">{escape(title)}</h1><p>{escape(description)}</p></div>{badge}</header>',
        unsafe_allow_html=True,
    )


def store_label(name: str) -> None:
    st.sidebar.markdown(
        '<div class="inv-rail"><p class="inv-eyebrow">Điều hành cửa hàng</p>'
        f'<p class="inv-store">{escape(name)}</p></div>', unsafe_allow_html=True,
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
