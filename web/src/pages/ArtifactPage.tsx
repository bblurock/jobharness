import { useParams, Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import { ErrorBox, Status, bytes, fmt } from '../ui'

export default function ArtifactPage() {
  const id = Number(useParams().id)
  const q = useQuery({ queryKey: ['artifact', id], queryFn: () => api.artifact(id) })
  const isPdf = q.data?.artifact.mime === 'application/pdf'
  const text = useQuery({ queryKey: ['artifact-text', id], queryFn: () => api.text(id), enabled: !!q.data && !isPdf })
  if (q.error) return <ErrorBox error={q.error} />
  if (!q.data) return <p className="muted">Loading…</p>
  const { artifact: a, lineage, versions, decisions } = q.data
  return (
    <>
      <div className="pagehead"><div>
        <div className="muted">{a.kind}{a.track ? ` · ${a.track} track` : ''}{a.posting_id ? <> · <Link to={`/roles/${a.posting_id}`}>role #{a.posting_id}</Link></> : null}</div>
        <h1>{a.title} <span className="muted">v{a.version}</span></h1>
        <Status s={a.status} />
        {a.status === 'submitted' && <span className="small muted"> This is the exact file you sent. It can't be changed or deleted.</span>}
      </div>
        <a href={api.contentUrl(a.id)} target="_blank" rel="noreferrer">Open file ↗</a>
      </div>
      <div className="grid2">
        <section className="panel">
          {isPdf ? <iframe className="pdf" src={api.contentUrl(a.id)} title={a.title} /> : <div className="jd mono">{text.data ?? 'Loading…'}</div>}
        </section>
        <div className="stack">
          <section className="panel small">
            <h2>Metadata</h2>
            <table><tbody>
              <tr><td className="muted">sha256</td><td className="mono">{a.sha256.slice(0, 16)}…</td></tr>
              <tr><td className="muted">size</td><td>{bytes(a.size_bytes)} · {a.mime}</td></tr>
              <tr><td className="muted">created</td><td>{fmt(a.created_at)} by {a.created_by}{a.run_id ? <> (<Link to={`/runs/${a.run_id}`}>run #{a.run_id}</Link>)</> : null}</td></tr>
              {a.source_path && <tr><td className="muted">source</td><td className="mono">{a.source_path.split('/').slice(-2).join('/')}</td></tr>}
              {Object.entries(a.meta).map(([k, v]) => <tr key={k}><td className="muted">{k}</td><td>{String(v)}</td></tr>)}
            </tbody></table>
          </section>
          <section className="panel">
            <h2>Derived from</h2>
            <ul className="timeline">{lineage.map(x => (
              <li key={x.id} className={x.id === a.id ? 'final' : ''}>
                <Link to={`/artifacts/${x.id}`}>{x.title}</Link> <span className="small muted">v{x.version} · {x.lineage_key}</span>
              </li>))}</ul>
          </section>
          <section className="panel">
            <h2>All versions</h2>
            <table><tbody>{versions.map(v => (
              <tr key={v.id}><td><Link to={`/artifacts/${v.id}`}>v{v.version}</Link></td><td><Status s={v.status} /></td>
                <td className="small muted">{fmt(v.created_at)}</td><td className="small">{String(v.meta.note ?? '')}</td></tr>))}
            </tbody></table>
          </section>
          {decisions.length > 0 && <section className="panel">
            <h2>Decisions</h2>
            {decisions.map(d => <div key={d.id} className="small"><b>{d.decision}</b> — {d.rationale} <span className="muted">({d.decided_by})</span></div>)}
          </section>}
        </div>
      </div>
    </>
  )
}
