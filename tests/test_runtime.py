import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jobharness.agents import angle, tailor
from jobharness.cv import render as cvrender
from jobharness.harness import queue
from jobharness.harness.cli_runtime import ClaudeCodeRuntime
from jobharness.harness.loop import Budget
from jobharness.harness.mcp_server import ToolBridge
from jobharness.harness.models.fake import FakeAdapter
from jobharness.harness.runs import Run
from jobharness.lifecycle import postings, stages
from jobharness.registry import artifacts
from jobharness.writing import notes

DEMO = Path(__file__).resolve().parents[1] / "demo"

# A stand-in for `claude -p ... --output-format stream-json`: it replays a script, running each
# tool call through our real ToolBridge (what the MCP server does), and prints stream-json.
FAKE_CLAUDE = r'''#!{python}
import json, os, sys
args = sys.argv[1:]
cfg = json.load(open(args[args.index("--mcp-config") + 1]))["mcpServers"]["jh"]
run_id = int(cfg["args"][cfg["args"].index("--run") + 1])
os.environ.update(cfg.get("env", {{}}))
assert args[args.index("--tools") + 1] == "", "built-in tools must be removed"
assert "ANTHROPIC_API_KEY" not in os.environ, "subscription runs must not see the API key"
from jobharness.db import repo
from jobharness.harness.mcp_server import ToolBridge
bridge = ToolBridge(repo.connect(), run_id)
def out(d): print(json.dumps(d), flush=True)
out({{"type": "system", "subtype": "init"}})
for i, step in enumerate(json.load(open(os.environ["FAKE_SCRIPT"]))):
    if "rate_limit" in step:
        out({{"type": "rate_limit_event", "rate_limit_info": {{"status": step["rate_limit"], "rateLimitType": "five_hour", "resetsAt": 1}}}})
        continue
    mid = f"m{{i}}"
    content = [{{"type": "text", "text": step.get("text", "")}}]
    if "tool" in step:
        content.append({{"type": "tool_use", "name": "mcp__jh__" + step["tool"], "input": step.get("args", {{}})}})
    out({{"type": "assistant", "message": {{"id": mid, "model": "claude-opus-5-5", "content": content, "usage": {{"input_tokens": 100, "output_tokens": 1}}}}}})
    if "tool" in step:
        text, err = bridge.call(step["tool"], step.get("args", {{}}))
        out({{"type": "user", "message": {{"content": [{{"type": "tool_result", "content": text, "is_error": err}}]}}}})
out({{"type": "result", "subtype": "success", "is_error": False, "result": "done", "num_turns": 3,
     "usage": {{"input_tokens": 300, "output_tokens": 900, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}},
     "total_cost_usd": 0.0195, "permission_denials": []}})
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE_CLAUDE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")

    def script(steps):
        p = tmp_path / f"script{len(list(tmp_path.glob('script*')))}.json"
        p.write_text(json.dumps(steps))
        monkeypatch.setenv("FAKE_SCRIPT", str(p))
        return ClaudeCodeRuntime("claude-opus-5-5", executable=str(exe), timeout_s=120)
    return script


@pytest.fixture
def cvhome(home):
    shutil.copytree(DEMO / "cv", home / "cv")
    shutil.copytree(DEMO / "profile", home / "profile", dirs_exist_ok=True)
    return home


@pytest.fixture
def role(conn, cvhome):
    p = postings.upsert(conn, company="Lumen Labs", title="Forward Deployed Engineer", source="test",
                        jd_text="You will deploy support agents with our customers across the region.\n"
                                "Founders and early engineers are welcome.")["posting"]
    stages.create(conn, p["id"], actor="owner")
    return p


SPEC = {"entries": [{"slug": "lumenwise", "bullets": [{"mode": "keep", "sources": ["m:lumenwise.2"]}]}]}


def test_claude_code_runtime_end_to_end(conn, role, fake_claude, monkeypatch):
    monkeypatch.setattr(cvrender, "compile_pdf", lambda tex, timeout=180: b"%PDF-fake")
    monkeypatch.setattr(cvrender, "page_count", lambda pdf: 1)
    monkeypatch.setattr(tailor, "_max_pages", lambda *a: 1)
    rt = fake_claude([{"text": "reading", "tool": "get_role_context"},
                      {"tool": "submit_application"},
                      {"tool": "save_tailoring", "args": {"spec": SPEC}},
                      {"text": "saved"}])
    out, res = tailor.run(conn, role["id"], adapter=rt, judge_adapter=FakeAdapter([{"text": '{"verdicts": []}'}]))
    assert out.status == "completed", out.error
    assert res["status"] == "drafted" and res["blockers"] == []
    ev = [(e["type"], json.loads(e["payload_json"] or "null")) for e in
          conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (out.run_id,))]
    types = [t for t, _ in ev]
    assert types.count("model") == 4 and types.count("tool_call") == 3
    assert any(t == "tool_denied" and "unknown tool" in p["reason"] for t, p in ev)
    assert ev[0][1]["runtime"] == "claude_code"
    # totals come from the CLI's final report; cost is a list-price equivalent, not spend
    u = Run(conn, out.run_id).row()["usage"]
    assert u["tokens_out"] == 900 and u["cost_usd"] == 0.0195 and "equivalent" in u["cost_basis"]
    assert all(e["cost_usd"] is None for e in conn.execute(
        "SELECT cost_usd FROM events WHERE run_id=? AND type='model'", (out.run_id,)))


def test_budget_overrun_stops_the_cli(conn, role, fake_claude):
    rt = fake_claude([{"tool": "get_role_context"}] * 6)
    out, res = tailor.run(conn, role["id"], adapter=rt, budget=Budget(max_steps=2))
    assert out.status == "paused" and "step budget" in out.error and res is None


def test_rate_limit_fails_run_and_queue_backs_off(conn, role, fake_claude, monkeypatch):
    rt = fake_claude([{"tool": "get_role_context"}, {"rate_limit": "rejected"}, {"tool": "get_role_context"}])
    from jobharness.harness import models
    monkeypatch.setattr(models, "for_role", lambda conn, role, **kw: rt)
    job = queue.add(conn, "tailor", role["id"], {"track": "fde"})
    j = queue.run_job(conn, job["id"])
    assert j["status"] == "queued" and j["not_before"] and j["error"].startswith("rate_limited")
    assert j["attempts"] == 1


def test_bridge_enforces_policy_and_logs(conn, role):
    r = Run.create(conn, kind="tailor", agent="tailor_cv", posting_id=role["id"], source="track:fde")
    b = ToolBridge(conn, r.id)
    assert {t["name"] for t in b.list()} == {"get_role_context", "get_cv_inventory", "check_tailoring",
                                             "save_tailoring", "propose_decision"}
    assert b.call("fetch_url", {"url": "https://example.com"})[1] is True     # not this agent's tool
    for _ in range(2):
        assert b.call("get_cv_inventory", {})[1] is False
    text, err = b.call("get_cv_inventory", {})                                   # per-run limit is 2
    assert err and "limit" in text
    types = [t for (t,) in conn.execute("SELECT type FROM events WHERE run_id=? ORDER BY seq", (r.id,))]
    assert types.count("tool_denied") == 2 and types.count("tool_result") == 2


def test_event_seq_is_safe_across_writers(conn, role):
    r = Run.create(conn, kind="tailor", agent="tailor_cv", posting_id=role["id"])
    other = Run(conn, r.id)          # a second writer with a stale view, like the MCP server process
    r.log("info", {"a": 1})
    other.log("info", {"b": 2})
    r.log("info", {"c": 3})
    assert [s for (s,) in conn.execute("SELECT seq FROM events WHERE run_id=? ORDER BY seq", (r.id,))] == [1, 2, 3]


# ---------- queue ----------
def test_queue_skips_missing_prerequisites(conn, role):
    j = queue.run_job(conn, queue.add(conn, "write", role["id"])["id"])
    assert j["status"] == "skipped" and "company brief" in j["error"]


def test_queue_respects_parallel_cap(conn, role, tmp_path, monkeypatch):
    log = tmp_path / "conc.log"
    worker = tmp_path / "worker.py"
    worker.write_text(f'''import sqlite3, sys, time, os
db = sqlite3.connect({str(conn.execute("PRAGMA database_list").fetchone()[2])!r}, timeout=10)
jid = int(sys.argv[1])
open({str(log)!r}, "a").write(f"start {{jid}} {{time.time()}}\\n")
time.sleep(0.6)
open({str(log)!r}, "a").write(f"end {{jid}} {{time.time()}}\\n")
db.execute("UPDATE jobs SET status='done' WHERE id=?", (jid,)); db.commit()
''')
    monkeypatch.setattr(queue, "_child_cmd", lambda jid: [sys.executable, str(worker), str(jid)])
    for _ in range(5):
        queue.add(conn, "research", role["id"])
    done = queue.run_queue(conn, parallel=2, poll_s=0.1, echo=lambda *a: None)
    assert len(done) == 5 and all(j["status"] == "done" for j in done)
    events = sorted((float(t), kind) for kind, _, t in (ln.split() for ln in log.read_text().splitlines()))
    live = peak = 0
    for _, kind in events:
        live += 1 if kind == "start" else -1
        peak = max(peak, live)
    assert peak <= 2
    with pytest.raises(queue.QueueError):
        queue.run_queue(conn, parallel=9)


# ---------- notes + angle brief ----------
@pytest.fixture
def notes_home(cvhome):
    d = cvhome / "notes"
    d.mkdir()
    (d / "harness.md").write_text(
        "# Sandboxes\n\nTeams now give each agent task its own sandbox VM so a bad tool call can't touch "
        "the host. Containment failures are still common.\n\n# Context\n\nLong-running agents lose track "
        "after compaction; teams keep state in files and logs instead of the context window.\n")
    with open(cvhome / "profile" / "seed.yaml", "a") as f:
        f.write("knowledge:\n  - {dir: notes, glob: '*.md'}\n")
    return cvhome


def test_notes_search_ranks_relevant_paragraphs(notes_home):
    idx = notes.load()
    assert len(idx.chunks) == 2
    assert idx.search("sandbox VM per task")[0].heading == "Sandboxes"
    assert idx.search("compaction context window")[0].heading == "Context"


BRIEF = {
    "traits": [{"text": "Works directly with customers to deploy agents.", "sources": ["j:1"]},
               {"text": "Welcomes founders and early engineers.", "sources": ["j:2"]},
               {"text": "Its customers are logistics companies.", "sources": ["c:1"]}],
    "themes": [
        {"name": "Sandboxes per task", "now": {"text": "Each agent task gets its own sandbox VM.", "sources": ["k:harness.1"]},
         "problems": {"text": "Containment failures are still common.", "sources": ["k:harness.1"]},
         "next": {"text": "(inferred) Sandboxes become the default for any tool that runs code.", "sources": ["k:harness.1"]},
         "evidence": [], "gap": "no sandbox work on record"},
        {"name": "Context", "now": {"text": "State lives in files and logs, not the context window.", "sources": ["k:harness.2"]},
         "problems": {"text": "Long-running agents lose track after compaction.", "sources": ["k:harness.2"]},
         "next": {"text": "(inferred) More teams keep agent state outside the model.", "sources": ["k:harness.2"]},
         "evidence": [{"text": "Shipped a support agent on Temporal.", "sources": ["m:lumenwise.1"]}], "gap": ""}],
    "directions": [{"thesis": f"Direction {i}", "why_company": {"text": "They deploy agents with customers.", "sources": ["j:1"]},
                    "evidence": {"text": "Ran discovery calls with 12 companies.", "sources": ["m:lumenwise.2"]},
                    "problem": {"text": "Agents lose track after compaction.", "sources": ["k:harness.2"]},
                    "risk": "No sandbox work yet."} for i in (1, 2, 3)],
    "questions": ["Which customer problem would you start with?"],
}


def _angle_role(conn, role):
    artifacts.add(conn, kind="company_brief", data=b"Lumen Labs serves logistics firms in Southeast Asia with "
                  b"support agents.", title="brief", lineage_key=f"brief:{role['id']}", posting_id=role["id"],
                  created_by="agent:1")


def test_angle_brief_end_to_end(conn, role, notes_home):
    _angle_role(conn, role)
    bad = json.loads(json.dumps(BRIEF))
    bad["traits"][0] = {"text": "Wants 10 years of experience.", "sources": []}
    bad["directions"][0]["evidence"] = {"text": "Led 50 engineers.", "sources": ["m:lumenwise.2"]}
    script = [{"calls": [{"name": "get_sources", "input": {}}]},
              {"calls": [{"name": "search_notes", "input": {"query": "sandbox VM"}},
                         {"name": "search_notes", "input": {"query": "compaction context"}}]},
              {"calls": [{"name": "check_brief", "input": {"brief": bad}}]},
              {"calls": [{"name": "save_brief", "input": {"brief": BRIEF}}]},
              {"text": "done"}]
    out, res = angle.run(conn, role["id"], adapter=FakeAdapter(script))
    assert out.status == "completed" and res["status"] == "drafted", res
    check_out = conn.execute("SELECT payload_json FROM events WHERE run_id=? AND type='tool_result' AND "
                             "json_extract(payload_json,'$.name')='check_brief'", (out.run_id,)).fetchone()[0]
    assert "no_sources" in check_out and "new_number" in check_out
    a = artifacts.get(conn, res["angle_brief"])
    text = artifacts.blob_bytes(a).decode()
    assert "## Directions you could take" in text and "k:harness.1" in text
    assert a["meta"]["cited_notes"]["k:harness.2"].startswith("Long-running agents")
    # the brief never becomes the owner's answers
    assert conn.execute("SELECT COUNT(*) FROM artifacts WHERE kind='intent'").fetchone()[0] == 0


def test_angle_needs_brief(conn, role, notes_home):
    with pytest.raises(ValueError, match="company brief"):
        angle.run(conn, role["id"], adapter=FakeAdapter([]))


@pytest.mark.skipif(os.environ.get("JH_LIVE") != "1", reason="live CLI test; set JH_LIVE=1")
def test_live_claude_single_shot():
    t = ClaudeCodeRuntime("claude-haiku-5-5")
    t.start("Answer with one word.", "Say ok")
    t0 = time.monotonic()
    turn = t.step([])
    assert turn.text.strip().lower().startswith("ok") and time.monotonic() - t0 < 120


def test_claude_single_shot_sends_prompt_on_stdin(monkeypatch):
    """`--tools` is variadic; a prompt placed after it would be swallowed as a tool name."""
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["input"] = cmd, kw.get("input")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"result": "ok", "usage": {}}), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    t = ClaudeCodeRuntime("claude-haiku-5-5", executable="claude")
    t.start("system", "judge these lines")
    assert t.step([]).text == "ok"
    assert seen["input"] == "judge these lines" and "judge these lines" not in seen["cmd"]
    assert seen["cmd"][-2:] == ["--tools", ""]
