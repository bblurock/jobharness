"""`jh` — command line for the harness. Every command here acts as the owner (a human actor)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer
from dotenv import load_dotenv

# .env next to the repo (git-ignored), then the current directory; real env vars win.
load_dotenv(Path(__file__).resolve().parents[2] / ".env")
load_dotenv()

from jobharness import decisions as dec
from jobharness.db import repo
from jobharness.harness import context as ctx
from jobharness.lifecycle import postings as pst
from jobharness.lifecycle import stages as stg
from jobharness.registry import artifacts as art
from jobharness.sources import importer

app = typer.Typer(no_args_is_help=True, help="Job-search agent harness.")
posting = typer.Typer(no_args_is_help=True, help="Postings (roles).")
artifact = typer.Typer(no_args_is_help=True, help="File registry.")
application = typer.Typer(no_args_is_help=True, help="Application lifecycle.")
app.add_typer(posting, name="posting")
app.add_typer(artifact, name="artifact")
app.add_typer(application, name="app")
runcmd = typer.Typer(no_args_is_help=True, help="Agent runs.")
model = typer.Typer(no_args_is_help=True, help="Model roles and prices.")
app.add_typer(runcmd, name="run")
app.add_typer(model, name="model")
cvcmd = typer.Typer(no_args_is_help=True, help="Tailored CVs: inventory, check, approve.")
app.add_typer(cvcmd, name="cv")
formcmd = typer.Typer(no_args_is_help=True, help="Application forms: which questions a role asks.")
app.add_typer(formcmd, name="form")
writecmd = typer.Typer(no_args_is_help=True, help="Cover letters and form answers: your angle, approve.")
app.add_typer(writecmd, name="write")
queuecmd = typer.Typer(no_args_is_help=True, help="Work queue: run agent jobs a few at a time.")
app.add_typer(queuecmd, name="queue")
jobcmd = typer.Typer(no_args_is_help=True, help="One queued job (used by the queue's workers).")
app.add_typer(jobcmd, name="job")

from jobharness.config import owner

ME = owner()


def _out(obj) -> None:
    typer.echo(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def _conn():
    return repo.connect()


@app.command()
def init():
    """Create data/jobs.db and data/blobs under JOBHARNESS_HOME."""
    path = repo.init()
    from jobharness.harness import models
    models.ensure_defaults(repo.connect())
    typer.echo(f"initialised {path}")


@app.command()
def seed():
    """Import the research JD corpus, shortlist, CV lineage, preferences and profile facts."""
    from jobharness import seed as s
    _out(s.run())


@app.command()
def serve(port: int = 8787, reload: bool = False):
    """Run the API (the dashboard dev server proxies to it)."""
    import uvicorn
    uvicorn.run("jobharness.api.app:app", host="127.0.0.1", port=port, reload=reload)


# ---------- postings ----------
@posting.command("add")
def posting_add(company: str, title: str, url: str | None = None, location: str | None = None,
                jd_file: Path | None = typer.Option(None, help="JD text file; '-' reads stdin")):
    """Add a posting by hand (JD from a file or stdin)."""
    jd = sys.stdin.read() if str(jd_file) == "-" else (jd_file.read_text() if jd_file else None)
    ats = importer.ats_from_url(url)
    city = "Singapore" if location and "singapore" in location.lower() else location
    key = pst.canonical_key(company=company, title=title, city=city, **(ats or {}))
    r = pst.upsert(_conn(), company=company, title=title, jd_text=jd, source="manual", url=url, canonical=key,
                   languages=importer.languages(title, jd or ""), role_family=importer.role_family(title),
                   location_city=city, country="SG" if city == "Singapore" else None, apply_url=url,
                   track=importer.track_for("SG" if city == "Singapore" else None,
                                            "remote" if location and "remote" in location.lower() else None))
    _out({"event": r["event"], "posting_id": r["posting"]["id"]})


@posting.command("import")
def posting_import(path: Path, source: str = typer.Option(..., help="e.g. linkedin")):
    """Import a JSON list of postings (e.g. written by the LinkedIn skill)."""
    res = importer.import_json(_conn(), path, source=source)
    _out({"new": sum(r["event"] == "new" for r in res), "updated": sum(r["event"] == "updated" for r in res),
          "seen": sum(r["event"] == "seen" for r in res)})


@posting.command("list")
def posting_list(status: str | None = None):
    for p in pst.list_(_conn(), status=status):
        typer.echo(f"{p['id']:>4}  {p['status']:<7} {p.get('stage') or '-':<12} {p['company']:<12} {p['title']}")


@app.command()
def context(posting_id: int, model_view: bool = typer.Option(False, "--model", help="show the prompt form")):
    """Show the role context pack (what the dashboard and agents see)."""
    pack = ctx.build(_conn(), posting_id)
    if model_view:
        typer.echo(ctx.render_for_model(pack))
    else:
        pack["jd"]["latest_text"] = (pack["jd"]["latest_text"] or "")[:400] + "…"
        _out(pack)


# ---------- artifacts ----------
@artifact.command("add")
def artifact_add(path: Path, kind: str, lineage: str | None = None, posting_id: int | None = None,
                 track: str | None = None, parent: int | None = None, note: str | None = None):
    """Register a file; with an existing --lineage it becomes the next version."""
    a = art.add_file(_conn(), path, kind=kind, lineage_key=lineage, posting_id=posting_id, track=track,
                     parent_id=parent, created_by=ME, meta={"note": note} if note else None)
    _out({k: a[k] for k in ("id", "kind", "lineage_key", "version", "parent_id", "sha256", "status")})


@artifact.command("list")
def artifact_list(kind: str | None = None, posting_id: int | None = None, latest: bool = True):
    for a in art.list_(_conn(), kind=kind, posting_id=posting_id, latest_only=latest):
        typer.echo(f"{a['id']:>4}  {a['kind']:<14} v{a['version']:<3} {a['status']:<10} {a['lineage_key']:<28} "
                   f"{a['title']}")


@artifact.command("show")
def artifact_show(artifact_id: int):
    c = _conn()
    a = art.get(c, artifact_id)
    _out({"artifact": a, "lineage": [(x["id"], x["lineage_key"], x["version"]) for x in art.lineage(c, artifact_id)],
          "versions": [(x["id"], x["version"], x["status"]) for x in art.versions(c, a["lineage_key"])]})


@artifact.command("status")
def artifact_status(artifact_id: int, status: str):
    _out(art.set_status(_conn(), artifact_id, status))


# ---------- applications ----------
@application.command("create")
def app_create(posting_id: int, note: str | None = None):
    _out(stg.create(_conn(), posting_id, actor=ME, note=note))


@application.command("attach")
def app_attach(application_id: int, cv: int | None = None, cover_letter: int | None = None):
    _out(stg.attach(_conn(), application_id, cv_artifact_id=cv, cover_letter_artifact_id=cover_letter))


@application.command("stage")
def app_stage(application_id: int, to: str, note: str | None = None, channel: str | None = None):
    """Move an application. `applied` needs an attached CV PDF and freezes it."""
    try:
        _out(stg.move(_conn(), application_id, to, actor=ME, note=note, channel=channel))
    except stg.StageError as e:
        typer.secho(str(e), fg="red")
        raise typer.Exit(1) from e


@application.command("next")
def app_next(application_id: int, action: str, due: str | None = None):
    _out(stg.set_next_action(_conn(), application_id, action, due))


# ---------- decisions ----------
@app.command()
def decide(subject_type: str, subject_id: int, decision: str, why: str | None = None):
    """Record a decision, e.g. `jh decide posting 12 skip --why "needs post-training"`."""
    _out(dec.record(_conn(), subject_type=subject_type, subject_id=subject_id, decision=decision,
                    rationale=why, decided_by=ME))


@app.command()
def confirm(decision_id: int, reject: bool = False, why: str | None = None):
    """Confirm (or --reject) an agent's proposed decision."""
    _out(dec.resolve(_conn(), decision_id, accept=not reject, decided_by=ME, rationale=why))


# ---------- agents ----------
@runcmd.command("research")
def run_research(posting_id: int, max_cost: float = 1.5):
    """Research the company behind a role and save a brief (draft artifact)."""
    from jobharness.agents import research
    from jobharness.harness.loop import Budget
    out = research.run(_conn(), posting_id, budget=Budget(max_steps=12, max_tokens=250_000, max_cost_usd=max_cost))
    _out(out.__dict__)


@runcmd.command("tailor")
def run_tailor(posting_id: int, track: str = "fde", max_cost: float = 2.0):
    """Draft a CV tailored to a role from one track. Every line is fact-checked; you approve."""
    from jobharness.agents import tailor
    from jobharness.harness.loop import Budget
    out, result = tailor.run(_conn(), posting_id, track=track,
                             budget=Budget(max_steps=10, max_tokens=300_000, max_cost_usd=max_cost))
    _out({**out.__dict__, "result": result})


@runcmd.command("resume")
def run_resume(run_id: int):
    """Resume a paused or failed run from its checkpoint."""
    conn = _conn()
    row = conn.execute("SELECT agent FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise typer.BadParameter(f"no run {run_id}")
    if row["agent"] == "angle_brief":
        raise typer.BadParameter("angle briefs aren't resumable; run `jh run angle <posting_id>` again")
    if row["agent"] == "write_application":
        from jobharness.agents import writer
        out, result = writer.resume(conn, run_id)
        _out({**out.__dict__, "result": result})
        return
    if row["agent"] == "tailor_cv":
        from jobharness.agents import tailor
        out, result = tailor.resume(conn, run_id)
        _out({**out.__dict__, "result": result})
        return
    from jobharness.agents import research
    _out(research.resume(conn, run_id).__dict__)


@cvcmd.command("inventory")
def cv_inventory(track: str = "fde"):
    """Show the claim inventory the tailoring agent sees."""
    from jobharness.agents import tailor
    inv, _ = tailor.load_inventory()
    typer.echo(inv.render_for_model(track))


@cvcmd.command("check")
def cv_check(spec_path: Path):
    """Run the deterministic fabrication check on a spec JSON file."""
    from jobharness.agents import tailor
    from jobharness.cv import factcheck
    from jobharness.cv.spec import TailorSpec
    inv, _ = tailor.load_inventory()
    probs = factcheck.check(TailorSpec.model_validate_json(spec_path.read_text()), inv)
    typer.echo(factcheck.summarize(probs))
    raise typer.Exit(1 if probs else 0)


@cvcmd.command("approve")
def cv_approve(artifact_id: int, ok_stretch: str = typer.Option("", help="comma-separated line IDs you accept")):
    """Approve a tailored CV (its .tex artifact) after reading its check report."""
    from jobharness.cv.approve import approve
    ids = [x.strip() for x in ok_stretch.split(",") if x.strip()]
    _out(approve(_conn(), artifact_id, actor=ME, ok_stretch=ids))


@model.command("list")
def model_list():
    from jobharness.harness import models
    c = _conn()
    models.ensure_defaults(c)
    for r in c.execute("SELECT * FROM model_roles ORDER BY role"):
        typer.echo(f"{r['role']:<12} {r['provider']:<11} {r['model']}")


@model.command("set")
def model_set(role: str, provider: str, model_id: str):
    """e.g. `jh model set screener openrouter qwen/qwen3-coder`"""
    from jobharness.harness import models
    _out(models.set_role(_conn(), role, provider, model_id))


@model.command("price")
def model_price(model_id: str, input_per_m: float, output_per_m: float, cache_read_per_m: float | None = None):
    """Set USD-per-1M-token prices for a model the harness has no list price for."""
    from jobharness.harness import models
    models.set_price(_conn(), model_id, input_per_m, output_per_m, cache_read_per_m)
    typer.echo("saved")




@runcmd.command("angle")
def run_angle(posting_id: int, max_cost: float = 2.5):
    """Brief yourself before writing your angle: what they want, the field in 2026, directions to take."""
    from jobharness.agents import angle
    from jobharness.harness.loop import Budget
    out, result = angle.run(_conn(), posting_id, budget=Budget(max_steps=24, max_tokens=600_000,
                                                               max_cost_usd=max_cost))
    _out({**out.__dict__, "result": result})


@runcmd.command("write")
def run_write(posting_id: int, track: str = "fde", max_cost: float = 2.0):
    """Draft a cover letter and form answers for a role. Needs your angle and a company brief first."""
    from jobharness.agents import writer
    from jobharness.harness.loop import Budget
    out, result = writer.run(_conn(), posting_id, track=track,
                             budget=Budget(max_steps=10, max_tokens=300_000, max_cost_usd=max_cost))
    _out({**out.__dict__, "result": result})


@formcmd.command("fetch")
def form_fetch(posting_id: int):
    """Read the role's application form from Ashby or Greenhouse (read-only)."""
    from jobharness.sources import forms
    a = forms.fetch(_conn(), posting_id)
    _out({"artifact": a["id"], **a["meta"]})


@formcmd.command("add")
def form_add(posting_id: int, file: Path = typer.Option(..., help="text file, one question per line")):
    """Store pasted form questions when the form can't be fetched."""
    from jobharness.sources import forms
    a = forms.store(_conn(), posting_id, forms.from_text(file.read_text()))
    _out({"artifact": a["id"], **a["meta"]})


@formcmd.command("show")
def form_show(posting_id: int):
    from jobharness.sources import forms
    _out(forms.latest(_conn(), posting_id))


@writecmd.command("angle")
def write_angle(posting_id: int, why: str = typer.Option(...), problem: str = typer.Option(...),
                lead: str = typer.Option(...), avoid: str = ""):
    """Record your own answers for this role: the voice and reason the writer builds on."""
    from jobharness.writing import sources
    a = sources.save_intent(_conn(), posting_id, {"why": why, "problem": problem, "lead": lead, "avoid": avoid},
                            created_by=ME)
    _out({"artifact": a["id"], "version": a["version"]})


@writecmd.command("approve")
def write_approve(artifact_id: int, ok_stretch: str = typer.Option("", help="comma-separated line IDs you accept")):
    """Approve a cover letter (its .tex artifact) or a form-answer set after reading its checks."""
    from jobharness.cv.approve import approve
    ids = [x.strip() for x in ok_stretch.split(",") if x.strip()]
    _out(approve(_conn(), artifact_id, actor=ME, ok_stretch=ids))


@queuecmd.command("add")
def queue_add(agent: str, posting_id: int, track: str = "fde"):
    """Queue an agent job: research | tailor | write | angle."""
    from jobharness.harness import queue
    _out(queue.add(_conn(), agent, posting_id, {"track": track} if agent in ("tailor", "write") else {}))


@queuecmd.command("ls")
def queue_ls(status: str | None = None):
    from jobharness.harness import queue
    for j in queue.list_(_conn(), status):
        typer.echo(f"#{j['id']:<4} {j['status']:<8} {j['agent']:<8} {j['company']} — {j['title']}"
                   + (f"  run #{j['run_id']}" if j.get("run_id") else "") + (f"  [{j['error']}]" if j.get("error") else ""))


@queuecmd.command("run")
def queue_run(parallel: int = 2, herdr: bool = typer.Option(False, help="run each job in a Herdr terminal")):
    """Run queued jobs, at most --parallel at once (max 4); backs off on rate limits."""
    from jobharness.harness import queue
    done = queue.run_queue(_conn(), parallel=parallel, herdr=herdr, echo=typer.echo)
    typer.echo(f"{len(done)} job(s) finished")


@jobcmd.command("run")
def job_run(job_id: int):
    from jobharness.harness import queue
    _out(queue.run_job(_conn(), job_id))


@app.command("mcp-serve")
def mcp_serve(run: int):
    """Serve a run's tools over MCP (stdio). Started by a CLI runtime, not by hand."""
    from jobharness.harness import mcp_server
    mcp_server.serve(run)


if __name__ == "__main__":
    app()
