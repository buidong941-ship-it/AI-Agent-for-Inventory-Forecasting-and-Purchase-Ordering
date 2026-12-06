"""CLI tiện ích.

    python -m src.cli init-demo [--n-skus 150]     # tạo CSDL demo từ dữ liệu mô phỏng (bỏ qua nếu đã có)
    python -m src.cli import-csv <thư_mục>          # nạp CSV thật (products, suppliers, supplier_products, sales, inventory_snapshots)
    python -m src.cli weekly                        # chạy quy trình tuần 1 lần
    python -m src.cli chat "Mặt hàng nào sắp hết?"
    python -m src.cli check-ai                      # gọi thử LLM và Jev bằng key thật (báo lỗi nếu hỏng)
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
    sub.add_parser("check-ai")
    sub.add_parser("password-hash")
    sub.add_parser("init-db")
    p = sub.add_parser("backup")
    p.add_argument("destination")
    p = sub.add_parser("restore")
    p.add_argument("source")
    p.add_argument("destination")
    a = ap.parse_args(argv)
    s = get_settings()

    if a.cmd == 'init-db':
        from .db.schema import init_db
        conn = connect(s.db_path)
        try:
            init_db(conn)
        finally:
            conn.close()
        print('Đã khởi tạo lược đồ; chưa có dữ liệu demo')
        return
    if a.cmd in ('backup', 'restore'):
        from .operations import backup, restore
        if a.cmd == 'backup':
            conn = connect(s.db_path)
            try:
                print(backup(conn, a.destination))
            finally:
                conn.close()
        else:
            restore(a.source, a.destination)
            print('Đã khôi phục sang CSDL mới; kiểm tra trước khi chuyển dịch vụ')
        return

    if a.cmd == "password-hash":
        from getpass import getpass
        from .auth import password_hash
        password = getpass("Mật khẩu mới (tối thiểu 12 ký tự): ")
        if len(password) < 12:
            raise SystemExit("Mật khẩu cần ít nhất 12 ký tự")
        print(password_hash(password))
        return

    if a.cmd == "init-demo":
        if s.app_mode != 'demo':
            raise SystemExit('Chỉ tạo dữ liệu demo khi APP_MODE=demo')
        if Path(s.db_path).exists() and not a.force:
            print(f"Đã có CSDL {s.db_path}")
            return
        from .etl import synthetic

        data = synthetic.generate(n_skus=a.n_skus)
        load_tables(connect(s.db_path), data.tables())
        print(f"Đã tạo CSDL demo {s.db_path}")
    elif a.cmd == "import-csv":
        folder = Path(a.folder)
        from .service import InventoryService
        from .etl.connectors import CSVConnector, import_rows
        service = InventoryService(settings=s)
        try:
            for table in ('products', 'suppliers', 'supplier_products'):
                file = folder / f'{table}.csv'
                if file.exists():
                    service.update_master_data(table, pd.read_csv(file, dtype={'sku_id': str, 'supplier_id': str}),
                                               'cli', create=True)
            count = import_rows(service.conn, CSVConnector(folder).fetch(None))
            print(f'Đã nhập {count} dòng; dữ liệu khác được giữ nguyên')
        finally:
            service.close()
    elif a.cmd == "weekly":
        from .notify.channels import make_notifier
        from .service import InventoryService
        from .workflows import run_weekly

        out = run_weekly(InventoryService(settings=s), notifier=make_notifier(s))
        print(out["message"])
    elif a.cmd == "chat":
        from .agent.runner import InventoryAgent
        from .agent.tools import AgentToolkit
        from .service import InventoryService, proposal_text

        res = InventoryAgent(AgentToolkit(InventoryService(settings=s))).run(a.message)
        print(res.text)
        for p in res.proposals:
            print(f"\n[Phiếu {p['proposal_id']} – CHƯA thực hiện, xác nhận trên dashboard]\n{proposal_text(p)}",
                  *p["warnings"], sep="\n⚠ " if p["warnings"] else "")
    elif a.cmd == "check-ai":
        from .agent.jev import WRITE_QUESTIONS, make_jev
        from .agent.llm_clients import ai_stack, make_client

        print("AI:", ai_stack())
        r = make_client().messages.create(model=s.anthropic_model, max_tokens=50,
                                          messages=[{"role": "user", "content": "Trả lời đúng một từ: OK"}])
        print("LLM:", r.model, "→", r.content[0].text)
        jev = make_jev()
        if jev is None:
            print("Jev chưa bật; lớp cảnh báo bổ sung này là tùy chọn")
            return
        action = {"tool": "update_po_line", "qty": 5, "unit": "pack", "products": {"SKU0001": "Sữa Milo hộp 180ml"}}
        for text in ("Giảm sữa Milo xuống 5 thùng", "Đừng giảm sữa Milo xuống 5 thùng", "dung giam sua milo con 5 thung"):
            print("Jev:", text, "→", jev.ask({"conversation": [{"role": "user", "content": text}], "action": action},
                                             WRITE_QUESTIONS))


if __name__ == "__main__":
    main()
