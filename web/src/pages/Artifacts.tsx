import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { ErrorBox, Status, bytes, fmt } from '../ui'

export default function Artifacts() {
  const [kind, setKind] = useState('')
  const [track, setTrack] = useState('')
  const [status, setStatus] = useState('')
  const [latest, setLatest] = useState(true)
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['artifacts', kind, track, status, latest], queryFn: () => api.artifacts({ kind, track, status, latest }) })
  return (
    <>
      <div className="pagehead"><div>
        <h1>Files</h1>
        <div className="muted">Every CV, cover letter, brief and JD snapshot, stored by content hash. New versions never overwrite old ones, and a CV you sent is frozen.</div>
      </div></div>
      <div className="filters">
        <select value={kind} onChange={e => setKind(e.target.value)}>
          <option value="">All kinds (except JD snapshots)</option>
          {['cv_pdf', 'cv_source', 'cover_letter', 'company_brief', 'gap_report', 'jd_snapshot', 'profile_facts', 'note'].map(k => <option key={k}>{k}</option>)}
        </select>
        <select value={track} onChange={e => setTrack(e.target.value)}>
          <option value="">Any track</option>{['fde', 'harness', 'commerce'].map(t => <option key={t}>{t}</option>)}
        </select>
        <select value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">Any status</option>{['draft', 'approved', 'submitted', 'superseded'].map(t => <option key={t}>{t}</option>)}
        </select>
        <label className="row small"><input type="checkbox" checked={latest} onChange={e => setLatest(e.target.checked)} /> latest version only</label>
      </div>
      <ErrorBox error={q.error} />
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead><tr><th>#</th><th>Title</th><th>Kind</th><th>Version</th><th>Status</th><th>Track</th><th>Lineage</th><th>Size</th><th>Created</th></tr></thead>
          <tbody>{(q.data ?? []).map(a => (
            <tr key={a.id} className="click" onClick={() => nav(`/artifacts/${a.id}`)}>
              <td className="muted">{a.id}</td><td>{a.title}</td><td className="small">{a.kind}</td><td>v{a.version}</td>
              <td><Status s={a.status} /></td><td className="small">{a.track ?? '—'}</td>
              <td className="mono muted">{a.lineage_key}</td><td className="small muted">{bytes(a.size_bytes)}</td>
              <td className="small muted">{fmt(a.created_at)} · {a.created_by}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
    </>
  )
}
