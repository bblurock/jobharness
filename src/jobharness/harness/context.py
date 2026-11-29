"""Role context pack: everything known about one role, assembled just in time.

The dashboard's role page and every agent prompt read the same pack, so what the owner
sees is what the agent saw. `render_for_model` produces the bounded text form; JD text
is wrapped as untrusted data (see harness.sanitize).
"""

from __future__ import annotations

from jobharness import decisions
from jobharness.db import repo
from jobharness.harness import sanitize
from jobharness.lifecycle import postings, stages
from jobharness.registry import artifacts


def build(conn, posting_id: int, *, include_jd_text: bool = True) -> dict:
    p = postings.get(conn, posting_id)
    jd_versions = postings.jd_versions(conn, posting_id)
    jd_text = None
    if include_jd_text and jd_versions:
        jd_text = artifacts.blob_bytes(artifacts.get(conn, jd_versions[-1]["artifact_id"])).decode(errors="replace")

    app = repo.row(conn.execute("SELECT * FROM applications WHERE posting_id=?", (posting_id,)).fetchone())
    ev = repo.row(conn.execute(
        "SELECT * FROM evaluations WHERE posting_id=? ORDER BY id DESC LIMIT 1", (posting_id,)).fetchone())
    gaps = repo.rows(conn.execute("SELECT * FROM gaps WHERE evaluation_id=?", (ev["id"],))) if ev else []

    arts = artifacts.list_(conn, posting_id=posting_id)
    if app:
        for aid in (app["cv_artifact_id"], app["cover_letter_artifact_id"]):
            if aid and all(a["id"] != aid for a in arts):
                arts.append(artifacts.get(conn, aid))
    by_kind: dict[str, list[dict]] = {}
    for a in arts:
        by_kind.setdefault(a["kind"], []).append(a)

    brief = next((a for a in by_kind.get("company_brief", []) if a["status"] != "superseded"), None)
    brief_text = artifacts.blob_bytes(brief).decode(errors="replace") if brief else None

    return {
        "posting": p,
        "jd": {"versions": jd_versions, "latest_text": jd_text,
               "guard": sanitize.scan(jd_text) if jd_text else None},
        "company_brief": {"artifact": brief, "text": brief_text},
        "evaluation": ev,
        "gaps": gaps,
        "application": app,
        "stage_history": stages.history(conn, app["id"]) if app else [],
        "decisions": decisions.for_posting(conn, posting_id),
        "artifacts": by_kind,
        "posting_events": postings.events(conn, posting_id),
    }


def render_for_model(pack: dict, max_jd_chars: int = 12000) -> str:
    """Compact text for prompts. Untrusted text is fenced and labelled as data."""
    p = pack["posting"]
    lines = [
        f"# Role: {p['title']} at {p['company']}",
        f"posting_id={p['id']} status={p['status']} role_family={p['role_family']} track={p['track']}",
        f"location={p.get('location_city') or '?'} workplace={p.get('workplace_type') or '?'} "
        f"languages_required={p.get('languages_required') or []}",
    ]
    if pack["application"]:
        a = pack["application"]
        lines.append(f"application_stage={a['stage']} next_action={a.get('next_action')}")
    if pack["decisions"]:
        lines.append("## Decisions so far")
        lines += [f"- [{d['status']}] {d['decision']} — {d.get('rationale') or ''} ({d['decided_by']})"
                  for d in pack["decisions"][-10:]]
    if pack["company_brief"]["text"]:
        lines += ["## Company brief (generated earlier)", pack["company_brief"]["text"][:4000]]
    if pack["jd"]["latest_text"]:
        lines.append("## Job description")
        lines.append(sanitize.wrap_untrusted(pack["jd"]["latest_text"][:max_jd_chars], source="job description"))
    return "\n".join(lines)
