"""Per-user settings. Personal facts live in the private workspace (JOBHARNESS_HOME),
never in this repo."""

from __future__ import annotations

import os

from jobharness.db import repo


def owner() -> str:
    """The human actor name recorded on stage moves and decisions (default 'owner')."""
    return os.environ.get("JOBHARNESS_OWNER", "owner")


def cv_paths() -> dict:
    """Where the CV inputs live, from JOBHARNESS_HOME/profile/seed.yaml:
    master = the last `cv_master` entry, facts = `profile_facts`,
    policy = `claims_policy` (default profile/claims-policy.yaml)."""
    import yaml

    base = repo.home()
    seed = base / "profile" / "seed.yaml"
    cfg = (yaml.safe_load(seed.read_text()) or {}) if seed.exists() else {}
    masters = cfg.get("cv_master") or []
    if not masters:
        raise FileNotFoundError(f"no cv_master in {seed}; the tailoring agent needs a master CV")
    return {"master": base / masters[-1]["path"],
            "facts": base / cfg["profile_facts"] if cfg.get("profile_facts") else None,
            "policy": base / cfg.get("claims_policy", "profile/claims-policy.yaml")}


def letter_header() -> dict:
    """Name, contact line and font for cover letters, from seed.yaml `letter_header`."""
    import yaml

    seed = repo.home() / "profile" / "seed.yaml"
    cfg = (yaml.safe_load(seed.read_text()) or {}) if seed.exists() else {}
    h = cfg.get("letter_header") or {}
    if not h.get("name"):
        raise FileNotFoundError(f"set letter_header: {{name, contact, font}} in {seed}")
    return h


def candidate_context() -> str:
    """Short candidate facts agents may use (e.g. work authorisation), from
    JOBHARNESS_HOME/profile/candidate.md. Empty if the file doesn't exist."""
    path = repo.home() / "profile" / "candidate.md"
    return path.read_text().strip() if path.exists() else ""
