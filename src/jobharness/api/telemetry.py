"""Telemetry endpoints: runs, run timelines (events), spend by model role, source health."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from jobharness.db import repo

router = APIRouter(prefix="/api")


def db():
    c = repo.connect()
    try:
        yield c
    finally:
        c.close()


@router.get("/runs")
def runs(posting_id: int | None = None, limit: int = 100, conn=Depends(db)):
    q = ("SELECT r.*, p.title AS posting_title, "
         "(SELECT COUNT(*) FROM events e WHERE e.run_id=r.id) AS n_events, "
         "(SELECT COALESCE(SUM(cost_usd),0) FROM events e WHERE e.run_id=r.id) AS cost_usd, "
         "json_extract(r.usage_json, '$.runtime') AS runtime, "
         "json_extract(r.usage_json, '$.cost_usd') AS usage_cost, "
         # Run totals come from the run's usage (a subscription CLI's own final report counts
         # cached input); per-event sums are the fallback for runs without one.
         "COALESCE(json_extract(r.usage_json, '$.tokens_in'), "
         "(SELECT COALESCE(SUM(tokens_in),0) FROM events e WHERE e.run_id=r.id)) AS tokens_in, "
         "COALESCE(json_extract(r.usage_json, '$.tokens_out'), "
         "(SELECT COALESCE(SUM(tokens_out),0) FROM events e WHERE e.run_id=r.id)) AS tokens_out "
         "FROM runs r LEFT JOIN postings p ON p.id=r.posting_id")
    args: list = []
    if posting_id:
        q += " WHERE r.posting_id=?"
        args.append(posting_id)
    q += " ORDER BY r.id DESC LIMIT ?"
    args.append(limit)
    return repo.rows(conn.execute(q, args))


@router.get("/runs/{run_id}")
def run_detail(run_id: int, conn=Depends(db)):
    r = repo.row(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
    if r is None:
        raise HTTPException(404, "run not found")
    events = repo.rows(conn.execute("SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,)))
    children = repo.rows(conn.execute("SELECT id, kind, agent, status FROM runs WHERE parent_run_id=?", (run_id,)))
    return {"run": r, "events": events, "children": children}


@router.get("/telemetry")
def telemetry(conn=Depends(db)):
    by_model = repo.rows(conn.execute(
        """SELECT e.model, r.agent, json_extract(e.payload_json, '$.runtime') AS runtime, COUNT(*) AS calls, SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out,
                  SUM(COALESCE(cache_read,0)) AS cache_read, ROUND(SUM(COALESCE(cost_usd,0)), 4) AS cost_usd,
                  CAST(AVG(latency_ms) AS INTEGER) AS avg_latency_ms
           FROM events e JOIN runs r ON r.id=e.run_id WHERE e.type='model'
           GROUP BY e.model, r.agent, runtime ORDER BY cost_usd DESC"""))
    by_status = dict(conn.execute("SELECT status, COUNT(*) FROM runs GROUP BY status").fetchall())
    denied = conn.execute("SELECT COUNT(*) FROM events WHERE type='tool_denied'").fetchone()[0]
    sources = repo.rows(conn.execute(
        """SELECT s.source, COUNT(DISTINCT s.posting_id) AS postings, MAX(s.seen_at) AS last_seen,
                  SUM(CASE WHEN p.status='open' THEN 1 ELSE 0 END) AS open_sightings
           FROM sightings s JOIN postings p ON p.id=s.posting_id GROUP BY s.source"""))
    roles = repo.rows(conn.execute("SELECT * FROM model_roles ORDER BY role"))
    return {"by_model": by_model, "runs_by_status": by_status, "tool_denials": denied, "sources": sources,
            "model_roles": roles}
