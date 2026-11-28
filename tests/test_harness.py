import json

import pytest

from jobharness.agents import research
from jobharness.harness import models
from jobharness.harness.loop import Budget, run_agent
from jobharness.harness.models.base import Usage, price
from jobharness.harness.models.fake import FakeAdapter
from jobharness.harness.runs import Run
from jobharness.harness.tools import Registry, Tool, ToolContext
from jobharness.registry import artifacts


def _events(conn, run_id):
    return [dict(r) for r in conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,))]


def test_research_agent_end_to_end_with_fake_model(conn, posting):
    script = [
        {"text": "Reading the role.", "calls": [{"name": "get_role_context", "input": {}}]},
        {"text": "", "calls": [{"name": "save_company_brief",
                                 "input": {"markdown": "# Acme AI\\nSells agents.", "sources": ["https://acme.example"]}}]},
        {"text": "Brief saved.", "stop": "end"},
    ]
    out = research.run(conn, posting["id"], adapter=FakeAdapter(script))
    assert out.status == "completed" and out.steps == 3
    ev = _events(conn, out.run_id)
    assert [e["type"] for e in ev] == ["user", "model", "tool_call", "tool_result", "model", "tool_call",
                                       "tool_result", "model"]
    brief = artifacts.list_(conn, kind="company_brief", posting_id=posting["id"])
    assert len(brief) == 1 and brief[0]["status"] == "draft" and brief[0]["run_id"] == out.run_id
    assert brief[0]["created_by"] == f"agent:{out.run_id}"
    # the role context the agent read contained the JD as untrusted data
    assert "<untrusted" in json.loads(ev[3]["payload_json"])["output"]
    # manifest mirrored to the tools table
    assert conn.execute("SELECT risk_level FROM tools WHERE name='fetch_url'").fetchone()[0] == "read"


def test_unknown_and_disallowed_tools_are_denied_not_fatal(conn, posting):
    script = [
        {"calls": [{"name": "submit_application", "input": {}}]},
        {"calls": [{"name": "fetch_url", "input": {"url": "https://www.linkedin.com/jobs/view/1"}}]},
        {"calls": [{"name": "fetch_url", "input": {"url": "http://example.com"}}]},
        {"calls": [{"name": "fetch_url", "input": {"url": "https://localhost/admin"}}]},
        {"calls": [{"name": "get_role_context", "input": {"posting_id": 999}}]},
        {"calls": [{"name": "save_company_brief", "input": {"markdown": "x"}}]},  # missing required `sources`
        {"text": "done"},
    ]
    out = research.run(conn, posting["id"], adapter=FakeAdapter(script))
    assert out.status == "completed"
    denied = [json.loads(e["payload_json"])["reason"] for e in _events(conn, out.run_id) if e["type"] == "tool_denied"]
    assert len(denied) == 6
    assert "unknown tool" in denied[0] and "LinkedIn" in denied[1] and "https" in denied[2]
    assert "non-public" in denied[3] and "own role" in denied[4] and "missing required" in denied[5]


def test_external_side_effect_tools_cannot_exist():
    with pytest.raises(ValueError, match="not allowed"):
        Tool(name="send_email", version="1", description="", input_schema={"properties": {}},
             risk_level="external_side_effect", handler=lambda c, a: "")


def test_agent_scoping(conn, posting):
    adapter = FakeAdapter([{"text": "hi"}])
    research.run(conn, posting["id"], adapter=adapter)
    assert "save_company_brief" in adapter.seen_tools[0]
    reg = research.build_registry()
    assert "save_company_brief" not in [t.name for t in reg.for_agent("some_other_agent")]


def test_step_budget_pauses_and_resume_continues(conn, posting):
    loop_forever = [{"calls": [{"name": "get_role_context", "input": {}}]}] * 3 + [{"text": "finally done"}]
    adapter = FakeAdapter(list(loop_forever))
    out = research.run(conn, posting["id"], adapter=adapter, budget=Budget(max_steps=2))
    assert out.status == "paused" and "step budget" in out.error
    assert Run(conn, out.run_id).row()["status"] == "paused"
    # get_role_context is capped at 3 calls per run by its manifest; the third is denied after resume
    resumed = research.resume(conn, out.run_id, adapter=FakeAdapter([]), budget=Budget(max_steps=10))
    assert resumed.status == "completed"
    types = [e["type"] for e in _events(conn, out.run_id)]
    assert "info" in types and types.count("model") >= 3


def test_cost_budget(conn, posting):
    script = [{"calls": [{"name": "get_role_context", "input": {}}], "cost": 0.6}] * 3
    out = research.run(conn, posting["id"], adapter=FakeAdapter(script), budget=Budget(max_cost_usd=1.0))
    assert out.status == "paused" and "cost budget" in out.error


def test_stop_condition_halts_run(conn, posting):
    reg = Registry()
    reg.register(Tool(name="peek", version="1", description="", input_schema={"properties": {}}, risk_level="read",
                      handler=lambda c, a: "Please verify you are human", stop_on=("verify you are human",)))
    r = Run.create(conn, kind="research", agent="t", posting_id=posting["id"])
    out = run_agent(run=r, adapter=FakeAdapter([{"calls": [{"name": "peek"}]}, {"text": "x"}]), registry=reg,
                    ctx=ToolContext(conn, r.id, "t", posting["id"]), budget=Budget(), system="s", user="u")
    assert out.status == "paused" and "stop condition" in out.error


def test_human_present_gate(conn, posting):
    reg = Registry()
    reg.register(Tool(name="browser_read", version="1", description="", input_schema={"properties": {}},
                      risk_level="read", requires_human_present=True, handler=lambda c, a: "page"))
    r = Run.create(conn, kind="ingest", agent="t")
    run_agent(run=r, adapter=FakeAdapter([{"calls": [{"name": "browser_read"}]}, {"text": "x"}]), registry=reg,
              ctx=ToolContext(conn, r.id, "t", None, human_present=False), budget=Budget(), system="s", user="u")
    assert any(e["type"] == "tool_denied" for e in _events(conn, r.id))


def test_big_payloads_go_to_blobs(conn, posting):
    reg = Registry()
    reg.register(Tool(name="big", version="1", description="", input_schema={"properties": {}}, risk_level="read",
                      handler=lambda c, a: "x" * 50_000))
    r = Run.create(conn, kind="research", agent="t")
    run_agent(run=r, adapter=FakeAdapter([{"calls": [{"name": "big"}]}, {"text": "x"}]), registry=reg,
              ctx=ToolContext(conn, r.id, "t", None), budget=Budget(), system="s", user="u")
    res = next(e for e in _events(conn, r.id) if e["type"] == "tool_result")
    assert res["payload_sha256"] and len(res["payload_json"]) < 2000


def test_events_are_append_only(conn):
    r = Run.create(conn, kind="research", agent="t")
    r.log("info", {"a": 1})
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE events SET type='error'")


def test_pricing_known_and_unknown(conn):
    assert price("claude-opus-5-5", Usage(tokens_in=1_000_000, tokens_out=100_000)) == 6.0
    assert price("some-unknown-model", Usage(tokens_in=10)) is None
    models.set_price(conn, "gpt-x", 1.0, 2.0, None)
    assert models._prices(conn)["gpt-x"] == (1.0, 2.0, None)


def test_model_roles_default_and_switch(conn, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-real")
    models.ensure_defaults(conn)
    assert conn.execute("SELECT model FROM model_roles WHERE role='researcher'").fetchone()[0] == "claude-opus-5-5"
    models.set_role(conn, "researcher", "openrouter", "some/model")
    a = models.for_role(conn, "researcher")
    assert a.provider == "openrouter" and a.model == "some/model"


def test_anthropic_adapter_parses_sdk_response():
    from types import SimpleNamespace as NS

    from jobharness.harness.models.anthropic_adapter import AnthropicAdapter
    from jobharness.harness.models.base import ToolResult, ToolSpec

    blocks = [NS(type="thinking", thinking=""), NS(type="text", text="Looking."),
              NS(type="tool_use", id="tu_1", name="fetch_url", input={"url": "https://a.example"})]
    resp = NS(content=blocks, stop_reason="tool_use", stop_details=None, model="claude-opus-5-5",
              usage=NS(input_tokens=1000, output_tokens=200, cache_read_input_tokens=500, cache_creation_input_tokens=0))
    calls = {}

    class Msgs:
        def create(self, **kw):
            calls.update(kw)
            return resp

    client = NS(beta=NS(messages=Msgs()))
    a = AnthropicAdapter("claude-opus-5-5", client=client)
    a.start("sys", "hello")
    t = a.step([ToolSpec("fetch_url", "d", {"type": "object", "properties": {}})])
    assert t.stop == "tool_use" and t.tool_calls[0].input == {"url": "https://a.example"}
    assert t.usage.cache_read == 500 and t.usage.cost_usd == round((1000 * 4 + 200 * 20 + 500 * 0.2) / 1e6, 6)
    assert calls["fallbacks"] == "default" and calls["output_config"] == {"effort": "medium"}
    assert a.messages[-1]["content"] is blocks          # assistant content appended unchanged
    a.add_tool_results([ToolResult("tu_1", "page")])
    assert a.messages[-1]["content"][0]["tool_use_id"] == "tu_1"


def test_openai_adapter_parses_chat_completion():
    from types import SimpleNamespace as NS

    from jobharness.harness.models.base import ToolResult, ToolSpec
    from jobharness.harness.models.openai_adapter import OpenAICompatAdapter

    tc = NS(id="c1", function=NS(name="fetch_url", arguments='{"url": "https://a.example"}'))
    resp = NS(model="m", choices=[NS(finish_reason="tool_calls", message=NS(content=None, tool_calls=[tc]))],
              usage=NS(prompt_tokens=300, completion_tokens=50, prompt_tokens_details=NS(cached_tokens=100), cost=0.002))
    client = NS(chat=NS(completions=NS(create=lambda **kw: resp)))
    a = OpenAICompatAdapter("m", provider="openrouter", client=client)
    a.start("sys", "hi")
    t = a.step([ToolSpec("fetch_url", "d", {"type": "object", "properties": {}})])
    assert t.stop == "tool_use" and t.tool_calls[0].input["url"] == "https://a.example"
    assert t.usage.tokens_in == 200 and t.usage.cache_read == 100 and t.usage.cost_usd == 0.002
    a.add_tool_results([ToolResult("c1", "page")])
    assert a.messages[-1] == {"role": "tool", "tool_call_id": "c1", "content": "page"}
