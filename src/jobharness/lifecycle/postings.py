"""Postings: upsert by canonical_key, JD versions as artifacts, market events.

Posting status (open/missing/closed) is about the market and never changes an
application's stage. A posting closes after it is missing on 2 consecutive runs.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from jobharness.db import repo
from jobharness.registry import artifacts

CLOSE_AFTER_MISSING = 2
_FIELDS = ("title", "role_family", "track", "location_city", "country", "workplace_type", "travel_pct",
           "salary_min", "salary_max", "salary_currency", "salary_period", "salary_basis", "salary_source",
           "mcf_exempt_likely", "apply_url", "residency_requirement", "is_agency")


def norm_title(title: str) -> str:
    t = re.sub(r"\(.*?\)", " ", title.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def canonical_key(*, company: str, title: str, city: str | None = None, ats: str | None = None,
                  board: str | None = None, job_id: str | None = None) -> str:
    if ats and board and job_id:
        return f"ats:{ats}:{board}:{job_id}"
    slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")
    return f"fuzzy:{slug}:{norm_title(title).replace(' ', '-')}:{(city or 'any').lower()}"


def upsert_company(conn, name: str, **kw) -> int:
    r = conn.execute("SELECT id FROM companies WHERE name=?", (name,)).fetchone()
    if r:
        return r["id"]
    cols = ["name", *kw.keys()]
    cur = conn.execute(f"INSERT INTO companies({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       (name, *kw.values()))
    return repo.rid(cur)


def _event(conn, posting_id: int, type_: str, diff: dict | None = None) -> None:
    conn.execute("INSERT INTO posting_events(posting_id, type, diff_json, at) VALUES (?,?,?,?)",
                 (posting_id, type_, json.dumps(diff or {}), repo.now()))


def upsert(conn: sqlite3.Connection, *, company: str, title: str, jd_text: str | None = None,
           source: str, source_job_id: str | None = None, url: str | None = None,
           canonical: str | None = None, languages: list[str] | None = None,
           source_fields: dict | None = None, created_by: str = "owner", **fields) -> dict:
    """Insert or update a posting seen at a source. Returns {"posting": row, "event": new|updated|seen}."""
    unknown = set(fields) - set(_FIELDS)
    if unknown:
        raise ValueError(f"unknown posting fields: {sorted(unknown)}")
    ts = repo.now()
    company_id = upsert_company(conn, company)
    key = canonical or canonical_key(company=company, title=title, city=fields.get("location_city"))
    existing = conn.execute("SELECT * FROM postings WHERE canonical_key=?", (key,)).fetchone()
    event = "seen"
    if existing is None:
        cols = {"canonical_key": key, "company_id": company_id, "title": title, "title_norm": norm_title(title),
                "languages_required_json": json.dumps(languages or []), "first_seen_at": ts,
                "last_seen_at": ts, **fields}
        cur = conn.execute(f"INSERT INTO postings({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           tuple(cols.values()))
        posting_id = repo.rid(cur)
        _event(conn, posting_id, "new", {"source": source})
        event = "new"
    else:
        posting_id = existing["id"]
        diff = {k: [existing[k], v] for k, v in fields.items() if v is not None and existing[k] != v}
        if title != existing["title"]:
            diff["title"] = [existing["title"], title]
        if languages is not None and json.loads(existing["languages_required_json"]) != languages:
            diff["languages_required"] = [json.loads(existing["languages_required_json"]), languages]
        sets = {"last_seen_at": ts, "missing_count": 0, "status": "open"}
        if diff:
            sets.update({k: v[1] for k, v in diff.items() if k in _FIELDS or k == "title"})
            if "title" in diff:
                sets["title_norm"] = norm_title(title)
            if "languages_required" in diff:
                sets["languages_required_json"] = json.dumps(languages)
        conn.execute(f"UPDATE postings SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                     (*sets.values(), posting_id))
        if existing["status"] != "open":
            _event(conn, posting_id, "reopened", {"source": source})
        if diff:
            _event(conn, posting_id, "updated", diff)
            event = "updated"
    conn.execute("INSERT INTO sightings(posting_id, source, source_job_id, url, seen_at, source_fields_json) "
                 "VALUES (?,?,?,?,?,?)", (posting_id, source, source_job_id, url, ts,
                                          json.dumps(source_fields or {})))
    conn.commit()
    if jd_text and add_jd_version(conn, posting_id, jd_text, created_by=created_by) and event == "seen":
        _event(conn, posting_id, "updated", {"jd": "new version"})
        conn.commit()
        event = "updated"
    return {"posting": get(conn, posting_id), "event": event}


def add_jd_version(conn, posting_id: int, jd_text: str, created_by: str) -> bool:
    """Store the JD as a jd_snapshot artifact. Returns True if this text is new for the posting."""
    data = jd_text.encode()
    jd_hash = hashlib.sha256(data).hexdigest()
    if conn.execute("SELECT 1 FROM jd_versions WHERE posting_id=? AND jd_hash=?", (posting_id, jd_hash)).fetchone():
        return False
    p = get(conn, posting_id)
    art = artifacts.add(conn, kind="jd_snapshot", data=data, title=f"JD — {p['title']}",
                        lineage_key=f"jd:{posting_id}", posting_id=posting_id, created_by=created_by,
                        mime="text/plain", status="approved")
    conn.execute("INSERT INTO jd_versions(posting_id, jd_hash, artifact_id, fetched_at) VALUES (?,?,?,?)",
                 (posting_id, jd_hash, art["id"], repo.now()))
    conn.commit()
    return True


def mark_run_results(conn, source: str, seen_keys: set[str]) -> dict:
    """After a full sweep of `source`, advance open postings it did not return: open -> missing -> closed."""
    counts = {"missing": 0, "closed": 0}
    rows_ = conn.execute(
        "SELECT DISTINCT p.* FROM postings p JOIN sightings s ON s.posting_id=p.id "
        "WHERE s.source=? AND p.status<>'closed'", (source,)).fetchall()
    for p in rows_:
        if p["canonical_key"] in seen_keys:
            continue
        n = p["missing_count"] + 1
        status = "closed" if n >= CLOSE_AFTER_MISSING else "missing"
        conn.execute("UPDATE postings SET missing_count=?, status=? WHERE id=?", (n, status, p["id"]))
        _event(conn, p["id"], status, {"source": source, "missing_count": n})
        counts[status] += 1
    conn.commit()
    return counts


def get(conn, posting_id: int) -> dict:
    r = repo.row(conn.execute(
        "SELECT p.*, c.name AS company FROM postings p JOIN companies c ON c.id=p.company_id WHERE p.id=?",
        (posting_id,)).fetchone())
    if r is None:
        raise ValueError(f"posting {posting_id} not found")
    return r


def list_(conn, status: str | None = None) -> list[dict]:
    q = ("SELECT p.*, c.name AS company, a.stage, a.id AS application_id, "
         "(SELECT GROUP_CONCAT(DISTINCT s.source) FROM sightings s WHERE s.posting_id=p.id) AS sources "
         "FROM postings p JOIN companies c ON c.id=p.company_id "
         "LEFT JOIN applications a ON a.posting_id=p.id")
    args = []
    if status:
        q += " WHERE p.status=?"
        args.append(status)
    q += " ORDER BY p.last_seen_at DESC, p.id DESC"
    return repo.rows(conn.execute(q, args))


def jd_versions(conn, posting_id: int) -> list[dict]:
    return repo.rows(conn.execute(
        "SELECT j.*, a.version, a.sha256 FROM jd_versions j JOIN artifacts a ON a.id=j.artifact_id "
        "WHERE j.posting_id=? ORDER BY a.version", (posting_id,)))


def events(conn, posting_id: int) -> list[dict]:
    return repo.rows(conn.execute("SELECT * FROM posting_events WHERE posting_id=? ORDER BY id", (posting_id,)))
