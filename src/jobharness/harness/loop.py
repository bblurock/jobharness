"""The agent loop: model -> tool calls -> results -> repeat, inside hard budgets.

The loop itself is deliberately boring (every harness converges on it). What matters is
around it: budgets checked before each step, every call logged, policy enforced by the
registry, a checkpoint after every step, and an explicit end state.
"""

from __future__ import annotations

from dataclasses import dataclass

from jobharness.harness.models.base import ModelAdapter, ToolResult
from jobharness.harness.runs import Run
from jobharness.harness.tools import Registry, StopRun, ToolContext, ToolDenied


@dataclass
class Budget:
    max_steps: int = 12
    max_tokens: int = 200_000          # input + output across the run
    max_cost_usd: float = 1.00
    max_output_tokens_per_step: int = 16_000

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class BudgetExceeded(Exception):
    pass


@dataclass
class Outcome:
    status: str                         # completed | failed | paused
    final_text: str
    run_id: int
    steps: int
    usage: dict
    error: str | None = None


def run_agent(*, run: Run, adapter: ModelAdapter, registry: Registry, ctx: ToolContext, budget: Budget,
              system: str | None = None, user: str | None = None, resume: bool = False) -> Outcome:
    if getattr(adapter, "external_loop", False):
        # A CLI runtime (Claude Code / Codex) runs the conversation; our tools reach it via MCP.
        if resume:
            raise ValueError("runs on a CLI runtime can't resume from a checkpoint; re-run instead")
        assert system is not None and user is not None
        return adapter.run(run=run, registry=registry, ctx=ctx, budget=budget, system=system, user=user)
    tools = registry.for_agent(ctx.agent)
    specs = [t.spec() for t in tools]
    usage = {"steps": 0, "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cost_usd": 0.0, "cost_unknown": False}

    if resume:
        snap = run.load_transcript()
        if snap is None:
            raise ValueError("nothing to resume: run has no checkpoint")
        adapter.restore(snap)
        usage.update({k: v for k, v in (run.row().get("usage") or {}).items() if k in usage})
        run.log("info", {"resumed_at_step": usage["steps"]})
        run.conn.execute("UPDATE runs SET status='running' WHERE id=?", (run.id,))
        run.conn.commit()
    else:
        assert system is not None and user is not None
        adapter.start(system, user)
        run.log("user", {"system_chars": len(system), "user": user, "tools": [s.name for s in specs],
                         "model": f"{adapter.provider}:{adapter.model}", "budget": budget.as_dict()})

    final_text = ""
    try:
        while True:
            _check_budget(usage, budget)
            turn = adapter.step(specs, max_tokens=budget.max_output_tokens_per_step)
            usage["steps"] += 1
            usage["tokens_in"] += turn.usage.tokens_in + turn.usage.cache_read
            usage["tokens_out"] += turn.usage.tokens_out
            usage["cache_read"] += turn.usage.cache_read
            if turn.usage.cost_usd is None:
                usage["cost_unknown"] = True
            else:
                usage["cost_usd"] = round(usage["cost_usd"] + turn.usage.cost_usd, 6)
            run.log("model", {"text": turn.text, "stop": turn.stop, "raw_stop": turn.raw_stop,
                              "tool_calls": [c.__dict__ for c in turn.tool_calls], **turn.extra},
                    model=turn.model, tokens_in=turn.usage.tokens_in, tokens_out=turn.usage.tokens_out,
                    cache_read=turn.usage.cache_read, cost_usd=turn.usage.cost_usd, latency_ms=turn.usage.latency_ms)
            run.set_usage(usage)
            final_text = turn.text or final_text

            if turn.stop == "refusal":
                raise RuntimeError(f"model refused (category: {turn.extra.get('refusal_category')})")
            if turn.stop == "max_tokens" and not turn.tool_calls:
                raise RuntimeError("model hit the output limit mid-answer; raise max_output_tokens_per_step")
            if turn.stop == "pause":
                run.checkpoint({"steps": usage["steps"]}, adapter.snapshot())
                continue
            if not turn.tool_calls:
                break

            results = []
            for call in turn.tool_calls:
                run.log("tool_call", {"id": call.id, "name": call.name, "input": call.input})
                try:
                    out = registry.call(ctx, call.name, call.input)
                    run.log("tool_result", {"id": call.id, "name": call.name, "output": out})
                    results.append(ToolResult(call.id, out))
                except ToolDenied as e:
                    run.log("tool_denied", {"id": call.id, "name": call.name, "reason": str(e)})
                    results.append(ToolResult(call.id, f"Denied by policy: {e}", is_error=True))
                except StopRun:
                    raise
                except Exception as e:  # noqa: BLE001 — tool bug: logged with its type, reported to the model
                    run.log("error", {"id": call.id, "name": call.name, "error": f"{type(e).__name__}: {e}"})
                    results.append(ToolResult(call.id, f"Tool failed: {type(e).__name__}: {e}", is_error=True))
            adapter.add_tool_results(results)
            run.checkpoint({"steps": usage["steps"]}, adapter.snapshot())

        run.checkpoint({"steps": usage["steps"], "done": True}, adapter.snapshot())
        run.finish("completed")
        return Outcome("completed", final_text, run.id, usage["steps"], usage)
    except (BudgetExceeded, StopRun) as e:
        run.log("info", {"paused": str(e)})
        run.checkpoint({"steps": usage["steps"], "paused": str(e)}, adapter.snapshot())
        run.finish("paused", str(e))
        return Outcome("paused", final_text, run.id, usage["steps"], usage, str(e))
    except Exception as e:  # noqa: BLE001 — any other failure ends the run as failed, logged with its type
        run.log("error", {"error": f"{type(e).__name__}: {e}"})
        run.checkpoint({"steps": usage["steps"], "failed": True}, adapter.snapshot())
        run.finish("failed", f"{type(e).__name__}: {e}")
        return Outcome("failed", final_text, run.id, usage["steps"], usage, f"{type(e).__name__}: {e}")


def _check_budget(usage: dict, b: Budget) -> None:
    if usage["steps"] >= b.max_steps:
        raise BudgetExceeded(f"step budget ({b.max_steps}) used")
    if usage["tokens_in"] + usage["tokens_out"] >= b.max_tokens:
        raise BudgetExceeded(f"token budget ({b.max_tokens}) used")
    if usage["cost_usd"] >= b.max_cost_usd:
        raise BudgetExceeded(f"cost budget (${b.max_cost_usd}) used")
