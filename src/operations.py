"""Sao lưu SQLite nhất quán và khôi phục sang file mới, không ghi đè dữ liệu đang chạy."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


def backup(conn: sqlite3.Connection, destination: str) -> dict:
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.with_suffix(target.suffix + '.json').exists():
        raise ValueError("File sao lưu đã tồn tại; hãy dùng tên mới")
    temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with sqlite3.connect(temporary) as copied:
            conn.backup(copied)
            if copied.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError("Bản sao lưu không vượt qua kiểm tra toàn vẹn")
            version = copied.execute('PRAGMA user_version').fetchone()[0]
        os.chmod(temporary, 0o600)
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        os.link(temporary, target)
        manifest = {'sha256': digest, 'schema_version': version, 'created_at': datetime.now(timezone.utc).isoformat()}
        with target.with_suffix(target.suffix + '.json').open('x', encoding='utf-8') as output:
            json.dump(manifest, output)
        return manifest
    finally:
        temporary.unlink(missing_ok=True)


def restore(source: str, destination: str) -> None:
    source, target = Path(source), Path(destination)
    manifest = json.loads(source.with_suffix(source.suffix + '.json').read_text(encoding='utf-8'))
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['sha256']:
        raise ValueError("Checksum sao lưu không khớp; không được khôi phục")
    if target.exists():
        raise ValueError("Không ghi đè CSDL đang có; hãy khôi phục sang đường dẫn mới")
    with sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or conn.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError("Bản sao lưu có dữ liệu không toàn vẹn")
        backup(conn, str(target))
