import pytest

from jobharness.db import repo


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBHARNESS_HOME", str(tmp_path))
    repo.init()
    return tmp_path


@pytest.fixture
def conn(home):
    c = repo.connect()
    yield c
    c.close()


@pytest.fixture
def posting(conn):
    from jobharness.lifecycle import postings
    return postings.upsert(conn, company="Acme AI", title="Forward Deployed Engineer (Mandarin)",
                           jd_text="Build agents with customers.", source="test",
                           location_city="Singapore")["posting"]
