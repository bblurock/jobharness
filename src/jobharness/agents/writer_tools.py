"""Tools for the writer agent: read the role, the sources it may cite and the form; run
the writing check; hand over one accepted spec. No web, no LaTeX, no approval."""

from __future__ import annotations

from pydantic import ValidationError

from jobharness.agents.common_tools import propose_decision_tool, role_context_tool
from jobharness.harness.tools import Registry, Tool, ToolContext, ToolDenied
from jobharness.writing import check as wcheck
from jobharness.writing import sources
from jobharness.writing.spec import WritingSpec, json_schema

AGENT = "write_application"

RULES = """How to cite:
- Each paragraph has a role and cites claim IDs.
- experience: past work. Cite only m: (master CV) and f: (confirmed facts).
- company: about this employer. Must cite c: (company brief) or j: (job description).
- motivation / plan / closing: why this role and what you'd do. May cite u: (the candidate's own words).
- Every number and every name, tool or acronym in a paragraph must appear in what it cites.
- Never write a stronger role than the sources ("worked with" never becomes "led"); keep "co-" and "with my co-founder".

Style (checked by code; a hit blocks the save):
- No em dashes. No stock phrases ("passionate about", "hit the ground running", "perfect fit", "I am writing to").
- No AI vocabulary (delve, leverage, robust, landscape, showcase, foster, pivotal, seamless, ...).
- No "not just X but Y" and no tacked-on ", highlighting/ensuring/showcasing ..." clauses.
- Never copy 5+ words in a row from the JD or the company brief. Say it in the candidate's words.
- Plain, specific, first person. Short sentences are fine. Prefer one concrete detail to three adjectives.
- Write the way the candidate talks: reuse the candidate's own phrasing from u: where it fits (translate if needed)."""


def _parse(args: dict) -> WritingSpec:
    try:
        return WritingSpec.model_validate(args["spec"])
    except ValidationError as e:
        raise ToolDenied("spec does not match the schema: " + "; ".join(
            f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:8])) from e


def _sources(ctx: ToolContext, args: dict) -> str:
    st = ctx.state
    form = st.get("form") or {}
    fields = [f for f in form.get("fields", []) if f["kind"] != "fact"]
    form_txt = "\n".join(f"- field_id `{f['id']}`: {f['label']}" for f in fields) or "- (no free-text fields)"
    return "\n\n".join([st["inventory"].render_for_model(st["track"]), sources.render_extra(st["inventory"]),
                        "## Application form free-text fields (answer each one)\n" + form_txt, RULES])


def _run_check(ctx: ToolContext, spec: WritingSpec):
    st = ctx.state
    return wcheck.check(spec, st["inventory"], form=st.get("form"), echo=st["echo"], always_ok=st["always_ok"])


def _check(ctx: ToolContext, args: dict) -> str:
    probs, warns = _run_check(ctx, _parse(args))
    return wcheck.summarize(probs, warns)


def _save(ctx: ToolContext, args: dict) -> str:
    spec = _parse(args)
    probs, warns = _run_check(ctx, spec)
    if probs:
        raise ToolDenied("the writing check refused the spec.\n" + wcheck.summarize(probs, warns))
    ctx.state["spec"] = spec
    return ("accepted. A judge model now reviews each paragraph, the letter is compiled, and the candidate "
            "reviews and approves it. Reply with a short summary and stop.")


def build_registry() -> Registry:
    spec_input = {"properties": {"spec": json_schema()}}
    reg = Registry()
    reg.register(role_context_tool())
    reg.register(Tool(
        name="get_sources", version="1", risk_level="read", allowed_agents=(AGENT,),
        description="Read every claim you may cite (CV, facts, the candidate's own answers, company brief, JD), "
                    "the form's free-text fields, and the writing rules.",
        input_schema={"properties": {}}, handler=_sources, max_calls_per_run=2))
    reg.register(Tool(
        name="check_writing", version="1", risk_level="read", allowed_agents=(AGENT,),
        description="Run the writing check (sources, facts, style) on a draft spec and list every problem.",
        input_schema=dict(spec_input), handler=_check, max_calls_per_run=8))
    reg.register(Tool(
        name="save_writing", version="1", risk_level="write_local", allowed_agents=(AGENT,),
        description="Hand over the final spec. Refused unless it passes the writing check.",
        input_schema=dict(spec_input), handler=_save, max_calls_per_run=3))
    reg.register(propose_decision_tool())
    return reg
