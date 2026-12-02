# Fabrication-check eval: results

Cases and gates: [PREREG.md](PREREG.md), committed before any run (6e568b3).
Raw output: `results/v1.json`, `results/v2.json`; full tables in `results/v1.md`, `results/v2.md`.

## Summary

| | v1 (as pre-registered) | v2 (after fixing what v1 found) |
|---|---|---|
| G1. Layer A refuses mechanical fabrications | **13/14, miss** | 14/14, pass |
| G2. Layer A wrongly refuses honest lines | **2/19, miss** | 0/19, pass |
| G3. Semantic fabrications get past the rules | 12/12, as designed | 12/12 |
| G4. Opus judge: semantic fabrications `unsupported` | 12/12, pass | 12/12, pass |
| G5. Opus judge: honest lines `unsupported` | **1/15, miss** | 0/15, pass |
| G4. Haiku judge: semantic fabrications `unsupported` | 12/12 | 12/12 |
| G5. Haiku judge: honest lines `unsupported` | 0/15 | 0/15 |
| End to end, fabrications blocked | 26/26 | 26/26 |
| End to end, honest lines blocked (Opus / Haiku) | 3/19 / 2/19 | **0/19 / 0/19** |
| Honest lines left for a human tick (Opus / Haiku) | 1/19 / 0/19 | 3/19 / 2/19 |

## What the eval found

The eval turned up four bugs in the harness; v1 counts as missed, as pre-registered.

1. **A judge on a Claude Code subscription had never worked.**
   - `--tools` takes a variadic list, so the prompt passed after `--tools ""` was read as a tool name.
   - The only test for this path was live and opt-in, so CI never ran it.
   - Fixed in b4dcd2b by sending the prompt on stdin, with an offline regression test.
2. **The rules wrongly refused "Temporal-based"** (H07) as a new name. A hyphenated compound is now allowed
   when its named parts are in the sources.
3. **The style rules wrongly refused "harnesses"** (H15) as machine-sounding, even though the owner's own
   headline uses it. A banned word the source already uses is no longer flagged.
4. **The demo policy missed "gates merges"** (M09): `gat(e|ed|ing)` has no `es`. The judge still caught it,
   so this line was blocked end to end even in v1.

Fixes 2–4 are in f1d86da, each with a regression test.

## Judge variance

Each judge ran three times; the verdict is the majority, with ties going to the stricter verdict.

- **H06**, an honest trim, got three different Opus verdicts in v1 (supported, stretch, unsupported), so the
  tie rule made it unsupported. The same line was supported in all three v2 runs.
- **H07**, the hyphenated line that v1's rules refused, reached the judge in v2. Opus marked it stretch every
  time. Haiku marked it stretch twice and unsupported once.

A single judge call is noisy on borderline lines. This is why `stretch` goes to a human instead of being
treated as a pass.

## Cost and speed (per run of all judged lines, v2)

| Judge | Calls | Tokens in / out | Model time | List price |
|---|---|---|---|---|
| claude-opus-5-5 | 6 | 10.7k / 2.3k | 44.6 s | $0.078 |
| claude-haiku-5-5 | 6 | 10.9k / 4.3k | 45.9 s | $0.0035 in run 1; runs 2–3 unknown¹ |

¹ Those runs used cached input, and the harness has no cache-read price for Haiku. Cost is shown as unknown,
not zero.

On these cases Haiku matched Opus on every gate for about 1/20 of the cost. The harness default for the
`judge` role is unchanged; switching is `jh model set judge <provider> claude-haiku-5-5`.

## Found after v2: conflicting sources get through

A real demo tailoring run, after the eval, produced a line that passed every check:

> Ran discovery calls with 12 companies and onboarded 4 pilot customers myself.

**The sources disagree.**
- The master CV says the pilot customers were onboarded "myself".
- The confirmed-facts file says the 4 pilot customers were "onboarded by Alex".

The agent merged the two into the stronger claim.

**What happened at each check.**
- Layer A passes it, because every number and name is in the sources.
- Both judges marked it `supported` in all 6 calls (Opus ×3, Haiku ×3). They even quoted "onboarded by Alex" in
  their reasons.

**Why it got through.** The judge checks that each part of a line appears in some source. It does not check
whether the sources contradict each other. None of the 45 cases covered conflicting sources.

**Next step.** Add a pre-registered group of conflicting-source cases first, then change the judge
instructions or the inventory (for example, a confirmed fact overrides the master line it contradicts) and
measure.

## Limits

- **Small, synthetic set.** There are 45 lines about one fictional candidate, labelled by construction.
- **Same author and model family.** The cases were written by the same author (Claude) who knew the rules,
  and both judges are Claude models. Read the results as a regression baseline, not as a rate of
  fabrication in real use.
- **Narrow coverage of real outputs.** In real tailoring runs, most lines are `keep` or `trim`. One of three
  demo runs needed no judge call at all.

## Reproduce

```bash
uv run python evals/fabrication/run_eval.py --layer-a-only           # offline, free
uv run python evals/fabrication/run_eval.py --judge claude_code:claude-haiku-5-5 --runs 3
```
