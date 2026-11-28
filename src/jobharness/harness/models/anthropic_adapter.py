"""Claude via the official Anthropic SDK (Messages API, manual tool loop).

- The assistant's `response.content` is appended unchanged every turn, so thinking
  blocks stay valid (the API requires an append-only history).
- Adaptive thinking is the default on current models; depth is set with `effort`.
- Refusals: server-side fallback (`fallbacks: "default"`) is enabled, and a
  `refusal` stop reason is surfaced to the loop instead of being read as text.
"""

from __future__ import annotations

import time
from typing import Any

import anthropic

from jobharness.harness.models.base import ToolCall, ToolResult, ToolSpec, Turn, Usage, price

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicAdapter:
    provider = "anthropic"

    def __init__(self, model: str, effort: str = "medium", client: Any = None):
        self.model = model
        self.effort = effort
        self.client = client or anthropic.Anthropic()
        self.system = ""
        self.messages: list[Any] = []

    def start(self, system: str, user: str) -> None:
        self.system = system
        self.messages = [{"role": "user", "content": user}]

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self, tools: list[ToolSpec], max_tokens: int = 16000) -> Turn:
        t0 = time.monotonic()
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=self.system,
            messages=self.messages,
            tools=[{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools],
            output_config={"effort": self.effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        latency = int((time.monotonic() - t0) * 1000)
        self.messages.append({"role": "assistant", "content": resp.content})
        u = resp.usage
        usage = Usage(tokens_in=u.input_tokens or 0, tokens_out=u.output_tokens or 0,
                      cache_read=getattr(u, "cache_read_input_tokens", 0) or 0,
                      cache_write=getattr(u, "cache_creation_input_tokens", 0) or 0, latency_ms=latency)
        served_by = getattr(resp, "model", None) or self.model
        usage.cost_usd = price(served_by, usage)
        calls = [ToolCall(id=b.id, name=b.name, input=dict(b.input)) for b in resp.content if b.type == "tool_use"]
        text = "".join(b.text for b in resp.content if b.type == "text")
        stop = {"end_turn": "end", "tool_use": "tool_use", "max_tokens": "max_tokens",
                "refusal": "refusal", "pause_turn": "pause"}.get(resp.stop_reason or "", "other")
        extra = {}
        if resp.stop_reason == "refusal" and getattr(resp, "stop_details", None):
            extra["refusal_category"] = getattr(resp.stop_details, "category", None)
        return Turn(text=text, tool_calls=calls, stop=stop, usage=usage, model=served_by,
                    raw_stop=resp.stop_reason, extra=extra)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        # All results for one assistant turn go back in a single user message.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}
            for r in results]})

    def snapshot(self) -> dict:
        def dump(m):
            c = m["content"]
            if isinstance(c, list):
                c = [b.model_dump(exclude_none=True) if hasattr(b, "model_dump") else b for b in c]
            return {"role": m["role"], "content": c}
        return {"provider": self.provider, "model": self.model, "system": self.system,
                "messages": [dump(m) for m in self.messages]}

    def restore(self, snap: dict) -> None:
        self.system = snap["system"]
        self.messages = snap["messages"]
