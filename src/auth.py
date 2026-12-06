"""Danh tính nội bộ; mật khẩu chỉ lưu dạng PBKDF2, không nhận quyền từ client."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from collections import OrderedDict
from threading import Lock
from dataclasses import dataclass

ROLES = {
    "viewer": {"read"},
    "buyer": {"read", "edit", "chat", "run"},
    "warehouse": {"read", "receive"},
    "manager": {"read", "edit", "chat", "run", "approve", "send", "receive", "config"},
}
_attempts = OrderedDict()
_attempt_lock = Lock()


def allow_attempt(key: str, limit: int = 60) -> bool:
    """Giới hạn theo phút, bộ nhớ có trần; production hiện chỉ chạy một tiến trình API."""
    window = int(time.monotonic() // 60)
    with _attempt_lock:
        previous, count = _attempts.pop(key, (window, 0))
        count = count + 1 if previous == window else 1
        _attempts[key] = (window, count)
        while len(_attempts) > 4096:
            _attempts.popitem(last=False)
        return count <= limit


@dataclass(frozen=True)
class Identity:
    name: str
    role: str

    def can(self, permission: str) -> bool:
        return permission in ROLES.get(self.role, set())


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000).hex()
    return f"pbkdf2_sha256$600000${salt}${digest}"


def authenticate(username: str, password: str) -> Identity | None:
    users = json.loads(os.getenv("AUTH_USERS", "{}"))
    user = users.get(username, {})
    encoded = user.get("password_hash", "")
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or not 100_000 <= int(iterations) <= 1_000_000:
            return None
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
        if hmac.compare_digest(actual, expected) and user.get("role") in ROLES:
            return Identity(username, user["role"])
    except (ValueError, TypeError):
        pass
    return None


def demo_identity() -> Identity | None:
    return Identity("quan_ly", "manager") if os.getenv("APP_MODE") == "demo" and os.getenv('DEMO_NO_AUTH') == '1' else None


def session_valid(session: dict) -> Identity | None:
    if time.time() - session.get("created", 0) > 3600:
        return None
    users = json.loads(os.getenv("AUTH_USERS", "{}"))
    user = users.get(session.get("name"), {})
    if user.get("password_hash") != session.get("credential") or user.get("role") not in ROLES:
        return None
    return Identity(session["name"], user["role"])
