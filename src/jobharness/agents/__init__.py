"""Agent table: how to rebuild an agent's tools and per-run state from a run row.

Used by the MCP server (a separate process started by a CLI runtime), so a run executed
by Claude Code or Codex gets exactly the same tools, limits and state as the API loop.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from jobharness.harness.tools import Registry


@dataclass
class AgentSpec:
    registry: Callable[[], Registry]
    state: Callable[[object, dict], dict]


def _research() -> AgentSpec:
    from jobharness.agents import research
    return AgentSpec(research.build_registry, lambda conn, row: {})


def _tailor() -> AgentSpec:
    from jobharness.agents import tailor
    from jobharness.agents.tailor_tools import build_registry

    def state(conn, row):
        return {"inventory": tailor.load_inventory()[0], "track": tailor._track_of(row)}
    return AgentSpec(build_registry, state)


def _writer() -> AgentSpec:
    from jobharness.agents import tailor, writer
    from jobharness.agents.writer_tools import build_registry
    return AgentSpec(build_registry, lambda conn, row: writer._prepare(conn, row["posting_id"], tailor._track_of(row)))


def _angle() -> AgentSpec:
    from jobharness.agents import angle
    from jobharness.agents.angle_tools import build_registry
    return AgentSpec(build_registry, lambda conn, row: angle.prepare(conn, row["posting_id"]))


AGENTS: dict[str, Callable[[], AgentSpec]] = {
    "research_company": _research, "tailor_cv": _tailor, "write_application": _writer, "angle_brief": _angle,
}


def spec_for(agent: str) -> AgentSpec:
    if agent not in AGENTS:
        raise ValueError(f"unknown agent {agent!r}")
    return AGENTS[agent]()
