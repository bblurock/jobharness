"""File registry: every file the harness touches (JD snapshots, CV sources and PDFs,
cover letters, company briefs, gap reports) is stored once, content-addressed, and
described by an append-only `artifacts` row.

Versioning: all versions of one logical file share a `lineage_key`. A new version is a
new row with version = previous + 1 and parent_id pointing at what it was derived from
(which may be in another lineage, e.g. a tailored CV derived from the FDE track master).

Submitted artifacts (the exact CV sent to an employer) are frozen by a DB trigger.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import sqlite3
from pathlib import Path

from jobharness.db import repo

KINDS = set(repo.ARTIFACT_KINDS)


class ArtifactError(ValueError):
    pass


def _store_blob(data: bytes, base: Path | None = None) -> tuple[str, str]:
    sha = hashlib.sha256(data).hexdigest()
    rel = f"{sha[:2]}/{sha}"
    path = repo.blob_dir(base) / rel
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return sha, rel


def blob_bytes(artifact: dict, base: Path | None = None, verify: bool = True) -> bytes:
    data = (repo.blob_dir(base) / artifact["blob_path"]).read_bytes()
    if verify and hashlib.sha256(data).hexdigest() != artifact["sha256"]:
        raise ArtifactError(f"blob for artifact {artifact['id']} fails its sha256 check")
    return data


def _guess_mime(name: str | None) -> str:
    if name and name.endswith(".tex"):
        return "application/x-tex"
    if name and name.endswith(".md"):
        return "text/markdown"
    return (mimetypes.guess_type(name or "")[0]) or "application/octet-stream"


def add(conn: sqlite3.Connection, *, kind: str, data: bytes, title: str, created_by: str,
        lineage_key: str | None = None, parent_id: int | None = None, posting_id: int | None = None,
        application_id: int | None = None, track: str | None = None, status: str = "draft",
        run_id: int | None = None, profile_version_id: int | None = None, mime: str | None = None,
        source_path: str | None = None, meta: dict | None = None, base: Path | None = None) -> dict:
    """Register a file. With an existing lineage_key this creates the next version and
    marks earlier non-submitted versions superseded. Identical content to the latest
    version adds no version. If that version is still a draft, its meta is refreshed, so a
    re-check that renders the same file doesn't leave the old check results on it. An approved
    or submitted version keeps the meta it was approved with."""
    if kind not in KINDS:
        raise ArtifactError(f"unknown kind {kind!r}")
    sha, rel = _store_blob(data, base)
    lineage_key = lineage_key or f"{kind}:{sha[:12]}"
    latest = conn.execute(
        "SELECT * FROM artifacts WHERE lineage_key=? ORDER BY version DESC LIMIT 1", (lineage_key,)
    ).fetchone()
    if latest is not None and latest["sha256"] == sha:
        if meta is not None and latest["status"] == "draft":
            conn.execute("UPDATE artifacts SET meta_json=?, run_id=COALESCE(?, run_id) WHERE id=?",
                         (json.dumps(meta), run_id, latest["id"]))
            conn.commit()
            return get(conn, latest["id"])
        return repo.row(latest)
    version = 1 if latest is None else latest["version"] + 1
    if latest is not None and parent_id is None:
        parent_id = latest["id"]
    cur = conn.execute(
        """INSERT INTO artifacts(kind, posting_id, application_id, track, lineage_key, version, parent_id,
             sha256, blob_path, mime, size_bytes, title, status, created_by, run_id, profile_version_id,
             source_path, meta_json, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (kind, posting_id, application_id, track, lineage_key, version, parent_id, sha, rel,
         mime or _guess_mime(source_path or title), len(data), title, status, created_by, run_id,
         profile_version_id, source_path, json.dumps(meta or {}), repo.now()),
    )
    if latest is not None:
        conn.execute(
            "UPDATE artifacts SET status='superseded' WHERE lineage_key=? AND id<>? "
            "AND status IN ('draft','approved')", (lineage_key, repo.rid(cur)))
    conn.commit()
    return get(conn, repo.rid(cur))


def add_file(conn, path: Path, **kw) -> dict:
    path = Path(path)
    kw.setdefault("title", path.name)
    kw.setdefault("source_path", str(path))
    return add(conn, data=path.read_bytes(), **kw)


def derive(conn, parent_id: int, *, data: bytes, lineage_key: str, title: str, created_by: str, **kw) -> dict:
    """Create a new lineage (or next version of one) whose first version descends from
    an artifact in another lineage, e.g. tailored CV <- track master."""
    parent = get(conn, parent_id)
    kw.setdefault("kind", parent["kind"])
    kw.setdefault("track", parent["track"])
    return add(conn, data=data, lineage_key=lineage_key, parent_id=parent_id, title=title,
               created_by=created_by, **kw)


def get(conn, artifact_id: int) -> dict:
    r = repo.row(conn.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone())
    if r is None:
        raise ArtifactError(f"artifact {artifact_id} not found")
    return r


def set_status(conn, artifact_id: int, status: str, *, gate: str | None = None) -> dict:
    if status == "submitted":
        raise ArtifactError("use lock_submitted(); submission happens through the application stage gate")
    if status == "approved" and gate != "cv.approve":
        lk = conn.execute("SELECT lineage_key FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
        if lk and (lk[0] or "").startswith(("cv:tailored:", "letter:", "answers:")):
            raise ArtifactError("agent-written CVs, letters and answers are approved through their checks: "
                                "`jh cv approve` / `jh write approve`")
    try:
        conn.execute("UPDATE artifacts SET status=? WHERE id=?", (status, artifact_id))
    except sqlite3.IntegrityError as e:
        raise ArtifactError(str(e)) from e
    conn.commit()
    return get(conn, artifact_id)


def lock_submitted(conn, artifact_id: int) -> None:
    """Freeze an artifact. Called only by lifecycle.stages when a stage moves to `applied`."""
    try:
        conn.execute("UPDATE artifacts SET status='submitted' WHERE id=?", (artifact_id,))
    except sqlite3.IntegrityError as e:
        raise ArtifactError(str(e)) from e


def lineage(conn, artifact_id: int) -> list[dict]:
    """Ancestors from this artifact back to its root, following parent_id across lineages."""
    chain, cur = [], artifact_id
    seen = set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        a = get(conn, cur)
        chain.append(a)
        cur = a["parent_id"]
    return chain


def versions(conn, lineage_key: str) -> list[dict]:
    return repo.rows(conn.execute(
        "SELECT * FROM artifacts WHERE lineage_key=? ORDER BY version", (lineage_key,)))


def list_(conn, *, kind: str | None = None, posting_id: int | None = None, track: str | None = None,
          status: str | None = None, latest_only: bool = False) -> list[dict]:
    q, args = "SELECT * FROM artifacts a WHERE 1=1", []
    for col, val in (("kind", kind), ("posting_id", posting_id), ("track", track), ("status", status)):
        if val is not None:
            q += f" AND a.{col}=?"
            args.append(val)
    if latest_only:
        q += " AND a.version = (SELECT MAX(version) FROM artifacts b WHERE b.lineage_key=a.lineage_key)"
    q += " ORDER BY a.created_at DESC, a.id DESC"
    return repo.rows(conn.execute(q, args))
