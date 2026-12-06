"""Connector lấy dữ liệu từ POS / file CSV, có xử lý lỗi (dùng dữ liệu gần nhất nếu API lỗi)."""
from __future__ import annotations

import sqlite3
import datetime as dt
import math
from pathlib import Path

import pandas as pd


class ConnectorError(RuntimeError):
    pass


class BaseConnector:
    """Trả về các bản ghi bán hàng / tồn kho mới kể từ ngày `since`."""

    name = "base"

    def fetch(self, since) -> dict[str, pd.DataFrame]:  # pragma: no cover - interface
        raise NotImplementedError


class CSVConnector(BaseConnector):
    """Đọc file export từ POS (KiotViet/Sapo...) đã chuẩn hóa cột: sales.csv, inventory_snapshots.csv."""

    name = "csv"

    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def fetch(self, since) -> dict[str, pd.DataFrame]:
        out = {}
        f = self.folder / "sales.csv"
        if f.exists():
            df = pd.read_csv(f, parse_dates=["sold_at"], dtype={'id': str, 'sku_id': str})
            out["sales"] = df
        f = self.folder / "inventory_snapshots.csv"
        if f.exists():
            df = pd.read_csv(f, parse_dates=["snapshot_date"], dtype={'sku_id': str})
            out["inventory_snapshots"] = df
        return out


class FailingConnector(BaseConnector):
    """Dùng trong kiểm thử: mô phỏng API POS bị lỗi."""

    name = "pos_api"

    def fetch(self, since):
        raise ConnectorError("POS API timeout (HTTP 504)")


def clean_sales(df: pd.DataFrame) -> pd.DataFrame:
    """Làm sạch: bỏ dòng thiếu SKU, số lượng âm (trả hàng xử lý riêng), chuẩn hóa ngày."""
    df = df.dropna(subset=["sku_id", "sold_at", "qty"]).copy()
    df = df[df["qty"] > 0]
    df["sold_at"] = pd.to_datetime(df["sold_at"]).dt.date
    return df


def sync(conn: sqlite3.Connection, connector: BaseConnector) -> dict:
    """Đồng bộ dữ liệu mới. Nếu lỗi → giữ dữ liệu cũ và báo rõ ràng."""
    last = conn.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
    try:
        data = connector.fetch(last or "1900-01-01")
        n = import_rows(conn, data, connector.name)
    except Exception as e:
        with conn:
            conn.execute("INSERT INTO sync_runs(source,created_at,rows,status,error) VALUES (?,?,0,'failed',?)",
                         (connector.name, dt.datetime.now(dt.timezone.utc).isoformat(), str(e)[:2000]))
        return {"status": "stale", "source": connector.name, "error": str(e), "last_data_date": last}
    new_last = conn.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
    return {"status": "ok", "source": connector.name, "rows": n, "last_data_date": new_last}


def validate_rows(conn, data: dict) -> dict:
    if set(data) - {"sales", "inventory_snapshots"}:
        raise ConnectorError("Chỉ được nhập sales và inventory_snapshots")
    products = {r[0] for r in conn.execute("SELECT sku_id FROM products")}
    normalized, errors = {}, []
    for table, frame in data.items():
        required = {"sku_id", "sold_at", "qty", "unit_price", "id"} if table == "sales" else {"sku_id", "snapshot_date", "on_hand"}
        allowed = required | ({"promo_flag", "channel"} if table == "sales" else {"reserved", "on_order"})
        if required - set(frame) or set(frame) - allowed:
            raise ConnectorError(f"{table}: cột bắt buộc {', '.join(sorted(required))}; cột lạ không được phép")
        rows = []
        keys = set()
        for number, row in enumerate(frame.to_dict('records'), 2):
            try:
                if row["sku_id"] not in products:
                    raise ValueError("SKU chưa có trong danh mục")
                date_key = "sold_at" if table == "sales" else "snapshot_date"
                date = pd.Timestamp(row[date_key])
                if pd.isna(date):
                    raise ValueError("Ngày không hợp lệ")
                row[date_key] = str(date.date())
                numeric = ("qty", "unit_price") if table == "sales" else ("on_hand", "reserved", "on_order")
                for key in numeric:
                    value = float(row.get(key, 0))
                    if not math.isfinite(value) or value < 0:
                        raise ValueError(f"{key} phải là số hữu hạn không âm")
                    row[key] = value
                if table == "sales":
                    if pd.isna(row["id"]) or not str(row["id"]).strip():
                        raise ValueError("Thiếu mã giao dịch")
                    row["id"] = str(row["id"])
                    promo = float(row.get('promo_flag', 0))
                    if promo not in (0, 1):
                        raise ValueError("promo_flag phải là 0 hoặc 1")
                    row['promo_flag'] = int(promo)
                    key = row["id"]
                else:
                    if row['on_order'] != 0:
                        raise ValueError("on_order do hệ thống quản lý từ PO; CSV chỉ nhập tồn thực tế")
                    key = (row['sku_id'], row['snapshot_date'])
                if key in keys:
                    raise ValueError("Trùng khóa trong cùng file")
                keys.add(key)
                rows.append(row)
            except (ValueError, TypeError) as exc:
                errors.append(f"{table}, dòng {number}: {exc}")
        normalized[table] = rows
    if errors:
        raise ConnectorError('\n'.join(errors[:100]))
    return normalized


def import_rows(conn, data: dict, source: str = "csv") -> int:
    rows = validate_rows(conn, data)
    n = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for row in rows.get('sales', []):
            existing = conn.execute("SELECT sale_id FROM source_sales WHERE source=? AND external_id=?", (source, row['id'])).fetchone()
            values = (row['sku_id'], row['sold_at'], row['qty'], row['unit_price'], row.get('promo_flag', 0), row.get('channel', 'store'))
            if existing:
                conn.execute("UPDATE sales SET sku_id=?,sold_at=?,qty=?,unit_price=?,promo_flag=?,channel=? WHERE id=?", (*values, existing[0]))
            else:
                cur = conn.execute("INSERT INTO sales(sku_id,sold_at,qty,unit_price,promo_flag,channel) VALUES (?,?,?,?,?,?)", values)
                conn.execute("INSERT INTO source_sales VALUES (?,?,?)", (source, row['id'], cur.lastrowid))
            n += 1
        for row in rows.get('inventory_snapshots', []):
            incoming = conn.execute("SELECT COALESCE(SUM(l.final_qty-COALESCE(l.received_qty,0)),0) FROM po_lines l "
                                    "JOIN purchase_orders p ON p.po_id=l.po_id WHERE l.sku_id=? AND p.status='sent'",
                                    (row['sku_id'],)).fetchone()[0]
            conn.execute("INSERT INTO inventory_snapshots VALUES (?,?,?,?,?) ON CONFLICT(sku_id,snapshot_date) "
                         "DO UPDATE SET on_hand=excluded.on_hand,reserved=excluded.reserved,on_order=excluded.on_order",
                         (row['sku_id'], row['snapshot_date'], row['on_hand'], incoming, row['reserved']))
            n += 1
        conn.execute("INSERT INTO sync_runs(source,created_at,rows,status) VALUES (?,?,?,'done')",
                     (source, dt.datetime.now(dt.timezone.utc).isoformat(), n))
    return n
