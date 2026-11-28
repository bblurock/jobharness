"""Import postings from files: the research JD corpus, or JSON written by the LinkedIn
skill in Claude Code (the harness itself never drives a browser).

JD text file format (header lines, blank line, body):
    TITLE: ...
    LOC: ...
    URL: ...
    DATE: ...
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from jobharness.lifecycle import postings

_ATS_PATTERNS = [
    ("greenhouse", re.compile(r"greenhouse\.io/(?P<board>[^/]+)/jobs/(?P<id>\d+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/(?P<board>[^/]+)/(?P<id>[0-9a-f-]{36})")),
    ("lever", re.compile(r"jobs\.lever\.co/(?P<board>[^/]+)/(?P<id>[0-9a-f-]{36})")),
    ("mcf", re.compile(r"mycareersfuture\.gov\.sg/job/[^?#]*?-(?P<id>[0-9a-f]{32})")),
]

_FAMILY_RULES = [
    ("fde", re.compile(r"forward[- ]deployed|deployed engineer|\bfde\b", re.IGNORECASE)),
    ("applied_ai", re.compile(r"applied ai|ai engineer|ml engineer|machine learning engineer", re.IGNORECASE)),
    ("agent_platform", re.compile(r"\bagents?\b|harness|agent platform", re.IGNORECASE)),
    ("solutions", re.compile(r"solutions?|customer engineer|sales engineer|architect", re.IGNORECASE)),
]
_LANG = re.compile(r"\b(mandarin|japanese|korean|bahasa|vietnamese|thai|cantonese)\b", re.IGNORECASE)
_LANG_REQ = re.compile(r"(fluen\w*|proficien\w*|native|speak\w*|required)[^.\n]{0,60}"
                       r"\b(mandarin|japanese|korean|bahasa|vietnamese|thai|cantonese)\b"
                       r"|\b(mandarin|japanese|korean|bahasa|vietnamese|thai|cantonese)\b[^.\n]{0,40}"
                       r"(fluen\w*|proficien\w*|required|speaking)", re.IGNORECASE)


def ats_from_url(url: str | None) -> dict | None:
    for ats, pat in _ATS_PATTERNS:
        m = pat.search(url or "")
        if m:
            return {"ats": ats, "board": m.groupdict().get("board", "mcf"), "job_id": m.group("id")}
    return None


def role_family(title: str) -> str:
    for fam, pat in _FAMILY_RULES:
        if pat.search(title):
            return fam
    return "other"


def languages(title: str, body: str) -> list[str]:
    found = {m.group(1).title() for m in _LANG.finditer(title)}
    for m in _LANG_REQ.finditer(body):
        found.add(next(g for g in m.groups() if g and g.lower() in
                       {"mandarin", "japanese", "korean", "bahasa", "vietnamese", "thai", "cantonese"}).title())
    return sorted(found)


def parse_jd_file(path: Path) -> dict:
    text = path.read_text(errors="replace")
    head, _, body = text.partition("\n\n")
    meta = {}
    for line in head.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            meta[k.strip().upper()] = v.strip()
    return {"title": meta.get("TITLE") or path.stem, "location": meta.get("LOC"), "url": meta.get("URL"),
            "date": meta.get("DATE"), "body": body.strip()}


def track_for(country: str | None, workplace: str | None) -> str:
    """primary = Singapore-based; secondary = remote (US-remote harness track); other = out of scope."""
    if country == "SG":
        return "primary"
    return "secondary" if workplace == "remote" else "other"


def _country(loc: str | None) -> tuple[str | None, str | None]:
    if not loc:
        return None, None
    if "singapore" in loc.lower():
        return "Singapore", "SG"
    city = loc.split(",")[0].strip()
    return city, None


def import_jd_file(conn, path: Path, company: str, *, source: str = "research_corpus",
                   created_by: str = "seed") -> dict:
    d = parse_jd_file(path)
    ats = ats_from_url(d["url"])
    city, country = _country(d["location"])
    key = postings.canonical_key(company=company, title=d["title"], city=city, **(ats or {}))
    workplace = "remote" if d["location"] and "remote" in d["location"].lower() else None
    return postings.upsert(
        conn, company=company, title=d["title"], jd_text=d["body"], source=source,
        source_job_id=(ats or {}).get("job_id"), url=d["url"], canonical=key,
        languages=languages(d["title"], d["body"]), created_by=created_by,
        source_fields={"location": d["location"], "date": d["date"], "file": path.name},
        role_family=role_family(d["title"]), location_city=city, country=country,
        workplace_type=workplace, apply_url=d["url"],
        track=track_for(country, workplace),
    )


def import_json(conn, path: Path, *, source: str, created_by: str = "owner") -> list[dict]:
    """Import a list of {company, title, url, location?, jd_text?, workplace_type?} objects,
    e.g. written by the LinkedIn skill. Unknown keys go to source_fields."""
    items = json.loads(Path(path).read_text())
    out = []
    for it in items:
        ats = ats_from_url(it.get("apply_url") or it.get("url"))
        city, country = _country(it.get("location"))
        key = postings.canonical_key(company=it["company"], title=it["title"], city=city, **(ats or {}))
        known = {"company", "title", "url", "apply_url", "location", "jd_text", "workplace_type"}
        out.append(postings.upsert(
            conn, company=it["company"], title=it["title"], jd_text=it.get("jd_text"), source=source,
            url=it.get("url"), canonical=key, created_by=created_by,
            languages=languages(it["title"], it.get("jd_text") or ""),
            source_fields={k: v for k, v in it.items() if k not in known} | {"location": it.get("location")},
            role_family=role_family(it["title"]), location_city=city, country=country,
            workplace_type=it.get("workplace_type"), apply_url=it.get("apply_url") or it.get("url"),
            track=track_for(country, it.get("workplace_type"))))
    return out
