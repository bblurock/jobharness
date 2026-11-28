import type { ReactNode } from 'react'

export const STAGE_TONE: Record<string, string> = {
  shortlisted: '', tailoring: 'info', applied: 'info', screening: 'warn', interviewing: 'warn',
  offer: 'ok', rejected: 'bad', withdrawn: '', ghosted: '',
}
export const STATUS_TONE: Record<string, string> = {
  draft: '', approved: 'ok', submitted: 'info', superseded: '', proposed: 'warn', final: 'ok', rejected: 'bad',
  open: 'ok', missing: 'warn', closed: '', completed: 'ok', running: 'info', failed: 'bad', paused: 'warn',
  queued: '', cancelled: '',
}

export const Chip = ({ children, tone = '' }: { children: ReactNode; tone?: string }) =>
  <span className={`chip ${tone}`}>{children}</span>

export const Stage = ({ s }: { s: string }) => <Chip tone={STAGE_TONE[s]}>{s}</Chip>
export const Status = ({ s }: { s: string }) => <Chip tone={STATUS_TONE[s]}>{s}</Chip>

// Timestamps are stored in UTC; show them in the viewer's local zone.
export function fmt(ts: string | null | undefined, withTime = true) {
  if (!ts) return '—'
  const d = new Date(ts)
  return withTime
    ? d.toLocaleString(undefined, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
}

export const bytes = (n: number) => n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : n > 1e3 ? `${(n / 1e3).toFixed(0)} KB` : `${n} B`

export const ErrorBox = ({ error }: { error: unknown }) =>
  error ? <div className="err">{error instanceof Error ? error.message : String(error)}</div> : null

/** Line-level LCS diff, good enough for JD versions (a few hundred lines). */
export function lineDiff(a: string, b: string): { t: 'same' | 'add' | 'del'; s: string }[] {
  const x = a.split('\n'), y = b.split('\n')
  const n = x.length, m = y.length
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1))
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
  const out: { t: 'same' | 'add' | 'del'; s: string }[] = []
  let i = 0, j = 0
  while (i < n && j < m) {
    if (x[i] === y[j]) { out.push({ t: 'same', s: x[i] }); i++; j++ }
    else if (L[i + 1][j] >= L[i][j + 1]) out.push({ t: 'del', s: x[i++] })
    else out.push({ t: 'add', s: y[j++] })
  }
  while (i < n) out.push({ t: 'del', s: x[i++] })
  while (j < m) out.push({ t: 'add', s: y[j++] })
  return out
}
