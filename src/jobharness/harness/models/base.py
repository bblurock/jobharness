"""Model adapter interface.

Each provider adapter owns its *native* transcript (Anthropic content blocks go back
unchanged, as the API requires; OpenAI-style messages stay in that shape). The loop only
sees provider-neutral Turns, ToolCalls and Usage, so swapping a model is a config change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost_usd: float | None = None   # None = no known price for this model; never guessed
    latency_ms: int = 0


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall]
    stop: str                      # end | tool_use | max_tokens | refusal | other
    usage: Usage
    model: str
    raw_stop: str | None = None
    extra: dict = field(default_factory=dict)


class ModelAdapter(Protocol):
    provider: str
    model: str

    def start(self, system: str, user: str) -> None: ...
    def step(self, tools: list[ToolSpec], max_tokens: int = 16000) -> Turn: ...
    def add_tool_results(self, results: list[ToolResult]) -> None: ...
    def add_user(self, text: str) -> None: ...
    def snapshot(self) -> dict[str, Any]: ...      # JSON-able transcript for checkpoints
    def restore(self, snap: dict[str, Any]) -> None: ...


# USD per 1M tokens: (input, output, cache_read). Anthropic first-party list prices
# (Claude API skill, cached 2026-11-03). Other providers: add a row via
# `jh model price` or leave unknown; cost then shows as unknown, not zero.
PRICES: dict[str, tuple[float, float, float | None]] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, None),   # cache-read price not in our source; unknown if used
}
CACHE_WRITE_MULT = 1.25  # Anthropic 5-minute cache writes cost 1.25x input


def price(model: str, u: Usage, overrides: dict | None = None) -> float | None:
    p = (overrides or {}).get(model) or PRICES.get(model)
    if not p:
        return None
    inp, out, cread = p
    if cread is None:
        if u.cache_read:
            return None
        cread = 0.0
    return round((u.tokens_in * inp + u.tokens_out * out + u.cache_read * cread
                  + u.cache_write * inp * CACHE_WRITE_MULT) / 1e6, 6)


def api_cost(turn: Turn) -> float | None:
    """Spend to record on the turn's event. A subscription runtime (Claude Code, Codex) charges
    nothing per call, so its event carries no cost; the list-price equivalent goes in the payload."""
    return None if turn.extra.get("runtime") else turn.usage.cost_usd


def runtime_note(turn: Turn) -> dict:
    rt = turn.extra.get("runtime")
    return {"runtime": rt, "list_price_usd": turn.usage.cost_usd} if rt else {}
