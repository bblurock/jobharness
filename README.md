# jobharness

A local job-search tool built as an agent harness. It keeps every role you're considering, every file you
make for it (JD snapshots, CV versions, cover letters, company briefs), every decision and the reason
for it, and the full application lifecycle. Agents do the research and screening; **you** decide and
apply.

It is also a small, readable example of the parts every agent harness needs:

| Component | Where | What it does here |
|---|---|---|
| Agent loop | `harness/loop.py` | model → tool calls → results → repeat, with step/token/cost budgets and an explicit end state |
| Tool registry | `harness/tools.py` | manifests with risk level, per-run and daily limits, rate limits, human-present flag, stop conditions — enforced in code before every call |
| Model adapter | `harness/models/` | one interface over Anthropic, OpenAI and OpenRouter; `model_roles` maps agent roles to models, so switching is config |
| Session log | `harness/runs.py` | append-only `events` per run (model calls, tool calls, results, denials, errors), big payloads stored by hash |
| State | `db/schema.sql`, `lifecycle/` | SQLite; the application stage machine and posting lifecycle are deterministic code, never a model |
| Context management | `harness/context.py` | one "role context pack" feeds both the dashboard and every agent prompt — what you see is what the agent saw |
| Permissions | `harness/tools.py`, `lifecycle/stages.py`, `api/app.py` | see below |
| Telemetry | `api/telemetry.py`, dashboard → Runs | tokens, cache hits, latency and cost per model and agent; blocked tool calls; source health |
| File registry | `registry/artifacts.py` | content-addressed blobs, versions with lineage across files, frozen once submitted |

## Safety rules (enforced in code, not prompts)

- **Nothing can submit an application or send a message.** The tool registry has two risk levels,
  `read` and `write_local`; there is no level for outbound side effects, so such a tool can't be registered.
- **Only you can mark a role `applied`**, and only with the exact CV PDF you sent attached. That file is
  then frozen by a database trigger: it can't be edited or deleted.
- **Agents propose; you decide.** A decision recorded by an agent is a proposal until you confirm it.
- **Untrusted text stays data.** JDs and web pages are cleaned of instruction-like lines and wrapped in
  `<untrusted>` tags. Agents that read them only hold read and local-write tools.
- **No logged-in browsing from the harness.** `fetch_url` is https-only, refuses non-public addresses and
  LinkedIn, and halts the run on a CAPTCHA page. LinkedIn is read only from a separate, human-present
  Claude Code skill that hands results to `jh posting import`.
- **Logs are append-only.** `events`, `decisions`, `application_events` and `posting_events` reject updates.

## Quick start

```bash
uv sync
cd web && pnpm install && cd ..
JOBHARNESS_HOME=$PWD/demo uv run jh init
JOBHARNESS_HOME=$PWD/demo uv run jh seed          # three fictional roles
JOBHARNESS_HOME=$PWD/demo uv run jh serve         # API on 127.0.0.1:8787
cd web && pnpm dev                                # dashboard on localhost:5173
```

Your own data lives outside the repo, in `JOBHARNESS_HOME` (default `~/.jobharness`): `data/jobs.db`,
`data/blobs/`, and `profile/seed.yaml` + `profile/candidate.md`. Copy `.env.example` to `.env` to set it.

## Agents

```bash
uv run jh run research <posting_id>     # company brief, saved as a draft file on the role
uv run jh run resume <run_id>           # continue a paused or failed run from its checkpoint
uv run jh model list
uv run jh model set researcher openrouter <model>   # or anthropic / openai
uv run jh model price <model> <in> <out> [cache_read] # USD per 1M tokens, for models without a built-in price
```

Set `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `OPENROUTER_API_KEY` for the providers you use. All roles
default to `claude-opus-5-5`. Cost is shown as *unknown*, never zero, for a model without a price.

## CLI for the lifecycle

```bash
uv run jh posting list
uv run jh context <posting_id> [--model]          # the role context pack (or its prompt form)
uv run jh artifact add cv.pdf cv_pdf --lineage cv:acme --posting-id 3 --parent 41
uv run jh app attach <application_id> --cv <artifact_id>
uv run jh app stage <application_id> applied --channel ats
uv run jh decide posting 3 "skip" --why "needs post-training experience"
uv run jh confirm <decision_id>                   # accept an agent's proposal (or --reject)
```

## Tests

```bash
uv run pytest
```

## Roadmap

Ingest from ATS boards and MyCareersFuture with dedup and closure detection; a screening agent that
writes a gap list with evidence; a tailoring agent that derives CV versions and checks every bullet
against a facts file; evals for the screener against human labels.

MIT licensed.
