"""Đo cùng đầu vào trên Kaggle; không đánh đồng cache nhanh hơn với dự báo chính xác hơn."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from pathlib import Path

import pandas as pd

from ..config import get_settings
from ..db.schema import connect, load_tables
from ..etl.synthetic import generate
from ..service import InventoryService, FORECAST_CODE


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / 'performance.db'
    if db.exists():
        raise ValueError('Hãy dùng thư mục kết quả mới để không trộn các lần đo')
    conn = connect(str(db))
    load_tables(conn, generate(n_skus=150, seed=37).tables())
    conn.close()
    settings = get_settings(db_path=str(db), app_mode='demo')
    s = InventoryService(str(db), settings)
    cold, warm = [], []
    try:
        for _ in range(3):
            start = time.perf_counter()
            result = s.run_forecast(force=True)
            cold.append(time.perf_counter() - start)
        expected = s.forecasts(result['run_id']).drop(columns='run_id').reset_index(drop=True)
        for _ in range(10):
            start = time.perf_counter()
            fresh = InventoryService(str(db), settings)
            try:
                cached = fresh.run_forecast()
                warm.append(time.perf_counter() - start)
                assert cached['cached']
                actual = fresh.forecasts(cached['run_id']).drop(columns='run_id').reset_index(drop=True)
                pd.testing.assert_frame_equal(expected, actual)
            finally:
                fresh.close()
        ratio = statistics.median(cold) / statistics.median(warm)
        report = {'scenario': 'same_inputs_forecast_cache', 'n_skus': 150, 'seed': 37,
                  'cold_seconds': cold, 'warm_seconds_including_new_connection': warm,
                  'speedup_median': ratio, 'target_200x_met_for_this_scenario': ratio >= 200,
                  'cached_output_exactly_equal': True, 'accuracy_improvement_claimed': False,
                  'forecast_code_sha256': FORECAST_CODE, 'python': platform.python_version()}
        (out / 'performance.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2), flush=True)
    finally:
        s.close()


if __name__ == '__main__':
    main()
