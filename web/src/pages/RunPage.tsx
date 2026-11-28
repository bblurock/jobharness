import { useParams, Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, type RunEvent } from '../api'
import { Chip, ErrorBox, Status, fmt } from '../ui'

const TONE: Record<string, string> = { model: 'info', tool_call: '', tool_result: 'ok', tool_denied: 'bad', error: 'bad', approval: 'warn' }

export default function RunPage() {
  const id = Number(useParams().id)
  const q = useQuery({ queryKey: ['run', id], queryFn: () => api.run(id), refetchInterval: d => d.state.data?.run.status === 'running' ? 2000 : false })
  if (q.error) return <ErrorBox error={q.error} />
  if (!q.data) return <p className="muted">Loading…</p>
  const { run, events } = q.data
  return (
    <>
      <div className="pagehead"><div>
        <div className="muted">{run.kind}{run.posting_id ? <> · <Link to={`/roles/${run.posting_id}`}>role #{run.posting_id}</Link></> : null}</div>
        <h1>Run #{run.id} · {run.agent}</h1>
        <Status s={run.status} /> <span className="small muted">{fmt(run.started_at)} → {fmt(run.ended_at)}</span>
        {run.error && <div className="err" style={{ marginTop: 8 }}>{run.error}</div>}
      </div></div>
      <div className="grid2">
        <section className="panel">
          <h2>Timeline</h2>
          {events.map(e => <EventRow key={e.id} e={e} />)}
        </section>
        <div className="stack">
          <section className="panel small">
            <h2>Budget and usage</h2>
            <table>
              <thead><tr><th></th><th>Used</th><th>Limit</th></tr></thead>
              <tbody>
                <tr><td className="muted">steps</td><td>{run.usage.steps ?? 0}</td><td>{run.budget.max_steps}</td></tr>
                <tr><td className="muted">tokens</td><td>{((run.usage.tokens_in ?? 0) + (run.usage.tokens_out ?? 0)).toLocaleString()}</td><td>{run.budget.max_tokens?.toLocaleString()}</td></tr>
                <tr><td className="muted">cost</td><td>{run.usage.cost_unknown ? 'unknown (no price for this model)' : `$${(run.usage.cost_usd ?? 0).toFixed(4)}`}</td><td>${run.budget.max_cost_usd}</td></tr>
              </tbody>
            </table>
          </section>
          <section className="panel small">
            <h2>Checkpoint</h2>
            <pre className="mono" style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{JSON.stringify(run.checkpoint, null, 2).slice(0, 2000)}</pre>
          </section>
        </div>
      </div>
    </>
  )
}

function EventRow({ e }: { e: RunEvent }) {
  const p = e.payload as any
  const summary = e.type === 'tool_call' ? `${p?.name}(${JSON.stringify(p?.input ?? {}).slice(0, 120)})`
    : e.type === 'tool_denied' ? `${p?.name}: ${p?.reason}`
    : e.type === 'model' ? `${e.model} · ${e.tokens_in ?? 0} in / ${e.tokens_out ?? 0} out · ${e.latency_ms ?? 0} ms${e.cost_usd ? ` · $${e.cost_usd.toFixed(4)}` : ''}`
    : ''
  return (
    <details className="event">
      <summary><span className="muted small">#{e.seq}</span> <Chip tone={TONE[e.type]}>{e.type}</Chip> <span className="small">{summary}</span></summary>
      <pre>{typeof p === 'string' ? p : JSON.stringify(p, null, 2)}</pre>
    </details>
  )
}
