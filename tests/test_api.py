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
    assert seed.run() == {"jd_new": 3, "jd_seen": 0, "shortlisted": 2, "cv_artifacts": 0}
    assert seed.run()["jd_seen"] == 3          # idempotent
    c = repo.connect()
    tracks = dict(c.execute("SELECT title, track FROM postings").fetchall())
    assert tracks["Senior Software Engineer, Agent Runtime"] == "secondary"
    langs = c.execute("SELECT languages_required_json FROM postings WHERE title LIKE 'Applied AI%'").fetchone()[0]
    assert langs == '["Mandarin"]'
