"""Cấu hình chung của hệ thống (đọc từ biến môi trường / .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:  # .env là tùy chọn
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except Exception:  # pragma: no cover
    pass


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    app_mode: str = field(default_factory=lambda: os.getenv("APP_MODE", "production"))
    db_path: str = os.getenv("DB_PATH", str(ROOT / "data" / "inventory.db"))
    outbox_dir: str = os.getenv("OUTBOX_DIR", str(ROOT / "data" / "outbox"))
    store_name: str = os.getenv("STORE_NAME", "Mini Mart An Bình")

    # Chính sách tồn kho
    review_period_days: int = 7
    horizon_weeks: int = 8
    service_levels: dict = field(default_factory=lambda: {"A": 0.98, "B": 0.95, "C": 0.90})
    weekly_budget: float = _float("WEEKLY_BUDGET", 215_000_000)
    max_qty_multiple_of_monthly: float = 3.0
    shelf_life_safety: float = 0.8
    holding_cost_rate: float = 0.25  # chi phí lưu kho / năm theo % giá vốn
    auto_approve_below: float = _float("AUTO_APPROVE_BELOW", 0)  # 0 = tắt tự duyệt

    # Agent
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
    agent_effort: str = os.getenv("AGENT_EFFORT", "medium")
    agent_max_steps: int = 14
    max_data_age_days: int = 2
    agent_timeout_seconds: int = 180

    # Thông báo
    telegram_token: str | None = os.getenv("TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str | None = os.getenv("TELEGRAM_CHAT_ID")
    telegram_allowed_users: str = os.getenv("TELEGRAM_ALLOWED_USERS", "")

    results_dir: str = os.getenv("RESULTS_DIR", str(ROOT / "docs" / "report" / "results"))


def get_settings(**overrides) -> Settings:
    s = Settings()
    for k, v in overrides.items():
        setattr(s, k, v)
    return s
