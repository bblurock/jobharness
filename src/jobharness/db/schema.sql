-- jobharness schema v1. Source: research synthesis §5, plus artifacts and decisions.
-- Rules: lifecycle and dedup are deterministic code; logs (events, posting_events,
-- application_events, decisions) are append-only; blobs are content-addressed files.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);

-- ---------- sourcing ----------
CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  aliases_json TEXT NOT NULL DEFAULT '[]',
  tier TEXT CHECK (tier IN ('A','B','C')),
  ats TEXT,
  board_token TEXT,
  watch_reason TEXT,
  added_via TEXT,
  last_checked_at TEXT
);

CREATE TABLE IF NOT EXISTS postings (
  id INTEGER PRIMARY KEY,
  canonical_key TEXT NOT NULL UNIQUE,
  company_id INTEGER NOT NULL REFERENCES companies(id),
  title TEXT NOT NULL,
  title_norm TEXT NOT NULL,
  role_family TEXT NOT NULL DEFAULT 'other'
    CHECK (role_family IN ('fde','applied_ai','agent_platform','solutions','other')),
  track TEXT NOT NULL DEFAULT 'other' CHECK (track IN ('primary','secondary','other')),  -- primary=SG, secondary=US-remote harness
  location_city TEXT,
  country TEXT,
  workplace_type TEXT CHECK (workplace_type IN ('onsite','hybrid','remote')),
  languages_required_json TEXT NOT NULL DEFAULT '[]',
  residency_requirement TEXT,
  travel_pct INTEGER,
  salary_min REAL, salary_max REAL, salary_currency TEXT,
  salary_period TEXT CHECK (salary_period IN ('month','year')),
  salary_basis TEXT CHECK (salary_basis IN ('base','OTE','total')),
  salary_source TEXT,
  mcf_exempt_likely INTEGER NOT NULL DEFAULT 0,
  apply_url TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','missing','closed')),
  missing_count INTEGER NOT NULL DEFAULT 0,
  is_agency INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jd_versions (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  jd_hash TEXT NOT NULL,
  artifact_id INTEGER NOT NULL REFERENCES artifacts(id),
  fetched_at TEXT NOT NULL,
  UNIQUE (posting_id, jd_hash)
);

CREATE TABLE IF NOT EXISTS sightings (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  source TEXT NOT NULL,
  source_job_id TEXT,
  url TEXT,
  raw_sha256 TEXT,
  seen_at TEXT NOT NULL,
  source_fields_json TEXT NOT NULL DEFAULT '{}'
);

-- ---------- candidate ----------
CREATE TABLE IF NOT EXISTS profile_versions (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  facts_artifact_id INTEGER REFERENCES artifacts(id),
  evidence_bullets_json TEXT NOT NULL DEFAULT '[]',
  note TEXT
);

CREATE TABLE IF NOT EXISTS preferences (
  id INTEGER PRIMARY KEY,
  version INTEGER NOT NULL UNIQUE,
  body_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- ---------- file registry ----------
CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('jd_snapshot','company_brief','cv_source','cv_pdf',
                                     'cover_letter','gap_report','profile_facts','note','other',
                                     'intent','application_form','form_answers','outreach',
                                     'interview_brief','angle_brief')),
  posting_id INTEGER REFERENCES postings(id),
  application_id INTEGER REFERENCES applications(id),
  track TEXT,
  lineage_key TEXT NOT NULL,          -- all versions of one logical file share it
  version INTEGER NOT NULL,
  parent_id INTEGER REFERENCES artifacts(id),
  sha256 TEXT NOT NULL,
  blob_path TEXT NOT NULL,            -- relative to JOBHARNESS_HOME/data/blobs
  mime TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','approved','submitted','superseded')),
  created_by TEXT NOT NULL,           -- '<owner>' | 'seed' | 'agent:<run_id>'
  run_id INTEGER REFERENCES runs(id),
  profile_version_id INTEGER REFERENCES profile_versions(id),
  source_path TEXT,                   -- where it was imported from, for humans
  meta_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE (lineage_key, version)
);

-- A submitted artifact is frozen: no column may change except nothing.
CREATE TRIGGER IF NOT EXISTS artifacts_submitted_frozen
BEFORE UPDATE ON artifacts
WHEN OLD.status = 'submitted'
BEGIN
  SELECT RAISE(ABORT, 'artifact is submitted and immutable');
END;

CREATE TRIGGER IF NOT EXISTS artifacts_no_delete_submitted
BEFORE DELETE ON artifacts
WHEN OLD.status = 'submitted'
BEGIN
  SELECT RAISE(ABORT, 'artifact is submitted and immutable');
END;

-- ---------- scoring ----------
CREATE TABLE IF NOT EXISTS evaluations (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  jd_hash TEXT NOT NULL,
  rubric_version TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  profile_version_id INTEGER REFERENCES profile_versions(id),
  model TEXT,
  run_id INTEGER REFERENCES runs(id),
  gate_results_json TEXT NOT NULL DEFAULT '{}',
  coverage_json TEXT NOT NULL DEFAULT '{}',
  weighted_json TEXT NOT NULL DEFAULT '{}',
  total REAL,
  recommendation TEXT CHECK (recommendation IN ('pursue','maybe','skip')),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gaps (
  id INTEGER PRIMARY KEY,
  evaluation_id INTEGER NOT NULL REFERENCES evaluations(id),
  skill TEXT NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('blocker','major','minor')),
  closable_how TEXT
);

CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY,
  evaluation_id INTEGER NOT NULL REFERENCES evaluations(id),
  claim TEXT NOT NULL,
  source_type TEXT NOT NULL,
  span_or_url TEXT,
  fetched_at TEXT
);

-- ---------- pipeline ----------
CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  company_id INTEGER REFERENCES companies(id),
  relation TEXT,
  source TEXT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL UNIQUE REFERENCES postings(id),
  stage TEXT NOT NULL DEFAULT 'shortlisted'
    CHECK (stage IN ('shortlisted','tailoring','applied','screening','interviewing',
                     'offer','rejected','withdrawn','ghosted')),
  channel TEXT CHECK (channel IN ('ats','referral','recruiter','direct')),
  referral_contact_id INTEGER REFERENCES contacts(id),
  cv_artifact_id INTEGER REFERENCES artifacts(id),
  cover_letter_artifact_id INTEGER REFERENCES artifacts(id),
  applied_at TEXT,
  next_action TEXT,
  next_action_due TEXT,
  created_at TEXT NOT NULL
);

-- ---------- logs (append-only) ----------
CREATE TABLE IF NOT EXISTS application_events (
  id INTEGER PRIMARY KEY,
  application_id INTEGER NOT NULL REFERENCES applications(id),
  from_stage TEXT,
  to_stage TEXT NOT NULL,
  actor TEXT NOT NULL,
  note TEXT,
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posting_events (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  type TEXT NOT NULL CHECK (type IN ('new','updated','missing','closed','reopened')),
  diff_json TEXT NOT NULL DEFAULT '{}',
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY,
  subject_type TEXT NOT NULL CHECK (subject_type IN ('posting','application','artifact','profile','system')),
  subject_id INTEGER,
  decision TEXT NOT NULL,
  rationale TEXT,
  decided_by TEXT NOT NULL,           -- '<owner>' or 'agent:<run_id>'
  status TEXT NOT NULL DEFAULT 'final' CHECK (status IN ('proposed','final','rejected')),
  confirms_id INTEGER REFERENCES decisions(id),
  run_id INTEGER REFERENCES runs(id),
  evidence_refs_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);

-- ---------- harness ----------
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('ingest','screen','research','tailor','eval')),
  agent TEXT,
  posting_id INTEGER REFERENCES postings(id),
  source TEXT,
  parent_run_id INTEGER REFERENCES runs(id),
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','paused','completed','failed','cancelled')),
  checkpoint_json TEXT NOT NULL DEFAULT '{}',
  budget_json TEXT NOT NULL DEFAULT '{}',
  usage_json TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  started_at TEXT,
  ended_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  run_id INTEGER NOT NULL REFERENCES runs(id),
  seq INTEGER NOT NULL,
  ts TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('user','model','tool_call','tool_result','tool_denied',
                                     'compaction','approval','error','info')),
  payload_json TEXT,
  payload_sha256 TEXT,                -- set when payload is large and stored as a blob
  model TEXT,
  tokens_in INTEGER, tokens_out INTEGER, cache_read INTEGER,
  cost_usd REAL,
  latency_ms INTEGER,
  UNIQUE (run_id, seq)
);

CREATE TABLE IF NOT EXISTS tools (
  name TEXT PRIMARY KEY,
  version TEXT NOT NULL,
  schema_json TEXT NOT NULL,
  risk_level TEXT NOT NULL CHECK (risk_level IN ('read','write_local')),
  allowed_agents_json TEXT NOT NULL DEFAULT '["*"]',
  requires_human_present INTEGER NOT NULL DEFAULT 0,
  rate_limit_per_min INTEGER,
  daily_budget INTEGER,
  stop_on_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS model_roles (
  role TEXT PRIMARY KEY,
  provider TEXT NOT NULL CHECK (provider IN ('anthropic','openai','openrouter','fake','claude_code','codex')),
  model TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_prices (      -- USD per 1M tokens; overrides built-in list prices
  model TEXT PRIMARY KEY,
  input REAL NOT NULL,
  output REAL NOT NULL,
  cache_read REAL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_tasks (
  id INTEGER PRIMARY KEY,
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  jd_hash TEXT NOT NULL,
  human_label_json TEXT NOT NULL,
  rubric_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_trials (
  id INTEGER PRIMARY KEY,
  eval_task_id INTEGER NOT NULL REFERENCES eval_tasks(id),
  run_id INTEGER REFERENCES runs(id),
  score_json TEXT NOT NULL,
  grader TEXT NOT NULL,
  trial_n INTEGER NOT NULL
);

-- append-only guards on logs
CREATE TRIGGER IF NOT EXISTS events_append_only BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS app_events_append_only BEFORE UPDATE ON application_events
BEGIN SELECT RAISE(ABORT, 'application_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS posting_events_append_only BEFORE UPDATE ON posting_events
BEGIN SELECT RAISE(ABORT, 'posting_events is append-only'); END;
CREATE TRIGGER IF NOT EXISTS decisions_append_only BEFORE UPDATE ON decisions
BEGIN SELECT RAISE(ABORT, 'decisions is append-only; record a new decision instead'); END;

CREATE INDEX IF NOT EXISTS idx_artifacts_posting ON artifacts(posting_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_lineage ON artifacts(lineage_key);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, seq);
CREATE INDEX IF NOT EXISTS idx_decisions_subject ON decisions(subject_type, subject_id);

-- ---------- work queue (M5c) ----------
-- One row per agent job. The queue runs at most N at once and backs off on rate limits.
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  agent TEXT NOT NULL,                 -- research | tailor | write | angle
  posting_id INTEGER NOT NULL REFERENCES postings(id),
  args_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed','skipped')),
  run_id INTEGER REFERENCES runs(id),
  attempts INTEGER NOT NULL DEFAULT 0,
  not_before TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
