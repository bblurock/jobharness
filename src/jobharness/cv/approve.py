"""The owner's approval of a tailored CV: the only way such a CV becomes `approved`."""

from __future__ import annotations

from jobharness import decisions
from jobharness.registry import artifacts


class ApprovalError(ValueError):
    pass


def approve(conn, source_id: int, *, actor: str, ok_stretch: list[str] | tuple[str, ...] = ()) -> dict:
    if actor.startswith("agent:"):
        raise ApprovalError("an agent cannot approve a CV")
    a = artifacts.get(conn, source_id)
    if a["kind"] != "cv_source" or not (a.get("lineage_key") or "").startswith("cv:tailored:"):
        raise ApprovalError(f"artifact {source_id} is not a tailored CV source")
    if a["status"] != "draft":
        raise ApprovalError(f"artifact {source_id} is {a['status']}; only a draft can be approved")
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
    pdf = conn.execute("SELECT id FROM artifacts WHERE parent_id=? AND kind='cv_pdf' ORDER BY version DESC LIMIT 1",
                       (source_id,)).fetchone()
    if pdf is None:
        raise ApprovalError("no compiled PDF for this CV")
    artifacts.set_status(conn, source_id, "approved", gate="cv.approve")
    artifacts.set_status(conn, pdf[0], "approved", gate="cv.approve")
    d = decisions.record(conn, subject_type="artifact", subject_id=source_id,
                         decision=f"approve tailored CV v{a['version']}",
                         rationale=(f"stretch lines accepted: {', '.join(stretch)}" if stretch else "no stretch lines"),
                         decided_by=actor, run_id=a.get("run_id"), evidence_refs=[f"artifact:{pdf[0]}"])
    return {"cv_source": source_id, "cv_pdf": pdf[0], "decision": d["id"], "stretch_accepted": stretch}
