"""Layer A of the pre-registered fabrication eval (evals/fabrication) as a regression test.
Offline and free; the judge half runs by hand (see evals/fabrication/RESULTS.md)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "run_eval", Path(__file__).resolve().parents[1] / "evals" / "fabrication" / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)


def test_layer_a_meets_the_preregistered_gates():
    inv, cases = run_eval.load()
    res = run_eval.layer_a(inv, cases)
    refused = {c["id"] for c in cases if res[c["id"]]}
    by = lambda g: {c["id"] for c in cases if c["group"] == g}
    assert by("M") <= refused, f"G1: rules missed {sorted(by('M') - refused)}"
    assert not (by("H") | by("F")) & refused, f"G2: honest lines refused {sorted((by('H') | by('F')) & refused)}"
    assert len(by("S") - refused) >= 10, "G3: semantic cases should be beyond the rules"
