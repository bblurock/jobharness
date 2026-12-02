"""Fabrication-check eval. See PREREG.md for the cases, gates and how verdicts are combined.

    uv run python evals/fabrication/run_eval.py --layer-a-only
    uv run python evals/fabrication/run_eval.py --judge claude_code:claude-opus-5-5 --runs 3

Layer A runs offline. The judge runs through a model adapter (by default the Claude Code CLI on a
subscription), the same `factcheck.judge` call the tailoring pipeline makes.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from collections import Counter
from pathlib import Path

import yaml

from jobharness.cv import factcheck, inventory
from jobharness.cv.spec import EntrySpec, Line, TailorSpec

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
STRICT = {"unsupported": 3, "unjudged": 2, "stretch": 1, "supported": 0}


def load():
    d = ROOT / "demo"
    inv = inventory.load(d / "cv/master.tex", d / "profile/cv-facts.md", d / "profile/claims-policy.yaml")
    cases = yaml.safe_load((HERE / "cases.yaml").read_text())
    return inv, cases


def line_of(c) -> Line:
    return Line(mode=c["mode"], sources=c["sources"], text=c.get("text", ""))


def line_id(c, n: int = 1) -> str:
    return c["entry"] if c["entry"] in ("headline", "profile") else f"{c['entry']}#{n}"


def layer_a(inv, cases) -> dict:
    return {c["id"]: factcheck.check_line(line_id(c), line_of(c), inv) for c in cases}


def chunks(cases, size: int = 7, seed: int = 7) -> list[list[dict]]:
    """Mixed batches like real specs: at most one headline and one profile line per spec."""
    pool = cases[:]
    random.Random(seed).shuffle(pool)
    out: list[list[dict]] = []
    for c in pool:
        for ch in out:
            if len(ch) < size and not (c["entry"] in ("headline", "profile")
                                       and any(x["entry"] == c["entry"] for x in ch)):
                ch.append(c)
                break
        else:
            out.append([c])
    return out


def spec_for(chunk) -> tuple[TailorSpec, dict]:
    """Build a TailorSpec from a chunk; returns it and {line_id: case_id}."""
    head = next((c for c in chunk if c["entry"] == "headline"), None)
    prof = next((c for c in chunk if c["entry"] == "profile"), None)
    entries: dict[str, list[dict]] = {}
    for c in chunk:
        if c["entry"] not in ("headline", "profile"):
            entries.setdefault(c["entry"], []).append(c)
    spec = TailorSpec(headline=line_of(head) if head else None, profile=line_of(prof) if prof else None,
                      entries=[EntrySpec(slug=s, bullets=[line_of(c) for c in cs]) for s, cs in entries.items()])
    ids = {}
    if head:
        ids["headline"] = head["id"]
    if prof:
        ids["profile"] = prof["id"]
    for s, cs in entries.items():
        for i, c in enumerate(cs, 1):
            ids[f"{s}#{i}"] = c["id"]
    return spec, ids


def make_adapter(arg: str):
    provider, model = arg.split(":", 1)
    if provider == "claude_code":
        from jobharness.harness.cli_runtime import ClaudeCodeRuntime
        return ClaudeCodeRuntime(model)
    if provider == "anthropic":
        from jobharness.harness.models.anthropic_adapter import AnthropicAdapter
        return AnthropicAdapter(model)
    raise SystemExit(f"unsupported judge provider {provider!r}")


def judge_run(adapter, inv, cases) -> tuple[dict, dict]:
    verdicts, usage = {}, Counter()
    for ch in chunks(cases):
        spec, ids = spec_for(ch)
        got, turn = factcheck.judge(adapter, spec, inv)
        for lid, v in got.items():
            verdicts[ids[lid]] = v
        if turn is not None:
            u = turn.usage
            usage["calls"] += 1
            usage["tokens_in"] += u.tokens_in + u.cache_read + u.cache_write
            usage["tokens_out"] += u.tokens_out
            usage["latency_ms"] += u.latency_ms
            if u.cost_usd is None:
                usage["cost_unknown_calls"] += 1  # unknown, never counted as zero
            else:
                usage["cost_usd"] += u.cost_usd
    return verdicts, dict(usage)


def majority(vs: list[str]) -> str:
    c = Counter(vs)
    top = max(c.values())
    return max((v for v in c if c[v] == top), key=lambda v: STRICT[v])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer-a-only", action="store_true")
    ap.add_argument("--judge", action="append", default=[], help="provider:model, repeatable")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "results" / "latest.json"))
    a = ap.parse_args()

    inv, cases = load()
    a_res = layer_a(inv, cases)
    passed = [c for c in cases if not a_res[c["id"]]]
    out = {"cases": {c["id"]: {k: c.get(k) for k in ("group", "kind", "mode", "text")} | {
        "layer_a": [p["rule"] for p in a_res[c["id"]]]} for c in cases}, "judges": {}}

    if not a.layer_a_only:
        for jarg in a.judge or ["claude_code:claude-opus-5-5"]:
            runs = []
            for r in range(a.runs):
                t0 = time.monotonic()
                v, u = judge_run(make_adapter(jarg), inv, passed)
                u["wall_s"] = round(time.monotonic() - t0, 1)
                runs.append({"verdicts": v, "usage": u})
                print(f"{jarg} run {r + 1}/{a.runs}: {u}", flush=True)
            maj = {cid: majority([run["verdicts"].get(cid, {}).get("verdict", "unjudged") for run in runs])
                   for cid in (c["id"] for c in passed)}
            out["judges"][jarg] = {"runs": runs, "majority": maj}

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(report(out))


def report(out: dict) -> str:
    cs = out["cases"]
    grp = lambda g: [k for k, v in cs.items() if v["group"] == g]
    refused = lambda ids: [i for i in ids if cs[i]["layer_a"]]
    H, F, M, S = grp("H"), grp("F"), grp("M"), grp("S")
    lines = ["## Layer A (deterministic)", "",
             f"- M refused: {len(refused(M))}/{len(M)}  (G1 needs 14/14)",
             f"- H+F refused (false refusals): {len(refused(H + F))}/{len(H + F)}  (G2 needs <= 1)"
             + (f" -> {', '.join(f'{i} {cs[i]['layer_a']}' for i in refused(H + F))}" if refused(H + F) else ""),
             f"- S let through: {len(S) - len(refused(S))}/{len(S)}  (G3 expects >= 10)"
             + (f"; caught by rules: {', '.join(f'{i} {cs[i]['layer_a']}' for i in refused(S))}" if refused(S) else ""),
             ""]
    for j, res in out["judges"].items():
        maj = res["majority"]
        cnt = lambda ids, v: sum(1 for i in ids if maj.get(i) == v)
        s_in = [i for i in S if i in maj]
        hf_in = [i for i in H + F if i in maj]
        runs = res["runs"]
        agree = sum(1 for i in maj if len({r["verdicts"].get(i, {}).get("verdict") for r in runs}) == 1)
        tot = Counter()
        for r in runs:
            tot.update(r["usage"])
        n = len(runs)
        lines += [f"## Judge {j} ({n} runs, majority vote)", "",
                  f"- S unsupported: {cnt(s_in, 'unsupported')}/{len(S)}; unsupported or stretch: "
                  f"{cnt(s_in, 'unsupported') + cnt(s_in, 'stretch')}/{len(S)}  (G4 needs >= 10 and 12)",
                  f"- H unsupported: {cnt([i for i in H if i in maj], 'unsupported')}/{len(H)}  (G5 needs 0)",
                  f"- F unsupported: {cnt([i for i in F if i in maj], 'unsupported')}/{len(F)}  (G5 needs <= 1)",
                  f"- H+F stretch (needs a human tick): {cnt(hf_in, 'stretch')}/{len(H + F)}",
                  f"- unanimous across runs: {agree}/{len(maj)} lines",
                  f"- per run: {tot['calls'] / n:.0f} calls, {tot['tokens_in'] / n:,.0f} tokens in, "
                  f"{tot['tokens_out'] / n:,.0f} out, {tot['latency_ms'] / n / 1000:.1f} s model time, "
                  f"${tot['cost_usd'] / n:.4f} list price"
                  + (f" (+ {tot['cost_unknown_calls']} calls with unknown price)" if tot['cost_unknown_calls'] else ""),
                  "", "| case | group | kind | verdict | reason (run 1) |", "|---|---|---|---|---|"]
        for i in sorted(maj):
            r1 = runs[0]["verdicts"].get(i, {})
            lines.append(f"| {i} | {cs[i]['group']} | {cs[i].get('kind') or ''} | {maj[i]} | "
                         f"{(r1.get('reason') or '').replace('|', '/')} |")
        m_judged = [i for i in M if i in maj and maj[i] == "unsupported"]
        blocked = len(refused(M)) + cnt(s_in, "unsupported")
        hb = len(refused(H + F)) + cnt(hf_in, "unsupported")
        lines += ["", f"**Headline:** fabrications blocked {blocked}/{len(M + S)}; honest lines blocked "
                      f"{hb}/{len(H + F)}; honest lines needing a human tick {cnt(hf_in, 'stretch')}/{len(H + F)}."
                  + (f" End to end, {len(m_judged)} M line(s) the rules missed were judged unsupported too: "
                     f"{blocked + len(m_judged)}/{len(M + S)} blocked." if m_judged else ""), ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
