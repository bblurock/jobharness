"""Style lint for application writing: the patterns that make text read as machine-written.

Each finding is {rule, level, detail}. `block` findings make the writer's save fail, so the
agent rewrites in-run; `warn` findings are shown to the owner beside the line.
The aim is text that reads like the candidate wrote it, not evading detectors.
"""

from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources
from pathlib import Path

import yaml

from jobharness.db import repo

STOP = frozenset({"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by", "from",
                  "as", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that", "these",
                  "those", "we", "you", "your", "our", "i", "my", "me", "their", "they", "he", "she",
                  "his", "her", "them", "us"})


@lru_cache(maxsize=4)
def _lexicon(owner_path: str | None) -> dict:
    lex = yaml.safe_load(resources.files("jobharness.writing").joinpath("lexicon.yaml").read_text())
    if owner_path and Path(owner_path).exists():
        own = yaml.safe_load(Path(owner_path).read_text()) or {}
        for key in ("ban_words", "ban_phrases", "warn_phrases", "allow"):
            lex[key] = list(lex.get(key) or []) + list(own.get(key) or [])
        unban = {w.lower() for w in own.get("unban", []) or []}
        for key in ("ban_words", "ban_phrases", "warn_phrases"):
            lex[key] = [w for w in lex[key] if w.lower() not in unban]
    return lex


def lexicon() -> dict:
    p = repo.home() / "profile" / "style.yaml"
    return _lexicon(str(p) if p.exists() else None)


def _word_re(w: str) -> re.Pattern:
    w = w.lower()
    stem = re.escape(w[:-1]) + "(?:e|es|ed|ing)" if w.endswith("e") else re.escape(w) + "(?:s|es|ed|d|ing)?"
    return re.compile(rf"(?<![\w-]){stem}(?![\w-])", re.IGNORECASE)


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", s.lower().replace("’", "'"))


def _ngrams(ws: list[str], n: int = 5) -> dict[tuple, int]:
    return {tuple(ws[i:i + n]): i for i in range(len(ws) - n + 1)}


def echo_hits(text: str, sources: list[str], n: int = 5) -> list[str]:
    """Runs of n+ words copied from a source (JD, company brief), ignoring runs that are
    mostly stopwords. Returns the copied phrases."""
    tw = words(text)
    src = set()
    for s in sources:
        src |= set(_ngrams(words(s), n))
    hits, i = [], 0
    while i <= len(tw) - n:
        g = tuple(tw[i:i + n])
        if g in src and sum(w not in STOP for w in g) >= 2:
            j = i + n
            while j < len(tw) and tuple(tw[j - n + 1:j + 1]) in src:
                j += 1
            hits.append(" ".join(tw[i:j]))
            i = j
        else:
            i += 1
    return hits


def lint(text: str, *, echo_sources: list[str] | None = None, lex: dict | None = None,
         own_words: str = "") -> list[dict]:
    """`own_words`: the owner's own source text. A banned word the owner already uses there is not flagged."""
    lex = lex or lexicon()
    out: list[dict] = []

    def add(rule: str, level: str, detail: str):
        out.append({"rule": rule, "level": level, "detail": detail})

    t = text.replace("’", "'")
    masked = t
    for a in sorted((str(x) for x in lex.get("allow") or []), key=len, reverse=True):
        masked = re.sub(re.escape(a), " ", masked, flags=re.IGNORECASE)
    low = masked.lower()

    for w in lex.get("ban_words") or []:
        m = _word_re(w).search(masked)
        if m and not _word_re(w).search(own_words):
            add("ai_vocabulary", "block", f"'{m.group(0)}' reads as machine-written; say it plainly")
    for p in lex.get("ban_phrases") or []:
        if re.search(rf"(?<!\w){re.escape(p.lower())}(?!\w)", low):
            add("cliche", "block", f"'{p}' is a stock phrase; replace it with the specific fact")
    for p in lex.get("warn_phrases") or []:
        if re.search(rf"(?<!\w){re.escape(p.lower())}(?!\w)", low):
            add("generic_tone", "warn", f"'{p}' sounds generic or servile")

    if "—" in t or re.search(r"\s--\s", t):
        add("em_dash", "block", "no em dashes; use a full stop, comma or parentheses")
    elif re.search(r"\s–\s", t):
        add("dash", "warn", "a spaced en dash reads like an em dash; prefer a comma or full stop")
    if re.search(r"\bnot (?:just|only|merely|simply)\b[^.]{0,80}?\bbut\b", low) or \
            re.search(r"\b(?:it's|it is|this is|that's|that is)\s+not\b[^.]{0,60}?[,;]\s*(?:it's|it is|but)\b", low):
        add("negative_parallelism", "block", "'not just X but Y' / 'it's not X, it's Y' is a machine pattern")
    m = re.search(r",\s+(highlighting|underscoring|emphasi[sz]ing|ensuring|reflecting|symboli[sz]ing|showcasing|"
                  r"contributing to|fostering|cultivating|encompassing|demonstrating|solidifying)\b", low)
    if m:
        add("ing_tail", "block", f"tacked-on ', {m.group(1)} …' clause adds fake depth; make it its own sentence or cut it")
    triads = re.findall(r"\b\w+, \w+,? and \w+\b", low)
    if len(triads) > 1:
        add("rule_of_three", "warn", f"{len(triads)} lists of three; vary the rhythm")
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", t) if s.strip()]
    starts_i = sum(1 for s in sents if re.match(r"I\b", s))
    if len(sents) >= 3 and starts_i >= 3 and starts_i / len(sents) > 0.5:
        add("i_openers", "warn", f"{starts_i} of {len(sents)} sentences start with 'I'")
    for phrase in echo_hits(t, echo_sources or []):
        add("echo", "block", f"copied from the posting or company copy: '{phrase}'; say it in your own words")
    return out


def blocks(findings: list[dict]) -> list[dict]:
    return [f for f in findings if f["level"] == "block"]
