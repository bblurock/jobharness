import { useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type Artifact, type ContextPack } from '../api'
import { Chip, ErrorBox, Stage, Status, fmt, lineDiff } from '../ui'
import Markdown from '../Markdown'
import TailoringPanel from './Tailoring'
import WritingPanel from './Writing'

export default function Role() {
  const id = Number(useParams().id)
  const q = useQuery({ queryKey: ['context', id], queryFn: () => api.context(id) })
  if (q.error) return <ErrorBox error={q.error} />
  if (!q.data) return <p className="muted">Loading…</p>
  const pack = q.data
  const p = pack.posting
  return (
    <>
      <div className="pagehead">
        <div>
          <div className="muted">{p.company}{p.location_city ? ` · ${p.location_city}` : ''}{p.workplace_type ? ` · ${p.workplace_type}` : ''}</div>
          <h1>{p.title}</h1>
          <div>
            <Status s={p.status} /><Chip>{p.role_family}</Chip><Chip>track: {p.track}</Chip>
            {p.languages_required.map(l => <Chip key={l} tone="info">{l} required</Chip>)}
            {p.apply_url && <a className="small" href={p.apply_url} target="_blank" rel="noreferrer">posting ↗</a>}
          </div>
        </div>
      </div>
      <div className="grid2">
        <div className="stack">
          <JDPanel pack={pack} />
          <TailoringPanel postingId={p.id} />
          <WritingPanel postingId={p.id} />
          <GapPanel pack={pack} />
        </div>
        <div className="stack">
          <ApplicationPanel pack={pack} />
          <FilesPanel pack={pack} />
          <DecisionsPanel pack={pack} />
          <HistoryPanel pack={pack} />
        </div>
      </div>
    </>
  )
}

function useInvalidate(id: number) {
  const qc = useQueryClient()
  return () => {
    qc.invalidateQueries({ queryKey: ['context', id] })
    qc.invalidateQueries({ queryKey: ['board'] })
    qc.invalidateQueries({ queryKey: ['stats'] })
  }
}

// ---------------- JD ----------------
function JDPanel({ pack }: { pack: ContextPack }) {
  const [tab, setTab] = useState<'jd' | 'diff' | 'brief' | 'prompt'>('jd')
  const versions = pack.jd.versions
  const prompt = useQuery({ queryKey: ['prompt', pack.posting.id], queryFn: () => api.prompt(pack.posting.id), enabled: tab === 'prompt' })
  return (
    <section className="panel">
      <div className="tabs">
        <button className={tab === 'jd' ? 'on' : ''} onClick={() => setTab('jd')}>Job description {versions.length ? `v${versions.at(-1)!.version}` : ''}</button>
        {versions.length > 1 && <button className={tab === 'diff' ? 'on' : ''} onClick={() => setTab('diff')}>Changes</button>}
        <button className={tab === 'brief' ? 'on' : ''} onClick={() => setTab('brief')}>Company brief</button>
        <button className={tab === 'prompt' ? 'on' : ''} onClick={() => setTab('prompt')}>What the agent sees</button>
      </div>
      {tab === 'jd' && <div className="jd">{pack.jd.latest_text ?? <span className="muted">No JD text stored.</span>}</div>}
      {tab === 'diff' && <JDDiff versions={versions} />}
      {tab === 'brief' && (pack.company_brief.text
        ? <div className="jd md-box"><Markdown text={pack.company_brief.text} /></div>
        : <p className="muted">No brief yet. The <code>research_company</code> agent writes one: <code>jh run research {pack.posting.id}</code></p>)}
      {tab === 'prompt' && <PromptView text={prompt.data?.text} />}
    </section>
  )
}

// The exact text the agent receives. Rendered for reading; "raw" shows it byte for byte.
function PromptView({ text }: { text?: string }) {
  const [raw, setRaw] = useState(false)
  if (text == null) return <p className="muted">Loading…</p>
  return (
    <>
      <label className="small muted row" style={{ justifyContent: 'flex-end' }}>
        <input type="checkbox" checked={raw} onChange={e => setRaw(e.target.checked)} /> show raw text
      </label>
      {raw ? <div className="jd mono">{text}</div> : <div className="jd md-box"><Markdown text={text} /></div>}
    </>
  )
}

function JDDiff({ versions }: { versions: ContextPack['jd']['versions'] }) {
  const a = versions.at(-2)!, b = versions.at(-1)!
  const q = useQuery({ queryKey: ['jddiff', a.artifact_id, b.artifact_id], queryFn: async () => lineDiff(await api.text(a.artifact_id), await api.text(b.artifact_id)) })
  return (
    <div className="jd diff">
      <p className="muted small">v{a.version} ({fmt(a.fetched_at)}) → v{b.version} ({fmt(b.fetched_at)})</p>
      {q.data?.filter(l => l.t !== 'same').map((l, i) => <div key={i} className={l.t}>{l.t === 'add' ? '+ ' : '− '}{l.s}</div>)}
    </div>
  )
}

function GapPanel({ pack }: { pack: ContextPack }) {
  return (
    <section className="panel">
      <h2>Gap list</h2>
      {pack.gaps.length === 0
        ? <p className="muted">Not screened yet. The screening agent (milestone 4) writes the gap list here, with evidence for each gap.</p>
        : <table><tbody>{pack.gaps.map(g => <tr key={g.id}><td><Chip tone={g.severity === 'blocker' ? 'bad' : g.severity === 'major' ? 'warn' : ''}>{g.severity}</Chip></td><td>{g.skill}</td><td className="muted">{g.closable_how}</td></tr>)}</tbody></table>}
    </section>
  )
}

// ---------------- application ----------------
function ApplicationPanel({ pack }: { pack: ContextPack }) {
  const id = pack.posting.id
  const invalidate = useInvalidate(id)
  const app = pack.application
  const [note, setNote] = useState('')
  const [channel, setChannel] = useState('ats')
  const [next, setNext] = useState(app?.next_action ?? '')
  const [due, setDue] = useState(app?.next_action_due ?? '')
  const cvs = useQuery({ queryKey: ['cvs'], queryFn: () => api.artifacts({ kind: 'cv_pdf' }) })
  const create = useMutation({ mutationFn: () => api.createApplication(id), onSuccess: invalidate })
  const move = useMutation({ mutationFn: (to: string) => api.moveStage(app!.id, to, note || undefined, to === 'applied' ? channel : undefined), onSuccess: () => { setNote(''); invalidate() } })
  const attach = useMutation({ mutationFn: (cv: number) => api.attach(app!.id, { cv_artifact_id: cv }), onSuccess: invalidate })
  const saveNext = useMutation({ mutationFn: () => api.nextAction(app!.id, next || null, due || null), onSuccess: invalidate })

  if (!app) return (
    <section className="panel">
      <h2>Application</h2>
      <p className="muted">Not in your pipeline.</p>
      <button className="primary" onClick={() => create.mutate()}>Shortlist this role</button>
      <ErrorBox error={create.error} />
    </section>
  )
  const options = (cvs.data ?? []).filter(a => a.status !== 'superseded' && (a.posting_id === id || a.posting_id === null))
  const attached = options.find(a => a.id === app.cv_artifact_id) ?? (pack.artifacts.cv_pdf ?? []).find(a => a.id === app.cv_artifact_id)
  const locked = !['shortlisted', 'tailoring'].includes(app.stage)
  return (
    <section className="panel">
      <h2>Application</h2>
      <div className="row" style={{ marginBottom: 10 }}>
        <Stage s={app.stage} />
        {app.applied_at && <span className="small muted">applied {fmt(app.applied_at)} via {app.channel}</span>}
      </div>
      <div className="small" style={{ marginBottom: 10 }}>
        <div className="muted">CV {locked ? 'sent' : 'to send'}</div>
        {locked
          ? (attached ? <Link to={`/artifacts/${attached.id}`}>{attached.title} v{attached.version}</Link> : '—')
          : <select value={app.cv_artifact_id ?? ''} onChange={e => e.target.value && attach.mutate(Number(e.target.value))}>
              <option value="">Choose a CV PDF…</option>
              {options.map(a => <option key={a.id} value={a.id}>{a.title} · v{a.version} · {a.status}</option>)}
            </select>}
        {attached?.status === 'submitted' && <> <Chip tone="info">frozen</Chip></>}
      </div>
      {(pack.allowed_next ?? []).length > 0 && <>
        <div className="small muted">Move to</div>
        <div className="row" style={{ margin: '4px 0 8px' }}>
          {pack.allowed_next!.map(s => (
            <button key={s} className={s === 'applied' ? 'primary' : ''} disabled={move.isPending || (s === 'applied' && !app.cv_artifact_id)}
              title={s === 'applied' && !app.cv_artifact_id ? 'Attach the exact CV you sent first' : ''}
              onClick={() => { if (s !== 'applied' || confirm('Mark as applied? The attached CV will be frozen as the version you sent.')) move.mutate(s) }}>{s}</button>
          ))}
          {pack.allowed_next!.includes('applied') &&
            <select value={channel} onChange={e => setChannel(e.target.value)} title="How you applied">
              {['ats', 'referral', 'recruiter', 'direct'].map(c => <option key={c}>{c}</option>)}
            </select>}
        </div>
        <input placeholder="Note for this move (optional)" value={note} onChange={e => setNote(e.target.value)} style={{ width: '100%' }} />
      </>}
      <ErrorBox error={move.error ?? attach.error} />
      <div className="small muted" style={{ marginTop: 12 }}>Next action</div>
      <div className="row">
        <input value={next} onChange={e => setNext(e.target.value)} placeholder="e.g. Tailor CV from FDE track" style={{ flex: 1 }} />
        <input type="date" value={due?.slice(0, 10) ?? ''} onChange={e => setDue(e.target.value)} />
        <button onClick={() => saveNext.mutate()}>Save</button>
      </div>
    </section>
  )
}

// ---------------- files ----------------
const KIND_ORDER = ['cv_pdf', 'cv_source', 'cover_letter', 'company_brief', 'gap_report', 'note', 'jd_snapshot', 'other']

function FilesPanel({ pack }: { pack: ContextPack }) {
  const id = pack.posting.id
  const invalidate = useInvalidate(id)
  const [open, setOpen] = useState(false)
  const kinds = KIND_ORDER.filter(k => pack.artifacts[k]?.length)
  return (
    <section className="panel">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h2 style={{ margin: 0 }}>Files for this role</h2>
        <button onClick={() => setOpen(!open)}>{open ? 'Close' : '+ Add file'}</button>
      </div>
      {open && <UploadForm postingId={id} onDone={() => { setOpen(false); invalidate() }} />}
      <ul className="tree" style={{ marginTop: 10 }}>
        {kinds.map(k => (
          <li key={k}><span className="small muted">{k}</span>
            <ul>{groupLatest(pack.artifacts[k]).map(a => (
              <li key={a.id}>
                <Link to={`/artifacts/${a.id}`}>{a.title}</Link> <span className="small muted">v{a.version}</span> <Status s={a.status} />
                {a.parent_id && <span className="small muted"> ← from <Link to={`/artifacts/${a.parent_id}`}>#{a.parent_id}</Link></span>}
              </li>))}
            </ul>
          </li>))}
      </ul>
      {kinds.length === 0 && <p className="muted">No files yet.</p>}
    </section>
  )
}

function groupLatest(list: Artifact[]) {
  const m = new Map<string, Artifact>()
  for (const a of list) if (!m.has(a.lineage_key) || m.get(a.lineage_key)!.version < a.version) m.set(a.lineage_key, a)
  return [...m.values()]
}

function UploadForm({ postingId, onDone }: { postingId: number; onDone: () => void }) {
  const [kind, setKind] = useState('cv_pdf')
  const [parent, setParent] = useState('')
  const [note, setNote] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const masters = useQuery({ queryKey: ['masters'], queryFn: () => api.artifacts({ latest: true }) })
  const up = useMutation({
    mutationFn: () => {
      const fd = new FormData()
      fd.append('file', file!); fd.append('kind', kind); fd.append('posting_id', String(postingId))
      fd.append('lineage_key', `${kind}:posting:${postingId}`)
      if (parent) fd.append('parent_id', parent)
      if (note) fd.append('note', note)
      return api.upload(fd)
    }, onSuccess: onDone,
  })
  return (
    <div style={{ marginTop: 10, padding: 10, background: 'var(--neutral-bg)', borderRadius: 6 }} className="stack">
      <div className="row">
        <select value={kind} onChange={e => setKind(e.target.value)}>
          {['cv_pdf', 'cv_source', 'cover_letter', 'note', 'other'].map(k => <option key={k}>{k}</option>)}
        </select>
        <input type="file" onChange={e => setFile(e.target.files?.[0] ?? null)} />
      </div>
      <div className="row">
        <span className="small muted">Derived from</span>
        <select value={parent} onChange={e => setParent(e.target.value)} style={{ flex: 1 }}>
          <option value="">(previous version of this role's {kind}, if any)</option>
          {(masters.data ?? []).filter(a => a.kind.startsWith('cv') || a.kind === 'cover_letter').map(a =>
            <option key={a.id} value={a.id}>#{a.id} {a.title} v{a.version}</option>)}
        </select>
      </div>
      <input placeholder="What changed in this version?" value={note} onChange={e => setNote(e.target.value)} />
      <div className="row"><button className="primary" disabled={!file || up.isPending} onClick={() => up.mutate()}>Register version</button>
        <span className="small muted">Each upload to this role becomes the next version; old versions are kept.</span></div>
      <ErrorBox error={up.error} />
    </div>
  )
}

// ---------------- decisions ----------------
function DecisionsPanel({ pack }: { pack: ContextPack }) {
  const id = pack.posting.id
  const invalidate = useInvalidate(id)
  const [decision, setDecision] = useState('')
  const [why, setWhy] = useState('')
  const add = useMutation({ mutationFn: () => api.decide({ subject_type: 'posting', subject_id: id, decision, rationale: why || undefined }), onSuccess: () => { setDecision(''); setWhy(''); invalidate() } })
  const resolve = useMutation({ mutationFn: ({ d, ok }: { d: number; ok: boolean }) => api.resolve(d, ok), onSuccess: invalidate })
  const resolved = new Set(pack.decisions.map(d => d.confirms_id).filter(Boolean))
  return (
    <section className="panel">
      <h2>Decisions</h2>
      <ul className="timeline">
        {pack.decisions.map(d => (
          <li key={d.id} className={d.status}>
            <div><b>{d.decision}</b> <Status s={d.status} /> <span className="small muted">{d.subject_type} · {d.decided_by} · {fmt(d.created_at)}</span></div>
            {d.rationale && <div className="small">{d.rationale}</div>}
            {d.confirms_id && <div className="small muted">resolves proposal #{d.confirms_id}</div>}
            {d.status === 'proposed' && !resolved.has(d.id) && <div className="row" style={{ marginTop: 4 }}>
              <button onClick={() => resolve.mutate({ d: d.id, ok: true })}>Confirm</button>
              <button onClick={() => resolve.mutate({ d: d.id, ok: false })}>Reject</button></div>}
          </li>))}
      </ul>
      {pack.decisions.length === 0 && <p className="muted small">No decisions recorded.</p>}
      <div className="stack" style={{ marginTop: 10 }}>
        <input placeholder="Decision, e.g. 'tailor from FDE track' or 'skip'" value={decision} onChange={e => setDecision(e.target.value)} />
        <textarea placeholder="Why?" value={why} onChange={e => setWhy(e.target.value)} />
        <div><button disabled={!decision} onClick={() => add.mutate()}>Record decision</button></div>
        <ErrorBox error={add.error ?? resolve.error} />
      </div>
    </section>
  )
}

function HistoryPanel({ pack }: { pack: ContextPack }) {
  const items = [
    ...pack.stage_history.map(e => ({ at: e.at, text: <>{e.from_stage ? <>{e.from_stage} → </> : 'created as '}<b>{e.to_stage}</b>{e.note ? <span className="muted"> — {e.note}</span> : null}</>, who: e.actor })),
    ...pack.posting_events.map(e => ({ at: e.at, text: <>posting <b>{e.type}</b> <span className="muted mono">{Object.keys(e.diff).length ? JSON.stringify(e.diff).slice(0, 80) : ''}</span></>, who: 'market' })),
  ].sort((a, b) => a.at.localeCompare(b.at))
  return (
    <section className="panel">
      <h2>History</h2>
      <ul className="timeline">{items.map((i, n) => <li key={n}><div className="small">{i.text}</div><div className="small muted">{i.who} · {fmt(i.at)}</div></li>)}</ul>
    </section>
  )
}
