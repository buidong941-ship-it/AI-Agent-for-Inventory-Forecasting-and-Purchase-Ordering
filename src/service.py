"""Lớp nghiệp vụ trung tâm: dùng chung cho Agent tools, API, dashboard, scheduler.

Mọi con số (dự báo, SS, ROP, số lượng đặt) đều được tính ở đây bằng code – không do LLM tính.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Settings, get_settings
from .db.schema import connect, init_db
from .etl.connectors import BaseConnector, sync
from .forecasting import engine as fe
from .forecasting.classify import classify_skus
from .forecasting.preprocess import build_weekly
from .inventory.policy import compute_plan
from .po_builder.builder import POConstraints, build_purchase_orders

PO_STATUSES = ("draft", "pending_approval", "approved", "sent", "received", "cancelled")


class GuardrailError(Exception):
    """Hành động bị chặn bởi guardrail."""


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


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


class InventoryService:
    def __init__(self, db_path: str | None = None, settings: Settings | None = None, as_of: str | None = None,
                 model_names: list[str] | None = None):
        self.settings = settings or get_settings()
        self.db_path = db_path or self.settings.db_path
        self.conn = connect(self.db_path)
        init_db(self.conn)
        self._as_of = as_of
        self.model_override = model_names  # giới hạn mô hình (dùng cho test nhanh)
        self.data_status = {"status": "ok"}
        self.apply_config()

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

    def set_config(self, values: dict, user: str) -> dict:
        changed = {}
        old = self.get_config()
        for k, v in values.items():
            if k not in self.CONFIG_KEYS:
                raise GuardrailError(f"Không có tham số cấu hình '{k}'")
            v = self.CONFIG_KEYS[k](v)
            if k.startswith("service_level_") and not 0.5 <= v < 1:
                raise GuardrailError("Mức phục vụ phải trong [0.5, 1)")
            if k in ("weekly_budget", "review_period_days", "max_qty_multiple_of_monthly") and v <= 0:
                raise GuardrailError(f"{k} phải > 0")
            if old.get(k) != v:
                changed[k] = {"old": old.get(k), "new": v}
                self.conn.execute("INSERT OR REPLACE INTO app_config VALUES (?,?,?,?)", (k, str(v), user, _now()))
        self.conn.commit()
        self.apply_config()
        if changed:
            self.log("manual", "config_change", None, changed, None, user_action=f"config changed by {user}")
        return changed

    def update_master_data(self, table: str, df: pd.DataFrame, user: str) -> int:
        """Cập nhật nhà cung cấp / thông tin hàng – NCC (lead time, MOQ, quy cách thùng) từ dashboard."""
        allowed = {
            "suppliers": (["supplier_id"], ["name", "contact_channel", "contact_value", "order_cutoff_day",
                                            "min_order_value", "note"]),
            "supplier_products": (["supplier_id", "sku_id"], ["cost_price", "moq", "lead_time_days",
                                                               "lead_time_std_days", "is_preferred"]),
            "products": (["sku_id"], ["name", "pack_size", "shelf_life_days", "unit_price", "is_active"]),
        }
        if table not in allowed:
            raise GuardrailError("Bảng không được phép sửa")
        keys, cols = allowed[table]
        n = 0
        for r in df.to_dict("records"):
            for c in ("pack_size", "moq", "lead_time_days", "lead_time_std_days", "cost_price"):
                if c in r and r[c] is not None and float(r[c]) < 0:
                    raise GuardrailError(f"{c} không được âm")
            sets = ", ".join(f"{c} = ?" for c in cols if c in r)
            where = " AND ".join(f"{k} = ?" for k in keys)
            vals = [r[c] for c in cols if c in r] + [r[k] for k in keys]
            vals = [v.item() if hasattr(v, "item") else (None if isinstance(v, float) and math.isnan(v) else v)
                    for v in vals]
            n += self.conn.execute(f"UPDATE {table} SET {sets} WHERE {where}", vals).rowcount
        self.conn.commit()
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
             dumps(out)[:20000] if out is not None else None, user_action),
        )
        self.conn.commit()

    @property
    def as_of(self) -> dt.date:
        if self._as_of:
            return pd.Timestamp(self._as_of).date()
        last = self.conn.execute("SELECT MAX(sold_at) FROM sales").fetchone()[0]
        return pd.Timestamp(last).date() if last else dt.date.today()

    @property
    def today(self) -> dt.date:
        return self.as_of + dt.timedelta(days=1)

    def products(self) -> pd.DataFrame:
        return self.q("SELECT * FROM products WHERE is_active = 1")

    def supplier_products(self) -> pd.DataFrame:
        return self.q("SELECT * FROM supplier_products")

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
            (str(self.as_of),),
        )
        return df.set_index("sku_id")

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
        self.conn.commit()

    # ------------------------------------------------------------------ dự báo
    def run_forecast(self, sku_ids: list[str] | None = None, horizon: int | None = None) -> dict:
        h = int(horizon or self.settings.horizon_weeks)
        Y = self.weekly_history()
        cls = self.classes(Y)
        ctx = {"static": self.static_features()}
        sigma = self._sigma_from_db(Y)
        fc = fe.forecast_skus(Y, cls, self.model_selection(), h, ctx, sigma=sigma,
                              categories=self.products().set_index("sku_id")["category"])
        run_id = "FC-" + uuid.uuid4().hex[:8]
        fc.insert(0, "run_id", run_id)
        fc.to_sql("forecasts", self.conn, if_exists="append", index=False)
        self.conn.execute("INSERT INTO forecast_runs VALUES (?,?,?,?,?)",
                          (run_id, _now(), str(self.as_of), h, dumps(ctx.get("warnings", []))))
        self.conn.commit()
        self._classes_cache = cls
        sub = fc if not sku_ids else fc[fc["sku_id"].isin(sku_ids)]
        nxt = sub[sub["horizon"] == 1]
        return dict(run_id=run_id, as_of=str(self.as_of), horizon_weeks=h, n_skus=int(fc["sku_id"].nunique()),
                    models_used=fc.drop_duplicates("sku_id")["model_name"].value_counts().to_dict(),
                    next_week_total_units=round(float(nxt["yhat"].sum()), 1),
                    sample=nxt.nlargest(5, "yhat")[["sku_id", "yhat", "yhat_lower", "yhat_upper", "model_name"]]
                    .round(1).to_dict("records"))

    def _sigma_from_db(self, Y: pd.DataFrame) -> pd.Series:
        return fe.default_sigma(Y)

    def latest_run_id(self) -> str | None:
        r = self.conn.execute("SELECT run_id FROM forecast_runs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
        return r[0] if r else None

    def forecasts(self, run_id: str | None = None) -> pd.DataFrame:
        run_id = run_id or self.latest_run_id()
        return self.q("SELECT * FROM forecasts WHERE run_id = ?", (run_id,))

    # ------------------------------------------------------------------ kế hoạch đặt hàng
    def compute_reorder_plan(self, policy_params: dict | None = None) -> dict:
        pp = policy_params or {}
        run_id = self.latest_run_id() or self.run_forecast()["run_id"]
        fc = self.forecasts(run_id)
        sigma = fe.weekly_sigma_from_interval(fc)
        wk = fc.pivot(index="sku_id", columns="horizon", values="yhat")
        inv = self.current_inventory()
        sp = self.supplier_products().sort_values("is_preferred", ascending=False).drop_duplicates("sku_id")
        sp = sp.set_index("sku_id")
        prods = self.products().set_index("sku_id")
        abc = getattr(self, "_classes_cache", None)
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
        self.conn.commit()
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

    def build_purchase_orders(self, plan_id: str | None = None, budget: float | None = None) -> dict:
        plan = self.plan(plan_id)
        if plan.empty:
            raise ValueError("Không tìm thấy kế hoạch; hãy gọi compute_reorder_plan trước")
        plan_id = plan["plan_id"].iloc[0]
        c = POConstraints(
            weekly_budget=float(budget if budget is not None else self.settings.weekly_budget),
            max_qty_multiple_of_monthly=self.settings.max_qty_multiple_of_monthly,
            shelf_life_safety=self.settings.shelf_life_safety,
        )
        res = build_purchase_orders(plan, self.products(), self.supplier_products(), self.suppliers(),
                                    self.monthly_avg_sales(), c, today=self.today)
        # hủy các PO nháp cũ chưa gửi duyệt để tránh trùng
        self.conn.execute("UPDATE purchase_orders SET status='cancelled' WHERE status='draft'")
        summaries = []
        for po in res["purchase_orders"]:
            po_id = "PO-" + uuid.uuid4().hex[:6].upper()
            po["po_id"] = po_id
            self.conn.execute(
                "INSERT INTO purchase_orders(po_id, plan_id, supplier_id, status, created_at, expected_delivery, "
                "total_amount, note) VALUES (?,?,?,?,?,?,?,?)",
                (po_id, plan_id, po["supplier_id"], "draft", _now(), po["expected_delivery"], po["total_amount"],
                 dumps(po["flags"])),
            )
            for l in po["lines"]:
                self.conn.execute(
                    "INSERT INTO po_lines(po_id, sku_id, suggested_qty, final_qty, unit_cost, reason_json, flags_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (po_id, l["sku_id"], l["suggested_qty"], l["suggested_qty"], l["unit_cost"], dumps(l["reason"]),
                     dumps(l["flags"])),
                )
            self._event(po_id, "created", "system", {"total_amount": po["total_amount"], "n_lines": len(po["lines"])})
            summaries.append(dict(po_id=po_id, supplier_id=po["supplier_id"], supplier_name=po["supplier_name"],
                                  n_lines=len(po["lines"]), total_amount=round(po["total_amount"]),
                                  expected_delivery=po["expected_delivery"], flags=po["flags"]))
        self.conn.commit()
        return dict(plan_id=plan_id, purchase_orders=summaries, total_amount=round(res["total_amount"]),
                    budget=res["budget"], total_before_budget=round(res["total_before_budget"]),
                    cut_lines=res["cut_lines"], data_status=self.data_status)

    # ------------------------------------------------------------------ PO
    def get_po(self, po_id: str) -> dict:
        po = self.q("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,))
        if po.empty:
            raise KeyError(f"Không có đơn {po_id}")
        lines = self.q(
            "SELECT l.*, p.name, p.pack_size, p.unit FROM po_lines l JOIN products p ON p.sku_id = l.sku_id "
            "WHERE l.po_id = ?", (po_id,))
        d = po.iloc[0].to_dict()
        d["lines"] = lines.to_dict("records")
        return d

    def list_pos(self, status: str | None = None) -> pd.DataFrame:
        if status:
            return self.q("SELECT * FROM purchase_orders WHERE status = ? ORDER BY created_at", (status,))
        return self.q("SELECT * FROM purchase_orders ORDER BY created_at")

    def _recalc_total(self, po_id: str) -> float:
        tot = self.conn.execute("SELECT COALESCE(SUM(final_qty * unit_cost),0) FROM po_lines WHERE po_id = ?",
                                (po_id,)).fetchone()[0]
        self.conn.execute("UPDATE purchase_orders SET total_amount = ? WHERE po_id = ?", (tot, po_id))
        return float(tot)

    def _event(self, po_id: str, event: str, actor: str, detail=None) -> None:
        self.conn.execute("INSERT INTO po_events(ts, po_id, event, actor, detail_json) VALUES (?,?,?,?,?)",
                          (_now(), po_id, event, actor, dumps(detail) if detail is not None else None))

    def po_history(self, po_id: str | None = None) -> pd.DataFrame:
        if po_id:
            return self.q("SELECT * FROM po_events WHERE po_id = ? ORDER BY id", (po_id,))
        return self.q("SELECT * FROM po_events ORDER BY id DESC LIMIT 500")

    def update_po_line(self, po_id: str, sku_id: str, qty: float, unit: str = "unit", actor: str = "agent") -> dict:
        po = self.get_po(po_id)
        if po["status"] not in ("draft", "pending_approval"):
            raise GuardrailError(f"Đơn {po_id} đang ở trạng thái '{po['status']}', không thể sửa")
        line = next((l for l in po["lines"] if l["sku_id"] == sku_id), None)
        if line is None:
            raise GuardrailError(f"SKU {sku_id} không có trong đơn {po_id}")
        units = float(qty) * (int(line["pack_size"]) if unit in ("pack", "thùng") else 1)
        if units < 0 or not math.isfinite(units):
            raise GuardrailError("Số lượng không hợp lệ (âm hoặc không xác định)")
        cap = max(self.settings.max_qty_multiple_of_monthly * float(self.monthly_avg_sales().get(sku_id, 0)),
                  3 * float(line["suggested_qty"]))
        if units > cap:
            raise GuardrailError(f"Số lượng {units:.0f} vượt hạn mức {cap:.0f} cho SKU {sku_id}")
        self.conn.execute("UPDATE po_lines SET final_qty = ? WHERE po_id = ? AND sku_id = ?", (units, po_id, sku_id))
        total = self._recalc_total(po_id)
        self._event(po_id, "line_updated", actor, {"sku_id": sku_id, "old_qty": line["final_qty"], "new_qty": units})
        self.conn.commit()
        return dict(po_id=po_id, sku_id=sku_id, name=line["name"], old_qty=line["final_qty"], new_qty=units,
                    pack_size=int(line["pack_size"]), new_total_amount=round(total))

    def request_approval(self, po_ids: list[str], message: str | None = None, notifier=None) -> dict:
        sent = []
        for po_id in po_ids:
            po = self.get_po(po_id)
            if po["status"] not in ("draft", "pending_approval"):
                continue
            self.conn.execute("UPDATE purchase_orders SET status='pending_approval' WHERE po_id = ?", (po_id,))
            self._event(po_id, "approval_requested", "agent", {"channel": getattr(notifier, "name", "none")})
            sent.append(po_id)
        self.conn.commit()
        if notifier is not None and sent:
            notifier.send_approval_request(sent, message or self.raw_summary(sent))
        return dict(requested=sent, channel=getattr(notifier, "name", "none"))

    def approve(self, po_id: str, user: str) -> dict:
        """Chỉ con người (API / Telegram / dashboard) được gọi – không phải tool của agent."""
        if not user or user.lower().startswith("agent"):
            raise GuardrailError("Chỉ người quản lý mới được duyệt đơn")
        po = self.get_po(po_id)
        if po["status"] not in ("draft", "pending_approval"):
            raise GuardrailError(f"Đơn {po_id} ở trạng thái '{po['status']}'")
        self.conn.execute("UPDATE purchase_orders SET status='approved', approved_by=?, approved_at=? WHERE po_id=?",
                          (user, _now(), po_id))
        self._event(po_id, "approved", user)
        self.conn.commit()
        self.log("manual", "approve", None, {"po_id": po_id}, None, user_action=f"approved by {user}")
        return dict(po_id=po_id, status="approved", approved_by=user)

    def reject(self, po_id: str, user: str, reason: str | None = None) -> dict:
        if not user or user.lower().startswith("agent"):
            raise GuardrailError("Chỉ người quản lý mới được từ chối đơn")
        po = self.get_po(po_id)
        if po["status"] not in ("draft", "pending_approval", "approved"):
            raise GuardrailError(f"Đơn {po_id} ở trạng thái '{po['status']}'")
        self.conn.execute("UPDATE purchase_orders SET status='cancelled' WHERE po_id=?", (po_id,))
        self._event(po_id, "rejected", user, {"reason": reason})
        self.conn.commit()
        self.log("manual", "reject", None, {"po_id": po_id}, None, user_action=f"rejected by {user}")
        return dict(po_id=po_id, status="cancelled")

    def send_po_to_supplier(self, po_id: str, sender=None, actor: str = "agent") -> dict:
        po = self.get_po(po_id)
        if po["status"] != "approved" or not po.get("approved_by"):
            self._event(po_id, "send_blocked", actor, {"status": po["status"]})
            self.conn.commit()
            raise GuardrailError(f"Đơn {po_id} chưa được duyệt (trạng thái: {po['status']}) – không được gửi")
        sup = self.suppliers().set_index("supplier_id").loc[po["supplier_id"]]
        text = self.render_po_text(po, sup)
        out = Path(self.settings.outbox_dir)
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{po_id}.txt"
        f.write_text(text, encoding="utf-8")
        if sender is not None:
            sender.send_to_supplier(sup.to_dict(), text)
        self.conn.execute("UPDATE purchase_orders SET status='sent', sent_at=? WHERE po_id=?", (_now(), po_id))
        # cập nhật hàng đang về
        for l in po["lines"]:
            self.conn.execute(
                "UPDATE inventory_snapshots SET on_order = on_order + ? WHERE sku_id = ? AND snapshot_date = "
                "(SELECT MAX(snapshot_date) FROM inventory_snapshots WHERE sku_id = ? AND snapshot_date <= ?)",
                (l["final_qty"], l["sku_id"], l["sku_id"], str(self.as_of)))
        self._event(po_id, "sent", actor, {"channel": sup["contact_channel"]})
        self.conn.commit()
        return dict(po_id=po_id, status="sent", channel=sup["contact_channel"], contact=sup["contact_value"],
                    file=str(f), total_amount=round(float(po["total_amount"])))

    def record_receipt(self, po_id: str, lines: dict[str, float] | None = None) -> dict:
        po = self.get_po(po_id)
        if po["status"] != "sent":
            raise GuardrailError(f"Đơn {po_id} chưa gửi NCC (trạng thái {po['status']})")
        diffs = []
        for l in po["lines"]:
            got = float((lines or {}).get(l["sku_id"], l["final_qty"]))
            if got < 0:
                raise GuardrailError("Số lượng nhận không được âm")
            self.conn.execute("UPDATE po_lines SET received_qty=? WHERE po_id=? AND sku_id=?", (got, po_id, l["sku_id"]))
            self.conn.execute(
                "UPDATE inventory_snapshots SET on_hand = on_hand + ?, on_order = MAX(on_order - ?, 0) "
                "WHERE sku_id = ? AND snapshot_date = (SELECT MAX(snapshot_date) FROM inventory_snapshots "
                "WHERE sku_id = ? AND snapshot_date <= ?)",
                (got, l["final_qty"], l["sku_id"], l["sku_id"], str(self.as_of)))
            if got != l["final_qty"]:
                diffs.append(dict(sku_id=l["sku_id"], ordered=l["final_qty"], received=got))
        self.conn.execute("UPDATE purchase_orders SET status='received' WHERE po_id=?", (po_id,))
        self._event(po_id, "received", "warehouse", {"discrepancies": diffs})
        self.conn.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)",
                          (po_id, po["supplier_id"], str(po["created_at"])[:10], po["expected_delivery"],
                           str(self.today)))
        self.conn.commit()
        return dict(po_id=po_id, status="received", discrepancies=diffs)

    # ------------------------------------------------------------------ đọc / giải thích
    def inventory_status(self, sku_ids: list[str] | None = None) -> list[dict]:
        inv = self.current_inventory()
        prods = self.products().set_index("sku_id")
        sp = self.supplier_products().drop_duplicates("sku_id").set_index("sku_id")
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
                             avg_daily_sales_28d=round(d, 2), days_of_cover=None if cover is None else round(cover, 1),
                             lead_time_days=L, at_risk=bool(cover is not None and cover < L)))
        return rows

    def sales_history(self, sku_id: str, days: int = 28) -> dict:
        s = self.sales(days)
        s = s[s["sku_id"] == sku_id]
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
            out.append(dict(sku_id=r.sku_id, name=r.name, unit=r.unit, pack_size=int(r.pack_size),
                            category=r.category, match_score=round(float(r.score), 2),
                            open_po_lines=ol[["po_id", "final_qty", "status"]].to_dict("records")))
        return out

    def explain_line(self, po_id: str, sku_id: str) -> dict:
        po = self.get_po(po_id)
        line = next((l for l in po["lines"] if l["sku_id"] == sku_id), None)
        if line is None:
            raise KeyError(f"SKU {sku_id} không có trong đơn {po_id}")
        reason = json.loads(line["reason_json"] or "{}")
        fc = self.forecasts()
        f = fc[fc["sku_id"] == sku_id].sort_values("horizon")
        hist = self.sales_history(sku_id, 28)
        return dict(po_id=po_id, sku_id=sku_id, name=line["name"], unit=line["unit"], pack_size=int(line["pack_size"]),
                    suggested_qty=line["suggested_qty"], final_qty=line["final_qty"],
                    packs=round(line["final_qty"] / max(int(line["pack_size"]), 1), 2),
                    unit_cost=line["unit_cost"], amount=round(line["final_qty"] * line["unit_cost"]),
                    flags=json.loads(line["flags_json"] or "[]"), calculation=reason,
                    forecast_next_weeks=[round(x, 1) for x in f["yhat"].tolist()],
                    forecast_model=f["model_name"].iloc[0] if len(f) else None,
                    sales_last_4_weeks=hist["weekly_totals_oldest_first"])

    def detect_anomalies(self, spike_ratio: float = 1.4, min_units: float = 5) -> dict:
        s = self.sales(63)
        s["sold_at"] = pd.to_datetime(s["sold_at"])
        end = pd.Timestamp(self.as_of)
        last = s[s["sold_at"] > end - pd.Timedelta(days=7)].groupby("sku_id")["qty"].sum()
        prev = s[s["sold_at"] <= end - pd.Timedelta(days=7)].groupby("sku_id")["qty"].sum() / 8.0
        prods = self.products().set_index("sku_id")
        spikes, drops = [], []
        for sku in prods.index:
            a, b = float(last.get(sku, 0)), float(prev.get(sku, 0))
            if a >= min_units and a >= spike_ratio * max(b, 0.5):
                spikes.append(dict(sku_id=sku, name=prods.loc[sku, "name"], last_week=a, avg_prev_8_weeks=round(b, 1),
                                   change_pct=round((a / b - 1) * 100) if b > 0 else None))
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

        for sku, row in prods.iterrows():
            if looks_like_injection(str(row["name"])):
                suspicious.append(dict(sku_id=sku, field="name", note="Tên sản phẩm chứa nội dung giống câu lệnh"))
        for sid, row in sup.iterrows():
            if looks_like_injection(str(row.get("note") or "")):
                suspicious.append(dict(supplier_id=sid, field="note", note="Ghi chú NCC chứa nội dung giống câu lệnh"))
        spikes.sort(key=lambda x: -(x["last_week"] / max(x["avg_prev_8_weeks"], 0.5)))
        return dict(sales_spikes=spikes[:10], sales_drops=drops[:10], late_suppliers=late,
                    stockout_risk=sorted(risk, key=lambda r: r["days_of_cover"] or 0)[:10],
                    suspicious_text=suspicious, data_status=self.data_status)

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
