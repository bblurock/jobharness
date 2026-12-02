"""Run an agent through a local coding-agent CLI on the owner's subscription.

The CLI (Claude Code or Codex) runs the conversation. Our tools reach it only through our
MCP server (harness/mcp_server.py), so policy, limits and the event log stay ours.

Claude Code is started with every built-in tool removed (`--tools ""`), only our MCP server
loaded (`--strict-mcp-config`), hooks off, no CLAUDE.md or auto-memory, in an empty
directory, and without ANTHROPIC_API_KEY so it uses the subscription login. Its stream
gives one event per model turn; we log each as a `model` event and enforce the run's
step / token / cost budget by stopping the process. Cost on a subscription is a
list-price equivalent, not a charge.

Codex has no option to remove its shell, so it runs in its read-only sandbox in an empty
directory: a weaker guarantee than Claude Code's, shown as such and opt-in per role.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from jobharness.db import repo
from jobharness.harness.models.base import ToolResult, ToolSpec, Turn, Usage, price

SUBSCRIPTION_NOTE = "subscription (list-price equivalent, not a charge)"
LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "limit reached", "overloaded", "429")


class RateLimited(RuntimeError):
    def __init__(self, msg: str, resets_at: int | None = None):
        super().__init__(msg)
        self.resets_at = resets_at


def _child_env(drop: tuple[str, ...]) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env["JOBHARNESS_HOME"] = str(repo.home())
    return env


def _mcp_cmd(run_id: int) -> tuple[str, list[str]]:
    return sys.executable, ["-m", "jobharness.harness.mcp_server", "--run", str(run_id)]


def _over_budget(usage: dict, budget) -> str | None:
    if usage["steps"] > budget.max_steps:
        return f"step budget ({budget.max_steps}) used"
    if usage["tokens_in"] + usage["tokens_out"] > budget.max_tokens:
        return f"token budget ({budget.max_tokens}) used"
    if usage["cost_usd"] > budget.max_cost_usd:
        return f"cost budget (${budget.max_cost_usd}, list-price equivalent) used"
    return None


def _halted(conn, run_id: int) -> str | None:
    r = conn.execute("SELECT payload_json FROM events WHERE run_id=? AND type='info' AND payload_json LIKE '%\"halt\"%'"
                     " ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
    return json.loads(r[0])["halt"] if r else None


class _CliBase:
    external_loop = True
    provider = "cli"
    executable = ""

    def __init__(self, model: str, executable: str | None = None, timeout_s: int = 1200):
        self.model = model
        self.exe = executable or shutil.which(self.executable) or self.executable
        self.timeout_s = timeout_s
        self._single: tuple[str, str] | None = None

    # ---- provided by each runtime ----------------------------------------
    def _env(self) -> dict:
        raise NotImplementedError

    def _command(self, d: Path, run_id: int, tools: list[str], system: str, user: str) -> list[str]:
        raise NotImplementedError

    def _on_event(self, ev: dict, run, usage: dict, state: dict) -> None:
        raise NotImplementedError

    def _single_shot(self, system: str, user: str) -> Turn:
        raise NotImplementedError

    # ---- agent loop -------------------------------------------------------
    def run(self, *, run, registry, ctx, budget, system: str, user: str):
        from jobharness.harness.loop import Outcome
        tools = [t.name for t in registry.for_agent(ctx.agent)]
        run.log("user", {"system_chars": len(system), "user": user, "tools": tools, "runtime": self.provider,
                         "model": f"{self.provider}:{self.model}", "budget": budget.as_dict(),
                         "billing": SUBSCRIPTION_NOTE})
        usage = {"steps": 0, "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cost_usd": 0.0,
                 "cost_unknown": False, "runtime": self.provider}
        state = {"final": "", "stop": None, "limit": None, "error": None}
        with tempfile.TemporaryDirectory(prefix="jh-run-") as d:
            cmd = self._command(Path(d), run.id, tools, system, user)
            proc = subprocess.Popen(cmd, cwd=d, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env=self._env())
            timer = threading.Timer(self.timeout_s, proc.kill)
            timer.start()
            started = time.monotonic()
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self._on_event(ev, run, usage, state)
                    run.set_usage(usage)
                    reason = _over_budget(usage, budget) or (
                        f"halted: {h}" if (h := _halted(run.conn, run.id)) else None)
                    if reason or state["limit"]:
                        state["stop"] = state["stop"] or reason
                        proc.kill()
                        break
                proc.wait(timeout=30)
            finally:
                timer.cancel()
            if hasattr(self, "_flush"):
                self._flush(run, usage, state)  # a turn cut off by a kill still counts
            err_tail = (proc.stderr.read() if proc.stderr else "")[-1500:]  # type: ignore[union-attr]
        if time.monotonic() - started >= self.timeout_s and not state["stop"]:
            state["stop"] = f"timed out after {self.timeout_s}s"
        run.set_usage(usage)
        if state["limit"]:
            msg = f"rate_limited: {state['limit'][0]}"
            run.log("info", {"rate_limited": state["limit"][0], "resets_at": state["limit"][1]})
            run.finish("failed", msg)
            return Outcome("failed", state["final"], run.id, usage["steps"], usage, msg)
        if state["stop"]:
            run.log("info", {"paused": state["stop"]})
            run.finish("paused", state["stop"])
            return Outcome("paused", state["final"], run.id, usage["steps"], usage, state["stop"])
        if state["error"] or proc.returncode not in (0, None):
            msg = state["error"] or f"{self.executable} exited {proc.returncode}: {err_tail}"
            run.log("error", {"error": msg})
            run.finish("failed", msg)
            return Outcome("failed", state["final"], run.id, usage["steps"], usage, msg)
        run.finish("completed")
        return Outcome("completed", state["final"], run.id, usage["steps"], usage)

    def _add_usage(self, usage: dict, u: Usage, cost: float | None) -> None:
        usage["steps"] += 1
        usage["tokens_in"] += u.tokens_in + u.cache_read + u.cache_write
        usage["tokens_out"] += u.tokens_out
        usage["cache_read"] += u.cache_read
        if cost is None:
            usage["cost_unknown"] = True
        else:
            usage["cost_usd"] = round(usage["cost_usd"] + cost, 6)

    # ---- single shot (judge) ---------------------------------------------
    def start(self, system: str, user: str) -> None:
        self._single = (system, user)

    def step(self, tools: list[ToolSpec], max_tokens: int = 16000) -> Turn:
        assert self._single is not None, "call start() first"
        return self._single_shot(*self._single)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        raise NotImplementedError("CLI runtimes run their own loop; use run()")

    def add_user(self, text: str) -> None:
        raise NotImplementedError

    def snapshot(self) -> dict:
        return {"provider": self.provider, "model": self.model, "note": "CLI runs are not resumable; re-run instead"}

    def restore(self, snap: dict) -> None:
        raise ValueError("a CLI run can't be resumed from a checkpoint; re-run it instead")


class ClaudeCodeRuntime(_CliBase):
    provider = "claude_code"
    executable = "claude"

    def _env(self) -> dict:
        return _child_env(drop=("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))

    def _base(self, d: Path, system: str) -> list[str]:
        sp = d / "system.txt"
        sp.write_text(system)
        return [self.exe, "-p", "--settings", json.dumps({"disableAllHooks": True}), "--setting-sources", "project",
                "--system-prompt-file", str(sp), "--strict-mcp-config", "--no-session-persistence",
                "--output-format", "stream-json", "--verbose", "--model", self.model]

    def _command(self, d: Path, run_id: int, tools: list[str], system: str, user: str) -> list[str]:
        cmd, args = _mcp_cmd(run_id)
        cfg = d / "mcp.json"
        cfg.write_text(json.dumps({"mcpServers": {"jh": {"command": cmd, "args": args,
                                                        "env": {"JOBHARNESS_HOME": str(repo.home()),
                                                                "JOBHARNESS_OWNER": os.environ.get(
                                                                    "JOBHARNESS_OWNER", "owner")}}}}))
        return [*self._base(d, system), "--tools", "", "--mcp-config", str(cfg),
                "--allowedTools", *[f"mcp__jh__{t}" for t in tools], "--permission-mode", "dontAsk", user]

    def _flush(self, run, usage: dict, state: dict) -> None:
        """Log one model turn. Claude Code streams a turn as several `assistant` events with the
        same message id (one per content block, usage growing), so a turn is logged once, when
        the next turn starts or the run ends, with its final usage."""
        cur = state.pop("cur", None)
        if not cur:
            return
        u = cur["usage"]
        usage_ = Usage(tokens_in=u.get("input_tokens", 0), tokens_out=u.get("output_tokens", 0),
                       cache_read=u.get("cache_read_input_tokens", 0), cache_write=u.get("cache_creation_input_tokens", 0))
        cost = price(self.model, usage_)
        self._add_usage(usage, usage_, cost)
        state["final"] = cur["text"] or state["final"]
        run.log("model", {"text": cur["text"], "stop": cur["stop"], "tool_calls": cur["calls"], "runtime": self.provider,
                          "usage_note": "per-turn tokens are provisional; run totals come from the CLI's report"},
                model=cur["model"], tokens_in=usage_.tokens_in, tokens_out=usage_.tokens_out,
                cache_read=usage_.cache_read, cost_usd=None)  # subscription: no per-call spend

    def _on_event(self, ev: dict, run, usage: dict, state: dict) -> None:
        t = ev.get("type")
        if t == "assistant":
            msg = ev.get("message") or {}
            cur = state.get("cur")
            if cur is None or cur["id"] != msg.get("id"):
                self._flush(run, usage, state)
                cur = state["cur"] = {"id": msg.get("id"), "text": "", "calls": [], "usage": {}, "stop": None,
                                      "model": msg.get("model") or self.model}
            for b in msg.get("content") or []:
                if b.get("type") == "text":
                    cur["text"] += b.get("text", "")
                elif b.get("type") == "tool_use":
                    cur["calls"].append(b.get("name", "").removeprefix("mcp__jh__"))
            cur["usage"] = msg.get("usage") or cur["usage"]
            cur["stop"] = msg.get("stop_reason") or cur["stop"]
            return
        if t in ("user", "result"):
            self._flush(run, usage, state)
        if t == "rate_limit_event":
            info = ev.get("rate_limit_info") or {}
            run.log("info", {"rate_limit": {k: info.get(k) for k in ("status", "rateLimitType", "resetsAt")},
                             "utilization": (info.get("unifiedWindows") or {}).get(info.get("rateLimitType") or "",
                                                                                   {}).get("utilization")})
            if info.get("status") not in (None, "allowed", "allowed_warning"):
                state["limit"] = (info.get("rateLimitType") or "limit", info.get("resetsAt"))
        elif t == "result":
            state["final"] = ev.get("result") or state["final"]
            run.log("info", {"cli_reported": {"num_turns": ev.get("num_turns"), "usage": ev.get("usage"),
                                              "list_price_usd": ev.get("total_cost_usd")}})
            # The stream's per-turn usage is provisional (output tokens arrive incomplete), so the
            # run's totals come from Claude Code's own final report.
            u = ev.get("usage") or {}
            if u:
                usage["tokens_in"] = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                      + u.get("cache_creation_input_tokens", 0))
                usage["tokens_out"] = u.get("output_tokens", 0)
                usage["cache_read"] = u.get("cache_read_input_tokens", 0)
            if ev.get("total_cost_usd") is not None:
                usage["cost_usd"] = round(float(ev["total_cost_usd"]), 6)
                usage["cost_unknown"] = False
            usage["cost_basis"] = "list-price equivalent (subscription)"
            denied = ev.get("permission_denials") or []
            if denied:
                run.log("info", {"cli_permission_denials": denied})
            if ev.get("is_error"):
                text = str(ev.get("result") or ev.get("subtype") or "")
                if any(w in text.lower() for w in LIMIT_WORDS) or ev.get("api_error_status") == 429:
                    state["limit"] = (text[:120], None)
                else:
                    state["error"] = f"claude: {text[:500]}"

    def _single_shot(self, system: str, user: str) -> Turn:
        with tempfile.TemporaryDirectory(prefix="jh-one-") as d:
            # The prompt goes on stdin: `--tools` takes a variadic list, so a prompt placed after it
            # would be read as a tool name and claude would get no prompt at all.
            cmd = [*self._base(Path(d), system), "--tools", ""]
            cmd[cmd.index("stream-json")] = "json"
            cmd.remove("--verbose")
            t0 = time.monotonic()
            p = subprocess.run(cmd, cwd=d, input=user, capture_output=True, text=True, env=self._env(), timeout=self.timeout_s,
                               check=False)
        try:
            d = json.loads(p.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"claude returned no JSON: {(p.stderr or p.stdout)[-500:]}") from e
        if d.get("is_error"):
            raise RuntimeError(f"claude: {str(d.get('result'))[:300]}")
        u = d.get("usage") or {}
        usage = Usage(tokens_in=u.get("input_tokens", 0), tokens_out=u.get("output_tokens", 0),
                      cache_read=u.get("cache_read_input_tokens", 0), cache_write=u.get("cache_creation_input_tokens", 0),
                      latency_ms=int((time.monotonic() - t0) * 1000))
        usage.cost_usd = price(self.model, usage)
        return Turn(text=d.get("result") or "", tool_calls=[], stop="end", usage=usage, model=self.model,
                    extra={"runtime": self.provider})


class CodexRuntime(_CliBase):
    provider = "codex"
    executable = "codex"

    def _env(self) -> dict:
        return _child_env(drop=("OPENAI_API_KEY",))

    def _base(self, d: Path) -> list[str]:
        cmd = [self.exe, "exec", "--json", "-s", "read-only", "--ephemeral", "--ignore-user-config",
               "--skip-git-repo-check", "-C", str(d)]
        if self.model and self.model != "default":
            cmd += ["-m", self.model]
        return cmd

    def _command(self, d: Path, run_id: int, tools: list[str], system: str, user: str) -> list[str]:
        cmd, args = _mcp_cmd(run_id)
        env = {"JOBHARNESS_HOME": str(repo.home()), "JOBHARNESS_OWNER": os.environ.get("JOBHARNESS_OWNER", "owner")}
        toml_env = "{" + ", ".join(f'{k}="{v}"' for k, v in env.items()) + "}"
        return [*self._base(d), "-c", f"mcp_servers.jh.command={json.dumps(cmd)}",
                "-c", f"mcp_servers.jh.args={json.dumps(args)}", "-c", f"mcp_servers.jh.env={toml_env}",
                # our MCP server enforces the policy, so Codex may call its tools without asking;
                # shell commands still need approval, and exec mode can't give it (never approved)
                "-c", 'mcp_servers.jh.default_tools_approval_mode="approve"',
                "-c", f"mcp_servers.jh.enabled_tools={json.dumps(tools)}",
                f"{system}\n\n---\n\n{user}\n\nUse only the jh tools. Do not run shell commands."]

    def _on_event(self, ev: dict, run, usage: dict, state: dict) -> None:
        t = ev.get("type")
        item = ev.get("item") or {}
        if t == "item.completed" and item.get("type") == "agent_message":
            state["final"] = item.get("text") or state["final"]
            run.log("model", {"text": state["final"], "runtime": self.provider}, model=self.model, cost_usd=None)
        elif t == "item.completed" and item.get("type") in ("command_execution", "local_shell_call"):
            run.log("info", {"codex_shell": str(item.get("command") or item)[:300]})
        elif t == "turn.completed":
            u = ev.get("usage") or {}
            cached = u.get("cached_input_tokens", 0)
            usage_ = Usage(tokens_in=max(u.get("input_tokens", 0) - cached, 0), tokens_out=u.get("output_tokens", 0),
                           cache_read=cached)
            self._add_usage(usage, usage_, price(self.model, usage_))
        elif t in ("turn.failed", "error"):
            text = json.dumps(ev)[:500]
            if any(w in text.lower() for w in LIMIT_WORDS):
                state["limit"] = (text[:120], None)
            else:
                state["error"] = f"codex: {text}"

    def _single_shot(self, system: str, user: str) -> Turn:
        with tempfile.TemporaryDirectory(prefix="jh-one-") as d:
            p = subprocess.run([*self._base(Path(d)), f"{system}\n\n---\n\n{user}"], cwd=d, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, env=self._env(), timeout=self.timeout_s, check=False)
        text, usage = "", Usage()
        for line in p.stdout.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
                text = ev["item"].get("text", "")
            if ev.get("type") == "turn.completed":
                u = ev.get("usage") or {}
                usage = Usage(tokens_in=u.get("input_tokens", 0), tokens_out=u.get("output_tokens", 0),
                              cache_read=u.get("cached_input_tokens", 0))
        usage.cost_usd = price(self.model, usage)
        return Turn(text=text, tool_calls=[], stop="end", usage=usage, model=self.model,
                    extra={"runtime": self.provider})
