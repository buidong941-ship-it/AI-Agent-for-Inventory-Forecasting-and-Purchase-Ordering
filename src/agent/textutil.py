"""Tiện ích xử lý tiếng Việt: bỏ dấu, tách từ, so khớp tên sản phẩm, đọc số trong văn bản."""
from __future__ import annotations

import re
import unicodedata

STOPWORDS = {
    "giam", "con", "thung", "vi", "sao", "dat", "nhieu", "tai", "cho", "toi", "hay", "lai", "xuong", "len",
    "tang", "chi", "them", "bot", "the", "nhe", "oi", "va", "la", "de", "duoc", "khong", "ban", "minh", "voi",
    "so", "luong", "mat", "hang", "tuan", "nay", "doi", "thanh", "chinh", "ly", "do", "a", "ah", "vay",
    "nha", "di", "nua", "can", "nao", "bao",
}


def strip_accents(s: str) -> str:
    s = str(s).replace("đ", "d").replace("Đ", "D")
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return s.lower()


def tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", strip_accents(s))


def match_score(query: str, name: str) -> float:
    # bỏ từ dừng và số thuần (thường là số lượng: "còn 5 thùng")
    q = [t for t in tokens(query) if t not in STOPWORDS and not t.isdigit()]
    n = set(tokens(name))
    if not q:
        return 0.0
    score = sum(1 for t in q if t in n) / len(q)
    if score == 0:
        return 0.0
    qs, ns = " ".join(tokens(query)), " ".join(tokens(name))
    if ns == " ".join(q):
        score += 0.5
    elif ns in qs:
        score += 0.3
    # ưu tiên tên ngắn gọn khớp sát (ít từ thừa)
    score -= 0.01 * len(n - set(q))
    return score


_NUM = re.compile(r"(?<![\w/])(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)\s*(triệu|tr\b|nghìn|ngàn|k\b|%)?", re.IGNORECASE)


def extract_numbers(text: str) -> list[tuple[str, list[float]]]:
    """Trả về [(chuỗi gốc, [các cách hiểu có thể])]. Bỏ qua ngày tháng (dd/mm, yyyy-mm-dd) và mã (PO-xxx, SKU0001)."""
    clean = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)
    clean = re.sub(r"\b\d{1,2}/\d{1,2}(/\d{2,4})?\b", " ", clean)
    clean = re.sub(r"\b(PO|FC|PL|SKU|S|H)-?[0-9A-Z]+\b", " ", clean)
    out = []
    for m in _NUM.finditer(clean):
        raw, unit = m.group(1), (m.group(2) or "").lower()
        cands = set()
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
            cands.add(float(raw.replace(".", "")))
            cands.add(float(raw)) if raw.count(".") == 1 else None
        elif "," in raw:
            cands.add(float(raw.replace(",", ".")))
        elif "." in raw:
            cands.add(float(raw))
        else:
            cands.add(float(raw))
        mult = {"triệu": 1e6, "tr": 1e6, "nghìn": 1e3, "ngàn": 1e3, "k": 1e3}.get(unit, 1)
        vals = {c * mult for c in cands}
        if unit == "%":
            vals |= {c / 100.0 for c in cands}
        vals = sorted(vals)
        out.append((m.group(0).strip(), vals))
    return out
