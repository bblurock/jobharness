"""Application lifecycle: a deterministic state machine. No model ever moves a stage.

shortlisted -> tailoring -> applied -> screening -> interviewing -> offer
any open stage -> rejected | withdrawn | ghosted

The `applied` gate: only a human actor may set it, the application must point at a
cv_pdf artifact, and that artifact is frozen (status=submitted) in the same transaction.
"""

from __future__ import annotations

import sqlite3

from jobharness.config import owner
from jobharness.db import repo
from jobharness.registry import artifacts

STAGES = ["shortlisted", "tailoring", "applied", "screening", "interviewing", "offer",
          "rejected", "withdrawn", "ghosted"]
TERMINAL = {"offer", "rejected", "withdrawn", "ghosted"}
FORWARD = {
    "shortlisted": {"tailoring", "applied"},
    "tailoring": {"applied", "shortlisted"},
    "applied": {"screening", "interviewing"},
    "screening": {"interviewing"},
    "interviewing": {"offer"},
}


class StageError(ValueError):
    pass


def allowed_next(stage: str) -> set[str]:
    if stage in TERMINAL:
        # reopening a closed application is allowed only back to shortlisted
        return {"shortlisted"} if stage in {"withdrawn", "ghosted"} else set()
    nxt = set(FORWARD.get(stage, set()))
    nxt |= {"withdrawn"} | ({"rejected", "ghosted"} if stage not in {"shortlisted", "tailoring"} else set())
    return nxt


def create(conn: sqlite3.Connection, posting_id: int, actor: str, note: str | None = None,
           stage: str = "shortlisted") -> dict:
    if stage not in {"shortlisted", "tailoring"}:
        raise StageError("applications start at shortlisted or tailoring")
    existing = conn.execute("SELECT id FROM applications WHERE posting_id=?", (posting_id,)).fetchone()
    if existing:
        return get(conn, existing["id"])
    ts = repo.now()
    cur = conn.execute("INSERT INTO applications(posting_id, stage, created_at) VALUES (?,?,?)",
                       (posting_id, stage, ts))
    conn.execute("INSERT INTO application_events(application_id, from_stage, to_stage, actor, note, at) "
                 "VALUES (?,?,?,?,?,?)", (repo.rid(cur), None, stage, actor, note, ts))
    conn.commit()
    return get(conn, repo.rid(cur))


def get(conn, application_id: int) -> dict:
    r = repo.row(conn.execute("SELECT * FROM applications WHERE id=?", (application_id,)).fetchone())
    if r is None:
        raise StageError(f"application {application_id} not found")
    return r


def attach(conn, application_id: int, *, cv_artifact_id: int | None = None,
           cover_letter_artifact_id: int | None = None) -> dict:
    app = get(conn, application_id)
    if app["stage"] not in {"shortlisted", "tailoring"}:
        raise StageError("documents can only change before the application is sent")
    for aid, kind in ((cv_artifact_id, "cv_pdf"), (cover_letter_artifact_id, "cover_letter")):
        if aid is not None and artifacts.get(conn, aid)["kind"] != kind:
            raise StageError(f"artifact {aid} is not a {kind}")
    if cv_artifact_id is not None:
        conn.execute("UPDATE applications SET cv_artifact_id=? WHERE id=?", (cv_artifact_id, application_id))
    if cover_letter_artifact_id is not None:
        conn.execute("UPDATE applications SET cover_letter_artifact_id=? WHERE id=?",
                     (cover_letter_artifact_id, application_id))
    conn.commit()
    return get(conn, application_id)


def move(conn, application_id: int, to_stage: str, *, actor: str, note: str | None = None,
         channel: str | None = None) -> dict:
    app = get(conn, application_id)
    frm = app["stage"]
    if to_stage not in STAGES:
        raise StageError(f"unknown stage {to_stage!r}")
    if to_stage not in allowed_next(frm):
        raise StageError(f"cannot move {frm} -> {to_stage}; allowed: {sorted(allowed_next(frm))}")
    if to_stage == "applied":
        if actor != owner():
            raise StageError("only the owner can mark an application as applied")
        if app["cv_artifact_id"] is None:
            raise StageError("attach the exact CV PDF you sent before marking applied")
    ts = repo.now()
    try:
        if to_stage == "applied":
            artifacts.lock_submitted(conn, app["cv_artifact_id"])
            if app["cover_letter_artifact_id"]:
                artifacts.lock_submitted(conn, app["cover_letter_artifact_id"])
            conn.execute("UPDATE applications SET stage=?, applied_at=?, channel=COALESCE(?, channel) WHERE id=?",
                         (to_stage, ts, channel, application_id))
        else:
            conn.execute("UPDATE applications SET stage=? WHERE id=?", (to_stage, application_id))
        conn.execute("INSERT INTO application_events(application_id, from_stage, to_stage, actor, note, at) "
                     "VALUES (?,?,?,?,?,?)", (application_id, frm, to_stage, actor, note, ts))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get(conn, application_id)


def set_next_action(conn, application_id: int, action: str | None, due: str | None) -> dict:
    conn.execute("UPDATE applications SET next_action=?, next_action_due=? WHERE id=?",
                 (action, due, application_id))
    conn.commit()
    return get(conn, application_id)


def history(conn, application_id: int) -> list[dict]:
    return repo.rows(conn.execute(
        "SELECT * FROM application_events WHERE application_id=? ORDER BY id", (application_id,)))
