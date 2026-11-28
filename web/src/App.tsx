import { NavLink, Route, Routes } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import Board from './pages/Board'
import Role from './pages/Role'
import Artifacts from './pages/Artifacts'
import ArtifactPage from './pages/ArtifactPage'
import Postings from './pages/Postings'
import Runs from './pages/Runs'
import RunPage from './pages/RunPage'

export default function App() {
  const stats = useQuery({ queryKey: ['stats'], queryFn: api.stats })
  const s = stats.data
  const apps = s ? Object.values(s.applications as Record<string, number>).reduce((a, b) => a + b, 0) : undefined
  return (
    <div className="shell">
      <nav className="nav">
        <div className="brand">jobharness<span>search · screen · track</span></div>
        <NavLink to="/" end>Pipeline <span className="count">{apps ?? ''}</span></NavLink>
        <NavLink to="/postings">Postings <span className="count">{s?.postings_open ?? ''}</span></NavLink>
        <NavLink to="/artifacts">Files <span className="count">{s?.artifacts ?? ''}</span></NavLink>
        <NavLink to="/runs">Runs &amp; telemetry <span className="count">{s?.runs ?? ''}</span></NavLink>
        {s?.pending_proposals ? <p className="small" style={{ padding: '12px 8px' }}>
          <span className="chip warn">{s.pending_proposals} agent proposal{s.pending_proposals > 1 ? 's' : ''} to review</span>
        </p> : null}
      </nav>
      <main className="main">
        <Routes>
          <Route path="/" element={<Board />} />
          <Route path="/roles/:id" element={<Role />} />
          <Route path="/postings" element={<Postings />} />
          <Route path="/artifacts" element={<Artifacts />} />
          <Route path="/artifacts/:id" element={<ArtifactPage />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/runs/:id" element={<RunPage />} />
        </Routes>
      </main>
    </div>
  )
}
