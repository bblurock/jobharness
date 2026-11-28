"""Decision log: append-only record of what was decided, by whom, and why.

Agents can only *propose* (status=proposed). The owner confirms or rejects a proposal by
recording a new decision whose `confirms_id` points at it; the proposal row never changes.
"""

from __future__ import annotations

import json
import sqlite3

from jobharness.db import repo

SUBJECTS = {"posting", "application", "artifact", "profile", "system"}


class DecisionError(ValueError):
    pass


def record(conn: sqlite3.Connection, *, subject_type: str, subject_id: int | None, decision: str,
           decided_by: str, rationale: str | None = None, run_id: int | None = None,
           evidence_refs: list | None = None) -> dict:
    if subject_type not in SUBJECTS:
        raise DecisionError(f"unknown subject_type {subject_type!r}")
    status = "proposed" if decided_by.startswith("agent:") else "final"
    cur = conn.execute(
        "INSERT INTO decisions(subject_type, subject_id, decision, rationale, decided_by, status, run_id, "
        "evidence_refs_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (subject_type, subject_id, decision, rationale, decided_by, status, run_id,
         json.dumps(evidence_refs or []), repo.now()))
    conn.commit()
    return get(conn, repo.rid(cur))


def resolve(conn, proposal_id: int, *, accept: bool, decided_by: str, rationale: str | None = None) -> dict:
    p = get(conn, proposal_id)
    if p["status"] != "proposed":
        raise DecisionError("only proposals can be confirmed or rejected")
    if decided_by.startswith("agent:"):
        raise DecisionError("an agent cannot confirm a proposal")
    cur = conn.execute(
        "INSERT INTO decisions(subject_type, subject_id, decision, rationale, decided_by, status, confirms_id, "
        "evidence_refs_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (p["subject_type"], p["subject_id"], p["decision"], rationale, decided_by,
         "final" if accept else "rejected", proposal_id, "[]", repo.now()))
    conn.commit()
    return get(conn, repo.rid(cur))


def get(conn, decision_id: int) -> dict:
    r = repo.row(conn.execute("SELECT * FROM decisions WHERE id=?", (decision_id,)).fetchone())
    if r is None:
        raise DecisionError(f"decision {decision_id} not found")
    return r


def for_subject(conn, subject_type: str, subject_id: int) -> list[dict]:
    return repo.rows(conn.execute(
        "SELECT * FROM decisions WHERE subject_type=? AND subject_id=? ORDER BY id", (subject_type, subject_id)))


def for_posting(conn, posting_id: int) -> list[dict]:
    """Decisions about a posting, its application, and its artifacts."""
    return repo.rows(conn.execute(
        """SELECT * FROM decisions WHERE
             (subject_type='posting' AND subject_id=:p)
          OR (subject_type='application' AND subject_id IN (SELECT id FROM applications WHERE posting_id=:p))
          OR (subject_type='artifact' AND subject_id IN (SELECT id FROM artifacts WHERE posting_id=:p))
           ORDER BY id""", {"p": posting_id}))
