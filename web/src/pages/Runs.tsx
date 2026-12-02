import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { ErrorBox, Status, fmt } from '../ui'

const usd = (n: number | null | undefined) => `$${(n ?? 0).toFixed(4)}`

export default function Runs() {
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs })
  const t = useQuery({ queryKey: ['telemetry'], queryFn: api.telemetry })
  const nav = useNavigate()
  const jobs = useQuery({ queryKey: ['jobs'], queryFn: api.jobs, refetchInterval: 5000 })
  const totalCost = (t.data?.by_model ?? []).reduce((s: number, r: any) => s + (r.cost_usd ?? 0), 0)
  const subEquiv = (runs.data ?? []).filter(r => r.runtime).reduce((s, r) => s + (r.usage_cost ?? 0), 0)
  return (
    <>
      <div className="pagehead"><div>
        <h1>Runs &amp; telemetry</h1>
        <div className="muted">Every agent run, with each model call, tool call and result logged in order. Nothing is edited after the fact.</div>
      </div></div>
      <ErrorBox error={runs.error ?? t.error} />
      <div className="kpis">
        <div className="panel kpi"><div className="v">{runs.data?.length ?? '—'}</div><div className="l">runs</div></div>
        <div className="panel kpi"><div className="v">{usd(totalCost)}</div><div className="l">API spend</div></div>
        <div className="panel kpi"><div className="v">≈{usd(subEquiv)}</div><div className="l">on subscriptions (list-price equivalent, not charged)</div></div>
        <div className="panel kpi"><div className="v">{t.data?.tool_denials ?? '—'}</div><div className="l">tool calls blocked by policy</div></div>
        <div className="panel kpi"><div className="v">{t.data?.runs_by_status?.failed ?? 0}</div><div className="l">failed runs</div></div>
      </div>
      {(jobs.data ?? []).length > 0 && (
        <section className="panel" style={{ marginBottom: 14 }}>
          <h2>Queue</h2>
          <p className="small muted">Run with <code>jh queue run --parallel 2</code> (add <code>--herdr</code> to watch workers in Herdr). At most 4 at once.</p>
          <table className="small"><thead><tr><th>#</th><th>Job</th><th>Role</th><th>Status</th><th>Run</th><th>Note</th></tr></thead>
            <tbody>{jobs.data!.map(j => (
              <tr key={j.id}><td className="muted">{j.id}</td><td>{j.agent}</td><td>{j.company} · {j.title}</td>
                <td><Status s={j.status === 'done' ? 'completed' : j.status} /></td>
                <td>{j.run_id ? <a onClick={() => nav(`/runs/${j.run_id}`)}>#{j.run_id}</a> : '—'}</td>
                <td className="muted">{j.error ?? ''}</td></tr>))}
            </tbody></table>
        </section>
      )}
      <div className="grid2">
        <section className="panel" style={{ padding: 0 }}>
          <table>
            <thead><tr><th>#</th><th>Agent</th><th>Role</th><th>Status</th><th>Events</th><th>Tokens in/out</th><th>Cost</th><th>Started</th></tr></thead>
            <tbody>{(runs.data ?? []).map(r => (
              <tr key={r.id} className="click" onClick={() => nav(`/runs/${r.id}`)}>
                <td className="muted">{r.id}</td><td>{r.agent ?? r.kind}</td><td className="small">{r.posting_title ?? '—'}</td>
                <td><Status s={r.status} /></td><td>{r.n_events}</td>
                <td className="small">{r.tokens_in.toLocaleString()} / {r.tokens_out.toLocaleString()}</td>
                <td className="small">{r.runtime ? <span title="subscription run: list-price equivalent, not a charge">≈{usd(r.usage_cost)} <span className="muted">{r.runtime === 'claude_code' ? 'Claude Code' : 'Codex'}</span></span> : usd(r.cost_usd)}</td><td className="small muted">{fmt(r.started_at)}</td>
              </tr>))}
            </tbody>
          </table>
          {runs.data?.length === 0 && <p className="muted" style={{ padding: 14 }}>No runs yet. Try <code>jh run research &lt;posting_id&gt;</code>.</p>}
        </section>
        <div className="stack">
          <section className="panel">
            <h2>Spend by model and agent</h2>
            <table><thead><tr><th>Model</th><th>Agent</th><th>Calls</th><th>Avg latency</th><th>Cost</th></tr></thead>
              <tbody>{(t.data?.by_model ?? []).map((r: any, i: number) => (
                <tr key={i}><td className="mono">{r.model}</td><td className="small">{r.agent}</td><td>{r.calls}</td><td className="small">{r.avg_latency_ms != null ? `${r.avg_latency_ms} ms` : '—'}</td><td>{r.runtime ? <span className="muted" title="subscription calls are not charged per call">{r.runtime === 'claude_code' ? 'Claude Code' : 'Codex'} plan</span> : usd(r.cost_usd)}</td></tr>))}
              </tbody></table>
          </section>
          <section className="panel">
            <h2>Model roles</h2>
            <p className="small muted">Which model each agent role uses. Change with <code>jh model set &lt;role&gt; &lt;provider&gt; &lt;model&gt;</code>; no code change needed.</p>
            <table><tbody>{(t.data?.model_roles ?? []).map((r: any) => (
              <tr key={r.role}><td>{r.role}</td><td className="small">{r.provider}</td><td className="mono">{r.model}</td></tr>))}
            </tbody></table>
          </section>
          <section className="panel">
            <h2>Source health</h2>
            <table><thead><tr><th>Source</th><th>Postings</th><th>Open</th><th>Last seen</th></tr></thead>
              <tbody>{(t.data?.sources ?? []).map((s: any) => (
                <tr key={s.source}><td>{s.source}</td><td>{s.postings}</td><td>{s.open_sightings}</td><td className="small muted">{fmt(s.last_seen)}</td></tr>))}
              </tbody></table>
          </section>
        </div>
      </div>
    </>
  )
}
