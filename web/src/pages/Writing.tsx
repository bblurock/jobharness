import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type WriteLine, type WritingDoc } from '../api'
import { Chip, ErrorBox, Status, fmt } from '../ui'
import Markdown from '../Markdown'

const VERDICT_TONE: Record<string, string> = { supported: 'ok', stretch: 'warn', unsupported: 'bad', unjudged: 'bad' }

// Cover letter and form answers for one role. Starts with "Your angle": the owner's own
// words, which the writer builds the letter around and may cite only for motivation and plans.
export default function WritingPanel({ postingId }: { postingId: number }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['writing', postingId], queryFn: () => api.writing(postingId) })
  const refresh = () => qc.invalidateQueries({ queryKey: ['writing', postingId] })
  const fetchForm = useMutation({ mutationFn: () => api.fetchForm(postingId), onSuccess: refresh })
  if (q.error) return <section className="panel"><h2>Cover letter and form</h2><ErrorBox error={q.error} /></section>
  if (!q.data) return null
  const w = q.data
  const free = (w.form?.fields ?? []).filter(f => f.kind !== 'fact')
  return (
    <section className="panel">
      <h2>Cover letter and form</h2>
      {w.angle_brief_text
        ? <details className="small" open={!w.intent}><summary><b>Angle brief</b> <span className="muted">v{w.angle_brief?.version} · {fmt(w.angle_brief?.created_at)} · read this before answering</span></summary>
            <div className="jd md-box" style={{ maxHeight: 560 }}>
              <Markdown text={w.angle_brief_text} cites={w.angle_brief?.meta.cited_notes as Record<string, string> | undefined} />
            </div>
            <p className="muted small">Hover a source tag to see the note or page it cites.</p></details>
        : <p className="small muted">No angle brief yet: <code>jh run angle {postingId}</code> maps what they want, the field in 2026 and directions you could take.</p>}
      <AngleForm postingId={postingId} questions={w.questions} intent={w.intent} onSaved={refresh} />
      <h3 className="small">Application form</h3>
      {w.form
        ? <ul className="small">{free.map(f => <li key={f.id}>{f.label} <span className="muted">({f.kind === 'cover_letter' ? 'cover letter' : 'free text'}{f.required ? ', required' : ''})</span></li>)}
            {free.length === 0 && <li className="muted">No free-text fields.</li>}</ul>
        : <p className="small muted">Not fetched yet. <button onClick={() => fetchForm.mutate()} disabled={fetchForm.isPending}>Fetch form</button></p>}
      {fetchForm.error && <ErrorBox error={fetchForm.error} />}
      <p className="small muted">
        {!w.has_brief ? <>Needs a company brief: <code>jh run research {postingId}</code>. </> : null}
        {!w.intent ? <>Needs your angle above. </> : null}
        {w.has_brief && w.intent ? <>Ready: <code>jh run write {postingId}</code></> : null}
      </p>
      {w.letter && <Doc title="Cover letter" doc={w.letter} pdfId={w.letter_pdf?.id} postingId={postingId} />}
      {w.answers && <Doc title="Form answers" doc={w.answers} text={w.answers_text} postingId={postingId} />}
    </section>
  )
}

function AngleForm({ postingId, questions, intent, onSaved }: {
  postingId: number; questions: { key: string; label: string }[]; intent: Record<string, string> | null; onSaved: () => void
}) {
  const [vals, setVals] = useState<Record<string, string>>(intent ?? {})
  const [open, setOpen] = useState(!intent)
  useEffect(() => { if (intent) setVals(intent) }, [intent])
  const save = useMutation({ mutationFn: () => api.saveIntent(postingId, vals), onSuccess: () => { setOpen(false); onSaved() } })
  if (!open) {
    return <p className="small">Your angle: saved. <button onClick={() => setOpen(true)}>Edit</button></p>
  }
  return (
    <div className="stack small">
      <div className="muted">Your angle, in your own words (any language, rough is fine). The letter is built around this.</div>
      {questions.map(qn => (
        <label key={qn.key} className="stack">
          <span>{qn.label}</span>
          <textarea rows={2} value={vals[qn.key] ?? ''} onChange={e => setVals({ ...vals, [qn.key]: e.target.value })} />
        </label>
      ))}
      <div className="row"><button className="primary" disabled={save.isPending} onClick={() => save.mutate()}>Save my angle</button></div>
      {save.error && <ErrorBox error={save.error} />}
    </div>
  )
}

function Doc({ title, doc, pdfId, text, postingId }: { title: string; doc: WritingDoc; pdfId?: number; text?: string | null; postingId: number }) {
  const qc = useQueryClient()
  const [ok, setOk] = useState<Record<string, boolean>>({})
  const m = doc.meta
  const stretch = m.lines.filter(l => l.verdict === 'stretch').map(l => l.id)
  const pending = stretch.filter(i => !ok[i])
  const approve = useMutation({
    mutationFn: () => api.approveCv(doc.id, stretch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['writing', postingId] }),
  })
  const blocked = m.blockers.length > 0 || pending.length > 0 || doc.status !== 'draft'
  return (
    <div className="stack" style={{ marginTop: 14 }}>
      <h3>{title} <span className="muted small">v{doc.version} · {fmt(doc.created_at)}</span></h3>
      <div className="row small">
        <Status s={doc.status} />
        {m.pages != null && <Chip tone={m.pages > 1 ? 'bad' : ''}>{m.pages} page{m.pages === 1 ? '' : 's'}</Chip>}
        {doc.run_id && <Link to={`/runs/${doc.run_id}`}>run #{doc.run_id}</Link>}
        {text && <button onClick={() => navigator.clipboard.writeText(text)}>Copy all</button>}
      </div>
      {m.spec.rationale && <p className="small"><b>Why:</b> {m.spec.rationale}</p>}
      {m.blockers.length > 0 && <div className="err small"><b>Blocked:</b><ul>{m.blockers.map(b => <li key={b}>{b}</li>)}</ul></div>}
      <table className="small">
        <thead><tr><th>Paragraph</th><th>Text and sources</th><th>Check</th></tr></thead>
        <tbody>{m.lines.map(l => <Row key={l.id} l={l} ok={!!ok[l.id]} setOk={v => setOk({ ...ok, [l.id]: v })} editable={doc.status === 'draft'} />)}</tbody>
      </table>
      {doc.status === 'draft' && (
        <div className="row">
          <button className="primary" disabled={blocked || approve.isPending} onClick={() => approve.mutate()}>Approve {title.toLowerCase()}</button>
          <span className="muted small">{m.blockers.length ? 'Fix the blockers by re-running the writer.'
            : pending.length ? `Tick the ${pending.length} stretch paragraph(s) you accept.` : 'Ready for your approval.'}</span>
        </div>
      )}
      {approve.error && <ErrorBox error={approve.error} />}
      {pdfId && <iframe title={title} src={api.contentUrl(pdfId)} style={{ width: '100%', height: 520, border: '1px solid var(--line)' }} />}
    </div>
  )
}

function Row({ l, ok, setOk, editable }: { l: WriteLine; ok: boolean; setOk: (v: boolean) => void; editable: boolean }) {
  return (
    <tr>
      <td><code>{l.id}</code><br /><Chip>{l.mode}</Chip></td>
      <td>
        <div>{l.text} <button className="small" onClick={() => navigator.clipboard.writeText(l.text)}>copy</button></div>
        <details className="muted"><summary>{l.sources.length} source(s)</summary>
          <ul>{l.sources.map(s => <li key={s.id}><code>{s.id}</code> {s.text}</li>)}</ul></details>
      </td>
      <td>
        <Chip tone={VERDICT_TONE[l.verdict]}>{l.verdict}</Chip>
        {l.flags.map(f => <Chip key={f} tone="warn">{f.replace('_', ' ')}</Chip>)}
        <div className="muted">{l.reason}</div>
        {l.warnings.map(w => <div key={w} className="muted">⚠ {w}</div>)}
        {l.verdict === 'stretch' && editable && (
          <label className="small"><input type="checkbox" checked={ok} onChange={e => setOk(e.target.checked)} /> I accept this</label>
        )}
      </td>
    </tr>
  )
}
