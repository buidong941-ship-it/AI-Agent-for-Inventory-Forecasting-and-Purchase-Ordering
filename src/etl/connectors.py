"""Connector lấy dữ liệu từ POS / file CSV, có xử lý lỗi (dùng dữ liệu gần nhất nếu API lỗi)."""
from __future__ import annotations

import sqlite3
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
            df = pd.read_csv(f, parse_dates=["sold_at"])
            out["sales"] = clean_sales(df[df["sold_at"] > pd.Timestamp(since)])
        f = self.folder / "inventory_snapshots.csv"
        if f.exists():
            df = pd.read_csv(f, parse_dates=["snapshot_date"])
            out["inventory_snapshots"] = df[df["snapshot_date"] > pd.Timestamp(since)]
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
    except Exception as e:  # lỗi API POS
        return {"status": "stale", "source": connector.name, "error": str(e), "last_data_date": last}
    n = 0
    for table, df in data.items():
        if len(df):
            if table == "sales" and "id" in df.columns:
                df = df.drop(columns=["id"])
            df.to_sql(table, conn, if_exists="append", index=False)
            n += len(df)
    conn.commit()
    new_last = conn.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
    return {"status": "ok", "source": connector.name, "rows": n, "last_data_date": new_last}
