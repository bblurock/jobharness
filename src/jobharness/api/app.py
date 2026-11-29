"""Local HTTP API for the dashboard. Binds to 127.0.0.1 only.

Actor model: the API acts for the human at the keyboard. Agents never call this API;
they act only through the tool registry, which has no stage-changing or sending tools.
Requests that change an application's stage must also carry `X-JH-Human: 1`, which the
dashboard sets on explicit button presses, so a stray script can't mark something applied.
"""

from __future__ import annotations

import sqlite3
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from jobharness import decisions as dec
from jobharness.config import owner
from jobharness.cv.approve import ApprovalError
from jobharness.cv.approve import approve as cv_approve
from jobharness.db import repo
from jobharness.harness import context as ctx
from jobharness.lifecycle import postings as pst
from jobharness.lifecycle import stages as stg
from jobharness.registry import artifacts as art

app = FastAPI(title="jobharness", version="0.1.0")
ME = owner()


def db():
    c = repo.connect()
    try:
        yield c
    finally:
        c.close()


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (stg.StageError, art.ArtifactError, dec.DecisionError, ApprovalError, ValueError, sqlite3.IntegrityError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


# ---------- read ----------
@app.get("/api/stats")
def stats(conn=Depends(db)):
    q = lambda s: conn.execute(s).fetchone()[0]
    return {
        "postings_open": q("SELECT COUNT(*) FROM postings WHERE status='open'"),
        "postings_total": q("SELECT COUNT(*) FROM postings"),
        "applications": dict(conn.execute("SELECT stage, COUNT(*) FROM applications GROUP BY stage").fetchall()),
        "artifacts": q("SELECT COUNT(*) FROM artifacts"),
        "runs": q("SELECT COUNT(*) FROM runs"),
        "pending_proposals": q("SELECT COUNT(*) FROM decisions d WHERE status='proposed' AND NOT EXISTS "
                               "(SELECT 1 FROM decisions r WHERE r.confirms_id=d.id)"),
    }


@app.get("/api/board")
def board(conn=Depends(db)):
    rows = repo.rows(conn.execute(
        """SELECT a.*, p.title, p.role_family, p.track, p.status AS posting_status, p.location_city,
                  p.languages_required_json, c.name AS company,
                  (SELECT MAX(at) FROM application_events e WHERE e.application_id=a.id) AS last_moved_at,
                  (SELECT version || ':' || status FROM artifacts t WHERE t.lineage_key='cv:tailored:' || p.id
                     ORDER BY version DESC LIMIT 1) AS tailored
           FROM applications a JOIN postings p ON p.id=a.posting_id JOIN companies c ON c.id=p.company_id
           ORDER BY COALESCE(a.next_action_due, '9999'), a.id"""))
    return {"stages": stg.STAGES, "cards": rows}


@app.get("/api/postings")
def list_postings(status: str | None = None, conn=Depends(db)):
    return pst.list_(conn, status=status)


@app.get("/api/postings/{posting_id}/context")
def posting_context(posting_id: int, conn=Depends(db)):
    pack = _guard(ctx.build, conn, posting_id)
    if pack["application"]:
        pack["allowed_next"] = sorted(stg.allowed_next(pack["application"]["stage"]))
    return pack


@app.get("/api/postings/{posting_id}/prompt")
def posting_prompt(posting_id: int, conn=Depends(db)):
    return {"text": ctx.render_for_model(_guard(ctx.build, conn, posting_id))}


@app.get("/api/artifacts")
def list_artifacts(kind: str | None = None, track: str | None = None, status: str | None = None,
                   posting_id: int | None = None, latest: bool = True, conn=Depends(db)):
    rows = art.list_(conn, kind=kind, track=track, status=status, posting_id=posting_id, latest_only=latest)
    if kind is None:
        rows = [r for r in rows if r["kind"] != "jd_snapshot"] if posting_id is None else rows
    return rows


@app.get("/api/artifacts/{artifact_id}")
def artifact_detail(artifact_id: int, conn=Depends(db)):
    a = _guard(art.get, conn, artifact_id)
    return {"artifact": a, "lineage": art.lineage(conn, artifact_id), "versions": art.versions(conn, a["lineage_key"]),
            "decisions": dec.for_subject(conn, "artifact", artifact_id)}


@app.get("/api/artifacts/{artifact_id}/content")
def artifact_content(artifact_id: int, conn=Depends(db)):
    a = _guard(art.get, conn, artifact_id)
    data = _guard(art.blob_bytes, a)
    mime = a["mime"] if a["mime"].startswith(("application/pdf", "image/")) else "text/plain; charset=utf-8"
    # RFC 6266/5987: ASCII fallback plus UTF-8 name, so titles like "CV — fde" don't break the header
    ascii_name = a["title"].encode("ascii", "replace").decode().replace('"', "'")
    disposition = f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(a['title'])}"
    return Response(content=data, media_type=mime, headers={"Content-Disposition": disposition})


# ---------- write (human) ----------
@app.post("/api/artifacts")
async def upload_artifact(file: UploadFile = File(...), kind: str = Form(...), lineage_key: str | None = Form(None),
                          posting_id: int | None = Form(None), track: str | None = Form(None),
                          parent_id: int | None = Form(None), note: str | None = Form(None), conn=Depends(db)):
    data = await file.read()
    return _guard(art.add, conn, kind=kind, data=data, title=file.filename or "upload", created_by=ME,
                  lineage_key=lineage_key, posting_id=posting_id, track=track, parent_id=parent_id,
                  mime=file.content_type, source_path=file.filename, meta={"note": note} if note else None)


class StatusIn(BaseModel):
    status: str


@app.post("/api/artifacts/{artifact_id}/status")
def artifact_status(artifact_id: int, body: StatusIn, conn=Depends(db)):
    return _guard(art.set_status, conn, artifact_id, body.status)


@app.get("/api/postings/{posting_id}/tailoring")
def tailoring(posting_id: int, conn=Depends(db)):
    """The latest tailored CV for a role, with its line-by-line check report."""
    row = conn.execute("SELECT id FROM artifacts WHERE lineage_key=? ORDER BY version DESC LIMIT 1",
                       (f"cv:tailored:{posting_id}",)).fetchone()
    if row is None:
        return {"cv_source": None}
    src = art.get(conn, row[0])
    pdf = conn.execute("SELECT id FROM artifacts WHERE parent_id=? AND kind='cv_pdf' ORDER BY version DESC LIMIT 1",
                       (src["id"],)).fetchone()
    versions = repo.rows(conn.execute(
        "SELECT id, version, status, run_id, created_at FROM artifacts WHERE lineage_key=? ORDER BY version",
        (f"cv:tailored:{posting_id}",)))
    return {"cv_source": src, "cv_pdf": art.get(conn, pdf[0]) if pdf else None, "versions": versions}


@app.get("/api/postings/{posting_id}/writing")
def writing(posting_id: int, conn=Depends(db)):
    """Your angle, the application form, and the latest cover letter and form answers for a role."""
    from jobharness.sources import forms
    from jobharness.writing import sources as wsrc

    def latest(lk):
        r = conn.execute("SELECT id FROM artifacts WHERE lineage_key=? ORDER BY version DESC LIMIT 1", (lk,)).fetchone()
        return art.get(conn, r[0]) if r else None

    letter = latest(f"letter:{posting_id}")
    pdf = None
    if letter:
        r = conn.execute("SELECT id FROM artifacts WHERE parent_id=? AND mime='application/pdf' "
                         "ORDER BY version DESC LIMIT 1", (letter["id"],)).fetchone()
        pdf = art.get(conn, r[0]) if r else None
    answers = latest(f"answers:{posting_id}")
    angle = latest(f"angle:{posting_id}")
    return {"questions": [{"key": k, "label": q} for k, q in wsrc.INTENT_QUESTIONS],
            "angle_brief": angle, "angle_brief_text": art.blob_bytes(angle).decode() if angle else None,
            "intent": wsrc.intent(conn, posting_id), "form": forms.latest(conn, posting_id),
            "has_brief": latest(f"brief:{posting_id}") is not None,
            "letter": letter, "letter_pdf": pdf, "answers": answers,
            "answers_text": art.blob_bytes(answers).decode() if answers else None}


@app.get("/api/jobs")
def jobs(conn=Depends(db)):
    from jobharness.harness import queue
    return queue.list_(conn)[:100]


class IntentIn(BaseModel):
    why: str
    problem: str
    lead: str
    avoid: str = ""


@app.post("/api/postings/{posting_id}/intent")
def save_intent(posting_id: int, body: IntentIn, x_jh_human: str | None = Header(None), conn=Depends(db)):
    """Your own answers for this role. Human-only: they are the voice the writer builds on."""
    from jobharness.writing import sources as wsrc
    if x_jh_human != "1":
        raise HTTPException(status_code=403, detail="your angle must be typed by you in the dashboard")
    return _guard(wsrc.save_intent, conn, posting_id, body.model_dump(), created_by=ME)


@app.post("/api/postings/{posting_id}/form/fetch")
def fetch_form(posting_id: int, conn=Depends(db)):
    from jobharness.sources import forms
    try:
        return forms.fetch(conn, posting_id)
    except (forms.FormError, httpx.HTTPError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class ApproveIn(BaseModel):
    ok_stretch: list[str] = []


@app.post("/api/artifacts/{artifact_id}/approve")
def approve_cv(artifact_id: int, body: ApproveIn, x_jh_human: str | None = Header(None), conn=Depends(db)):
    if x_jh_human != "1":
        raise HTTPException(status_code=403, detail="approval must come from a human action in the dashboard")
    return _guard(cv_approve, conn, artifact_id, actor=ME, ok_stretch=body.ok_stretch)


class AppIn(BaseModel):
    posting_id: int
    note: str | None = None


@app.post("/api/applications")
def create_application(body: AppIn, conn=Depends(db)):
    return _guard(stg.create, conn, body.posting_id, actor=ME, note=body.note)


class AttachIn(BaseModel):
    cv_artifact_id: int | None = None
    cover_letter_artifact_id: int | None = None


@app.post("/api/applications/{application_id}/attach")
def attach(application_id: int, body: AttachIn, conn=Depends(db)):
    return _guard(stg.attach, conn, application_id, cv_artifact_id=body.cv_artifact_id,
                  cover_letter_artifact_id=body.cover_letter_artifact_id)


class StageIn(BaseModel):
    to: str
    note: str | None = None
    channel: str | None = None


@app.post("/api/applications/{application_id}/stage")
def move_stage(application_id: int, body: StageIn, x_jh_human: str | None = Header(None), conn=Depends(db)):
    if x_jh_human != "1":
        raise HTTPException(status_code=403, detail="stage changes must come from a human action in the dashboard")
    return _guard(stg.move, conn, application_id, body.to, actor=ME, note=body.note, channel=body.channel)


class NextIn(BaseModel):
    action: str | None = None
    due: str | None = None


@app.post("/api/applications/{application_id}/next")
def next_action(application_id: int, body: NextIn, conn=Depends(db)):
    return _guard(stg.set_next_action, conn, application_id, body.action, body.due)


class DecisionIn(BaseModel):
    subject_type: str
    subject_id: int | None = None
    decision: str
    rationale: str | None = None


@app.post("/api/decisions")
def record_decision(body: DecisionIn, conn=Depends(db)):
    return _guard(dec.record, conn, subject_type=body.subject_type, subject_id=body.subject_id,
                  decision=body.decision, rationale=body.rationale, decided_by=ME)


class ResolveIn(BaseModel):
    accept: bool
    rationale: str | None = None


@app.post("/api/decisions/{decision_id}/resolve")
def resolve_decision(decision_id: int, body: ResolveIn, conn=Depends(db)):
    return _guard(dec.resolve, conn, decision_id, accept=body.accept, decided_by=ME, rationale=body.rationale)


# Telemetry routes are added by the harness module (M2).
from jobharness.api import telemetry

app.include_router(telemetry.router)
