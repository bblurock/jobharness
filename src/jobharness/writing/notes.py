"""The owner's own research notes as citable sources (k:), searched rather than loaded.

Configured in the private seed.yaml:
    knowledge:
      - research/05-harness-practices.md            # a file (relative to JOBHARNESS_HOME, or absolute / ~)
      - {dir: ~/notes/briefs, glob: "*.md"}          # a folder of notes

Notes are split into paragraphs; `search()` ranks them with BM25 so an agent pulls the
few that matter. Returned paragraphs become claims (k:<file>.<n>) the agent may cite.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

from jobharness.cv.latex import slugify
from jobharness.db import repo

STOP = frozenset({"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by", "from",
                  "as", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these",
                  "those", "we", "you", "our", "their", "they", "he", "she", "his", "her", "them", "us",
                  "not", "no", "but", "if", "then", "than", "so"})


@dataclass
class Chunk:
    id: str
    text: str
    path: str
    heading: str


def tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9+#.-]*[a-z0-9+#]|[a-z0-9]", s.lower()) if w not in STOP]


def _paths(entries: list) -> list[Path]:
    out: list[Path] = []
    base = repo.home()
    for e in entries or []:
        if isinstance(e, str):
            p = Path(e).expanduser()
            out.append(p if p.is_absolute() else base / p)
        elif isinstance(e, dict) and e.get("dir"):
            d = Path(e["dir"]).expanduser()
            d = d if d.is_absolute() else base / d
            out += sorted(d.glob(e.get("glob", "*.md")))
    return [p for p in out if p.is_file()]


def _split(text: str) -> list[tuple[str, str]]:
    """(heading, paragraph) pairs; tables and lists stay with their paragraph."""
    heading, buf, out = "", [], []

    def flush():
        para = "\n".join(buf).strip()
        if len(para) >= 80:
            out.append((heading, para))
        buf.clear()

    for line in text.splitlines():
        if re.match(r"#{1,6}\s", line):
            flush()
            heading = line.lstrip("#").strip()
        elif not line.strip():
            flush()
        else:
            buf.append(line)
    flush()
    return out


class NoteIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self.by_id = {c.id: c for c in chunks}
        self.docs = [tokens(c.heading + " " + c.text) for c in chunks]
        self.avg = sum(map(len, self.docs)) / max(len(self.docs), 1)
        df: Counter = Counter()
        for d in self.docs:
            df.update(set(d))
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def search(self, query: str, k: int = 8) -> list[Chunk]:
        q = tokens(query)
        scored = []
        for i, d in enumerate(self.docs):
            tf = Counter(d)
            s = sum(self.idf.get(w, 0) * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / self.avg))
                    for w in q if w in tf)
            if s > 0:
                scored.append((s, i))
        return [self.chunks[i] for _, i in sorted(scored, reverse=True)[:k]]


def load(entries: list | None = None) -> NoteIndex:
    if entries is None:
        seed = repo.home() / "profile" / "seed.yaml"
        entries = list(((yaml.safe_load(seed.read_text()) or {}).get("knowledge") or []) if seed.exists() else [])
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for p in _paths(entries):
        stem = slugify(p.stem)[:40] or "note"
        while stem in seen:
            stem += "-x"
        seen.add(stem)
        for n, (heading, para) in enumerate(_split(p.read_text(errors="replace")), 1):
            chunks.append(Chunk(f"k:{stem}.{n}", para[:1600], str(p), heading))
    return NoteIndex(chunks)
