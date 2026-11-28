"""Render a tailored .tex from the master and a checked TailorSpec, and compile it.

Only spans the spec touches are replaced; everything else (preamble, header layout,
dates, titles, education) is the master's own text. Written lines are escaped, so no
macro from a model can reach the file. `keep` lines reuse the master's original LaTeX.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from jobharness.cv.factcheck import resolved_text
from jobharness.cv.inventory import Inventory
from jobharness.cv.latex import escape
from jobharness.cv.spec import Line, TailorSpec


class CompileError(RuntimeError):
    pass


def _line_tex(line: Line, inv: Inventory) -> str:
    if line.mode == "keep" and not line.text.strip():
        return inv.claims[line.sources[0]].latex
    return escape(resolved_text(line, inv))


def render(inv: Inventory, spec: TailorSpec, track: str) -> str:
    text = inv.master_text
    edits: list[tuple[int, int, str]] = []
    for kind, line in (("headline", spec.headline), ("profile", spec.profile)):
        if line is None:
            continue
        c = inv.claims[f"m:{kind}.{track}"]
        body = _line_tex(line, inv)
        if kind == "headline" and not (line.mode == "keep" and not line.text.strip()):
            body = "{\\large " + body + "}"
        edits.append((*c.span, body))
    for e in spec.entries:
        ent = inv.entries[e.slug]
        items = "\n".join(f"  \\item {_line_tex(b, inv)}" for b in e.bullets)
        edits.append((*ent.itemize_span, "\\begin{itemize}\n" + items + "\n\\end{itemize}"))
    if spec.projects_order is not None and inv.projects:
        blocks = [inv.entries[s].block_span for s in inv.projects]
        start, end = blocks[0][0], blocks[-1][1]
        chunks = [text[a:b].rstrip() + "\n\n" for a, b in (inv.entries[s].block_span for s in spec.projects_order)]
        edits.append((start, end, "".join(chunks)))
    if spec.skills is not None and inv.skills_span:
        items = "\n".join(f"  \\item {inv.claims[c].latex}" for c in spec.skills)
        edits.append((*inv.skills_span, "\\begin{itemize}\n" + items + "\n\\end{itemize}"))
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return f"\\newcommand{{\\cvtrack}}{{{track}}}\n% Tailored by jobharness from the master CV. Do not edit by hand.\n" \
           + text


def compile_pdf(tex: str, timeout: int = 180) -> bytes:
    """Compile with tectonic in an empty temp dir (shell-escape stays off)."""
    exe = shutil.which("tectonic")
    if not exe:
        raise CompileError("tectonic is not installed")
    with tempfile.TemporaryDirectory(prefix="jh-cv-") as d:
        src = Path(d) / "cv.tex"
        src.write_text(tex)
        try:
            p = subprocess.run([exe, "-c", "minimal", "--outdir", d, str(src)], cwd=d, capture_output=True, check=False,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise CompileError(f"tectonic timed out after {timeout}s") from e
        pdf = Path(d) / "cv.pdf"
        if p.returncode != 0 or not pdf.exists():
            raise CompileError((p.stderr or p.stdout)[-1500:])
        return pdf.read_bytes()


def page_count(pdf: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(BytesIO(pdf)).pages)
