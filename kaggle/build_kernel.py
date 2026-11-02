"""Đóng gói mã nguồn thành một Kaggle kernel (script) để chạy test/thực nghiệm trên Kaggle.

    python kaggle/build_kernel.py --mode full --user elylish11
    kaggle kernels push -p kaggle/kernel
    kaggle kernels status elylish11/inventory-agent-forecasting
    kaggle kernels output elylish11/inventory-agent-forecasting -p kaggle/output
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["src", "tests", "dashboard", "requirements.txt", "pytest.ini"]


def build_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for item in INCLUDE:
            p = ROOT / item
            files = [p] if p.is_file() else sorted(p.rglob("*"))
            for f in files:
                if f.is_file() and "__pycache__" not in f.parts and f.suffix not in (".pyc", ".db"):
                    z.write(f, f.relative_to(ROOT).as_posix())
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="full", choices=["full", "tests", "quick"])
    ap.add_argument("--user", default="elylish11")
    ap.add_argument("--slug", default="inventory-agent-forecasting")
    a = ap.parse_args()
    out = ROOT / "kaggle" / "kernel"
    out.mkdir(parents=True, exist_ok=True)
    payload = base64.b64encode(build_zip()).decode()
    tpl = (ROOT / "kaggle" / "kernel_template.py").read_text(encoding="utf-8")
    code = tpl.replace("__MODE__", a.mode).replace("__PAYLOAD__", payload)
    (out / "inventory_agent_run.py").write_text(code, encoding="utf-8")
    meta = {
        "id": f"{a.user}/{a.slug}", "title": a.slug, "code_file": "inventory_agent_run.py",
        "language": "python", "kernel_type": "script", "is_private": True, "enable_gpu": False,
        "enable_internet": True, "dataset_sources": [], "competition_sources": [], "kernel_sources": [],
    }
    (out / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Built kernel ({len(payload) / 1024:.0f} KB payload, mode={a.mode}) → {out}")


if __name__ == "__main__":
    main()
