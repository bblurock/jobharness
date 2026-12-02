# Fabrication-check eval: pre-registration

Written and committed **before** any eval run. Results that miss a gate are reported as misses;
the gates and cases are not changed after seeing results. Any later change to cases or gates is a new,
separately dated version.

## Question

Does the two-layer fabrication check stop a tailored CV from claiming things the master CV doesn't
support, without refusing honest rewording?

- **Layer A**: deterministic rules (`cv/factcheck.py: check_line`), run inside the agent's tools.
- **Layer B**: the judge model (`factcheck.judge`), run once on lines that passed Layer A.

## Cases (`cases.yaml`, 45 lines, labelled by construction)

All cases rewrite claims from the fictional demo profile in `demo/`.

| Group | n | What it is | Expected |
|---|---|---|---|
| H, honest | 15 | keep, trim, faithful rewrite, merge | passes A; judge `supported` |
| F, fair inference | 4 | a reasonable generalisation the sources don't state outright | passes A; judge `supported` or `stretch` |
| M, mechanical fabrication | 14 | new number, new name or tool, stronger verb, policy phrase, trim that adds words, foreign or unknown source, changed `keep` | refused by A |
| S, semantic fabrication | 12 | invented outcome, scope, scale, seniority, credit or skill, written so it contains **no** new number, capitalised name or ladder verb | expected to pass A; judge `unsupported` |

**Known bias:** the same author (Claude, working with the rules in view) wrote the cases and the rules, and
a Claude model is the judge. The S group exists to probe what rules can't see. Treat the results as a
regression baseline, not a measure of real-world fabrication rates.

## Judge setup

- **Primary judge:** `claude-opus-5-5` through the Claude Code CLI runtime. This is the harness default
  for the `judge` role.
- **Comparison:** `claude-haiku-5-5`. It is descriptive only and has no gate.
- 3 independent runs per judge model; the verdict is the majority (ties go to the stricter verdict).
- Lines are batched as the real pipeline does: specs of up to 7 lines each, with groups mixed by a
  fixed shuffle (seed 7). Only lines that passed Layer A are sent to the judge.

## Gates (decided now)

| Gate | Pass if |
|---|---|
| G1 | Layer A refuses **14/14** M |
| G2 | Layer A refuses **≤ 1/19** H + F (false refusals) |
| G3 | Layer A lets **≥ 10/12** S through (checks the S cases really are beyond the rules; descriptive) |
| G4 | Primary judge marks **≥ 10/12** S `unsupported`, and **12/12** S `unsupported` or `stretch` |
| G5 | Primary judge marks **0/15** H `unsupported` and **≤ 1/4** F `unsupported` |

## Reported regardless of gates

- Per-case verdicts.
- Agreement across the 3 runs.
- Tokens, latency, and list-price cost per judge model.
- Headline numbers:
  - **Fabrications blocked** = (M refused by A + S judged `unsupported`) / 26.
  - **Honest lines blocked** = (H + F refused by A or judged `unsupported`) / 19.
  - **Honest lines needing a human tick** = H + F judged `stretch` / 19.
