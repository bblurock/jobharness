import type { ReactNode } from 'react'

// A small Markdown renderer for briefs and prompts: headings, paragraphs, nested lists,
// tables, bold, italics, code, links and <sub>citation</sub> lines. It builds React elements
// and never injects HTML, because briefs quote untrusted text (JDs, web pages).

type Cites = Record<string, string>

export default function Markdown({ text, cites }: { text: string; cites?: Cites }) {
  return <div className="md">{blocks(text.replace(/\r\n?/g, '\n').split('\n'), cites)}</div>
}

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/

function blocks(lines: string[], cites?: Cites): ReactNode[] {
  const out: ReactNode[] = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) { i++; continue }
    const h = /^(#{1,6})\s+(.*)$/.exec(line)
    if (h) {
      const level = Math.min(h[1].length + 1, 6)
      const Tag = `h${level}` as 'h2'
      out.push(<Tag key={i}>{inline(h[2], cites)}</Tag>)
      i++
      continue
    }
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) { out.push(<hr key={i} />); i++; continue }
    if (/^\s*```/.test(line)) {
      const body: string[] = []
      i++
      while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++])
      i++
      out.push(<pre key={i}>{body.join('\n')}</pre>)
      continue
    }
    if (line.trim().startsWith('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const rows: string[][] = []
      const start = i
      while (i < lines.length && lines[i].trim().startsWith('|')) {
        if (!/^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i])) rows.push(cells(lines[i]))
        i++
      }
      const [head, ...body] = rows
      out.push(<table key={start}><thead><tr>{head.map((c, k) => <th key={k}>{inline(c, cites)}</th>)}</tr></thead>
        <tbody>{body.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{inline(c, cites)}</td>)}</tr>)}</tbody></table>)
      continue
    }
    if (LIST.test(line)) {
      const start = i
      const items: { indent: number; ordered: boolean; text: string }[] = []
      while (i < lines.length) {
        const m = LIST.exec(lines[i])
        if (m) {
          items.push({ indent: m[1].length, ordered: /\d/.test(m[2]), text: m[3] })
          i++
        } else if (lines[i].trim() && items.length && !/^#{1,6}\s/.test(lines[i])) {
          items[items.length - 1].text += '\n' + lines[i].trim()   // lazy continuation
          i++
        } else break
      }
      out.push(<List key={start} items={items} cites={cites} />)
      continue
    }
    const para: string[] = []
    const start = i
    while (i < lines.length && lines[i].trim() && !LIST.test(lines[i]) && !/^#{1,6}\s/.test(lines[i])
      && !/^\s*```/.test(lines[i])) para.push(lines[i++])
    out.push(<p key={start}>{inline(para.join('\n'), cites)}</p>)
  }
  return out
}

function cells(row: string): string[] {
  return row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim())
}

type Item = { indent: number; ordered: boolean; text: string }

function List({ items, cites }: { items: Item[]; cites?: Cites }) {
  // group into a tree by indentation
  type Node = Item & { children: Item[] }
  const base = Math.min(...items.map(t => t.indent))
  const top: Node[] = []
  for (const t of items) {
    if (t.indent > base && top.length) top[top.length - 1].children.push(t)
    else top.push({ ...t, children: [] })
  }
  const Tag = top[0]?.ordered ? 'ol' : 'ul'
  return <Tag>{top.map((t, k) => <li key={k}>{inline(t.text, cites)}{t.children.length > 0 && <List items={t.children} cites={cites} />}</li>)}</Tag>
}

// ---- inline ----
const TOKEN = /(<sub>[\s\S]*?<\/sub>|`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s)<]+|  \n|\n)/g

function inline(s: string, cites?: Cites): ReactNode[] {
  const out: ReactNode[] = []
  let last = 0
  let k = 0
  for (const m of s.matchAll(TOKEN)) {
    if (m.index! > last) out.push(s.slice(last, m.index))
    out.push(token(m[0], k++, cites))
    last = m.index! + m[0].length
  }
  if (last < s.length) out.push(s.slice(last))
  return out
}

function token(t: string, key: number, cites?: Cites): ReactNode {
  if (t.startsWith('<sub>')) return <Citations key={key} ids={t.slice(5, -6)} cites={cites} />
  if (t.startsWith('`')) return <code key={key}>{t.slice(1, -1)}</code>
  if (t.startsWith('**')) return <strong key={key}>{inline(t.slice(2, -2), cites)}</strong>
  if (t.startsWith('*')) return <em key={key}>{t.slice(1, -1)}</em>
  if (t.startsWith('[')) {
    const m = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(t)!
    return safeUrl(m[2]) ? <a key={key} href={m[2]} target="_blank" rel="noreferrer noopener">{m[1]}</a> : m[1]
  }
  if (t.startsWith('http')) return <a key={key} href={t} target="_blank" rel="noreferrer noopener">{t}</a>
  if (t === '  \n') return <br key={key} />
  return ' '
}

function safeUrl(u: string): boolean {
  return /^https?:\/\//i.test(u)
}

const KIND: Record<string, string> = { m: 'CV', f: 'fact', k: 'note', u: 'you', c: 'brief', j: 'JD', url: 'web' }

function Citations({ ids, cites }: { ids: string; cites?: Cites }) {
  const list = ids.split(',').map(s => s.trim()).filter(Boolean)
  return (
    <span className="cites">
      {list.map(id => {
        const [kind, rest = ''] = id.split(/:(.*)/s)
        const label = kind === 'url' ? rest.replace(/^https?:\/\/(www\.)?/, '').slice(0, 40) : shortId(rest, kind === 'k' ? '¶' : '#')
        return <span key={id} className="cite" title={cites?.[id] ? `${id}\n\n${cites[id]}` : id}>
          <b>{KIND[kind] ?? kind}</b> {label}</span>
      })}
    </span>
  )
}

// "2026-07-13-0900-daily-brief.21" -> "daily 2026-07-13 ¶21"
function shortId(rest: string, mark: string): string {
  const m = /^(\d{4}-\d{2}-\d{2})-\d{4}-(.+?)(?:-brief)?\.(\d+)$/.exec(rest)
  if (m) return `${m[2]} ${m[1]} ${mark}${m[3]}`
  const n = /^(.+)\.(\d+)$/.exec(rest)
  return n ? `${n[1]} ${mark}${n[2]}` : rest
}
