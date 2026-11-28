import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { Chip, ErrorBox, Stage, Status, fmt } from '../ui'

export default function Postings() {
  const [track, setTrack] = useState('primary')
  const [status, setStatus] = useState('open')
  const [text, setText] = useState('')
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['postings'], queryFn: api.postings })
  const rows = useMemo(() => (q.data ?? []).filter(p =>
    (!track || p.track === track) && (!status || p.status === status) &&
    (!text || `${p.company} ${p.title}`.toLowerCase().includes(text.toLowerCase()))), [q.data, track, status, text])
  return (
    <>
      <div className="pagehead"><div>
        <h1>Postings</h1>
        <div className="muted">Everything the sources have found. <b>primary</b> = Singapore-based, <b>secondary</b> = remote (US-remote harness track), <b>other</b> = out of scope.</div>
      </div></div>
      <div className="filters">
        <select value={track} onChange={e => setTrack(e.target.value)}>
          <option value="">All tracks</option>{['primary', 'secondary', 'other'].map(t => <option key={t}>{t}</option>)}
        </select>
        <select value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">Any status</option>{['open', 'missing', 'closed'].map(t => <option key={t}>{t}</option>)}
        </select>
        <input placeholder="Search company or title" value={text} onChange={e => setText(e.target.value)} />
        <span className="muted small" style={{ alignSelf: 'center' }}>{rows.length} shown</span>
      </div>
      <ErrorBox error={q.error} />
      <div className="panel" style={{ padding: 0 }}>
        <table>
          <thead><tr><th>Company</th><th>Title</th><th>Family</th><th>Location</th><th>Salary</th><th>Status</th><th>Pipeline</th><th>Source</th><th>Last seen</th></tr></thead>
          <tbody>{rows.map(p => (
            <tr key={p.id} className="click" onClick={() => nav(`/roles/${p.id}`)}>
              <td>{p.company}</td>
              <td>{p.title} {p.languages_required.map(l => <Chip key={l} tone="info">{l}</Chip>)}</td>
              <td className="small">{p.role_family}</td>
              <td className="small">{p.location_city ?? '—'}{p.workplace_type ? ` · ${p.workplace_type}` : ''}</td>
              <td className="small">{p.salary_min ? `${p.salary_currency ?? ''} ${p.salary_min.toLocaleString()}–${(p.salary_max ?? p.salary_min).toLocaleString()}/${p.salary_period}` : p.mcf_exempt_likely ? <Chip tone="warn">not posted (≥ S$22.5k?)</Chip> : <span className="muted">—</span>}</td>
              <td><Status s={p.status} /></td>
              <td>{p.stage ? <Stage s={p.stage} /> : <span className="muted small">—</span>}</td>
              <td className="small muted">{p.sources}</td>
              <td className="small muted">{fmt(p.last_seen_at, false)}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
    </>
  )
}
