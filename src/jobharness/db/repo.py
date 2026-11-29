"""Database access: one SQLite file under JOBHARNESS_HOME/data, plus a content-addressed blob store.

Thin by design: plain sqlite3 with Row factory, no ORM. Every write that matters
goes through a domain module (registry, lifecycle, decisions), not raw SQL from callers.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

SCHEMA_VERSION = 3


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
    """Create data/, blobs/ and the schema, then apply pending migrations. Safe to re-run.

    A fresh database is created at the latest version. An existing one is copied to
    jobs.db.bak-<version>-<timestamp> before any migration touches it."""
    blob_dir(base).mkdir(parents=True, exist_ok=True)
    path = db_path(base)
    existed = path.exists()
    conn = sqlite3.connect(path)
    current = 0
    if existed and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone():
        current = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
    schema = resources.files("jobharness.db").joinpath("schema.sql").read_text()
    if not existed or current == 0:
        conn.executescript(schema)
        conn.execute("DELETE FROM schema_version")
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        conn.commit()
    else:
        pending = [v for v in sorted(MIGRATIONS) if v > current]
        if pending:
            conn.close()
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            shutil.copy2(path, path.with_name(f"jobs.db.bak-v{current}-{stamp}"))
            conn = sqlite3.connect(path)
            for v in pending:
                MIGRATIONS[v](conn)
                conn.execute("INSERT INTO schema_version(version) VALUES (?)", (v,))
                conn.commit()
        conn.executescript(schema)      # new tables, triggers and indexes (all IF NOT EXISTS)
        conn.commit()
    conn.close()
    return path


def _rebuild_with_check(conn: sqlite3.Connection, table: str, column: str, values: list[str]) -> None:
    """Change a column's IN (...) CHECK constraint, the SQLite way: create a copy of the
    table with the new constraint, copy every row, drop the old table, rename the copy.
    Triggers and indexes on the table are recreated afterwards from schema.sql."""
    ddl = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    allowed = ",".join(f"'{v}'" for v in values)
    new_ddl, n = re.subn(rf"CHECK \({column} IN \([^)]*\)\)", f"CHECK ({column} IN ({allowed}))", ddl, count=1)
    if n != 1:
        raise RuntimeError(f"could not find the CHECK on {table}.{column}")
    # SQLite stores a renamed table's name quoted ("artifacts"), so match both forms.
    new_ddl, n = re.subn(rf'CREATE TABLE\s+(["`]?){table}\1(?=\s*\()', f"CREATE TABLE {table}__new", new_ddl, count=1)
    if n != 1:
        raise RuntimeError(f"could not find CREATE TABLE {table}")
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN")
        conn.execute(new_ddl)
        conn.execute(f"INSERT INTO {table}__new SELECT * FROM {table}")
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {table}__new RENAME TO {table}")
        bad = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"foreign key check failed after rebuilding {table}: {bad[:3]}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


ARTIFACT_KINDS_V2 = ["jd_snapshot", "company_brief", "cv_source", "cv_pdf", "cover_letter", "gap_report",
                     "profile_facts", "note", "other", "intent", "application_form", "form_answers", "outreach",
                     "interview_brief"]


def _m2_writing_kinds(conn: sqlite3.Connection) -> None:
    _rebuild_with_check(conn, "artifacts", "kind", ARTIFACT_KINDS_V2)


ARTIFACT_KINDS = [*ARTIFACT_KINDS_V2, "angle_brief"]
PROVIDERS = ["anthropic", "openai", "openrouter", "fake", "claude_code", "codex"]


def _m3_runtimes(conn: sqlite3.Connection) -> None:
    _rebuild_with_check(conn, "artifacts", "kind", ARTIFACT_KINDS)
    _rebuild_with_check(conn, "model_roles", "provider", PROVIDERS)


MIGRATIONS = {2: _m2_writing_kinds, 3: _m3_runtimes}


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
