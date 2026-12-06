import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Unit test luôn dùng LLM offline để kết quả xác định (đánh giá với DeepSeek/Claude chạy trong experiments)
os.environ["LLM_PROVIDER"] = "offline"
os.environ["APP_MODE"] = "demo"
os.environ['DEMO_NO_AUTH'] = '1'


@pytest.fixture(scope="session")
def small_data():
    from src.etl import synthetic

    return synthetic.generate(n_skus=30, start="2023-01-02", end="2026-11-01", seed=3)


@pytest.fixture(scope="session")
def base_db(tmp_path_factory, small_data):
    from src.db.schema import connect, load_tables

    p = tmp_path_factory.mktemp("db") / "base.db"
    conn = connect(str(p))
    load_tables(conn, small_data.tables())
    conn.close()
    return str(p)


@pytest.fixture()
def service(tmp_path, base_db):
    import shutil

    from src.config import get_settings
    from src.service import InventoryService

    p = tmp_path / "t.db"
    shutil.copy(base_db, p)
    s = get_settings(db_path=str(p), outbox_dir=str(tmp_path / "outbox"))
    return InventoryService(str(p), s, model_names=["ma4", "tsb", "croston_sba", "seasonal_naive"])
