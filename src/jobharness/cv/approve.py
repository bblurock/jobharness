"""The owner's approval of agent-written application documents: tailored CVs, cover
letters and form answers. The only way such a document becomes `approved`."""

from __future__ import annotations

from jobharness import decisions
from jobharness.registry import artifacts

GATED = {  # lineage prefix -> (kind of the reviewed artifact, needs a compiled PDF child, label)
    "cv:tailored:": ("cv_source", True, "tailored CV"),
    "letter:": ("cover_letter", True, "cover letter"),
    "answers:": ("form_answers", False, "form answers"),
}


class ApprovalError(ValueError):
    pass


def gated(lineage_key: str | None) -> bool:
    return any((lineage_key or "").startswith(p) for p in GATED)


def approve(conn, artifact_id: int, *, actor: str, ok_stretch: list[str] | tuple[str, ...] = ()) -> dict:
    if actor.startswith("agent:"):
        raise ApprovalError("an agent cannot approve a document")
    a = artifacts.get(conn, artifact_id)
    lk = a.get("lineage_key") or ""
    rule = next((v for p, v in GATED.items() if lk.startswith(p) and not lk.endswith(":pdf")), None)
    if rule is None or a["kind"] != rule[0]:
        raise ApprovalError(f"artifact {artifact_id} is not an agent-written CV, letter or answer set")
    _, needs_pdf, label = rule
    if a["status"] != "draft":
        raise ApprovalError(f"artifact {artifact_id} is {a['status']}; only a draft can be approved")
    meta = a.get("meta") or {}
    if meta.get("blockers"):
        raise ApprovalError("blocked: " + " | ".join(meta["blockers"]))
    lines = {ln["id"]: ln for ln in meta.get("lines", [])}
    unknown = [i for i in ok_stretch if i not in lines]
    if unknown:
        raise ApprovalError(f"no such lines: {unknown}")
    stretch = [i for i, ln in lines.items() if ln["verdict"] == "stretch"]
    pending = [i for i in stretch if i not in ok_stretch]
    if pending:
        raise ApprovalError(f"read and OK these stretch lines first: {pending}")
    pdf = conn.execute("SELECT id FROM artifacts WHERE parent_id=? AND mime='application/pdf' "
                       "ORDER BY version DESC LIMIT 1", (artifact_id,)).fetchone()
    if needs_pdf and pdf is None:
        raise ApprovalError(f"no compiled PDF for this {label}")
    artifacts.set_status(conn, artifact_id, "approved", gate="cv.approve")
    if pdf:
        artifacts.set_status(conn, pdf[0], "approved", gate="cv.approve")
    d = decisions.record(conn, subject_type="artifact", subject_id=artifact_id,
                         decision=f"approve {label} v{a['version']}",
                         rationale=(f"stretch lines accepted: {', '.join(stretch)}" if stretch else "no stretch lines"),
                         decided_by=actor, run_id=a.get("run_id"),
                         evidence_refs=[f"artifact:{pdf[0]}"] if pdf else [])
    return {"artifact": artifact_id, "pdf": pdf[0] if pdf else None, "decision": d["id"],
            "stretch_accepted": stretch}
