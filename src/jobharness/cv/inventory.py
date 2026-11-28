"""Claim inventory: the master CV and the facts file, split into numbered source claims.

Claim IDs:
  m:headline.<track>   m:profile.<track>          header tagline / profile paragraph per track
  m:<entry>.<n>        m:<entry>.sub / .org       experience bullets and entry sub-lines
  m:<entry>.body                                  paragraph entries (projects, earlier roles)
  m:skills.<n>                                    skills items
  f:<section>.<n>                                 bullets in the facts file

Facts bullets that say something must NOT be claimed ("do not claim", "overstates", ...)
are not usable as sources; they become `forbidden_notes` shown to the agent and the judge.
Hard rules live in a claims-policy YAML ({id, pattern, reason}) and are checked by regex.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from jobharness.cv.latex import args, detex, slugify, strip_comments

NOTE_MARKERS = re.compile(r"do not claim|don't claim|must not|never claim|overstates|correction needed|"
                          r"not be claimed|\bnot\b[^.]{0,40}\bclaim", re.IGNORECASE)


@dataclass
class Claim:
    id: str
    text: str                       # plain text
    kind: str                       # headline | profile | bullet | sub | org | body | skill | fact
    latex: str = ""                 # original LaTeX (master claims only)
    entry: str | None = None
    track: str | None = None
    span: tuple[int, int] | None = None   # content span in the master text


@dataclass
class Entry:
    slug: str
    section: str
    title: str
    header: str                     # dates, title and place, plain text
    block_span: tuple[int, int]
    itemize_span: tuple[int, int] | None = None
    bullets: list[str] = field(default_factory=list)


@dataclass
class Rule:
    id: str
    pattern: re.Pattern
    reason: str


@dataclass
class Inventory:
    master_text: str
    claims: dict[str, Claim] = field(default_factory=dict)
    entries: dict[str, Entry] = field(default_factory=dict)
    projects: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    skills_span: tuple[int, int] | None = None
    tracks: list[str] = field(default_factory=list)
    forbidden_notes: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)

    def add(self, c: Claim) -> None:
        if c.id in self.claims:
            raise ValueError(f"duplicate claim id {c.id}")
        self.claims[c.id] = c

    def source_text(self, ids: list[str]) -> str:
        return " ".join(self.claims[i].text for i in ids if i in self.claims)

    def render_for_model(self, track: str) -> str:
        """The inventory as the tailoring agent sees it."""
        out = [f"# Claim inventory (track: {track})", "",
               "Every line you write must cite claim IDs from this list. Quote IDs exactly.", ""]
        out.append("## Header and profile")
        for cid, c in self.claims.items():
            if c.kind in ("headline", "profile"):
                mark = " (this track)" if c.track == track else ""
                out.append(f"- {cid}{mark}: {c.text}")
        for e in self.entries.values():
            if e.section != "experience":
                continue
            out += ["", f"## Experience entry `{e.slug}` — {e.header}"]
            for cid, c in self.claims.items():
                if c.entry == e.slug:
                    out.append(f"- {cid}: {c.text}")
        out += ["", "## Projects (reorder or drop only; pass slugs in projects_order)"]
        for slug in self.projects:
            out.append(f"- {slug}: {self.claims[f'm:{slug}.body'].text}"
                       if f"m:{slug}.body" in self.claims else f"- {slug}")
        out += ["", "## Skills (reorder or drop only; pass claim IDs in skills)"]
        out += [f"- {cid}: {self.claims[cid].text}" for cid in self.skills]
        facts = [c for c in self.claims.values() if c.kind == "fact"]
        if facts:
            out += ["", "## Confirmed facts (usable as sources)"]
            out += [f"- {c.id}: {c.text}" for c in facts]
        if self.forbidden_notes:
            out += ["", "## Do NOT claim (from the facts file)"]
            out += [f"- {n}" for n in self.forbidden_notes]
        if self.rules:
            out += ["", "## Hard rules (checked by code; a matching line is refused)"]
            out += [f"- {r.id}: {r.reason}" for r in self.rules]
        return "\n".join(out)


def _entry_slug(title: str, taken: set[str]) -> str:
    parts = [p.strip() for p in title.split(",")]
    name = parts[-1] if len(parts) > 1 and any(ch.isupper() for ch in parts[-1]) else parts[0]
    slug = slugify(name) or "entry"
    base, n = slug, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    taken.add(slug)
    return slug


def _items(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Spans of each \\item's content between start and end."""
    marks = [m.end() for m in re.finditer(r"\\item\b", text[start:end])]
    spans = []
    for k, m in enumerate(marks):
        nxt = marks[k + 1] - len("\\item") if k + 1 < len(marks) else end - start
        spans.append((start + m, start + nxt))
    return spans


def _strip_span(text: str, a: int, b: int) -> tuple[int, int]:
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def parse_master(text: str) -> Inventory:
    inv = Inventory(master_text=text)
    body = text.index("\\begin{document}")
    end_doc = text.index("\\end{document}")
    secs = [(m.start(), m) for m in re.finditer(r"\\cvsection\{([^}]*)\}", text) if m.start() > body]
    bounds = [(m.group(1).strip().lower(), m.end(), secs[k + 1][0] if k + 1 < len(secs) else end_doc)
              for k, (_, m) in enumerate(secs)]
    header_end = secs[0][0] if secs else end_doc

    def track_blocks(a: int, b: int):
        for m in re.finditer(r"\\track\{", text[a:b]):
            (tname, tcontent), _ = args(text, a + m.start() + len("\\track"), 2)
            yield text[tname[0]:tname[1]], tcontent

    for track, span in track_blocks(body, header_end):
        inv.add(Claim(f"m:headline.{track}", detex(text[span[0]:span[1]]), "headline",
                      text[span[0]:span[1]], track=track, span=span))
        inv.tracks.append(track)

    taken: set[str] = set()
    for name, a, b in bounds:
        if name == "profile":
            for track, span in track_blocks(a, b):
                inv.add(Claim(f"m:profile.{track}", detex(text[span[0]:span[1]]), "profile",
                              text[span[0]:span[1]], track=track, span=span))
            continue
        if name == "skills":
            ib, ie = text.index("\\begin{itemize}", a), text.index("\\end{itemize}", a)
            inv.skills_span = (ib, ie + len("\\end{itemize}"))
            for n, (sa, sb) in enumerate(_items(text, ib + len("\\begin{itemize}"), ie), 1):
                sa, sb = _strip_span(text, sa, sb)
                cid = f"m:skills.{n}"
                inv.add(Claim(cid, detex(text[sa:sb]), "skill", text[sa:sb], span=(sa, sb)))
                inv.skills.append(cid)
            continue
        starts = [a + m.start() for m in re.finditer(r"\\entry(?=\s*\{)", text[a:b])]
        for k, es in enumerate(starts):
            ee = starts[k + 1] if k + 1 < len(starts) else b
            (d, t, p), after = args(text, es + len("\\entry"), 3)
            title = detex(text[t[0]:t[1]])
            slug = _entry_slug(title, taken)
            header = " · ".join(x for x in (detex(text[d[0]:d[1]]), title, detex(text[p[0]:p[1]])) if x)
            entry = Entry(slug, name, title, header, (es, ee))
            rest = text[after:ee]
            for macro, kind in (("\\sub", "sub"), ("\\org", "org")):
                i = rest.find(macro + "{")
                if i >= 0:
                    (s,), _ = args(text, after + i + len(macro), 1)
                    inv.add(Claim(f"m:{slug}.{kind}", detex(text[s[0]:s[1]]), kind, text[s[0]:s[1]], slug, span=s))
            ib = rest.find("\\begin{itemize}")
            if ib >= 0:
                ib += after
                ie = text.index("\\end{itemize}", ib)
                entry.itemize_span = (ib, ie + len("\\end{itemize}"))
                for n, (sa, sb) in enumerate(_items(text, ib + len("\\begin{itemize}"), ie), 1):
                    sa, sb = _strip_span(text, sa, sb)
                    cid = f"m:{slug}.{n}"
                    inv.add(Claim(cid, detex(text[sa:sb]), "bullet", text[sa:sb], slug, span=(sa, sb)))
                    entry.bullets.append(cid)
            else:
                plain = re.sub(r"\\(sub|org)\{[^}]*\}", "", strip_comments(rest)).strip()
                if plain:
                    inv.add(Claim(f"m:{slug}.body", detex(plain), "body", plain, slug))
            if name == "projects":
                inv.projects.append(slug)
            inv.entries[slug] = entry
    return inv


def _md_plain(s: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    return re.sub(r"\s+", " ", s.replace("**", "").replace("`", "")).strip()


def parse_facts(inv: Inventory, md: str) -> None:
    section, n = None, 0
    for line in md.splitlines():
        if line.startswith("## "):
            section = slugify(" ".join(line[3:].split()[:3])) or "facts"
            n = 0
            continue
        m = re.match(r"\s*[-*] (.+)", line)
        if not (m and section):
            continue
        text = _md_plain(m.group(1))
        if NOTE_MARKERS.search(text):
            inv.forbidden_notes.append(text)
            continue
        n += 1
        inv.add(Claim(f"f:{section}.{n}", text, "fact"))


def parse_policy(inv: Inventory, raw: str) -> None:
    for r in (yaml.safe_load(raw) or {}).get("rules", []):
        inv.rules.append(Rule(r["id"], re.compile(r["pattern"], re.IGNORECASE), r["reason"]))


def load(master: Path, facts: Path | None = None, policy: Path | None = None) -> Inventory:
    inv = parse_master(master.read_text())
    if facts and facts.exists():
        parse_facts(inv, facts.read_text())
    if policy and policy.exists():
        parse_policy(inv, policy.read_text())
    return inv
