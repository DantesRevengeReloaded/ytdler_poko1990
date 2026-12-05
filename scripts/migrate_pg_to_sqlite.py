#!/usr/bin/env python3
"""One-time migration script: copy history and jobs from PostgreSQL to SQLite.

Usage:
    python3 scripts/migrate_pg_to_sqlite.py [--sqlite-path /path/to/pokodler.db]
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

# Allow running directly as `python3 scripts/migrate_pg_to_sqlite.py`
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import db_dsn
from app.db.init_db import ensure_tables
from app.db.session import get_cursor, init_pool


def _iso(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


def migrate(sqlite_path: str | None = None, pg_dsn: str | None = None) -> dict[str, int]:
    try:
        import psycopg2
    except ImportError as exc:
        raise RuntimeError(
            "psycopg2 is required to read from PostgreSQL. Install psycopg2-binary temporarily to run this migration."
        ) from exc

    target_db = init_pool(sqlite_path)
    ensure_tables()

    dsn = pg_dsn or db_dsn()
    pg_conn = psycopg2.connect(dsn)
    counts = {"downloaded_songs": 0, "spotify_downloads": 0, "jobs": 0}

    try:
        with pg_conn.cursor() as pg_cur, get_cursor() as sq_cur:
            # 1. downloaded_songs
            pg_cur.execute(
                """
                SELECT id, type, title, time_length, size_mb, downloaded_date, url
                FROM downloaded_songs
                ORDER BY id ASC
                """
            )
            for row in pg_cur.fetchall():
                sq_cur.execute(
                    """
                    INSERT OR IGNORE INTO downloaded_songs
                        (id, type, title, time_length, size_mb, downloaded_date, url)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (row[0], row[1], row[2], row[3], row[4], _iso(row[5]), row[6]),
                )
                if sq_cur.rowcount:
                    counts["downloaded_songs"] += 1

            # 2. spotify_downloads
            pg_cur.execute(
                """
                SELECT id, playlist_title, source_type, track_title, artist, query,
                       filepath, status, error, downloaded_date
                FROM spotify_downloads
                ORDER BY id ASC
                """
            )
            for row in pg_cur.fetchall():
                sq_cur.execute(
                    """
                    INSERT OR IGNORE INTO spotify_downloads
                        (id, playlist_title, source_type, track_title, artist, query,
                         filepath, status, error, downloaded_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row[0], row[1], row[2], row[3], row[4], row[5],
                        row[6], row[7], row[8], _iso(row[9]),
                    ),
                )
                if sq_cur.rowcount:
                    counts["spotify_downloads"] += 1

            # 3. jobs
            pg_cur.execute(
                """
                SELECT job_id, job_type, phase, message, total, completed,
                       playlist_title, error, started_at, updated_at
                FROM jobs
                """
            )
            for row in pg_cur.fetchall():
                sq_cur.execute(
                    """
                    INSERT OR IGNORE INTO jobs
                        (job_id, job_type, phase, message, total, completed,
                         playlist_title, error, started_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row[0], row[1], row[2], row[3], row[4], row[5],
                        row[6], row[7], _iso(row[8]), _iso(row[9]),
                    ),
                )
                if sq_cur.rowcount:
                    counts["jobs"] += 1
    finally:
        pg_conn.close()

    print(f"SQLite target: {target_db}")
    for table, count in counts.items():
        print(f"  Migrated {count} rows into {table}")
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate PokoDler history from PostgreSQL to SQLite.")
    parser.add_argument("--sqlite-path", default=None, help="Optional custom SQLite destination path")
    parser.add_argument("--pg-dsn", default=None, help="Optional PostgreSQL DSN override")
    args = parser.parse_args()
    try:
        migrate(sqlite_path=args.sqlite_path, pg_dsn=args.pg_dsn)
        return 0
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
