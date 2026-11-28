"""Tools for the tailoring agent. It can read the role and the claim inventory, run the
fabrication check, and hand over one accepted spec. It cannot fetch the web, write LaTeX,
compile, approve, or touch the application stage."""

from __future__ import annotations

from pydantic import ValidationError

from jobharness.agents.common_tools import propose_decision_tool, role_context_tool
from jobharness.cv import factcheck
from jobharness.cv.spec import TailorSpec, json_schema
from jobharness.harness.tools import Registry, Tool, ToolContext, ToolDenied

AGENT = "tailor_cv"

MODES = """Line modes:
- keep: the source claim verbatim (leave `text` empty). One source.
- trim: delete words from ONE source; add or reorder none.
- rewrite: new wording for the same facts (e.g. the JD's vocabulary for the same work). Every number and every \
name/tool/acronym must appear in the cited sources.
- merge: combine two or more sources into one line, same rule.
Bullets in an entry may cite only that entry's m:<slug>.* claims and f:* facts."""


def _parse(args: dict) -> TailorSpec:
    try:
        return TailorSpec.model_validate(args["spec"])
    except ValidationError as e:
        raise ToolDenied("spec does not match the schema: " + "; ".join(
            f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:8])) from e


def _inventory(ctx: ToolContext, args: dict) -> str:
    return ctx.state["inventory"].render_for_model(ctx.state["track"]) + "\n\n" + MODES


def _check(ctx: ToolContext, args: dict) -> str:
    return factcheck.summarize(factcheck.check(_parse(args), ctx.state["inventory"]))


def _save(ctx: ToolContext, args: dict) -> str:
    spec = _parse(args)
    probs = factcheck.check(spec, ctx.state["inventory"])
    if probs:
        raise ToolDenied("fabrication check refused the spec.\n" + factcheck.summarize(probs))
    ctx.state["spec"] = spec
    return ("accepted. After you finish, a judge model checks every rewritten line against its sources, the CV is "
            "compiled, and the owner reviews and approves it. Reply with a short summary and stop.")


def build_registry() -> Registry:
    spec_input = {"properties": {"spec": json_schema()}}
    reg = Registry()
    reg.register(role_context_tool())
    reg.register(Tool(
        name="get_cv_inventory", version="1", risk_level="read", allowed_agents=(AGENT,),
        description="Read the candidate's claim inventory for this run's CV track: every master-CV line and "
                    "confirmed fact with its claim ID, the project and skills lists, and what must not be claimed.",
        input_schema={"properties": {}}, handler=_inventory, max_calls_per_run=2))
    reg.register(Tool(
        name="check_tailoring", version="1", risk_level="read", allowed_agents=(AGENT,),
        description="Run the fabrication check on a draft spec and list every problem. Use it before saving.",
        input_schema=dict(spec_input), handler=_check, max_calls_per_run=6))
    reg.register(Tool(
        name="save_tailoring", version="1", risk_level="write_local", allowed_agents=(AGENT,),
        description="Hand over the final spec. It is refused unless it passes the fabrication check.",
        input_schema=dict(spec_input), handler=_save, max_calls_per_run=3))
    reg.register(propose_decision_tool())
    return reg
