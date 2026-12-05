from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app.core.config import resolved_db_path

_db_path: Path | None = None


def init_pool(db_path: str | Path | None = None) -> Path:
    """Initialize and cache the SQLite database file path."""
    global _db_path
    if db_path is not None:
        path = Path(db_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        _db_path = path
    else:
        _db_path = resolved_db_path()
    return _db_path


def get_db_file() -> Path:
    if _db_path is None:
        return init_pool()
    return _db_path


def get_conn() -> sqlite3.Connection:
    db_file = get_db_file()
    conn = sqlite3.connect(str(db_file), timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


@contextmanager
def get_cursor():
    conn = get_conn()
    cur = conn.cursor()
    try:
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()
