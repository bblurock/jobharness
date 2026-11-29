// Typed client for the local jobharness API (proxied to 127.0.0.1:8787 by Vite).

export type Artifact = {
  id: number; kind: string; posting_id: number | null; application_id: number | null; track: string | null
  lineage_key: string; version: number; parent_id: number | null; sha256: string; mime: string
  size_bytes: number; title: string; status: 'draft' | 'approved' | 'submitted' | 'superseded'
  created_by: string; run_id: number | null; source_path: string | null; meta: Record<string, unknown>
  created_at: string
}
export type Decision = {
  id: number; subject_type: string; subject_id: number | null; decision: string; rationale: string | null
  decided_by: string; status: 'proposed' | 'final' | 'rejected'; confirms_id: number | null
  run_id: number | null; evidence_refs: string[]; created_at: string
}
export type Posting = {
  id: number; canonical_key: string; company: string; title: string; role_family: string; track: string
  location_city: string | null; country: string | null; workplace_type: string | null
  languages_required: string[]; status: 'open' | 'missing' | 'closed'; apply_url: string | null
  salary_min: number | null; salary_max: number | null; salary_currency: string | null
  salary_period: string | null; mcf_exempt_likely: number; first_seen_at: string; last_seen_at: string
  stage?: string | null; application_id?: number | null; sources?: string | null
}
export type Application = {
  id: number; posting_id: number; stage: string; channel: string | null; cv_artifact_id: number | null
  cover_letter_artifact_id: number | null; applied_at: string | null; next_action: string | null
  next_action_due: string | null; created_at: string
}
export type StageEvent = { id: number; from_stage: string | null; to_stage: string; actor: string; note: string | null; at: string }
export type Card = Application & {
  title: string; company: string; role_family: string; track: string; posting_status: string
  location_city: string | null; languages_required: string[]; last_moved_at: string
  tailored: string | null   // 'version:status' of the latest tailored CV
}
export type ContextPack = {
  posting: Posting
  jd: { versions: { id: number; artifact_id: number; version: number; jd_hash: string; fetched_at: string }[]; latest_text: string | null }
  company_brief: { artifact: Artifact | null; text: string | null }
  evaluation: Record<string, unknown> | null
  gaps: { id: number; skill: string; severity: string; closable_how: string | null }[]
  application: Application | null
  stage_history: StageEvent[]
  decisions: Decision[]
  artifacts: Record<string, Artifact[]>
  posting_events: { id: number; type: string; diff: Record<string, unknown>; at: string }[]
  allowed_next?: string[]
}
export type Run = {
  id: number; kind: string; agent: string | null; posting_id: number | null; posting_title: string | null
  status: string; started_at: string | null; ended_at: string | null; error: string | null
  n_events: number; cost_usd: number; tokens_in: number; tokens_out: number
  runtime: string | null; usage_cost: number | null
  budget: Record<string, number>; usage: Record<string, number>; checkpoint: Record<string, unknown>
}
export type RunEvent = {
  id: number; seq: number; ts: string; type: string; payload: unknown; model: string | null
  tokens_in: number | null; tokens_out: number | null; cache_read: number | null; cost_usd: number | null
  latency_ms: number | null
}

export type TailorLine = {
  id: string; mode: 'keep' | 'trim' | 'rewrite' | 'merge'; text: string
  verdict: 'supported' | 'stretch' | 'unsupported' | 'unjudged'; reason: string
  sources: { id: string; text: string }[]
}
export type TailorMeta = {
  track: string; lines: TailorLine[]; dropped: { id: string; text: string }[]; blockers: string[]
  pages: number | null; max_pages: number | null; spec: { rationale?: string }; master_artifact_id: number
}
export type Tailoring = {
  cv_source: (Artifact & { meta: TailorMeta }) | null; cv_pdf: Artifact | null
  versions?: { id: number; version: number; status: string; run_id: number | null; created_at: string }[]
}

export type WriteLine = TailorLine & { flags: string[]; warnings: string[] }
export type FormField = { id: string; label: string; type: string; required: boolean; kind: 'fact' | 'free_text' | 'cover_letter' }
export type WritingDoc = Artifact & { meta: { lines: WriteLine[]; blockers: string[]; pages?: number | null; spec: { rationale?: string } } }
export type Job = {
  id: number; agent: string; posting_id: number; status: string; run_id: number | null; attempts: number
  error: string | null; created_at: string; started_at: string | null; ended_at: string | null; title: string; company: string
}
export type Writing = {
  angle_brief: Artifact | null; angle_brief_text: string | null
  questions: { key: string; label: string }[]
  intent: Record<string, string> | null
  form: { source: string; title: string; fields: FormField[] } | null
  has_brief: boolean
  letter: WritingDoc | null; letter_pdf: Artifact | null
  answers: WritingDoc | null; answers_text: string | null
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init)
  if (!r.ok) {
    let detail = r.statusText
    try { detail = (await r.json()).detail ?? detail } catch { /* not JSON */ }
    throw new Error(detail)
  }
  return r.json()
}
const post = <T,>(path: string, body: unknown, headers: Record<string, string> = {}) =>
  req<T>(path, { method: 'POST', headers: { 'content-type': 'application/json', ...headers }, body: JSON.stringify(body) })

export const api = {
  stats: () => req<Record<string, any>>('/api/stats'),
  board: () => req<{ stages: string[]; cards: Card[] }>('/api/board'),
  postings: () => req<Posting[]>('/api/postings'),
  context: (id: number) => req<ContextPack>(`/api/postings/${id}/context`),
  prompt: (id: number) => req<{ text: string }>(`/api/postings/${id}/prompt`),
  artifacts: (q: Record<string, string | number | boolean | undefined> = {}) => {
    const p = new URLSearchParams(Object.entries(q).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]))
    return req<Artifact[]>(`/api/artifacts?${p}`)
  },
  artifact: (id: number) => req<{ artifact: Artifact; lineage: Artifact[]; versions: Artifact[]; decisions: Decision[] }>(`/api/artifacts/${id}`),
  contentUrl: (id: number) => `/api/artifacts/${id}/content`,
  text: async (id: number) => (await fetch(`/api/artifacts/${id}/content`)).text(),
  createApplication: (posting_id: number) => post<Application>('/api/applications', { posting_id }),
  attach: (id: number, body: { cv_artifact_id?: number; cover_letter_artifact_id?: number }) => post<Application>(`/api/applications/${id}/attach`, body),
  // X-JH-Human marks an explicit button press by the owner; the API refuses stage changes without it.
  moveStage: (id: number, to: string, note?: string, channel?: string) =>
    post<Application>(`/api/applications/${id}/stage`, { to, note, channel }, { 'X-JH-Human': '1' }),
  nextAction: (id: number, action: string | null, due: string | null) => post<Application>(`/api/applications/${id}/next`, { action, due }),
  decide: (body: { subject_type: string; subject_id: number | null; decision: string; rationale?: string }) => post<Decision>('/api/decisions', body),
  resolve: (id: number, accept: boolean, rationale?: string) => post<Decision>(`/api/decisions/${id}/resolve`, { accept, rationale }),
  upload: async (fd: FormData) => {
    const r = await fetch('/api/artifacts', { method: 'POST', body: fd })
    if (!r.ok) throw new Error((await r.json()).detail)
    return r.json() as Promise<Artifact>
  },
  setArtifactStatus: (id: number, status: string) => post<Artifact>(`/api/artifacts/${id}/status`, { status }),
  tailoring: (postingId: number) => req<Tailoring>(`/api/postings/${postingId}/tailoring`),
  // Approval of a tailored CV is the owner's checkpoint: same X-JH-Human marker as a stage change.
  approveCv: (id: number, ok_stretch: string[]) =>
    post<{ artifact: number; pdf: number | null; decision: number }>(`/api/artifacts/${id}/approve`, { ok_stretch }, { 'X-JH-Human': '1' }),
  writing: (postingId: number) => req<Writing>(`/api/postings/${postingId}/writing`),
  // Your angle is your own words: same X-JH-Human marker, so no agent can write it.
  saveIntent: (postingId: number, body: Record<string, string>) =>
    post<Artifact>(`/api/postings/${postingId}/intent`, body, { 'X-JH-Human': '1' }),
  fetchForm: (postingId: number) => post<Artifact>(`/api/postings/${postingId}/form/fetch`, {}),
  jobs: () => req<Job[]>('/api/jobs'),
  runs: () => req<Run[]>('/api/runs'),
  run: (id: number) => req<{ run: Run; events: RunEvent[]; children: Run[] }>(`/api/runs/${id}`),
  telemetry: () => req<Record<string, any>>('/api/telemetry'),
}
