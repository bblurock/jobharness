"""Per-user settings. Personal facts live in the private workspace (JOBHARNESS_HOME),
never in this repo."""

from __future__ import annotations

import os

from jobharness.db import repo


def owner() -> str:
    """The human actor name recorded on stage moves and decisions (default 'owner')."""
    return os.environ.get("JOBHARNESS_OWNER", "owner")


def candidate_context() -> str:
    """Short candidate facts agents may use (e.g. work authorisation), from
    JOBHARNESS_HOME/profile/candidate.md. Empty if the file doesn't exist."""
    path = repo.home() / "profile" / "candidate.md"
    return path.read_text().strip() if path.exists() else ""
