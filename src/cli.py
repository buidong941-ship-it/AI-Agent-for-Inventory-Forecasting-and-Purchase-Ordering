"""CLI tiện ích.

    python -m src.cli init-demo [--n-skus 150]     # tạo CSDL demo từ dữ liệu mô phỏng (bỏ qua nếu đã có)
    python -m src.cli import-csv <thư_mục>          # nạp CSV thật (products, suppliers, supplier_products, sales, inventory_snapshots)
    python -m src.cli weekly                        # chạy quy trình tuần 1 lần
    python -m src.cli chat "Mặt hàng nào sắp hết?"
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from .config import get_settings
from .db.schema import DATA_TABLES, connect, load_tables


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init-demo")
    p.add_argument("--n-skus", type=int, default=150)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("import-csv")
    p.add_argument("folder")
    sub.add_parser("weekly")
    p = sub.add_parser("chat")
    p.add_argument("message")
    a = ap.parse_args(argv)
    s = get_settings()

    if a.cmd == "init-demo":
        if Path(s.db_path).exists() and not a.force:
            print(f"Đã có CSDL {s.db_path}")
            return
        from .etl import synthetic

        data = synthetic.generate(n_skus=a.n_skus)
        load_tables(connect(s.db_path), data.tables())
        print(f"Đã tạo CSDL demo {s.db_path}")
    elif a.cmd == "import-csv":
        folder = Path(a.folder)
        tables = {t: pd.read_csv(folder / f"{t}.csv") for t in DATA_TABLES if (folder / f"{t}.csv").exists()}
        load_tables(connect(s.db_path), tables)
        print(f"Đã nạp: {list(tables)}")
    elif a.cmd == "weekly":
        from .notify.channels import make_notifier
        from .service import InventoryService
        from .workflows import run_weekly

        out = run_weekly(InventoryService(settings=s), notifier=make_notifier(s))
        print(out["message"])
    elif a.cmd == "chat":
        from .agent.runner import InventoryAgent
        from .agent.tools import AgentToolkit
        from .service import InventoryService

        print(InventoryAgent(AgentToolkit(InventoryService(settings=s))).run(a.message).text)


if __name__ == "__main__":
    main()
