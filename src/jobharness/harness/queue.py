"""Work queue: agent jobs run at most N at a time, with prerequisites and rate-limit backoff.

Each job runs in its own process (`python -m jobharness.cli job run <id>`), optionally inside
a Herdr terminal (`hc run --bg`) so the owner can watch, attach to or stop it. The parent
only launches and polls job rows; each child records its own status.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

from jobharness.db import repo

AGENTS = ("research", "tailor", "write", "angle")
MAX_PARALLEL = 4
MAX_ATTEMPTS = 3


class QueueError(ValueError):
    pass


def add(conn, agent: str, posting_id: int, args: dict | None = None) -> dict:
    if agent not in AGENTS:
        raise QueueError(f"unknown agent {agent!r}; one of {AGENTS}")
    cur = conn.execute("INSERT INTO jobs(agent, posting_id, args_json, created_at) VALUES (?,?,?,?)",
                       (agent, posting_id, json.dumps(args or {}), repo.now()))
    conn.commit()
    return get(conn, repo.rid(cur))


def get(conn, job_id: int) -> dict:
    j = repo.row(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
    if j is None:
        raise QueueError(f"no job {job_id}")
    return j


def list_(conn, status: str | None = None) -> list[dict]:
    q = "SELECT j.*, p.title, c.name AS company FROM jobs j JOIN postings p ON p.id=j.posting_id " \
        "JOIN companies c ON c.id=p.company_id"
    return repo.rows(conn.execute(q + (" WHERE j.status=?" if status else "") + " ORDER BY j.id DESC",
                                  (status,) if status else ()))


def missing_prereq(conn, job: dict) -> str | None:
    pid = job["posting_id"]

    def has(lineage: str) -> bool:
        return conn.execute("SELECT 1 FROM artifacts WHERE lineage_key=? AND status!='superseded'",
                            (lineage,)).fetchone() is not None
    if job["agent"] in ("write", "angle") and not has(f"brief:{pid}"):
        return f"no company brief yet; queue `research {pid}` first"
    if job["agent"] == "write" and not has(f"intent:{pid}"):
        return "your angle answers for this role are missing"
    return None


def _set(conn, job_id: int, **cols) -> None:
    conn.execute(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), job_id))
    conn.commit()


def run_job(conn, job_id: int) -> dict:
    """Run one job in this process. Called by the child process the queue starts."""
    job = get(conn, job_id)
    why = missing_prereq(conn, job)
    if why:
        _set(conn, job_id, status="skipped", error=why, ended_at=repo.now())
        return get(conn, job_id)
    _set(conn, job_id, status="running", started_at=repo.now(), attempts=job["attempts"] + 1)
    args, pid = job["args"] or {}, job["posting_id"]
    try:
        if job["agent"] == "research":
            from jobharness.agents import research
            out = research.run(conn, pid)
        elif job["agent"] == "tailor":
            from jobharness.agents import tailor
            out, _ = tailor.run(conn, pid, track=args.get("track", "fde"))
        elif job["agent"] == "write":
            from jobharness.agents import writer
            out, _ = writer.run(conn, pid, track=args.get("track", "fde"))
        else:
            from jobharness.agents import angle
            out, _ = angle.run(conn, pid)
    except Exception as e:  # noqa: BLE001 — the job fails with its reason; the queue keeps going
        _set(conn, job_id, status="failed", error=f"{type(e).__name__}: {e}", ended_at=repo.now())
        return get(conn, job_id)
    if out.status == "completed":
        _set(conn, job_id, status="done", run_id=out.run_id, ended_at=repo.now(), error=None)
    elif (out.error or "").startswith("rate_limited") and job["attempts"] + 1 < MAX_ATTEMPTS:
        wait = timedelta(minutes=15 * 2 ** job["attempts"])
        _set(conn, job_id, status="queued", run_id=out.run_id, error=out.error,
             not_before=(datetime.now(UTC) + wait).strftime("%Y-%m-%dT%H:%M:%SZ"))
    else:
        _set(conn, job_id, status="failed", run_id=out.run_id, error=out.error or out.status, ended_at=repo.now())
    return get(conn, job_id)


def _claim(conn) -> dict | None:
    row = conn.execute("SELECT id FROM jobs WHERE status='queued' AND (not_before IS NULL OR not_before <= ?) "
                       "ORDER BY id LIMIT 1", (repo.now(),)).fetchone()
    if row is None:
        return None
    conn.execute("UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'", (repo.now(), row[0]))
    conn.commit()
    return get(conn, row[0])


def _child_cmd(job_id: int) -> list[str]:
    return [sys.executable, "-m", "jobharness.cli", "job", "run", str(job_id)]


def run_queue(conn, *, parallel: int = 2, herdr: bool = False, poll_s: float = 2.0, echo=print) -> list[dict]:
    """Run queued jobs, at most `parallel` at once, until none are queued or running."""
    if not 1 <= parallel <= MAX_PARALLEL:
        raise QueueError(f"parallel must be 1–{MAX_PARALLEL}")
    if herdr and not shutil.which("hc"):
        raise QueueError("Herdr's `hc` command isn't on PATH")
    procs: dict[int, subprocess.Popen | None] = {}
    done: list[dict] = []
    while True:
        for jid in list(procs):
            j = get(conn, jid)
            proc = procs[jid]
            finished = j["status"] not in ("running",) and (proc is None or proc.poll() is not None)
            if proc is not None and proc.poll() is not None and j["status"] == "running":
                _set(conn, jid, status="failed", error=f"worker exited {proc.returncode}", ended_at=repo.now())
                j, finished = get(conn, jid), True
            if finished:
                procs.pop(jid)
                done.append(j)
                echo(f"job {jid} {j['agent']} → {j['status']}" + (f" ({j['error']})" if j.get("error") else ""))
        while len(procs) < parallel and (job := _claim(conn)) is not None:
            cmd = _child_cmd(job["id"])
            try:
                if herdr:
                    r = subprocess.run(["hc", "run", "--bg", "--no-parent", "--name", f"jh-job-{job['id']}",
                                        "--label", f"jobharness_job={job['id']}", "--",
                                        # Herdr starts programs from its own server, so pass our env explicitly
                                        "env", f"JOBHARNESS_HOME={repo.home()}",
                                        f"JOBHARNESS_OWNER={os.environ.get('JOBHARNESS_OWNER', 'owner')}", *cmd],
                                       capture_output=True, text=True, check=False)
                    if r.returncode != 0:
                        raise RuntimeError(f"hc run failed: {(r.stderr or r.stdout).strip()[:300]}")
                    procs[job["id"]] = None
                else:
                    procs[job["id"]] = subprocess.Popen(cmd)
            except Exception as e:  # noqa: BLE001 — a job that can't start fails; the queue goes on
                _set(conn, job["id"], status="failed", error=f"could not start: {e}", ended_at=repo.now())
                echo(f"job {job['id']} could not start: {e}")
                continue
            echo(f"job {job['id']} {job['agent']} posting {job['posting_id']} started"
                 + (" in Herdr" if herdr else ""))
        if not procs and conn.execute("SELECT 1 FROM jobs WHERE status='queued' AND "
                                      "(not_before IS NULL OR not_before <= ?)", (repo.now(),)).fetchone() is None:
            return done
        time.sleep(poll_s)

