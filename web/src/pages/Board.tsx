import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Chip, ErrorBox, fmt } from '../ui'

export default function Board() {
  const q = useQuery({ queryKey: ['board'], queryFn: api.board })
  if (q.error) return <ErrorBox error={q.error} />
  if (!q.data) return <p className="muted">Loading…</p>
  const { stages, cards } = q.data
  const visible = stages.filter(s => !['withdrawn', 'ghosted'].includes(s) || cards.some(c => c.stage === s))
  return (
    <>
      <div className="pagehead">
        <div>
          <h1>Pipeline</h1>
          <div className="muted">Roles you're pursuing. Only you move a card to <b>applied</b>, with the exact CV you sent attached.</div>
        </div>
        <Link to="/postings">+ Shortlist from postings</Link>
      </div>
      <div className="board">
        {visible.map(stage => {
          const cs = cards.filter(c => c.stage === stage)
          return (
            <section className="col" key={stage}>
              <h2><span>{stage}</span><span>{cs.length}</span></h2>
              {cs.map(c => (
                <Link className="card" to={`/roles/${c.posting_id}`} key={c.id}>
                  <div className="co">{c.company}{c.location_city ? ` · ${c.location_city}` : ''}</div>
                  <div className="ti">{c.title}</div>
                  <div>
                    <Chip>{c.role_family}</Chip>
                    {c.languages_required.map(l => <Chip key={l} tone="info">{l}</Chip>)}
                    {c.posting_status !== 'open' && <Chip tone="warn">posting {c.posting_status}</Chip>}
                    {c.cv_artifact_id ? <Chip tone="ok">CV attached</Chip> : null}
                  </div>
                  {c.tailored && (() => { const [v, st] = c.tailored.split(':'); return <div className="small muted">tailored CV v{v} · {st === 'draft' ? 'awaiting your approval' : st}</div> })()}
                  {c.next_action && <div className="na">→ {c.next_action}{c.next_action_due ? ` · due ${fmt(c.next_action_due, false)}` : ''}</div>}
                </Link>
              ))}
            </section>
          )
        })}
      </div>
    </>
  )
}
