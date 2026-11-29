"""Render the cover letter (LaTeX, all model text escaped) and the form answers (markdown).

Greeting and sign-off are fixed by code, so the model can't add a servile opener or
closer. The header comes from the owner's private seed.yaml `letter_header`:
    letter_header: {name: ..., contact: "City · email · site", font: "EB Garamond"}
"""

from __future__ import annotations

from datetime import date

from jobharness.cv.latex import escape
from jobharness.writing.spec import WritingSpec

TEMPLATE = r"""\documentclass[11pt]{article}
\usepackage[a4paper,top=22mm,bottom=20mm,left=24mm,right=24mm]{geometry}
%FONT%
\usepackage[hidelinks]{hyperref}
\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{9pt}
\linespread{1.08}
\begin{document}
{\Large %NAME%}\\[2pt]
{\small %CONTACT%}

\vspace{10pt}
%DATE%

%RECIPIENT%

%GREETING%

%BODY%

Best regards,\\[4pt]
%NAME%
\end{document}
"""


def render_letter(spec: WritingSpec, *, header: dict, company: str, role_title: str,
                  today: date | None = None) -> str:
    font = header.get("font")
    font_tex = (r"\usepackage{fontspec}" + "\n" + rf"\setmainfont{{{font}}}[Numbers=Lining]") if font else ""
    body = "\n\n".join(escape(p.text.strip()) for p in spec.letter.paragraphs)
    d = (today or date.today()).strftime("%-d %B %Y")
    repl = {"%FONT%": font_tex, "%NAME%": escape(header.get("name", "")), "%CONTACT%": escape(header.get("contact", "")),
            "%DATE%": escape(d), "%RECIPIENT%": escape(f"{company} · {role_title}"),
            "%GREETING%": escape(f"Dear {company} hiring team,"), "%BODY%": body}
    out = TEMPLATE
    for k, v in repl.items():
        out = out.replace(k, v)
    return out


def render_answers(spec: WritingSpec, form: dict | None) -> str:
    labels = {f["id"]: f["label"] for f in (form or {}).get("fields", [])}
    out = []
    for a in spec.answers:
        out += [f"## {labels.get(a.field_id, a.field_id)}", ""]
        out += [p.text.strip() + "\n" for p in a.paragraphs]
    return "\n".join(out).strip() + "\n"
