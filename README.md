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
uv run jh run tailor <posting_id> --track fde   # draft a CV tailored to the role (see below)
uv run jh run resume <run_id>           # continue a paused or failed run from its checkpoint
uv run jh model list
uv run jh model set researcher openrouter <model>   # or anthropic / openai
uv run jh model price <model> <in> <out> [cache_read] # USD per 1M tokens, for models without a built-in price
```

Set `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `OPENROUTER_API_KEY` for the providers you use. All roles
default to `claude-opus-5-5`. Cost is shown as *unknown*, never zero, for a model without a price.

## Tailoring a CV without inventing anything

The tailoring agent never writes LaTeX. It reads the role and a **claim inventory** (every line of your
master CV and every bullet of your facts file, each with an ID) and sends a JSON spec in which every line
cites the claims it is based on, with a mode: `keep` (verbatim), `trim` (delete words only), `rewrite` or
`merge`.

1. **Deterministic check, inside the run.** Cited IDs must exist; `keep` must be verbatim and `trim` may
   only delete; every number and every name or tool in a written line must appear in its cited sources;
   bullets may cite only their own entry; lines matching your `claims-policy.yaml` rules are refused. The
   agent can call `check_tailoring` to fix problems; `save_tailoring` refuses anything that fails.
2. **Judge model, after the run.** Every non-verbatim line is judged against its sources:
   *supported*, *stretch* (a fair inference you must tick yourself) or *unsupported* (blocks approval).
3. **Code renders and compiles.** Model text is escaped, so no macro reaches the file; dates, titles and
   layout come from the master. The PDF may not be longer than the track's master.
4. **You approve** in the dashboard (Role page → Tailored CV) or with `jh cv approve <id> --ok-stretch ...`.
   A tailored CV can't be approved any other way.

```bash
uv run jh cv inventory --track fde     # what the agent sees
uv run jh cv check spec.json           # run the deterministic check on a spec yourself
uv run jh cv approve <artifact_id> --ok-stretch "profile,acme#2"
```

Inputs come from `profile/seed.yaml`: the last `cv_master` entry, `profile_facts`, and `claims_policy`.
See `demo/` for a fictional example of all three.

### Does the check work? A pre-registered eval

`evals/fabrication/` holds 45 labelled lines: honest rewrites, fair inferences, mechanical fabrications
(new numbers, tools, stronger verbs) and semantic ones the rules can't see ("most tickets", "single-handedly",
"tech lead"). Cases and pass/fail gates were committed before the first run.

| | Result (v2) |
|---|---|
| Fabrications blocked, end to end | 26/26 |
| Honest lines blocked | 0/19 |
| Semantic fabrications caught by the judge (Opus 5.5 / Haiku 5.5) | 12/12 / 12/12 |
| Judge cost per pass, list price (Opus / Haiku) | $0.078 / about $0.0035 |

The first run missed three gates. It found four bugs, including a Claude Code judge path that had never
worked; all are fixed with regression tests. Details, judge variance and limits:
[evals/fabrication/RESULTS.md](evals/fabrication/RESULTS.md). Layer A runs in the test suite.

## Cover letters, form answers and your angle

```bash
uv run jh form fetch <posting_id>        # the role's real application form (Ashby / Greenhouse, read-only)
uv run jh run angle <posting_id>         # brief: what they want, the field now, directions you could take
uv run jh write angle <posting_id> --why ... --problem ... --lead ...   # your own words (or the dashboard)
uv run jh run write <posting_id>         # cover letter + answers for the form's free-text fields
uv run jh write approve <artifact_id>
```

The writer cites claim IDs per paragraph. Your own answers (`u:`) may support motivation and plans,
never past experience. Code blocks machine-sounding text (AI vocabulary, stock phrases, em dashes,
"not just X but Y", tacked-on "-ing" clauses, 5+ words copied from the posting), stronger verbs than the
sources, and dropped shared credit. A judge model flags generic or indefensible lines; you approve.
The angle brief searches your own notes (`knowledge:` in `profile/seed.yaml`) and cites them.

## Running on a Claude Code or Codex subscription

Any agent role can run through the local `claude` or `codex` CLI instead of an API key:

```bash
uv run jh model set researcher claude_code claude-opus-5-5
uv run jh model set writer codex default
```

The CLI runs the conversation; the harness serves its tools over MCP (`harness/mcp_server.py`), so every
call still goes through the tool registry and the event log. Claude Code is started with all built-in
tools removed (`--tools ""`), only our MCP server, hooks off, no CLAUDE.md or auto-memory, in an empty
directory, and without `ANTHROPIC_API_KEY` (so it uses the subscription). Codex can't drop its shell, so it
runs in its read-only sandbox in an empty directory: a weaker guarantee. Cost on a subscription is shown as
a list-price equivalent, not spend. CLI runs can't resume from a checkpoint; re-run them.

## Queue

```bash
uv run jh queue add research 23 && uv run jh queue add angle 23
uv run jh queue run --parallel 2 [--herdr]     # at most 4; --herdr runs each job in a Herdr terminal
uv run jh queue ls
```

Jobs wait for their prerequisites (a company brief, your angle), and rate-limited runs back off and retry.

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
writes a gap list with evidence (and a cheap rules prefilter before any model runs); outreach and
follow-up drafts; interview briefs from what was sent; evals for the screener against human labels.

MIT licensed.
