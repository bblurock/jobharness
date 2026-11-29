import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type TailorLine } from '../api'
import { Chip, ErrorBox, Status, fmt } from '../ui'

const VERDICT_TONE: Record<string, string> = { supported: 'ok', stretch: 'warn', unsupported: 'bad', unjudged: 'bad' }

// The tailored CV for one role: every line next to the claims it cites, the judge's verdict,
// and the owner's approval. Approve stays disabled while anything blocks it.
export default function TailoringPanel({ postingId }: { postingId: number }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['tailoring', postingId], queryFn: () => api.tailoring(postingId) })
  const [ok, setOk] = useState<Record<string, boolean>>({})
  const approve = useMutation({
    mutationFn: ({ id, ids }: { id: number; ids: string[] }) => api.approveCv(id, ids),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tailoring', postingId] }); qc.invalidateQueries({ queryKey: ['context', postingId] }) },
  })
  if (q.error) return <section className="panel"><h2>Tailored CV</h2><ErrorBox error={q.error} /></section>
  const src = q.data?.cv_source
  if (!src) {
    return (
      <section className="panel">
        <h2>Tailored CV</h2>
        <p className="muted">None yet. Run <code>jh run tailor {postingId} --track fde</code>. The agent proposes a CV whose every
          line cites the master CV or the facts file; code checks it, a judge model reviews each rewritten line, and you approve it here.</p>
      </section>
    )
  }
  const m = src.meta
  const stretch = m.lines.filter(l => l.verdict === 'stretch').map(l => l.id)
  const pending = stretch.filter(i => !ok[i])
  const blocked = m.blockers.length > 0 || pending.length > 0 || src.status !== 'draft' || !q.data?.cv_pdf
  return (
    <section className="panel">
      <h2>Tailored CV <span className="muted small">v{src.version} · {m.track} track · {fmt(src.created_at)}</span></h2>
      <div className="row small">
        <Status s={src.status} />
        {m.pages != null && <Chip tone={m.max_pages != null && m.pages > m.max_pages ? 'bad' : ''}>{m.pages} of max {m.max_pages ?? '?'} pages</Chip>}
        {src.run_id && <Link to={`/runs/${src.run_id}`}>run #{src.run_id}</Link>}
        <Link to={`/artifacts/${src.id}`}>.tex #{src.id}</Link>
        {q.data?.cv_pdf && <Link to={`/artifacts/${q.data.cv_pdf.id}`}>PDF #{q.data.cv_pdf.id}</Link>}
      </div>
      {m.spec.rationale && <p className="small"><b>Why:</b> {m.spec.rationale}</p>}
      {m.blockers.length > 0 && (
        <div className="err small"><b>Blocked:</b><ul>{m.blockers.map(b => <li key={b}>{b}</li>)}</ul></div>
      )}
      <table className="small">
        <thead><tr><th>Line</th><th>Text and sources</th><th>Check</th></tr></thead>
        <tbody>{m.lines.map(l => <LineRow key={l.id} l={l} ok={!!ok[l.id]} setOk={v => setOk({ ...ok, [l.id]: v })} editable={src.status === 'draft'} />)}</tbody>
      </table>
      {m.dropped.length > 0 && (
        <details className="small"><summary>{m.dropped.length} master lines left out</summary>
          <ul className="dropped">{m.dropped.map(d => <li key={d.id}>{d.id.startsWith('project:') ? <>Project: <b>{d.text}</b></> : d.text} <span className="cite" title={d.id}>{d.id}</span></li>)}</ul>
        </details>
      )}
      {src.status === 'draft' && (
        <div className="row">
          <button className="primary" disabled={blocked || approve.isPending}
            onClick={() => approve.mutate({ id: src.id, ids: stretch })}>Approve this CV</button>
          <span className="muted small">
            {m.blockers.length ? 'Fix the blockers by re-running the agent.'
              : pending.length ? `Tick the ${pending.length} stretch line(s) you accept.` : 'Ready for your approval.'}
          </span>
        </div>
      )}
      {approve.error && <ErrorBox error={approve.error} />}
      {q.data?.cv_pdf && <iframe title="tailored CV" src={api.contentUrl(q.data.cv_pdf.id)} style={{ width: '100%', height: 560, border: '1px solid var(--line)', marginTop: 10 }} />}
    </section>
  )
}

function LineRow({ l, ok, setOk, editable }: { l: TailorLine; ok: boolean; setOk: (v: boolean) => void; editable: boolean }) {
  return (
    <tr>
      <td><code>{l.id}</code><br /><Chip>{l.mode}</Chip></td>
      <td>
        <div>{l.text}</div>
        {l.mode !== 'keep' && <ul className="muted">{l.sources.map(s => <li key={s.id}><code>{s.id}</code> {s.text}</li>)}</ul>}
        {l.mode === 'keep' && <div className="muted"><code>{l.sources[0]?.id}</code> verbatim</div>}
      </td>
      <td>
        <Chip tone={VERDICT_TONE[l.verdict]}>{l.verdict}</Chip>
        {l.mode !== 'keep' && <div className="muted">{l.reason}</div>}
        {l.verdict === 'stretch' && editable && (
          <label className="small"><input type="checkbox" checked={ok} onChange={e => setOk(e.target.checked)} /> I accept this</label>
        )}
      </td>
    </tr>
  )
}
