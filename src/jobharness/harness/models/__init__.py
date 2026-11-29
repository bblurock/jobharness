"""Model roles -> adapters. The `model_roles` table decides which provider and model an
agent role uses; changing it needs no code change."""

from __future__ import annotations

from jobharness.db import repo
from jobharness.harness.models.base import ModelAdapter

# Defaults written by `jh init`/`jh model reset`. Claude Opus 5.5 is the default model;
# switch any role (e.g. to a cheaper Haiku/Sonnet, or an OpenAI/OpenRouter model) with `jh model set`.
DEFAULT_ROLES = {
    "researcher": ("anthropic", "claude-opus-5-5"),
    "screener": ("anthropic", "claude-opus-5-5"),
    "judge": ("anthropic", "claude-opus-5-5"),
    "writer": ("anthropic", "claude-opus-5-5"),
}


def ensure_defaults(conn) -> None:
    for role, (prov, model) in DEFAULT_ROLES.items():
        conn.execute("INSERT OR IGNORE INTO model_roles(role, provider, model, updated_at) VALUES (?,?,?,?)",
                     (role, prov, model, repo.now()))
    conn.commit()


def set_role(conn, role: str, provider: str, model: str) -> dict:
    conn.execute("INSERT INTO model_roles(role, provider, model, updated_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(role) DO UPDATE SET provider=excluded.provider, model=excluded.model, "
                 "updated_at=excluded.updated_at", (role, provider, model, repo.now()))
    conn.commit()
    return repo.row(conn.execute("SELECT * FROM model_roles WHERE role=?", (role,)).fetchone()) or {}


def _prices(conn) -> dict:
    return {r["model"]: (r["input"], r["output"], r["cache_read"])
            for r in conn.execute("SELECT * FROM model_prices")}


def set_price(conn, model: str, inp: float, out: float, cache_read: float | None) -> None:
    conn.execute("INSERT INTO model_prices(model, input, output, cache_read, updated_at) VALUES (?,?,?,?,?) "
                 "ON CONFLICT(model) DO UPDATE SET input=excluded.input, output=excluded.output, "
                 "cache_read=excluded.cache_read, updated_at=excluded.updated_at",
                 (model, inp, out, cache_read, repo.now()))
    conn.commit()


def for_role(conn, role: str, **kw) -> ModelAdapter:
    ensure_defaults(conn)
    r = conn.execute("SELECT provider, model FROM model_roles WHERE role=?", (role,)).fetchone()
    if r is None:
        raise ValueError(f"no model configured for role {role!r}; run `jh model set {role} <provider> <model>`")
    provider, model = r["provider"], r["model"]
    if provider == "anthropic":
        from jobharness.harness.models.anthropic_adapter import AnthropicAdapter
        return AnthropicAdapter(model, **kw)
    if provider in ("openai", "openrouter"):
        from jobharness.harness.models.openai_adapter import OpenAICompatAdapter
        return OpenAICompatAdapter(model, provider=provider, prices=_prices(conn))
    if provider == "claude_code":
        from jobharness.harness.cli_runtime import ClaudeCodeRuntime
        return ClaudeCodeRuntime(model)  # type: ignore[return-value]
    if provider == "codex":
        from jobharness.harness.cli_runtime import CodexRuntime
        return CodexRuntime(model)  # type: ignore[return-value]
    raise ValueError(f"provider {provider!r} cannot be built from config (fake is for tests)")
