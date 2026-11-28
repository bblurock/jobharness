"""Database access: one SQLite file under JOBHARNESS_HOME/data, plus a content-addressed blob store.

Thin by design: plain sqlite3 with Row factory, no ORM. Every write that matters
goes through a domain module (registry, lifecycle, decisions), not raw SQL from callers.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

SCHEMA_VERSION = 1


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def home() -> Path:
    raw = os.environ.get("JOBHARNESS_HOME", "~/.jobharness")
    return Path(raw).expanduser().resolve()


def data_dir(base: Path | None = None) -> Path:
    return (base or home()) / "data"


def blob_dir(base: Path | None = None) -> Path:
    return data_dir(base) / "blobs"


def db_path(base: Path | None = None) -> Path:
    return data_dir(base) / "jobs.db"


def connect(base: Path | None = None) -> sqlite3.Connection:
    path = db_path(base)
    if not path.exists():
        raise FileNotFoundError(f"No database at {path}. Run `jh init` first.")
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init(base: Path | None = None) -> Path:
    """Create data/, blobs/ and the schema. Safe to re-run."""
    blob_dir(base).mkdir(parents=True, exist_ok=True)
    path = db_path(base)
    conn = sqlite3.connect(path)
    schema = resources.files("jobharness.db").joinpath("schema.sql").read_text()
    conn.executescript(schema)
    if conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 0:
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
    conn.commit()
    conn.close()
    return path


def row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k, v in list(d.items()):
        if k.endswith("_json") and isinstance(v, str):
            try:
                d[k[: -len("_json")]] = json.loads(v)
            except json.JSONDecodeError:
                d[k[: -len("_json")]] = None
            del d[k]
    return d


def rows(rs) -> list[dict]:
    return [d for r in rs if (d := row(r)) is not None]


def rid(cur: sqlite3.Cursor) -> int:
    """lastrowid of an INSERT, typed as int."""
    assert cur.lastrowid is not None
    return cur.lastrowid
