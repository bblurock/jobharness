"""Runs and the append-only event log.

A run is one agent execution. Every model call, tool call, tool result, denial and error
is an `events` row, in order (`seq`). Payloads over INLINE_LIMIT bytes are stored as
blobs and referenced by hash, so the log stays small and nothing is lost.
Checkpoints hold the adapter transcript (as a blob) so a paused or failed run can resume.
"""

from __future__ import annotations

import hashlib
import json

from jobharness.db import repo

INLINE_LIMIT = 16_000


class Run:
    def __init__(self, conn, run_id: int):
        self.conn = conn
        self.id = run_id
        self._seq = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events WHERE run_id=?", (run_id,)).fetchone()[0]

    @classmethod
    def create(cls, conn, *, kind: str, agent: str, posting_id: int | None = None, budget: dict | None = None,
               parent_run_id: int | None = None, source: str | None = None) -> Run:
        cur = conn.execute(
            "INSERT INTO runs(kind, agent, posting_id, source, parent_run_id, status, budget_json, started_at) "
            "VALUES (?,?,?,?,?,'running',?,?)",
            (kind, agent, posting_id, source, parent_run_id, json.dumps(budget or {}), repo.now()))
        conn.commit()
        return cls(conn, repo.rid(cur))

    def row(self) -> dict:
        return repo.row(self.conn.execute("SELECT * FROM runs WHERE id=?", (self.id,)).fetchone()) or {}

    def log(self, type_: str, payload=None, *, model: str | None = None, tokens_in: int | None = None,
            tokens_out: int | None = None, cache_read: int | None = None, cost_usd: float | None = None,
            latency_ms: int | None = None) -> int:
        body = json.dumps(payload, default=str, ensure_ascii=False) if payload is not None else None
        sha = None
        if body is not None and len(body.encode()) > INLINE_LIMIT:
            sha = _put_blob(body.encode())
            body = json.dumps({"_blob": sha, "preview": body[:500]})
        # seq is taken inside the INSERT: with a CLI runtime, the runtime and our MCP server
        # (a separate process) both append to the same run.
        cur = self.conn.execute(
            "INSERT INTO events(run_id, seq, ts, type, payload_json, payload_sha256, model, tokens_in, tokens_out,"
            " cache_read, cost_usd, latency_ms) VALUES (?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM events"
            " WHERE run_id=?),?,?,?,?,?,?,?,?,?,?) RETURNING seq",
            (self.id, self.id, repo.now(), type_, body, sha, model, tokens_in, tokens_out, cache_read, cost_usd,
             latency_ms))
        self._seq = cur.fetchone()[0]
        self.conn.commit()
        return self._seq

    def checkpoint(self, state: dict, transcript: dict) -> None:
        sha = _put_blob(json.dumps(transcript, default=str).encode())
        self.conn.execute("UPDATE runs SET checkpoint_json=? WHERE id=?",
                          (json.dumps({**state, "transcript_sha256": sha}), self.id))
        self.conn.commit()

    def load_transcript(self) -> dict | None:
        cp = self.row().get("checkpoint") or {}
        sha = cp.get("transcript_sha256")
        if not sha:
            return None
        return json.loads((repo.blob_dir() / sha[:2] / sha).read_bytes())

    def set_usage(self, usage: dict) -> None:
        self.conn.execute("UPDATE runs SET usage_json=? WHERE id=?", (json.dumps(usage), self.id))
        self.conn.commit()

    def finish(self, status: str, error: str | None = None) -> None:
        self.conn.execute("UPDATE runs SET status=?, error=?, ended_at=? WHERE id=?",
                          (status, error, repo.now(), self.id))
        self.conn.commit()


def _put_blob(data: bytes) -> str:
    sha = hashlib.sha256(data).hexdigest()
    path = repo.blob_dir() / sha[:2] / sha
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return sha


def event_payload(ev) -> dict:
    """An event's payload, reading it back from the blob store when it was too big to inline."""
    data = json.loads(ev["payload_json"] or "null") or {}
    if isinstance(data, dict) and "_blob" in data:
        sha = data["_blob"]
        data = json.loads((repo.blob_dir() / sha[:2] / sha).read_bytes())
    return data


def accepted_tool_input(conn, run_id: int, tool: str) -> dict | None:
    """Input of the last call to `tool` in this run that the policy let through (it has a
    tool_result, not a tool_denied). Agents hand over their final output this way, so the
    result is rebuilt from the event log, the same record the dashboard shows."""
    calls, accepted = {}, None
    for ev in conn.execute("SELECT type, payload_json FROM events WHERE run_id=? AND type IN "
                           "('tool_call','tool_result') ORDER BY seq", (run_id,)):
        d = event_payload(ev)
        if d.get("name") != tool:
            continue
        if ev["type"] == "tool_call":
            calls[d["id"]] = d["input"]
        elif d["id"] in calls:
            accepted = calls[d["id"]]
    return accepted
