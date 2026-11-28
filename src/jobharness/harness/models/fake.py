"""Scripted model for tests and offline demos. Each script entry is one Turn."""

from __future__ import annotations

from jobharness.harness.models.base import ToolCall, ToolResult, ToolSpec, Turn, Usage


class FakeAdapter:
    provider = "fake"

    def __init__(self, script: list[dict], model: str = "fake-1"):
        self.model = model
        self.script = list(script)
        self.messages: list[dict] = []
        self.seen_tools: list[list[str]] = []

    def start(self, system: str, user: str) -> None:
        self.messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def step(self, tools: list[ToolSpec], max_tokens: int = 16000) -> Turn:
        self.seen_tools.append([t.name for t in tools])
        if not self.script:
            return Turn(text="(script exhausted)", tool_calls=[], stop="end", usage=Usage(), model=self.model)
        s = self.script.pop(0)
        calls = [ToolCall(id=f"call_{len(self.messages)}_{i}", name=c["name"], input=c.get("input", {}))
                 for i, c in enumerate(s.get("calls", []))]
        self.messages.append({"role": "assistant", "content": s.get("text", ""),
                              "calls": [c.__dict__ for c in calls]})
        u = s.get("usage", {"tokens_in": 100, "tokens_out": 20})
        return Turn(text=s.get("text", ""), tool_calls=calls, stop="tool_use" if calls else s.get("stop", "end"),
                    usage=Usage(**u, cost_usd=s.get("cost", 0.0)), model=self.model)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        self.messages.append({"role": "tool", "results": [r.__dict__ for r in results]})

    def snapshot(self) -> dict:
        return {"provider": "fake", "model": self.model, "messages": self.messages, "script": self.script}

    def restore(self, snap: dict) -> None:
        self.messages = snap["messages"]
        self.script = snap.get("script", [])
