"""Seed the registry from the owner's private workspace (JOBHARNESS_HOME), driven by
`profile/seed.yaml`. Idempotent: re-running adds nothing already registered.

seed.yaml (private, never in this repo):

    jd_dir: research/raw/jd            # *.txt files: TITLE/LOC/URL/DATE header, blank line, body
    company_names: {acme: Acme AI}      # filename prefix -> company name
    shortlist:                         # files to put on the pipeline, each with a 'pursue' decision
      - file: acme_123.txt
        why: Best fit because ...
        next_action: Tailor CV
    cv_master:                         # versions of one master source, oldest first
      - {path: cv/master_v1.tex, note: first version}
    cv_pdfs:                           # compiled PDFs derived from the latest master
      - {path: cv/cv_fde.pdf, track: fde}
    preferences: profile/preferences.yaml
    profile_facts: profile/cv-facts.md
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from jobharness import decisions
from jobharness.config import owner
from jobharness.db import repo
from jobharness.lifecycle import stages
from jobharness.registry import artifacts
from jobharness.sources import importer


def run(base: Path | None = None) -> dict:
    base = base or repo.home()
    cfg_path = base / "profile" / "seed.yaml"
    if not cfg_path.exists():
        raise FileNotFoundError(f"{cfg_path} not found; see the docstring in jobharness/seed.py for its format")
    cfg = yaml.safe_load(cfg_path.read_text()) or {}
    conn = repo.connect(base)
    me = owner()
    counts = {"jd_new": 0, "jd_seen": 0, "shortlisted": 0, "cv_artifacts": 0}

    # 1. JD corpus
    names = cfg.get("company_names", {})
    posting_by_file: dict[str, int] = {}
    if cfg.get("jd_dir"):
        for f in sorted((base / cfg["jd_dir"]).glob("*.txt")):
            prefix = f.stem.split("_")[0]
            r = importer.import_jd_file(conn, f, names.get(prefix, prefix.title()))
            posting_by_file[f.name] = r["posting"]["id"]
            counts["jd_new" if r["event"] == "new" else "jd_seen"] += 1

    # 2. Shortlist, each with the reason recorded as a decision
    for item in cfg.get("shortlist", []):
        pid = posting_by_file.get(item["file"])
        if pid is None or conn.execute("SELECT 1 FROM applications WHERE posting_id=?", (pid,)).fetchone():
            continue
        app = stages.create(conn, pid, actor=me, note="seeded shortlist")
        decisions.record(conn, subject_type="posting", subject_id=pid, decision="pursue", rationale=item.get("why"),
                         decided_by=me, evidence_refs=item.get("evidence", []))
        if item.get("next_action"):
            stages.set_next_action(conn, app["id"], item["next_action"], None)
        counts["shortlisted"] += 1

    # 3. CV lineage: master versions (oldest first) -> compiled track PDFs
    before = conn.execute("SELECT COUNT(*) FROM artifacts WHERE kind IN ('cv_source','cv_pdf')").fetchone()[0]
    master = None
    for m in cfg.get("cv_master", []):
        path = base / m["path"]
        if not path.exists():
            continue
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        known = conn.execute("SELECT id FROM artifacts WHERE lineage_key='cv:master' AND sha256=?", (sha,)).fetchone()
        master = artifacts.get(conn, known["id"]) if known else artifacts.add_file(
            conn, path, kind="cv_source", lineage_key="cv:master", created_by="seed", status="approved",
            meta={"note": m.get("note", "")})
    for pdf in cfg.get("cv_pdfs", []):
        path = base / pdf["path"]
        if master and path.exists():
            artifacts.add(conn, kind="cv_pdf", data=path.read_bytes(), title=f"CV — {pdf['track']} track",
                          lineage_key=f"cv:track:{pdf['track']}", parent_id=master["id"], track=pdf["track"],
                          created_by="seed", status="approved", mime="application/pdf", source_path=str(path),
                          meta={"compile": pdf.get("compile", "")})
    counts["cv_artifacts"] = conn.execute(
        "SELECT COUNT(*) FROM artifacts WHERE kind IN ('cv_source','cv_pdf')").fetchone()[0] - before

    # 4. Preferences and profile facts
    if cfg.get("preferences") and (base / cfg["preferences"]).exists():
        body = yaml.safe_load((base / cfg["preferences"]).read_text())
        conn.execute("INSERT OR IGNORE INTO preferences(version, body_json, created_at) VALUES (?,?,?)",
                     (body.get("version", 1), json.dumps(body), repo.now()))
    if cfg.get("profile_facts") and (base / cfg["profile_facts"]).exists():
        art = artifacts.add_file(conn, base / cfg["profile_facts"], kind="profile_facts", lineage_key="profile:facts",
                                 created_by="seed", status="approved", mime="text/markdown")
        if not conn.execute("SELECT 1 FROM profile_versions WHERE facts_artifact_id=?", (art["id"],)).fetchone():
            conn.execute("INSERT INTO profile_versions(created_at, facts_artifact_id, note) VALUES (?,?,?)",
                         (repo.now(), art["id"], f"from {cfg['profile_facts']}"))
    conn.commit()
    conn.close()
    return counts
