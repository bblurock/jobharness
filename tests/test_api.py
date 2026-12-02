import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(home, posting):
    from jobharness.api.app import app
    return TestClient(app)


def test_board_and_context(client, posting):
    r = client.post("/api/applications", json={"posting_id": posting["id"]})
    assert r.status_code == 200
    board = client.get("/api/board").json()
    assert board["cards"][0]["stage"] == "shortlisted"
    ctx = client.get(f"/api/postings/{posting['id']}/context").json()
    assert "tailoring" in ctx["allowed_next"]
    assert "jd_snapshot" in ctx["artifacts"]


def test_stage_change_needs_human_header_and_cv(client, posting):
    app_id = client.post("/api/applications", json={"posting_id": posting["id"]}).json()["id"]
    r = client.post(f"/api/applications/{app_id}/stage", json={"to": "applied"})
    assert r.status_code == 403
    r = client.post(f"/api/applications/{app_id}/stage", json={"to": "applied"}, headers={"X-JH-Human": "1"})
    assert r.status_code == 400 and "attach" in r.json()["detail"]
    up = client.post("/api/artifacts", files={"file": ("CV — 履歷.pdf", b"%PDF-1.4 x", "application/pdf")},
                     data={"kind": "cv_pdf", "posting_id": str(posting["id"]), "lineage_key": "cv:acme"}).json()
    client.post(f"/api/applications/{app_id}/attach", json={"cv_artifact_id": up["id"]})
    r = client.post(f"/api/applications/{app_id}/stage", json={"to": "applied", "channel": "ats"},
                    headers={"X-JH-Human": "1"})
    assert r.status_code == 200
    assert client.get(f"/api/artifacts/{up['id']}").json()["artifact"]["status"] == "submitted"
    assert client.get(f"/api/artifacts/{up['id']}/content").content == b"%PDF-1.4 x"


def test_decisions_roundtrip(client, posting):
    d = client.post("/api/decisions", json={"subject_type": "posting", "subject_id": posting["id"],
                                            "decision": "skip", "rationale": "post-training heavy"}).json()
    assert d["status"] == "final" and d["decided_by"] == "owner"
    ctx = client.get(f"/api/postings/{posting['id']}/context").json()
    assert ctx["decisions"][0]["decision"] == "skip"


def test_demo_workspace_seeds(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path

    from jobharness import seed
    from jobharness.db import repo

    ws = tmp_path / "demo"
    shutil.copytree(Path(__file__).parents[1] / "demo", ws)
    monkeypatch.setenv("JOBHARNESS_HOME", str(ws))
    repo.init()
    assert seed.run() == {"jd_new": 3, "jd_seen": 0, "shortlisted": 2, "cv_artifacts": 1}
    assert seed.run()["jd_seen"] == 3          # idempotent
    c = repo.connect()
    tracks = dict(c.execute("SELECT title, track FROM postings").fetchall())
    assert tracks["Senior Software Engineer, Agent Runtime"] == "secondary"
    langs = c.execute("SELECT languages_required_json FROM postings WHERE title LIKE 'Applied AI%'").fetchone()[0]
    assert langs == '["Mandarin"]'


def test_subscription_run_is_not_api_spend(client, posting):
    """A Claude Code judge call is logged with its list price in the payload, not as spend, and the
    runs table shows the run's own token totals (which count cached input)."""
    from jobharness.db import repo
    from jobharness.harness.models.base import Turn, Usage, api_cost, runtime_note
    from jobharness.harness.runs import Run
    conn = repo.connect()
    r = Run.create(conn, kind="tailor", agent="tailor_cv", posting_id=posting["id"])
    turn = Turn(text="{}", tool_calls=[], stop="end", model="claude-opus-5-5", extra={"runtime": "claude_code"},
                usage=Usage(tokens_in=2, tokens_out=150, cache_write=9000, cost_usd=0.011))
    r.log("model", {"role": "judge", **runtime_note(turn)}, model=turn.model, tokens_in=2, tokens_out=150,
          cost_usd=api_cost(turn))
    r.set_usage({"tokens_in": 9002, "tokens_out": 150, "cost_usd": 0.011, "runtime": "claude_code"})
    run = next(x for x in client.get("/api/runs").json() if x["id"] == r.id)
    assert run["tokens_in"] == 9002 and run["cost_usd"] == 0 and run["usage_cost"] == 0.011
    row = next(x for x in client.get("/api/telemetry").json()["by_model"] if x["agent"] == "tailor_cv")
    assert row["runtime"] == "claude_code" and row["cost_usd"] == 0
