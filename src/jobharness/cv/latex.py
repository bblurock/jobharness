"""Small LaTeX helpers: brace matching, LaTeX -> plain text, plain text -> escaped LaTeX."""

from __future__ import annotations

import re


def match_brace(s: str, i: int) -> int:
    """Index just past the group that opens at s[i] == '{'."""
    if s[i] != "{":
        raise ValueError(f"expected '{{' at {i}")
    depth, j = 0, i
    while j < len(s):
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    raise ValueError("unbalanced braces")


def args(s: str, i: int, n: int) -> tuple[list[tuple[int, int]], int]:
    """Spans (start, end) of the contents of n brace groups starting at or after i."""
    spans = []
    for _ in range(n):
        while s[i] in " \t\n":
            i += 1
        end = match_brace(s, i)
        spans.append((i + 1, end - 1))
        i = end
    return spans, i


def strip_comments(s: str) -> str:
    return re.sub(r"(?<!\\)%[^\n]*", "", s)


_UNWRAP = re.compile(r"\\(?:textit|textbf|emph|large|Large|LARGE|small|itshape|MakeUppercase)\b\s*")


def detex(s: str) -> str:
    """Readable plain text from a LaTeX fragment (good enough for claims and checks)."""
    s = strip_comments(s)
    s = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", s)
    s = s.replace("\\,·\\,", " · ").replace("\\,", " ").replace("\\ ", " ").replace("~", " ")
    s = re.sub(r"\\\\(\[[^\]]*\])?", " ", s)
    for a, b in (("\\%", "%"), ("\\&", "&"), ("\\$", "$"), ("\\#", "#"), ("\\_", "_"), ("---", "—"), ("--", "–")):
        s = s.replace(a, b)
    s = _UNWRAP.sub("", s)
    s = re.sub(r"\\color\{[^}]*\}", "", s)
    s = re.sub(r"\\[a-zA-Z]+\*?", "", s)
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", s).strip()


_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#",
        "%": r"\%", "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}


def escape(text: str) -> str:
    """Plain text -> LaTeX that renders literally. No macro survives this."""
    return "".join(_ESC.get(c, c) for c in text)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
