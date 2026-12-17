"""Đóng gói mã nguồn thành một Kaggle kernel (script) để chạy test/thực nghiệm/UI trên Kaggle.

    python kaggle/build_kernel.py --mode full --user elylish11
    kaggle kernels push -p kaggle/kernel
    kaggle kernels status elylish11/inventory-agent-forecasting
    kaggle kernels output elylish11/inventory-agent-forecasting -p kaggle/output

    # Đánh giá LLM thật (DeepSeek + Jev): gắn Secrets trong trình soạn thảo Kaggle rồi Save & Run All
    python kaggle/build_kernel.py --mode llm

    # UI (dashboard Streamlit + Telegram bot) qua tunnel Cloudflare, kernel riêng "inventory-agent-ui"
    python kaggle/build_kernel.py --mode ui --hours 3
"""
from __future__ import annotations

import argparse
import ast
import base64
import io
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["src", "tests", "dashboard", "requirements.txt", "requirements-dev.txt", "requirements.lock", "pytest.ini",
           "Dockerfile", "docker-compose.yml", "Caddyfile", ".dockerignore", ".env.example", "README.md", "plan.md",
           "docs/ARCHITECTURE.md", "docs/UI_GUIDE.md", "docs/BAO_CAO.md",
           "docs/media/inventory-overview.webp", "docs/media/inventory-purchase-order.webp",
           "docs/DATASET.md", "docs/REPRODUCIBILITY.md",
           "CONTRIBUTING.md", "docs/DECISION_TRACE.md", "docs/RUNBOOK.md",
           "kaggle/build_kernel.py", "kaggle/kernel_template.py", "kaggle/ui_notebook.ipynb"]
# Kết quả thực nghiệm cho màn hình "Dự báo"/"Đánh giá hệ thống" (bỏ *.db và synthetic_csv cho nhẹ)
RESULTS = "docs/report/results"
SKIP_DIRS = {"__pycache__", "synthetic_csv", ".aws", ".git", ".agents", ".codex", ".venv"}


def build_zip(with_results: bool = False) -> bytes:
    items = INCLUDE + ([RESULTS] if with_results and (ROOT / RESULTS).is_dir() else [])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for item in items:
            p = ROOT / item
            files = [p] if p.is_file() else sorted(p.rglob("*"))
            for f in files:
                if (f.is_file() and not SKIP_DIRS & set(f.parts) and f.suffix not in (".pyc", ".db")
                        and (not f.name.startswith('.env') or f.name == '.env.example')):
                    if f.suffix == '.py':
                        ast.parse(f.read_text(encoding='utf-8-sig'), filename=f.relative_to(ROOT).as_posix())
                    z.write(f, f.relative_to(ROOT).as_posix())
    return buf.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="full", choices=["full", "tests", "quick", "llm", "ui", "inv-dev", "inv-final", "benchmark"])
    ap.add_argument("--user", default="elylish11")
    ap.add_argument("--slug", default=None, help="mặc định inventory-agent-forecasting (ui: inventory-agent-ui)")
    ap.add_argument("--hours", type=float, default=3, help="ui: số giờ giữ UI chạy (Kaggle tối đa 12)")
    ap.add_argument("--no-results", action="store_true", help="ui: không nhúng docs/report/results")
    ap.add_argument("--seeds", type=int, nargs="+", default=[], help="inv-final: chỉ chạy các seed này")
    a = ap.parse_args()
    # ui/llm dùng kernel riêng để lần push tests/full không ghi đè kernel đã gắn Secrets
    slug = a.slug or {"ui": "inventory-agent-ui", "llm": "inventory-agent-llm"}.get(a.mode, "inventory-agent-forecasting")
    out = ROOT / "kaggle" / "kernel"
    out.mkdir(parents=True, exist_ok=True)
    (out / 'kernel-metadata.json').unlink(missing_ok=True)
    payload = base64.b64encode(build_zip(with_results=a.mode == "ui" and not a.no_results)).decode()
    tpl = (ROOT / "kaggle" / "kernel_template.py").read_text(encoding="utf-8")
    code = (tpl.replace("__MODE__", a.mode).replace("__UI_HOURS__", str(min(a.hours, 11.5)))
            .replace("__SEEDS__", " ".join(map(str, a.seeds)))
            .replace("__PAYLOAD__", payload))
    (out / "inventory_agent_run.py").write_text(code, encoding="utf-8")
    meta = {
        "id": f"{a.user}/{slug}", "title": slug, "code_file": "inventory_agent_run.py",
        "language": "python", "kernel_type": "script", "is_private": True, "enable_gpu": False,
        "enable_internet": True, "dataset_sources": [], "competition_sources": [], "kernel_sources": [],
    }
    (out / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Built kernel {a.user}/{slug} ({len(payload) / 1024:.0f} KB payload, mode={a.mode}) -> {out}")


if __name__ == "__main__":
    main()
