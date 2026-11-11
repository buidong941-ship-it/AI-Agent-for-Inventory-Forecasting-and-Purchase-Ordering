"""Lược đồ CSDL (SQLite cho bản demo; tương thích PostgreSQL về cấu trúc)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

DDL = """
CREATE TABLE IF NOT EXISTS products(
  sku_id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, unit TEXT,
  pack_size INTEGER DEFAULT 1, shelf_life_days INTEGER, unit_price REAL,
  abc_class TEXT, is_active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sales(
  id INTEGER PRIMARY KEY, sku_id TEXT REFERENCES products(sku_id), sold_at DATE,
  qty REAL, unit_price REAL, promo_flag INTEGER DEFAULT 0, channel TEXT
);
CREATE INDEX IF NOT EXISTS ix_sales_sku_date ON sales(sku_id, sold_at);
CREATE TABLE IF NOT EXISTS inventory_snapshots(
  sku_id TEXT REFERENCES products(sku_id), snapshot_date DATE,
  on_hand REAL, on_order REAL DEFAULT 0, reserved REAL DEFAULT 0,
  PRIMARY KEY(sku_id, snapshot_date)
);
CREATE TABLE IF NOT EXISTS suppliers(
  supplier_id TEXT PRIMARY KEY, name TEXT, contact_channel TEXT, contact_value TEXT,
  order_cutoff_day INTEGER, min_order_value REAL DEFAULT 0, note TEXT
);
CREATE TABLE IF NOT EXISTS supplier_products(
  supplier_id TEXT REFERENCES suppliers(supplier_id), sku_id TEXT REFERENCES products(sku_id),
  cost_price REAL, moq REAL DEFAULT 0, lead_time_days REAL, lead_time_std_days REAL DEFAULT 0,
  is_preferred INTEGER DEFAULT 1, PRIMARY KEY(supplier_id, sku_id)
);
CREATE TABLE IF NOT EXISTS deliveries(
  po_ref TEXT, supplier_id TEXT, order_date DATE, expected_date DATE, received_date DATE
);
CREATE TABLE IF NOT EXISTS forecasts(
  run_id TEXT, sku_id TEXT, period_start DATE, horizon INTEGER,
  yhat REAL, yhat_lower REAL, yhat_upper REAL, model_name TEXT
);
CREATE INDEX IF NOT EXISTS ix_fc_run ON forecasts(run_id, sku_id);
CREATE TABLE IF NOT EXISTS forecast_runs(
  run_id TEXT PRIMARY KEY, created_at TEXT, as_of DATE, horizon INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS model_selection(
  demand_class TEXT PRIMARY KEY, model_name TEXT, wape REAL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS reorder_plans(
  plan_id TEXT, run_id TEXT, sku_id TEXT, d_bar REAL, sigma_d REAL, lead_time REAL,
  lead_time_std REAL, review_days REAL, service_level REAL, z REAL, safety_stock REAL,
  reorder_point REAL, order_up_to REAL, on_hand REAL, on_order REAL, reserved REAL,
  inventory_position REAL, q_raw REAL, days_of_cover REAL, demand_lr REAL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS purchase_orders(
  po_id TEXT PRIMARY KEY, plan_id TEXT, supplier_id TEXT REFERENCES suppliers(supplier_id),
  status TEXT CHECK(status IN ('draft','pending_approval','approved','sent','received','cancelled')),
  created_at TEXT, approved_by TEXT, approved_at TEXT, sent_at TEXT, expected_delivery DATE,
  total_amount REAL, note TEXT
);
CREATE TABLE IF NOT EXISTS po_lines(
  po_id TEXT REFERENCES purchase_orders(po_id), sku_id TEXT REFERENCES products(sku_id),
  suggested_qty REAL, final_qty REAL, received_qty REAL, unit_cost REAL, reason_json TEXT,
  flags_json TEXT, PRIMARY KEY(po_id, sku_id)
);
CREATE TABLE IF NOT EXISTS calendar_events(
  date DATE, event_name TEXT, event_type TEXT
);
CREATE TABLE IF NOT EXISTS po_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, po_id TEXT, event TEXT, actor TEXT, detail_json TEXT
);
CREATE TABLE IF NOT EXISTS app_config(
  key TEXT PRIMARY KEY, value TEXT, updated_by TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, step TEXT, tool_name TEXT,
  input_json TEXT, output_json TEXT, user_action TEXT
);
"""

DATA_TABLES = [
    "products", "suppliers", "supplier_products", "sales", "inventory_snapshots",
    "calendar_events", "deliveries",
]


def connect(db_path: str) -> sqlite3.Connection:
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def load_tables(conn: sqlite3.Connection, tables: dict, replace: bool = True) -> None:
    """Nạp các DataFrame vào CSDL (dùng cho ETL CSV / dữ liệu mô phỏng)."""
    init_db(conn)
    for name, df in tables.items():
        if replace:
            conn.execute(f"DELETE FROM {name}")
        df.to_sql(name, conn, if_exists="append", index=False, chunksize=20000)
    conn.commit()
