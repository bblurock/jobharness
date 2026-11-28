"""OpenAI and OpenRouter (any OpenAI-compatible endpoint) via the official `openai` SDK,
Chat Completions with function tools — the shape both providers accept.

Cost: OpenAI list prices are not hard-coded (we don't guess them). Set them with
`jh model price <model> <in> <out> [cache_read]`. OpenRouter may report `usage.cost`
itself; when present it is used as-is.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from openai import OpenAI

from jobharness.harness.models.base import ToolCall, ToolResult, ToolSpec, Turn, Usage, price

OPENROUTER_BASE = "https://openrouter.ai/api/v1"


class OpenAICompatAdapter:
    def __init__(self, model: str, provider: str = "openai", client: Any = None, prices: dict | None = None):
        self.provider = provider
        self.model = model
        self.prices = prices or {}
        if client is not None:
            self.client = client
        elif provider == "openrouter":
            self.client = OpenAI(base_url=OPENROUTER_BASE, api_key=os.environ.get("OPENROUTER_API_KEY"))
        else:
            self.client = OpenAI()
        self.messages: list[dict] = []

    def start(self, system: str, user: str) -> None:
        self.messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self, tools: list[ToolSpec], max_tokens: int = 16000) -> Turn:
        t0 = time.monotonic()
        kw: dict[str, Any] = {}
        if self.provider == "openrouter":
            kw["extra_body"] = {"usage": {"include": True}}
        if tools:
            kw["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                             "parameters": t.input_schema}} for t in tools]
        resp = self.client.chat.completions.create(
            model=self.model, messages=self.messages, max_completion_tokens=max_tokens, **kw)  # type: ignore[arg-type]
        latency = int((time.monotonic() - t0) * 1000)
        choice = resp.choices[0]
        msg = choice.message
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {"__invalid_json__": tc.function.arguments}
            calls.append(ToolCall(id=tc.id, name=tc.function.name, input=args))
        assistant: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if msg.tool_calls:
            assistant["tool_calls"] = [{"id": tc.id, "type": "function",
                                        "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                       for tc in msg.tool_calls]
        self.messages.append(assistant)
        u = resp.usage
        cached = 0
        if u is not None and getattr(u, "prompt_tokens_details", None) is not None:
            cached = getattr(u.prompt_tokens_details, "cached_tokens", 0) or 0
        usage = Usage(tokens_in=((u.prompt_tokens or 0) - cached) if u else 0,
                      tokens_out=(u.completion_tokens or 0) if u else 0, cache_read=cached, latency_ms=latency)
        reported = getattr(u, "cost", None) if u is not None else None
        usage.cost_usd = float(reported) if isinstance(reported, (int, float)) else price(self.model, usage, self.prices)
        stop = {"stop": "end", "tool_calls": "tool_use", "length": "max_tokens",
                "content_filter": "refusal"}.get(choice.finish_reason or "", "other")
        return Turn(text=msg.content or "", tool_calls=calls, stop=stop, usage=usage,
                    model=getattr(resp, "model", None) or self.model, raw_stop=choice.finish_reason)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            self.messages.append({"role": "tool", "tool_call_id": r.call_id,
                                  "content": ("ERROR: " if r.is_error else "") + r.content})

    def snapshot(self) -> dict:
        return {"provider": self.provider, "model": self.model, "messages": self.messages}

    def restore(self, snap: dict) -> None:
        self.messages = snap["messages"]
