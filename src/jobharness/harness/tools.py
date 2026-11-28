"""Tool registry with policy enforced in code, before every call.

A tool is a manifest plus a handler. The manifest decides who may call it and how often;
the handler never runs unless every check passes. Denials are logged as `tool_denied`
events and returned to the model as errors, so the loop keeps going.

Hard rule: there is no risk level for outbound side effects. A tool that would submit an
application, send a message, or click anything in a logged-in browser cannot be expressed
here, so it cannot be registered.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from jobharness.harness.models.base import ToolSpec

RISK_LEVELS = ("read", "write_local")


class ToolDenied(Exception):
    pass


@dataclass
class ToolContext:
    conn: Any
    run_id: int
    agent: str
    posting_id: int | None
    human_present: bool = False
    created: list[int] = field(default_factory=list)   # artifact ids written by this run
    state: dict = field(default_factory=dict)          # per-run scratch for an agent's tools (never persisted)


@dataclass
class Tool:
    name: str
    version: str
    description: str
    input_schema: dict
    risk_level: str
    handler: Callable[[ToolContext, dict], str]
    allowed_agents: tuple[str, ...] = ("*",)
    requires_human_present: bool = False
    rate_limit_per_min: int | None = None
    max_calls_per_run: int | None = None
    daily_budget: int | None = None
    stop_on: tuple[str, ...] = ()        # substrings in a result that end the run (e.g. a CAPTCHA page)

    def __post_init__(self):
        if self.risk_level not in RISK_LEVELS:
            raise ValueError(f"tool {self.name}: risk_level {self.risk_level!r} is not allowed; "
                             f"only {RISK_LEVELS} exist, by design")
        props = self.input_schema.get("properties", {})
        self.input_schema.setdefault("type", "object")
        self.input_schema.setdefault("additionalProperties", False)
        self.input_schema.setdefault("required", list(props))

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.input_schema)


class StopRun(Exception):
    """Raised when a tool result matches a stop condition."""


class Registry:
    def __init__(self):
        self.tools: dict[str, Tool] = {}
        self._recent: dict[str, deque] = defaultdict(deque)
        self._per_run: dict[tuple[int, str], int] = defaultdict(int)

    def register(self, tool: Tool) -> Tool:
        if tool.name in self.tools:
            raise ValueError(f"tool {tool.name} already registered")
        self.tools[tool.name] = tool
        return tool

    def for_agent(self, agent: str) -> list[Tool]:
        return [t for t in self.tools.values() if "*" in t.allowed_agents or agent in t.allowed_agents]

    def sync_manifest(self, conn) -> None:
        """Mirror manifests into the `tools` table so the dashboard can show them."""
        for t in self.tools.values():
            conn.execute(
                "INSERT INTO tools(name, version, schema_json, risk_level, allowed_agents_json, requires_human_present,"
                " rate_limit_per_min, daily_budget, stop_on_json) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET version=excluded.version, schema_json=excluded.schema_json, "
                "risk_level=excluded.risk_level, allowed_agents_json=excluded.allowed_agents_json, "
                "requires_human_present=excluded.requires_human_present, rate_limit_per_min=excluded.rate_limit_per_min,"
                " daily_budget=excluded.daily_budget, stop_on_json=excluded.stop_on_json",
                (t.name, t.version, json.dumps(t.input_schema), t.risk_level, json.dumps(list(t.allowed_agents)),
                 int(t.requires_human_present), t.rate_limit_per_min, t.daily_budget, json.dumps(list(t.stop_on))))
        conn.commit()

    def check(self, ctx: ToolContext, name: str, args: dict) -> Tool:
        tool = self.tools.get(name)
        if tool is None:
            raise ToolDenied(f"unknown tool {name!r}")
        if "*" not in tool.allowed_agents and ctx.agent not in tool.allowed_agents:
            raise ToolDenied(f"agent {ctx.agent!r} may not call {name}")
        if tool.requires_human_present and not ctx.human_present:
            raise ToolDenied(f"{name} needs the owner present; start the run interactively")
        _validate(tool.input_schema, args)
        if tool.max_calls_per_run is not None and self._per_run[(ctx.run_id, name)] >= tool.max_calls_per_run:
            raise ToolDenied(f"{name}: per-run limit of {tool.max_calls_per_run} calls reached")
        if tool.rate_limit_per_min is not None:
            q, now = self._recent[name], time.monotonic()
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= tool.rate_limit_per_min:
                raise ToolDenied(f"{name}: rate limit {tool.rate_limit_per_min}/min reached")
        if tool.daily_budget is not None:
            used = ctx.conn.execute(
                "SELECT COUNT(*) FROM events WHERE type='tool_call' AND json_extract(payload_json,'$.name')=? "
                "AND ts >= date('now')", (name,)).fetchone()[0]
            if used >= tool.daily_budget:
                raise ToolDenied(f"{name}: daily budget of {tool.daily_budget} calls used")
        return tool

    def call(self, ctx: ToolContext, name: str, args: dict) -> str:
        tool = self.check(ctx, name, args)
        self._per_run[(ctx.run_id, name)] += 1
        self._recent[name].append(time.monotonic())
        out = tool.handler(ctx, args)
        for marker in tool.stop_on:
            if marker.lower() in out.lower():
                raise StopRun(f"{name} returned a stop condition ({marker!r}); run halted for the owner to check")
        return out


def _validate(schema: dict, args: dict) -> None:
    """Small structural check (required keys, no extras, primitive types). Enough to
    reject malformed or truncated model output before a handler runs."""
    if not isinstance(args, dict):
        raise ToolDenied("tool input must be an object")
    props = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if k not in args]
    if missing:
        raise ToolDenied(f"missing required input: {missing}")
    if schema.get("additionalProperties") is False:
        extra = [k for k in args if k not in props]
        if extra:
            raise ToolDenied(f"unexpected input: {extra}")
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
    for k, v in args.items():
        t = props.get(k, {}).get("type")
        if t in types and not isinstance(v, types[t]):
            raise ToolDenied(f"input {k!r} must be {t}")
        if t == "integer" and isinstance(v, bool):
            raise ToolDenied(f"input {k!r} must be integer")

