"""Application forms: which questions a role's form actually asks.

Read-only fetches of public endpoints (nothing is ever submitted):
- Ashby: the hosted job page's GraphQL query `ApiJobPosting` (unofficial; may change).
- Greenhouse: the job board API with `?questions=true`.
Fallback: the owner pastes the questions, one per line.

Stored as an `application_form` artifact (JSON) in lineage `form:<posting_id>`.
Only free-text fields are drafted by the writer; identity, eligibility and dates stay
with the owner.
"""

from __future__ import annotations

import json
import re

import httpx

from jobharness.lifecycle import postings
from jobharness.registry import artifacts
from jobharness.sources.importer import ats_from_url

ASHBY_GQL = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
ASHBY_QUERY = """query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) {
  jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) {
    title applicationForm { sections { fieldEntries { ... on FormFieldEntry { isRequired field } } } } } }"""
FREE_TEXT = re.compile(r"\b(why|cover letter|additional information|anything else|tell us|describe|motivat|"
                       r"interest(ed)? in|what (excites|draws|attracts)|about you)\b", re.IGNORECASE)


class FormError(RuntimeError):
    pass


def _field(fid: str, label: str, typ: str, required: bool, free_text: bool, limit: int | None = None) -> dict:
    kind = "cover_letter" if re.search(r"cover letter", label, re.IGNORECASE) else ("free_text" if free_text else "fact")
    return {"id": fid, "label": label.strip(), "type": typ, "required": required, "kind": kind, "limit_words": limit}


def fetch_ashby(board: str, job_id: str) -> dict:
    body = {"operationName": "ApiJobPosting", "query": ASHBY_QUERY,
            "variables": {"organizationHostedJobsPageName": board, "jobPostingId": job_id}}
    r = httpx.post(ASHBY_GQL, json=body, timeout=20, headers={"User-Agent": "jobharness/0.1 (personal use)"})
    r.raise_for_status()
    jp = (r.json().get("data") or {}).get("jobPosting")
    if not jp:
        raise FormError("Ashby returned no posting (closed, or the board name is wrong)")
    fields = []
    for sec in jp["applicationForm"]["sections"]:
        for fe in sec["fieldEntries"]:
            f = fe.get("field") or {}
            typ = f.get("type", "")
            label = f.get("title") or ""
            free = typ == "LongText" or (typ == "String" and bool(FREE_TEXT.search(label)))
            fields.append(_field(f.get("path") or f.get("id") or label, label, typ, bool(fe.get("isRequired")), free))
    return {"source": "ashby", "title": jp["title"], "fields": fields}


def fetch_greenhouse(board: str, job_id: str) -> dict:
    r = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}", params={"questions": "true"},
                  timeout=20)
    r.raise_for_status()
    d = r.json()
    fields = []
    for q in d.get("questions", []):
        types = [f["type"] for f in q.get("fields", [])]
        label = q.get("label", "")
        free = "textarea" in types and "input_file" not in types or bool(FREE_TEXT.search(label)) and \
            any(t in ("textarea", "input_text") for t in types)
        if re.search(r"cover letter", label, re.IGNORECASE):
            free = True
        fid = (q.get("fields") or [{}])[0].get("name", label)
        fields.append(_field(fid, label, "/".join(types), bool(q.get("required")), free))
    return {"source": "greenhouse", "title": d.get("title", ""), "fields": fields}


def fetch(conn, posting_id: int) -> dict:
    p = postings.get(conn, posting_id)
    ats = ats_from_url(p.get("apply_url"))
    if not ats or ats["ats"] not in ("ashby", "greenhouse"):
        raise FormError("can't fetch this form automatically; paste the questions with `jh form add`")
    form = fetch_ashby(ats["board"], ats["job_id"]) if ats["ats"] == "ashby" else \
        fetch_greenhouse(ats["board"], ats["job_id"])
    return store(conn, posting_id, form)


def from_text(text: str) -> dict:
    qs = [ln.strip(" -•\t") for ln in text.splitlines() if ln.strip(" -•\t")]
    return {"source": "pasted", "title": "",
            "fields": [_field(f"q{i}", q, "LongText", False, True) for i, q in enumerate(qs, 1)]}


def store(conn, posting_id: int, form: dict, created_by: str = "owner") -> dict:
    return artifacts.add(conn, kind="application_form", data=json.dumps(form, indent=2, ensure_ascii=False).encode(),
                         title=f"Application form — role {posting_id}", lineage_key=f"form:{posting_id}",
                         posting_id=posting_id, created_by=created_by, status="approved", mime="application/json",
                         meta={"source": form["source"],
                               "free_text": [f["label"] for f in form["fields"] if f["kind"] != "fact"]})


def latest(conn, posting_id: int) -> dict | None:
    row = conn.execute("SELECT id FROM artifacts WHERE lineage_key=? ORDER BY version DESC LIMIT 1",
                       (f"form:{posting_id}",)).fetchone()
    return json.loads(artifacts.blob_bytes(artifacts.get(conn, row[0]))) if row else None
