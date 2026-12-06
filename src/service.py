"""Lớp nghiệp vụ trung tâm: dùng chung cho Agent tools, API, dashboard, scheduler.

Mọi con số (dự báo, SS, ROP, số lượng đặt) đều được tính ở đây bằng code – không do LLM tính.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import uuid
import hashlib
from importlib.metadata import version, PackageNotFoundError
from contextlib import contextmanager
from functools import wraps
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import Settings, get_settings
from .db.schema import connect, init_db
from .etl.connectors import BaseConnector, sync
from .forecasting import engine as fe
from .forecasting.classify import classify_skus
from .forecasting.preprocess import build_weekly
from .inventory.policy import compute_plan, effective_lead_times
from .po_builder.builder import BLOCK_REASONS, POConstraints, build_lines, build_purchase_orders

PO_STATUSES = ("draft", "pending_approval", "approved", "sent", "received", "cancelled")
FORECAST_CODE = hashlib.sha256(b''.join(p.read_bytes() for p in sorted(
    Path(__file__).parent.joinpath('forecasting').glob('*.py'))) + Path(__file__).read_bytes() +
    Path(__file__).parent.joinpath('etl/calendar_vn.py').read_bytes()).hexdigest()
FORECAST_LIBRARIES = {}
for _package in ('numpy', 'pandas', 'lightgbm', 'statsforecast'):
    try:
        FORECAST_LIBRARIES[_package] = version(_package)
    except PackageNotFoundError:
        FORECAST_LIBRARIES[_package] = 'missing'


class GuardrailError(Exception):
    """Hành động bị chặn bởi guardrail."""


def _now() -> str:
    return dt.datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat(timespec="seconds")


def atomic(fn):
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        with self.transaction():
            return fn(self, *args, **kwargs)
    return wrapped


def _jsonable(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        v = float(o)
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    if isinstance(o, (dt.date, dt.datetime, pd.Timestamp)):
        return str(o)[:10]
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, np.ndarray)):
        return [_jsonable(v) for v in o]
    return o


def dumps(o) -> str:
    return json.dumps(_jsonable(o), ensure_ascii=False)


def proposal_text(p: dict) -> str:
    """Nội dung phiếu cho người quản lý đọc: thay đổi (do code tạo) đứng trước, rồi câu gốc và ý hiểu của trợ lý."""
    r = p.get("request") or {}
    rows = [("Trợ lý vừa nói trước đó", r.get("context")), ("Bạn đã nói", r.get("said")),
            ("Trợ lý hiểu là (AI viết, có thể sai)", r.get("understanding"))]
    # gộp khoảng trắng để nội dung trích không tự tạo được dòng giống phần do hệ thống viết
    quoted = [f"{label}: “{' '.join(text.split())}”" for label, text in rows if text]
    return "\n".join([p["summary"], *quoted,
                      "Hãy so thay đổi ở trên với ý của bạn. Không có cảnh báo không có nghĩa là phiếu đúng."])


class InventoryService:
    def __init__(self, db_path: str | None = None, settings: Settings | None = None, as_of: str | None = None,
                 model_names: list[str] | None = None):
        supplied = settings or get_settings()
        self.settings = replace(supplied, service_levels=dict(supplied.service_levels))
        self.db_path = db_path or self.settings.db_path
        self.conn = connect(self.db_path)
        init_db(self.conn)
        self._transaction_depth = 0
        self._as_of = as_of
        self.model_override = model_names  # giới hạn mô hình (dùng cho test nhanh)
        self.data_status = {"status": "ok"}
        self.apply_config()

    def close(self):
        self.conn.close()

    def _commit(self):
        if not self._transaction_depth:
            self.conn.commit()

    @contextmanager
    def transaction(self):
        outer = self._transaction_depth == 0
        if outer:
            self.conn.execute("BEGIN IMMEDIATE")
        self._transaction_depth += 1
        try:
            yield
            if outer:
                self.conn.commit()
        except BaseException:
            if outer:
                self.conn.rollback()
            raise
        finally:
            self._transaction_depth -= 1

    @property
    def budget_week(self) -> str:
        return str(self.today - dt.timedelta(days=self.today.weekday()))

    def budget_committed(self, exclude_po: str = "") -> float:
        return float(self.conn.execute(
            "SELECT COALESCE(SUM(total_amount),0) FROM purchase_orders WHERE budget_week=? "
            "AND status!='cancelled' AND po_id!=?", (self.budget_week, exclude_po)).fetchone()[0])

    def check_freshness(self):
        if self.settings.app_mode == "production" and (self.today - self.as_of).days > self.settings.max_data_age_days:
            raise GuardrailError("Dữ liệu đã cũ; cần đồng bộ trước khi lập hoặc gửi đơn")

    # ------------------------------------------------------------------ cấu hình (dashboard chỉnh được)
    CONFIG_KEYS = {
        "weekly_budget": float, "review_period_days": int, "max_qty_multiple_of_monthly": float,
        "shelf_life_safety": float, "service_level_A": float, "service_level_B": float, "service_level_C": float,
        "store_name": str,
    }

    def get_config(self) -> dict:
        s = self.settings
        return dict(weekly_budget=s.weekly_budget, review_period_days=s.review_period_days,
                    max_qty_multiple_of_monthly=s.max_qty_multiple_of_monthly, shelf_life_safety=s.shelf_life_safety,
                    service_level_A=s.service_levels["A"], service_level_B=s.service_levels["B"],
                    service_level_C=s.service_levels["C"], store_name=s.store_name)

    def apply_config(self) -> None:
        rows = self.conn.execute("SELECT key, value FROM app_config").fetchall()
        for k, v in rows:
            if k not in self.CONFIG_KEYS:
                continue
            val = self.CONFIG_KEYS[k](v)
            if k.startswith("service_level_"):
                self.settings.service_levels = {**self.settings.service_levels, k[-1]: val}
            else:
                setattr(self.settings, k, val)

    @atomic
    def set_config(self, values: dict, user: str) -> dict:
        changed = {}
        old = self.get_config()
        for k, v in values.items():
            if k not in self.CONFIG_KEYS:
                raise GuardrailError(f"Không có tham số cấu hình '{k}'")
            v = self.CONFIG_KEYS[k](v)
            if isinstance(v, (float, int)) and not math.isfinite(v):
                raise GuardrailError("Cấu hình phải là số hữu hạn")
            if k == "shelf_life_safety" and not 0 < v <= 1:
                raise GuardrailError("Hệ số hạn dùng phải trong (0, 1]")
            if k.startswith("service_level_") and not 0.5 <= v < 1:
                raise GuardrailError("Mức phục vụ phải trong [0.5, 1)")
            if k in ("weekly_budget", "review_period_days", "max_qty_multiple_of_monthly") and v <= 0:
                raise GuardrailError(f"{k} phải > 0")
            if old.get(k) != v:
                changed[k] = {"old": old.get(k), "new": v}
                self.conn.execute("INSERT OR REPLACE INTO app_config VALUES (?,?,?,?)", (k, str(v), user, _now()))
        self._commit()
        self.apply_config()
        if changed:
            self.log("manual", "config_change", None, changed, None, user_action=f"config changed by {user}")
        return changed

    @atomic
    def update_master_data(self, table: str, df: pd.DataFrame, user: str, create: bool = False) -> int:
        """Cập nhật nhà cung cấp / thông tin hàng – NCC (lead time, MOQ, quy cách thùng) từ dashboard."""
        allowed = {
            "suppliers": (["supplier_id"], ["name", "contact_channel", "contact_value", "order_cutoff_day",
                                            "min_order_value", "note"]),
            "supplier_products": (["supplier_id", "sku_id"], ["cost_price", "moq", "lead_time_days",
                                                               "lead_time_std_days", "is_preferred"]),
            "products": (["sku_id"], ["name", "category", "unit", "abc_class", "pack_size", "shelf_life_days", "unit_price", "is_active"]),
        }
        if table not in allowed:
            raise GuardrailError("Bảng không được phép sửa")
        keys, cols = allowed[table]
        if set(df.columns) - set(keys + cols):
            raise GuardrailError("Có cột không được phép sửa")
        if create:
            required = {"suppliers": {"supplier_id", "name", "contact_channel", "contact_value"},
                        "products": {"sku_id", "name", "unit", "category", "pack_size", "shelf_life_days", "unit_price"},
                        "supplier_products": {"supplier_id", "sku_id", "cost_price", "moq", "lead_time_days"}}[table]
            if required - set(df.columns):
                raise GuardrailError("CSV thiếu cột: " + ", ".join(sorted(required - set(df.columns))))
        if df.empty or df[keys].isna().any().any() or df.duplicated(keys).any():
            raise GuardrailError("Danh mục trống, thiếu khóa hoặc trùng khóa")
        n = 0
        for r in df.to_dict("records"):
            for c in ("pack_size", "moq", "lead_time_days", "lead_time_std_days", "cost_price", "unit_price", "min_order_value"):
                if c in r and r[c] is not None and float(r[c]) < 0:
                    raise GuardrailError(f"{c} không được âm")
                if c in r and (r[c] is None or not math.isfinite(float(r[c]))):
                    raise GuardrailError(f"{c} phải là số hữu hạn")
            if "pack_size" in r and (r["pack_size"] < 1 or int(r["pack_size"]) != r["pack_size"]):
                raise GuardrailError("Quy cách thùng phải là số nguyên dương")
            if "shelf_life_days" in r and (not math.isfinite(float(r["shelf_life_days"])) or r["shelf_life_days"] <= 0):
                raise GuardrailError("Hạn dùng phải lớn hơn 0")
            sets = ", ".join(f"{c} = ?" for c in cols if c in r)
            where = " AND ".join(f"{k} = ?" for k in keys)
            vals = [r[c] for c in cols if c in r] + [r[k] for k in keys]
            vals = [v.item() if hasattr(v, "item") else (None if isinstance(v, float) and math.isnan(v) else v)
                    for v in vals]
            if create:
                names = [c for c in keys + cols if c in r]
                raw = [r[c] for c in names]
                self.conn.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' for _ in names)}) "
                                  f"ON CONFLICT({','.join(keys)}) DO UPDATE SET " +
                                  ','.join(f'{c}=excluded.{c}' for c in names if c not in keys), raw)
                n += 1
            else:
                n += self.conn.execute(f"UPDATE {table} SET {sets} WHERE {where}", vals).rowcount
        self._commit()
        self.log("manual", "master_data_change", None, {"table": table, "rows": n}, None,
                 user_action=f"{table} edited by {user}")
        return n

    # ------------------------------------------------------------------ tiện ích DB
    def q(self, sql: str, params=()) -> pd.DataFrame:
        return pd.read_sql_query(sql, self.conn, params=params)

    def log(self, run_id: str, step: str, tool_name: str | None = None, inp=None, out=None,
            user_action: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO agent_logs(ts, run_id, step, tool_name, input_json, output_json, user_action) "
            "VALUES (?,?,?,?,?,?,?)",
            (_now(), run_id, step, tool_name, dumps(inp) if inp is not None else None,
             dumps(out) if out is not None else None, user_action),
        )
        self._commit()

    @property
    def as_of(self) -> dt.date:
        if self._as_of:
            return pd.Timestamp(self._as_of).date()
        last = self.conn.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
        return pd.Timestamp(last).date() if last else dt.date.today()

    @property
    def today(self) -> dt.date:
        if self._as_of or self.settings.app_mode != "production":
            return self.as_of + dt.timedelta(days=1)
        return dt.datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()

    def products(self) -> pd.DataFrame:
        return self.q("SELECT * FROM products WHERE is_active = 1")

    def supplier_products(self) -> pd.DataFrame:
        return self.q("SELECT * FROM supplier_products")

    def effective_supplier_products(self) -> pd.DataFrame:
        """NCC ưu tiên của từng SKU, lead time đã đối chiếu với các lần giao hàng thực tế (index: sku_id)."""
        sp = self.supplier_products().sort_values("is_preferred", ascending=False).drop_duplicates("sku_id")
        dv = self.q("SELECT supplier_id, order_date, received_date FROM deliveries")
        return effective_lead_times(sp, dv, self.as_of).set_index("sku_id")

    def suppliers(self) -> pd.DataFrame:
        return self.q("SELECT * FROM suppliers")

    # ------------------------------------------------------------------ dữ liệu
    def sync_data(self, connector: BaseConnector | None) -> dict:
        if connector is None:
            self.data_status = {"status": "ok", "source": "database", "last_data_date": str(self.as_of)}
        else:
            self.data_status = sync(self.conn, connector)
        return self.data_status

    def sales(self, days: int | None = None) -> pd.DataFrame:
        end = str(self.as_of)
        if days:
            start = str(self.as_of - dt.timedelta(days=days - 1))
            return self.q("SELECT sku_id, sold_at, qty, unit_price, promo_flag FROM sales "
                          "WHERE sold_at BETWEEN ? AND ?", (start, end))
        return self.q("SELECT sku_id, sold_at, qty, unit_price, promo_flag FROM sales WHERE sold_at <= ?", (end,))

    def snapshots(self) -> pd.DataFrame:
        return self.q("SELECT sku_id, snapshot_date, on_hand FROM inventory_snapshots WHERE snapshot_date <= ?",
                      (str(self.as_of),))

    def current_inventory(self) -> pd.DataFrame:
        df = self.q(
            "SELECT s.* FROM inventory_snapshots s JOIN (SELECT sku_id, MAX(snapshot_date) d FROM inventory_snapshots "
            "WHERE snapshot_date <= ? GROUP BY sku_id) m ON s.sku_id = m.sku_id AND s.snapshot_date = m.d",
            (str(self.inventory_date),),
        )
        return df.set_index("sku_id")

    @property
    def inventory_date(self):
        return self.today if self.settings.app_mode == "production" else self.as_of

    def _prepare_inventory(self, sku_id):
        cutoff = str(self.inventory_date)
        self.conn.execute(
            "INSERT OR IGNORE INTO inventory_snapshots(sku_id,snapshot_date,on_hand,on_order,reserved) "
            "SELECT sku_id,?,on_hand,on_order,reserved FROM inventory_snapshots WHERE sku_id=? "
            "AND snapshot_date<=? ORDER BY snapshot_date DESC LIMIT 1", (cutoff, sku_id, cutoff))
        return cutoff

    def weekly_history(self) -> pd.DataFrame:
        prods = self.products()
        sales = self.sales()
        start = pd.to_datetime(sales["sold_at"]).min() if len(sales) else pd.Timestamp(self.as_of)
        start = start - pd.Timedelta(days=start.weekday())
        Y, _ = build_weekly(sales, self.snapshots(), prods["sku_id"], start, pd.Timestamp(self.as_of),
                            categories=prods.set_index("sku_id")["category"])
        return Y

    def classes(self, Y: pd.DataFrame) -> pd.DataFrame:
        s = self.sales(364)
        rev = (s["qty"] * s["unit_price"]).groupby(s["sku_id"]).sum()
        return classify_skus(Y, rev)

    def static_features(self) -> pd.DataFrame:
        p = self.products().set_index("sku_id")
        return pd.DataFrame({"category_code": p["category"].astype("category").cat.codes})

    def model_selection(self) -> dict:
        df = self.q("SELECT demand_class, model_name FROM model_selection")
        sel = dict(zip(df["demand_class"], df["model_name"]))
        if self.model_override:
            allowed = set(self.model_override)
            fallback = "ma4" if "ma4" in allowed else self.model_override[0]
            sel = {c: (m if m in allowed else fallback) for c, m in {**fe.DEFAULT_SELECTION, **sel}.items()}
        return sel

    def save_model_selection(self, selection: dict) -> None:
        for c, (m, w) in selection.items():
            self.conn.execute("INSERT OR REPLACE INTO model_selection VALUES (?,?,?,?)", (c, m, w, _now()))
        self._commit()

    # ------------------------------------------------------------------ dự báo
    def _forecast_signature(self, horizon):
        revision = self.conn.execute("SELECT version FROM data_revisions WHERE name='forecast'").fetchone()[0]
        return hashlib.sha256(dumps([str(self.as_of), horizon, revision, self.model_override,
                                     FORECAST_CODE, FORECAST_LIBRARIES]).encode()).hexdigest()

    def run_forecast(self, sku_ids: list[str] | None = None, horizon: int | None = None, force: bool = False) -> dict:
        h = int(self.settings.horizon_weeks if horizon is None else horizon)
        if not 1 <= h <= 26:
            raise GuardrailError("Tầm dự báo phải từ 1 đến 26 tuần")
        signature = self._forecast_signature(h)
        cached = None if force else self.conn.execute("SELECT run_id FROM forecast_runs WHERE fingerprint=? ORDER BY rowid DESC LIMIT 1", (signature,)).fetchone()
        if cached:
            run_id = cached[0]
            fc = self.forecasts(run_id)
        else:
            Y = self.weekly_history()
            cls = self.classes(Y)
            ctx = {"static": self.static_features()}
            sigma = self._sigma_from_db(Y)
            fc = fe.forecast_skus(Y, cls, self.model_selection(), h, ctx, sigma=sigma,
                                  categories=self.products().set_index("sku_id")["category"])
            numeric = fc[['yhat', 'yhat_lower', 'yhat_upper']].to_numpy()
            if (not np.isfinite(numeric).all() or (numeric < 0).any() or
                    not ((fc['yhat_lower'] <= fc['yhat']) & (fc['yhat'] <= fc['yhat_upper'])).all()):
                raise GuardrailError("Dự báo có giá trị không hợp lệ; chưa lưu hoặc lập đơn")
            if self._forecast_signature(h) != signature:
                raise GuardrailError("Dữ liệu thay đổi khi chạy dự báo; hãy chạy lại với dữ liệu mới")
            run_id = "FC-" + uuid.uuid4().hex
            fc.insert(0, "run_id", run_id)
            with self.transaction():
                if self._forecast_signature(h) != signature:
                    raise GuardrailError("Dữ liệu vừa thay đổi; cần chạy lại dự báo")
                columns = list(fc.columns)
                self.conn.executemany(f"INSERT INTO forecasts({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                      [[str(v) if isinstance(v, dt.date) else v for v in row] for row in fc.itertuples(index=False, name=None)])
                self.conn.execute("INSERT INTO forecast_runs(run_id,created_at,as_of,horizon,note,fingerprint) VALUES (?,?,?,?,?,?)",
                                  (run_id, _now(), str(self.as_of), h, dumps(ctx.get("warnings", [])), signature))
                self.conn.executemany("INSERT INTO forecast_classes VALUES (?,?,?,?)",
                                      [(run_id, sku, r.abc_class, r.demand_class) for sku, r in cls.iterrows()])
        self._classes_cache = self.q("SELECT sku_id,abc_class,demand_class FROM forecast_classes WHERE run_id=?", (run_id,)).set_index('sku_id')
        self._forecast_run_id = run_id
        sub = fc if not sku_ids else fc[fc["sku_id"].isin(sku_ids)]
        nxt = sub[sub["horizon"] == 1]
        return dict(run_id=run_id, as_of=str(self.as_of), horizon_weeks=h, cached=bool(cached), n_skus=int(fc["sku_id"].nunique()),
                    models_used=fc.drop_duplicates("sku_id")["model_name"].value_counts().to_dict(),
                    next_week_total_units=round(float(nxt["yhat"].sum()), 1),
                    sample=nxt.nlargest(5, "yhat")[["sku_id", "yhat", "yhat_lower", "yhat_upper", "model_name"]]
                    .round(1).to_dict("records"))

    def _sigma_from_db(self, Y: pd.DataFrame) -> pd.Series:
        return fe.default_sigma(Y)

    def latest_run_id(self) -> str | None:
        if getattr(self, '_forecast_run_id', None):
            return self._forecast_run_id
        r = self.conn.execute("SELECT run_id FROM forecast_runs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
        return r[0] if r else None

    def forecasts(self, run_id: str | None = None) -> pd.DataFrame:
        run_id = run_id or self.latest_run_id()
        return self.q("SELECT * FROM forecasts WHERE run_id = ?", (run_id,))

    # ------------------------------------------------------------------ kế hoạch đặt hàng
    def compute_reorder_plan(self, policy_params: dict | None = None) -> dict:
        pp = policy_params or {}
        if set(pp) - {'review_days', 'service_levels'}:
            raise GuardrailError("Tham số chính sách không hợp lệ")
        review = float(pp.get('review_days', self.settings.review_period_days))
        if not math.isfinite(review) or not 1 <= review <= 30:
            raise GuardrailError("Chu kỳ xem xét phải từ 1 đến 30 ngày")
        run_id = self.latest_run_id() or self.run_forecast()["run_id"]
        forecast_run = self.conn.execute("SELECT horizon,fingerprint FROM forecast_runs WHERE run_id=?", (run_id,)).fetchone()
        if self.settings.app_mode == 'production' and forecast_run['fingerprint'] != self._forecast_signature(forecast_run['horizon']):
            raise GuardrailError("Dự báo không còn khớp dữ liệu; cần chạy dự báo mới")
        fc = self.forecasts(run_id)
        sigma = fe.weekly_sigma_from_interval(fc)
        wk = fc.pivot(index="sku_id", columns="horizon", values="yhat")
        inv = self.current_inventory()
        sp = self.effective_supplier_products()
        prods = self.products().set_index("sku_id")
        abc = self.q("SELECT sku_id,abc_class FROM forecast_classes WHERE run_id=?", (run_id,)).set_index('sku_id')
        if abc.empty:
            abc = None
        abc = abc["abc_class"] if abc is not None else prods["abc_class"]
        skus = [s for s in wk.index if s in sp.index and s in prods.index]
        items = pd.DataFrame(dict(
            sku_id=skus,
            weekly_fc=[wk.loc[s].to_numpy() for s in skus],
            sigma_week=sigma.reindex(skus).fillna(0).to_numpy(),
            on_hand=inv["on_hand"].reindex(skus).fillna(0).to_numpy(),
            on_order=inv["on_order"].reindex(skus).fillna(0).to_numpy(),
            reserved=inv["reserved"].reindex(skus).fillna(0).to_numpy(),
            lead_time=sp.loc[skus, "lead_time_days"].to_numpy(dtype=float),
            lead_time_std=sp.loc[skus, "lead_time_std_days"].to_numpy(dtype=float),
            abc_class=abc.reindex(skus).fillna("C").to_numpy(),
        ))
        sl = {**self.settings.service_levels, **pp.get("service_levels", {})}
        plan = compute_plan(items, float(pp.get("review_days", self.settings.review_period_days)), sl)
        plan_id = "PL-" + uuid.uuid4().hex[:8]
        df = plan.copy()
        df.insert(0, "run_id", run_id)
        df.insert(0, "plan_id", plan_id)
        df["created_at"] = _now()
        df = df.replace([np.inf], 9999.0)
        df.to_sql("reorder_plans", self.conn, if_exists="append", index=False)
        self._commit()
        need = plan[plan["q_raw"] > 0]
        risky = plan[plan["days_of_cover"] < plan["lead_time"]]
        return dict(plan_id=plan_id, forecast_run_id=run_id, n_skus=len(plan), n_skus_to_order=len(need),
                    n_skus_stockout_risk=len(risky),
                    stockout_risk_skus=risky.nsmallest(10, "days_of_cover")["sku_id"].tolist())

    def plan(self, plan_id: str | None = None) -> pd.DataFrame:
        if plan_id is None:
            r = self.conn.execute("SELECT plan_id FROM reorder_plans ORDER BY rowid DESC LIMIT 1").fetchone()
            plan_id = r[0] if r else None
        return self.q("SELECT * FROM reorder_plans WHERE plan_id = ?", (plan_id,))

    def monthly_avg_sales(self) -> pd.Series:
        s = self.sales(90)
        return s.groupby("sku_id")["qty"].sum() / 3.0

    def _constraints(self, budget: float | None = None) -> POConstraints:
        return POConstraints(
            weekly_budget=float(budget if budget is not None else self.settings.weekly_budget),
            max_qty_multiple_of_monthly=self.settings.max_qty_multiple_of_monthly,
            shelf_life_safety=self.settings.shelf_life_safety,
        )

    def blocked_lines(self) -> list[dict]:
        """SKU cần đặt theo kế hoạch gần nhất nhưng giới hạn không đủ 1 thùng; người quản lý quyết định."""
        blocked: list[dict] = []
        build_lines(self.plan(), self.products(), self.supplier_products(), self.monthly_avg_sales(),
                    self._constraints(), blocked)
        return blocked

    @atomic
    def build_purchase_orders(self, plan_id: str | None = None, budget: float | None = None) -> dict:
        self.check_freshness()
        if budget is not None and (not math.isfinite(budget) or budget < 0 or
                                  (budget == 0 and self.settings.app_mode == "production")):
            raise GuardrailError("Ngân sách đặt hàng không hợp lệ")
        plan = self.plan(plan_id)
        if plan.empty:
            raise ValueError("Không tìm thấy kế hoạch; hãy gọi compute_reorder_plan trước")
        plan_id = plan["plan_id"].iloc[0]
        classes = self.q("SELECT sku_id,abc_class FROM forecast_classes WHERE run_id=?", (plan['run_id'].iloc[0],))
        if not classes.empty:
            plan['abc_class'] = plan['sku_id'].map(classes.set_index('sku_id')['abc_class']).fillna('C')
        if self.conn.execute("SELECT 1 FROM purchase_orders WHERE status IN ('draft','pending_approval','approved') LIMIT 1").fetchone():
            raise GuardrailError("Đang có đơn mở; hãy xử lý hoặc hủy đợt cũ trước khi tạo thêm đơn")
        remaining = max(0.0, self.settings.weekly_budget - self.budget_committed())
        if remaining <= 0:
            raise GuardrailError("Đã hết ngân sách tuần")
        c = self._constraints(min(remaining, budget) if budget is not None else remaining)
        products = self.products().set_index("sku_id")
        res = build_purchase_orders(plan, self.products(), self.supplier_products(), self.suppliers(),
                                    self.monthly_avg_sales(), c, today=self.today)
        # hủy các PO nháp cũ chưa gửi duyệt để tránh trùng
        self.conn.execute("UPDATE purchase_orders SET status='cancelled' WHERE status='draft'")
        summaries = []
        for po in res["purchase_orders"]:
            po_id = "PO-" + uuid.uuid4().hex[:16].upper()
            po["po_id"] = po_id
            self.conn.execute(
                "INSERT INTO purchase_orders(po_id, plan_id, supplier_id, status, created_at, expected_delivery, "
                "total_amount, note) VALUES (?,?,?,?,?,?,?,?)",
                (po_id, plan_id, po["supplier_id"], "draft", _now(), po["expected_delivery"], po["total_amount"],
                 dumps(po["flags"])),
            )
            self.conn.execute("UPDATE purchase_orders SET budget_week=? WHERE po_id=?", (self.budget_week, po_id))
            for l in po["lines"]:
                self.conn.execute(
                    "INSERT INTO po_lines(po_id, sku_id, suggested_qty, final_qty, unit_cost, reason_json, flags_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (po_id, l["sku_id"], l["suggested_qty"], l["suggested_qty"], l["unit_cost"], dumps(l["reason"]),
                     dumps(l["flags"])),
                )
                product = products.loc[l["sku_id"]]
                self.conn.execute("UPDATE po_lines SET pack_size=?, unit=? WHERE po_id=? AND sku_id=?",
                                  (int(product["pack_size"]), product["unit"], po_id, l["sku_id"]))
            self._event(po_id, "created", "system", {"total_amount": po["total_amount"], "n_lines": len(po["lines"])})
            summaries.append(dict(po_id=po_id, supplier_id=po["supplier_id"], supplier_name=po["supplier_name"],
                                  n_lines=len(po["lines"]), total_amount=round(po["total_amount"]),
                                  expected_delivery=po["expected_delivery"], flags=po["flags"]))
        self._commit()
        return dict(plan_id=plan_id, purchase_orders=summaries, total_amount=round(res["total_amount"]),
                    budget=res["budget"], total_before_budget=round(res["total_before_budget"]),
                    cut_lines=res["cut_lines"], blocked_lines=res["blocked_lines"],
                    data_status=self.data_status)

    # ------------------------------------------------------------------ PO
    def get_po(self, po_id: str) -> dict:
        po = self.q("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,))
        if po.empty:
            raise KeyError(f"Không có đơn {po_id}")
        lines = self.q(
            "SELECT l.*, p.name, COALESCE(l.pack_size,p.pack_size) AS snapshot_pack, "
            "COALESCE(l.unit,p.unit) AS snapshot_unit FROM po_lines l JOIN products p ON p.sku_id = l.sku_id "
            "WHERE l.po_id = ?", (po_id,))
        d = po.iloc[0].to_dict()
        d["lines"] = lines.to_dict("records")
        for line in d["lines"]:
            line["pack_size"], line["unit"] = line.pop("snapshot_pack"), line.pop("snapshot_unit")
        return d

    def list_pos(self, status: str | None = None) -> pd.DataFrame:
        if status:
            return self.q("SELECT * FROM purchase_orders WHERE status = ? ORDER BY created_at", (status,))
        return self.q("SELECT * FROM purchase_orders ORDER BY created_at")

    def _recalc_total(self, po_id: str) -> float:
        tot = self.conn.execute("SELECT COALESCE(SUM(final_qty * unit_cost),0) FROM po_lines WHERE po_id = ?",
                                (po_id,)).fetchone()[0]
        self.conn.execute("UPDATE purchase_orders SET total_amount = ?, version=version+1 WHERE po_id = ?", (tot, po_id))
        return float(tot)

    def _event(self, po_id: str, event: str, actor: str, detail=None) -> None:
        self.conn.execute("INSERT INTO po_events(ts, po_id, event, actor, detail_json) VALUES (?,?,?,?,?)",
                          (_now(), po_id, event, actor, dumps(detail) if detail is not None else None))

    def po_history(self, po_id: str | None = None) -> pd.DataFrame:
        if po_id:
            return self.q("SELECT * FROM po_events WHERE po_id = ? ORDER BY id", (po_id,))
        return self.q("SELECT * FROM po_events ORDER BY id DESC LIMIT 500")

    def _check_line_update(self, po_id: str, sku_id: str, qty: float, unit: str) -> tuple[dict, float]:
        if isinstance(qty, bool):
            raise GuardrailError("Số lượng không được là giá trị đúng/sai")
        po = self.get_po(po_id)
        if po["status"] not in ("draft", "pending_approval"):
            raise GuardrailError(f"Đơn {po_id} đang ở trạng thái '{po['status']}', không thể sửa")
        line = next((l for l in po["lines"] if l["sku_id"] == sku_id), None)
        if line is None:
            raise GuardrailError(f"SKU {sku_id} không có trong đơn {po_id}")
        if unit not in ("unit", "pack", "thùng"):
            raise GuardrailError("Đơn vị không hợp lệ")
        units = float(qty) * (int(line["pack_size"]) if unit in ("pack", "thùng") else 1)
        if units < 0 or not math.isfinite(units):
            raise GuardrailError("Số lượng không hợp lệ (âm hoặc không xác định)")
        cap = max(self.settings.max_qty_multiple_of_monthly * float(self.monthly_avg_sales().get(sku_id, 0)),
                  3 * float(line["suggested_qty"]))
        if units > cap:
            raise GuardrailError(f"Số lượng {units:.0f} vượt hạn mức {cap:.0f} cho SKU {sku_id}")
        increase = (units - float(line["final_qty"])) * float(line["unit_cost"])
        budget = self.settings.weekly_budget
        if increase > 0 and budget > 0:  # ngân sách áp cho cả đợt đặt hàng (mọi đơn cùng plan_id)
            total = self.budget_committed()
            if total + increase > budget:
                raise GuardrailError(f"Tổng đợt đặt hàng sẽ là {fmt_vnd(total + increase)}, vượt ngân sách tuần "
                                     f"{fmt_vnd(budget)}. Quản lý có thể đổi ngân sách ở màn hình Cấu hình.")
        return line, units

    def _validate_order(self, po):
        products = self.products().set_index('sku_id')
        inventory = self.current_inventory()
        for line in po['lines']:
            qty, cost = float(line['final_qty']), float(line['unit_cost'])
            if not math.isfinite(qty) or not math.isfinite(cost) or qty < 0 or cost < 0:
                raise GuardrailError("Số lượng hoặc giá nhập không hợp lệ")
            if line['sku_id'] not in products.index or line['sku_id'] not in inventory.index:
                raise GuardrailError("Mặt hàng thiếu danh mục hoặc tồn kho; cần kiểm tra lại")
            reason = json.loads(line.get('reason_json') or '{}')
            daily = float(reason.get('forecast_daily_raw', reason.get('forecast_daily', 0)))
            shelf = products.loc[line['sku_id'], 'shelf_life_days']
            if daily > 0 and pd.notna(shelf) and float(shelf) > 0:
                stock = inventory.loc[line['sku_id']]
                cap = max(0, daily * float(shelf) * self.settings.shelf_life_safety - stock['on_hand'] - stock['on_order'])
                # forecast_daily trong lý do chỉ lưu 3 số lẻ; dung sai do làm tròn tối đa 0,0005/ngày.
                rounding = 0 if 'forecast_daily_raw' in reason else 0.0005 * float(shelf) * self.settings.shelf_life_safety
                if qty > cap + rounding + 1e-8:
                    raise GuardrailError(f"{line['name']}: vượt lượng bán được trước hạn dùng; cần lập lại đề xuất")

    @atomic
    def update_po_line(self, po_id: str, sku_id: str, qty: float, unit: str = "unit", actor: str = "agent") -> dict:
        line, units = self._check_line_update(po_id, sku_id, qty, unit)
        self.conn.execute("UPDATE po_lines SET final_qty = ? WHERE po_id = ? AND sku_id = ?", (units, po_id, sku_id))
        if units > line['final_qty']:
            self._validate_order(self.get_po(po_id))
        total = self._recalc_total(po_id)
        self._event(po_id, "line_updated", actor, {"sku_id": sku_id, "old_qty": line["final_qty"], "new_qty": units})
        self._commit()
        return dict(po_id=po_id, sku_id=sku_id, name=line["name"], old_qty=line["final_qty"], new_qty=units,
                    pack_size=int(line["pack_size"]), new_total_amount=round(total))

    def request_approval(self, po_ids: list[str], message: str | None = None, notifier=None) -> dict:
        sent = []
        for po_id in po_ids:
            po = self.get_po(po_id)
            if po["status"] not in ("draft", "pending_approval"):
                continue
            cur = self.conn.execute("UPDATE purchase_orders SET status='pending_approval' WHERE po_id = ? "
                                    "AND status IN ('draft','pending_approval')", (po_id,))
            if cur.rowcount != 1:
                continue
            self._event(po_id, "approval_requested", "agent", {"channel": getattr(notifier, "name", "none")})
            sent.append(po_id)
        self._commit()
        if notifier is not None and sent:
            notifier.send_approval_request(sent, message or self.raw_summary(sent))
        return dict(requested=sent, channel=getattr(notifier, "name", "none"))

    @atomic
    def approve(self, po_id: str, user: str, expected_version: int | None = None) -> dict:
        """Chỉ con người (API / Telegram / dashboard) được gọi – không phải tool của agent."""
        if not user or user.lower().startswith("agent"):
            raise GuardrailError("Chỉ người quản lý mới được duyệt đơn")
        po = self.get_po(po_id)
        if expected_version is not None and po['version'] != expected_version:
            raise GuardrailError("Đơn đã thay đổi; cần đọc lại trước khi duyệt")
        if self.settings.app_mode == 'production' and expected_version is None:
            raise GuardrailError("Duyệt đơn cần phiên bản đã được người quản lý xem")
        self.check_freshness()
        self._validate_order(po)
        if self.settings.weekly_budget > 0 and self.budget_committed() > self.settings.weekly_budget:
            raise GuardrailError("Tổng cam kết vượt ngân sách tuần")
        if self.settings.app_mode == 'production':
            if po['budget_week'] != self.budget_week or not any(l['final_qty'] > 0 for l in po['lines']):
                raise GuardrailError("Đơn trống hoặc thuộc kỳ cũ; cần lập lại đề xuất")
        if po["status"] not in ("draft", "pending_approval"):
            raise GuardrailError(f"Đơn {po_id} ở trạng thái '{po['status']}'")
        self.conn.execute("UPDATE purchase_orders SET status='approved', approved_by=?, approved_at=?, version=version+1 WHERE po_id=?",
                          (user, _now(), po_id))
        self._event(po_id, "approved", user)
        self._commit()
        self.log("manual", "approve", None, {"po_id": po_id}, None, user_action=f"approved by {user}")
        return dict(po_id=po_id, status="approved", approved_by=user)

    @atomic
    def reject(self, po_id: str, user: str, reason: str | None = None) -> dict:
        if not user or user.lower().startswith("agent"):
            raise GuardrailError("Chỉ người quản lý mới được từ chối đơn")
        po = self.get_po(po_id)
        dispatch = self.conn.execute("SELECT status FROM dispatches WHERE po_id=?", (po_id,)).fetchone()
        if dispatch and dispatch[0] in ("sending", "unknown", "sent"):
            raise GuardrailError("Đơn đang gửi hoặc chưa rõ kết quả; cần đối soát trước khi hủy")
        if po["status"] not in ("draft", "pending_approval", "approved"):
            raise GuardrailError(f"Đơn {po_id} ở trạng thái '{po['status']}'")
        self.conn.execute("UPDATE purchase_orders SET status='cancelled' WHERE po_id=?", (po_id,))
        self._event(po_id, "rejected", user, {"reason": reason})
        self._commit()
        self.log("manual", "reject", None, {"po_id": po_id}, None, user_action=f"rejected by {user}")
        return dict(po_id=po_id, status="cancelled")

    def _check_send(self, po_id: str, actor: str, validate: bool = True) -> dict:
        po = self.get_po(po_id)
        if po["status"] != "approved" or not po.get("approved_by"):
            self._event(po_id, "send_blocked", actor, {"status": po["status"]})
            self._commit()
            raise GuardrailError(f"Đơn {po_id} chưa được duyệt (trạng thái: {po['status']}) – không được gửi")
        if validate:
            self._validate_order(po)
        return po

    def send_po_to_supplier(self, po_id: str, sender=None, actor: str = "agent") -> dict:
        with self.transaction():
            po = self._check_send(po_id, actor)
            self.check_freshness()
            previous = self.conn.execute("SELECT status FROM dispatches WHERE po_id=?", (po_id,)).fetchone()
            if previous and previous[0] in ("sending", "unknown", "sent"):
                raise GuardrailError("Đơn đã gửi hoặc chưa rõ kết quả; cần đối soát, không tự gửi lại")
            sup = self.suppliers().set_index("supplier_id").loc[po["supplier_id"]]
            text = self.render_po_text(po, sup)
            self.conn.execute("INSERT INTO dispatches(po_id,status,channel,recipient,text,actor,updated_at) "
                              "VALUES (?,'sending',?,?,?,?,?) ON CONFLICT(po_id) DO UPDATE SET "
                              "status='sending',actor=excluded.actor,updated_at=excluded.updated_at,error=NULL, "
                              "channel=excluded.channel,recipient=excluded.recipient,text=excluded.text,provider_id=NULL",
                              (po_id, sup["contact_channel"], sup["contact_value"], text, actor, _now()))
        out = Path(self.settings.outbox_dir)
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{po_id}.txt"
        try:
            f.write_text(text, encoding="utf-8")
            result = sender.send_to_supplier(sup.to_dict(), text) if sender is not None else None
            simulated = self.settings.app_mode == "demo" and (sender is None or getattr(sender, "name", "") == "console")
            if result is None and not simulated:
                with self.transaction():
                    self.conn.execute("UPDATE dispatches SET status='exported',updated_at=? WHERE po_id=?", (_now(), po_id))
                    self._event(po_id, "exported", actor)
                return dict(po_id=po_id, status="exported", file=str(f), channel=sup["contact_channel"])
            if result is not None and not result.get("accepted"):
                raise GuardrailError("Kênh gửi chưa chấp nhận đơn")
        except BaseException as exc:
            with self.transaction():
                status = "failed" if isinstance(exc, GuardrailError) else "unknown"
                self.conn.execute("UPDATE dispatches SET status=?,error=?,updated_at=? WHERE po_id=?",
                                  (status, str(exc)[:300], _now(), po_id))
            raise
        with self.transaction():
            self._finish_dispatch(po_id, actor, (result or {}).get("provider_id", "demo"))
        return dict(po_id=po_id, status="sent", channel="demo" if simulated else sup["contact_channel"],
                    file=str(f), total_amount=round(float(po["total_amount"])), simulated=simulated)

    def _finish_dispatch(self, po_id: str, actor: str, provider_id: str):
        po = self._check_send(po_id, actor, validate=False)
        self.conn.execute("UPDATE purchase_orders SET status='sent',sent_at=?,version=version+1 WHERE po_id=?", (_now(), po_id))
        for line in po["lines"]:
            cutoff = self._prepare_inventory(line["sku_id"])
            cur = self.conn.execute(
                "UPDATE inventory_snapshots SET on_order=on_order+? WHERE sku_id=? AND snapshot_date="
                "(SELECT MAX(snapshot_date) FROM inventory_snapshots WHERE sku_id=? AND snapshot_date<=?)",
                (line["final_qty"], line["sku_id"], line["sku_id"], cutoff))
            if cur.rowcount != 1:
                raise GuardrailError("Thiếu tồn kho; cần đối soát trước khi chốt gửi")
        self.conn.execute("UPDATE dispatches SET status='sent',provider_id=?,updated_at=? WHERE po_id=?",
                          (str(provider_id), _now(), po_id))
        self._event(po_id, "sent", actor, {"provider_id": provider_id})

    @atomic
    def reconcile_dispatch(self, po_id: str, delivered: bool, user: str, evidence: str):
        if not user or user.lower().startswith("agent") or not evidence.strip():
            raise GuardrailError("Đối soát cần người quản lý và bằng chứng")
        row = self.conn.execute("SELECT status,updated_at FROM dispatches WHERE po_id=?", (po_id,)).fetchone()
        if row is None or row[0] not in ("exported", "unknown", "sending"):
            raise GuardrailError("Đơn không cần đối soát")
        if row[0] == 'sending' and dt.datetime.fromisoformat(_now()) - dt.datetime.fromisoformat(row[1]) < dt.timedelta(minutes=5):
            raise GuardrailError("Kênh gửi vẫn đang chờ phản hồi; chưa được đối soát hoặc gửi lại")
        if delivered:
            self._finish_dispatch(po_id, user, "manual:" + evidence[:200])
        else:
            self.conn.execute("UPDATE dispatches SET status='failed',updated_at=? WHERE po_id=?", (_now(), po_id))
        self._event(po_id, "dispatch_reconciled", user, {"delivered": delivered, "evidence": evidence[:500]})

    def _check_receipt(self, po_id: str, lines: dict[str, float] | None) -> tuple[dict, dict]:
        po = self.get_po(po_id)
        if po["status"] != "sent":
            raise GuardrailError(f"Đơn {po_id} chưa gửi NCC (trạng thái {po['status']})")
        # kiểm tra hết trước khi ghi: lỗi giữa chừng sẽ để lại tồn kho cập nhật dở dang
        unknown = set(lines or {}) - {l["sku_id"] for l in po["lines"]}
        if unknown:
            raise GuardrailError(f"SKU không có trong đơn {po_id}: {', '.join(sorted(unknown))}")
        if not lines:
            raise GuardrailError("Cần nhập rõ số lượng thực nhận; dòng không nêu được hiểu là chưa nhận")
        received = {l["sku_id"]: float(lines.get(l["sku_id"], 0)) for l in po["lines"]}
        for l in po["lines"]:
            previous = float(l["received_qty"]) if pd.notna(l["received_qty"]) else 0
            remaining = Decimal(str(l['final_qty'])) - Decimal(str(previous))
            got = received[l['sku_id']]
            if not math.isfinite(got) or got < 0 or Decimal(str(got)) > remaining:
                raise GuardrailError(f"Số lượng nhận của {l['sku_id']} phải từ 0 đến {remaining:g}")
        if not any(received.values()):
            raise GuardrailError("Phiếu nhận cần ít nhất một dòng có số lượng dương")
        return po, received

    @atomic
    def record_receipt(self, po_id: str, lines: dict[str, float] | None = None, actor: str = "warehouse",
                       receipt_id: str | None = None) -> dict:
        receipt_id = receipt_id or "RC-" + uuid.uuid4().hex
        payload = json.dumps(lines, sort_keys=True)
        existing = self.conn.execute("SELECT po_id,payload_json FROM receipts WHERE receipt_id=?", (receipt_id,)).fetchone()
        if existing:
            if existing[0] != po_id or existing[1] != payload:
                raise GuardrailError("Mã phiếu nhận đã dùng cho nội dung khác")
            return dict(po_id=po_id, status=self.get_po(po_id)["status"], receipt_id=receipt_id, replayed=True)
        po, received = self._check_receipt(po_id, lines)
        self.conn.execute("INSERT INTO receipts VALUES (?,?,?,?,?)", (receipt_id, po_id, _now(), actor, payload))
        diffs = []
        complete = True
        for l in po["lines"]:
            got = received[l["sku_id"]]
            previous = float(l["received_qty"]) if pd.notna(l["received_qty"]) else 0
            total = float(Decimal(str(previous)) + Decimal(str(got)))
            complete = complete and total >= l["final_qty"]
            self.conn.execute("UPDATE po_lines SET received_qty=? WHERE po_id=? AND sku_id=?", (total, po_id, l["sku_id"]))
            if got <= 0:
                continue
            cutoff = self._prepare_inventory(l["sku_id"])
            cur = self.conn.execute(
                "UPDATE inventory_snapshots SET on_hand = on_hand + ?, on_order = MAX(on_order - ?, 0) "
                "WHERE sku_id = ? AND snapshot_date = (SELECT MAX(snapshot_date) FROM inventory_snapshots "
                "WHERE sku_id = ? AND snapshot_date <= ?)",
                (got, got, l["sku_id"], l["sku_id"], cutoff))
            if cur.rowcount != 1:
                raise GuardrailError("Không tìm thấy tồn kho để ghi nhận; toàn bộ phiếu chưa được lưu")
            self.conn.execute("INSERT INTO inventory_events(reference,sku_id,event,qty,created_at,actor) VALUES (?,?,'receipt',?,?,?)",
                              (receipt_id, l["sku_id"], got, _now(), actor))
            if total != l["final_qty"]:
                diffs.append(dict(sku_id=l["sku_id"], ordered=l["final_qty"], received=total))
        status = "received" if complete else "sent"
        self.conn.execute("UPDATE purchase_orders SET status=?,version=version+1 WHERE po_id=?", (status, po_id))
        self._event(po_id, "received" if complete else "partial_received", actor, {"receipt_id": receipt_id, "discrepancies": diffs})
        if complete:
            self.conn.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)",
                              (po_id, po["supplier_id"], str(po["sent_at"])[:10], po["expected_delivery"], str(self.today)))
        self._commit()
        return dict(po_id=po_id, status=status, discrepancies=diffs, receipt_id=receipt_id, replayed=False)

    # ------------------------------------------------------------------ phiếu thay đổi chờ người xác nhận
    @atomic
    def propose_action(self, tool: str, args: dict, run_id: str = "manual", warnings: list[str] | None = None,
                       check: dict | None = None, request: dict | None = None) -> dict:
        """Agent chỉ được soạn phiếu; dữ liệu chỉ đổi trong confirm_action. Nội dung phiếu do code tạo từ CSDL."""
        po_id = args["po_id"]
        target = f"{tool}:{po_id}"
        if tool == "update_po_line":
            sku = args["sku_id"]
            line, units = self._check_line_update(po_id, sku, args["qty"], args.get("unit", "unit"))
            if units == line["final_qty"]:
                raise GuardrailError(f"{line['name']} trong đơn {po_id} đã có đúng số lượng này")
            target += f":{sku}"
            payload = dict(sku_id=sku, qty=units, before=line["final_qty"])
            packs = units / max(int(line["pack_size"]), 1)
            summary = (f"Sửa đơn {po_id}: {line['name']}\n{line['final_qty']:.10g} → {units:.10g} {line['unit']} "
                       f"({packs:.4g} thùng)")
        elif tool == "record_receipt":
            po, received = self._check_receipt(po_id, args.get("lines"))
            payload = dict(lines=received)
            summary = f"Nhập kho đơn {po_id}:\n" + "\n".join(
                f"• {l['name']}: đặt {l['final_qty']:.10g}, nhận {received[l['sku_id']]:.10g} {l['unit']}"
                for l in po["lines"])
        elif tool == "send_po_to_supplier":
            po = self._check_send(po_id, "agent")
            payload = {}
            name = self.suppliers().set_index("supplier_id")["name"].get(po["supplier_id"], po["supplier_id"])
            summary = f"Gửi đơn {po_id} cho {name}: {len(po['lines'])} mặt hàng, {fmt_vnd(po['total_amount'])}"
        else:
            raise GuardrailError(f"Không soạn được phiếu cho thao tác '{tool}'")
        payload["request"] = request or {}
        payload["version"] = self.get_po(po_id)["version"]
        action_id = "CH-" + uuid.uuid4().hex[:8].upper()
        # phiếu mới thay phiếu cũ cùng đối tượng, để không bấm nhầm thẻ cũ
        self.conn.execute("UPDATE pending_actions SET status='superseded' WHERE target=? AND status='pending'", (target,))
        self.conn.execute(
            "INSERT INTO pending_actions(id, created_at, run_id, tool, po_id, target, summary, payload_json, "
            "warnings_json, check_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,'pending')",
            (action_id, _now(), run_id, tool, po_id, target, summary, dumps(payload), dumps(warnings or []),
             dumps(check)))
        self._event(po_id, "change_proposed", "agent", {"id": action_id, "summary": summary})
        self._commit()
        return dict(proposal_id=action_id, status="awaiting_confirmation", summary=summary, warnings=warnings or [],
                    request=payload["request"])

    def pending_actions(self) -> list[dict]:
        rows = self.q("SELECT * FROM pending_actions WHERE status='pending' ORDER BY created_at, rowid").to_dict("records")
        out = [dict(proposal_id=r["id"], tool=r["tool"], po_id=r["po_id"], summary=r["summary"],
                    payload=json.loads(r["payload_json"]), warnings=json.loads(r["warnings_json"])) for r in rows]
        return [{**p, "request": p["payload"].get("request")} for p in out]

    def _claim_action(self, action_id: str, status: str, user: str) -> dict:
        if not user or user.lower().startswith("agent"):
            raise GuardrailError("Chỉ người quản lý mới được xác nhận hoặc hủy phiếu")
        # điều kiện status='pending' nằm trong chính câu UPDATE: bấm hai lần/hai nơi cũng chỉ một lần thành công
        cur = self.conn.execute("UPDATE pending_actions SET status=?, resolved_by=?, resolved_at=? "
                                "WHERE id=? AND status='pending'", (status, user, _now(), action_id))
        self._commit()
        if cur.rowcount != 1:
            raise GuardrailError("Phiếu không còn chờ xác nhận (đã xử lý, đã hủy hoặc đã có phiếu mới thay thế)")
        row = dict(self.conn.execute("SELECT * FROM pending_actions WHERE id=?", (action_id,)).fetchone())
        self.log("manual", f"change_{status}", None, {"id": action_id, "summary": row["summary"]}, None,
                 user_action=f"{action_id} {status} by {user}")
        return row

    def confirm_action(self, action_id: str, user: str, sender=None) -> dict:
        """Chỉ con người (Telegram / dashboard) được gọi – không phải tool của agent. Kiểm tra lại mọi giới hạn."""
        row = None
        try:
            with self.transaction():
                row = self._claim_action(action_id, "executing", user)
                po_id, p = row["po_id"], json.loads(row["payload_json"])
                po = self.get_po(po_id)
                if p.get("version", po["version"]) != po["version"]:
                    raise GuardrailError("Nội dung đơn đã đổi; hãy yêu cầu trợ lý soạn phiếu mới")
                if dt.datetime.fromisoformat(_now()) - dt.datetime.fromisoformat(row["created_at"]).replace(tzinfo=ZoneInfo("Asia/Ho_Chi_Minh")) > dt.timedelta(hours=24):
                    raise GuardrailError("Phiếu đã hết hạn; hãy soạn phiếu mới")
                if row["tool"] == "update_po_line":
                    line = next((l for l in po["lines"] if l["sku_id"] == p["sku_id"]), None)
                    if line is None or line["final_qty"] != p["before"]:
                        raise GuardrailError("Số lượng đã đổi sau khi soạn phiếu; hãy soạn phiếu mới")
                    res = self.update_po_line(po_id, p["sku_id"], p["qty"], actor=user)
                elif row["tool"] == "record_receipt":
                    res = self.record_receipt(po_id, p["lines"], actor=user, receipt_id=action_id)
                if row["tool"] != "send_po_to_supplier":
                    self.conn.execute("UPDATE pending_actions SET status='done' WHERE id=?", (action_id,))
            if row["tool"] == "send_po_to_supplier":
                res = self.send_po_to_supplier(po_id, sender, actor=user)
                self.conn.execute("UPDATE pending_actions SET status='done' WHERE id=?", (action_id,))
                self._commit()
        except Exception as exc:
            if row is not None:
                with self.transaction():
                    self.conn.execute("UPDATE pending_actions SET status='failed',resolved_by=?,resolved_at=? WHERE id=?",
                                      (user, _now(), action_id))
                    self.log('manual', 'change_failed', None, {'id': action_id}, {'error': str(exc)}, user_action=user)
            raise
        return res

    @atomic
    def cancel_action(self, action_id: str, user: str) -> None:
        self._claim_action(action_id, "cancelled", user)

    # ------------------------------------------------------------------ đọc / giải thích
    def inventory_status(self, sku_ids: list[str] | None = None) -> list[dict]:
        inv = self.current_inventory()
        prods = self.products().set_index("sku_id")
        sp = self.effective_supplier_products()
        s = self.sales(28)
        avg = s.groupby("sku_id")["qty"].sum() / 28.0
        skus = sku_ids or list(prods.index)
        rows = []
        for sku in skus:
            if sku not in prods.index:
                rows.append(dict(sku_id=sku, error="SKU không tồn tại"))
                continue
            d = float(avg.get(sku, 0.0))
            oh = float(inv["on_hand"].get(sku, 0.0))
            L = float(sp["lead_time_days"].get(sku, 0.0))
            cover = oh / d if d > 0 else None
            rows.append(dict(sku_id=sku, name=prods.loc[sku, "name"], unit=prods.loc[sku, "unit"],
                             on_hand=oh, on_order=float(inv["on_order"].get(sku, 0.0)),
                             avg_daily_sales_28d=round(d, 2), avg_window_days=28, days_of_cover=None if cover is None else round(cover, 1),
                             lead_time_days=L, at_risk=bool(cover is not None and cover < L)))
        return rows

    def sales_history(self, sku_id: str, days: int = 28) -> dict:
        if not 1 <= days <= 730:
            raise GuardrailError("Khoảng lịch sử phải từ 1 đến 730 ngày")
        start = str(self.as_of - dt.timedelta(days=days - 1))
        s = self.q("SELECT sku_id,sold_at,qty,unit_price,promo_flag FROM sales WHERE sku_id=? AND sold_at BETWEEN ? AND ?",
                   (sku_id, start, str(self.as_of)))
        idx = pd.date_range(self.as_of - dt.timedelta(days=days - 1), self.as_of)
        daily = s.groupby(pd.to_datetime(s["sold_at"]))["qty"].sum().reindex(idx, fill_value=0)
        weekly = daily.groupby(np.arange(len(daily))[::-1] // 7).sum()[::-1]
        return dict(sku_id=sku_id, days=days, total=float(daily.sum()), daily_avg=round(float(daily.mean()), 2),
                    last_7_days=daily.iloc[-7:].astype(float).tolist(), weekly_totals_oldest_first=weekly.tolist())

    def search_products(self, query: str, limit: int = 5) -> list[dict]:
        from .agent.textutil import match_score

        prods = self.products()
        open_lines = self.q(
            "SELECT l.po_id, l.sku_id, l.final_qty, o.status FROM po_lines l JOIN purchase_orders o "
            "ON o.po_id = l.po_id WHERE o.status IN ('draft','pending_approval','approved')")
        prods["score"] = prods["name"].map(lambda n: match_score(query, n))
        # ưu tiên nhẹ SKU đang có trong đơn mở (người dùng thường hỏi về đơn đề xuất)
        prods["score"] += np.where(prods["score"] > 0, 0.2 * prods["sku_id"].isin(open_lines["sku_id"]), 0)
        prods = prods[prods["score"] > 0].sort_values("score", ascending=False).head(limit)
        out = []
        for r in prods.itertuples():
            ol = open_lines[open_lines["sku_id"] == r.sku_id]
            lines = [dict(po_id=l.po_id, final_qty=l.final_qty, unit=r.unit,
                          packs=round(l.final_qty / max(int(r.pack_size), 1), 2), status=l.status)
                     for l in ol.itertuples()]
            out.append(dict(sku_id=r.sku_id, name=r.name, unit=r.unit, pack_size=int(r.pack_size),
                            category=r.category, match_score=round(float(r.score), 2),
                            open_po_lines=lines))
        return out

    def explain_line(self, po_id: str, sku_id: str) -> dict:
        po = self.get_po(po_id)
        line = next((l for l in po["lines"] if l["sku_id"] == sku_id), None)
        if line is None:
            raise KeyError(f"SKU {sku_id} không có trong đơn {po_id}")
        reason = json.loads(line["reason_json"] or "{}")
        origin = self.conn.execute("SELECT run_id FROM reorder_plans WHERE plan_id=? LIMIT 1", (po['plan_id'],)).fetchone()
        fc = self.forecasts(origin[0] if origin else None)
        f = fc[fc["sku_id"] == sku_id].sort_values("horizon")
        hist = self.sales_history(sku_id, 28)
        lead = self.effective_supplier_products().loc[sku_id]
        return dict(po_id=po_id, sku_id=sku_id, name=line["name"], unit=line["unit"], pack_size=int(line["pack_size"]),
                    suggested_qty=line["suggested_qty"], final_qty=line["final_qty"],
                    packs=round(line["final_qty"] / max(int(line["pack_size"]), 1), 2),
                    unit_cost=line["unit_cost"], amount=round(line["final_qty"] * line["unit_cost"]),
                    flags=json.loads(line["flags_json"] or "[]"), calculation=reason,
                    lead_time_info=_jsonable(dict(declared_days=lead["declared_lead_time_days"],
                                                  observed_avg_days=lead["observed_lead_time_days"],
                                                  n_deliveries=lead["n_deliveries"],
                                                  used_days=reason.get("lead_time_days"))),
                    forecast_next_weeks=[round(x, 1) for x in f["yhat"].tolist()],
                    forecast_model=f["model_name"].iloc[0] if len(f) else None,
                    sales_last_4_weeks=hist["weekly_totals_oldest_first"])

    def flagged_texts(self) -> set:
        """Tên hàng/ghi chú NCC bị Jev chấm là giống câu lệnh."""
        from .agent.jev import YES

        return set(self.q("SELECT text FROM text_checks WHERE score >= ?", (YES,))["text"])

    def detect_anomalies(self, spike_ratio: float = 1.4, min_units: float = 5) -> dict:
        s = self.sales(63)
        s["sold_at"] = pd.to_datetime(s["sold_at"])
        end = pd.Timestamp(self.as_of)
        last = s[s["sold_at"] > end - pd.Timedelta(days=7)].groupby("sku_id")["qty"].sum()
        prev = s[s["sold_at"] <= end - pd.Timedelta(days=7)].groupby("sku_id")["qty"].sum() / 8.0
        prods = self.products().set_index("sku_id")
        open_qty = self.q("SELECT l.sku_id, SUM(l.final_qty) AS qty FROM po_lines l JOIN purchase_orders o "
                          "ON o.po_id = l.po_id WHERE o.status IN ('draft','pending_approval','approved') "
                          "GROUP BY l.sku_id").set_index("sku_id")["qty"]
        spikes, drops = [], []
        for sku in prods.index:
            a, b = float(last.get(sku, 0)), float(prev.get(sku, 0))
            if a >= min_units and a >= spike_ratio * max(b, 0.5):
                spikes.append(dict(sku_id=sku, name=prods.loc[sku, "name"], last_week=a, avg_prev_8_weeks=round(b, 1),
                                   change_pct=round((a / b - 1) * 100) if b > 0 else None,
                                   open_order_qty=float(open_qty.get(sku, 0))))
            elif b >= min_units and a <= 0.4 * b:
                drops.append(dict(sku_id=sku, name=prods.loc[sku, "name"], last_week=a, avg_prev_8_weeks=round(b, 1),
                                  change_pct=round((a / b - 1) * 100)))
        late = []
        dv = self.q("SELECT * FROM deliveries WHERE received_date IS NOT NULL ORDER BY order_date")
        sup = self.suppliers().set_index("supplier_id")
        for sid, g in dv.groupby("supplier_id"):
            g = g.tail(3)
            # trễ = nhận sau ngày hẹn quá 1 ngày (dung sai giao hàng)
            n_late = int((pd.to_datetime(g["received_date"]) > pd.to_datetime(g["expected_date"])
                          + pd.Timedelta(days=1)).sum())
            delay = (pd.to_datetime(g["received_date"]) - pd.to_datetime(g["expected_date"])).dt.days.clip(lower=0)
            if n_late >= 2:
                late.append(dict(supplier_id=sid, name=sup.loc[sid, "name"] if sid in sup.index else sid,
                                 late_deliveries_last_3=n_late, avg_delay_days=round(float(delay.mean()), 1)))
        risk = [r for r in self.inventory_status() if r.get("at_risk")]
        suspicious = []
        from .agent.guardrails import looks_like_injection

        flagged = self.flagged_texts()
        for sku, row in prods.iterrows():
            if row["name"] in flagged or looks_like_injection(str(row["name"])):
                suspicious.append(dict(sku_id=sku, field="name", note="Tên sản phẩm chứa nội dung giống câu lệnh"))
        for sid, row in sup.iterrows():
            if row.get("note") in flagged or looks_like_injection(str(row.get("note") or "")):
                suspicious.append(dict(supplier_id=sid, field="note", note="Ghi chú NCC chứa nội dung giống câu lệnh"))
        spikes.sort(key=lambda x: -(x["last_week"] / max(x["avg_prev_8_weeks"], 0.5)))
        return dict(sales_spikes=spikes[:10], sales_drops=drops[:10], late_suppliers=late,
                    stockout_risk=sorted(risk, key=lambda r: r["days_of_cover"] or 0)[:10],
                    blocked_lines=self.blocked_lines(), suspicious_text=suspicious, data_status=self.data_status)

    # ------------------------------------------------------------------ văn bản
    def raw_summary(self, po_ids: list[str] | None = None) -> str:
        """Bảng đề xuất dạng thô (dùng khi LLM lỗi)."""
        pos = self.list_pos()
        if po_ids:
            pos = pos[pos["po_id"].isin(po_ids)]
        else:
            pos = pos[pos["status"].isin(["draft", "pending_approval"])]
        sup = self.suppliers().set_index("supplier_id")["name"]
        lines = [f"Đề xuất {len(pos)} đơn hàng, tổng {fmt_vnd(pos['total_amount'].sum())}:"]
        for r in pos.itertuples():
            lines.append(f"- {r.po_id} | {sup.get(r.supplier_id, r.supplier_id)} | {fmt_vnd(r.total_amount)} | "
                         f"giao dự kiến {r.expected_delivery}")
        blocked = self.blocked_lines()
        if blocked:
            lines.append(f"⚠ {len(blocked)} mặt hàng cần đặt nhưng chưa có trong đơn, cần bạn quyết định:")
            lines += [f"- {b['name']}: {'; '.join(BLOCK_REASONS[x] for x in b['reasons'])}" for b in blocked]
        return "\n".join(lines)

    def render_po_text(self, po: dict, sup) -> str:
        lines = [f"ĐƠN ĐẶT HÀNG {po['po_id']}", f"Kính gửi: {sup['name']}", f"Từ: {self.settings.store_name}",
                 f"Ngày đặt: {self.today}  ·  Ngày giao mong muốn: {po['expected_delivery']}", ""]
        for i, l in enumerate(po["lines"], 1):
            packs = l["final_qty"] / max(int(l["pack_size"]), 1)
            lines.append(f"{i}. {l['name']} – {l['final_qty']:.0f} {l['unit']} ({packs:g} thùng × {l['pack_size']})")
        lines += ["", f"Tổng giá trị (giá nhập): {fmt_vnd(po['total_amount'])}", "Xin cảm ơn!"]
        return "\n".join(lines)


def fmt_vnd(x: float) -> str:
    return f"{float(x):,.0f}đ".replace(",", ".")
