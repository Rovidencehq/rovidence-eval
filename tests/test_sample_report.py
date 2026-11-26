"""The bundled example is the seeded pilot behind https://rovidence.com/sample-report.
These are the figures that page shows (and the README of the web app documents)."""

from rovidence_eval import evaluate_pilot_csv

from .conftest import EXAMPLES, ROOT


def report():
    return evaluate_pilot_csv(EXAMPLES / "sample_pilot_log.csv", EXAMPLES / "acceptance_gates.yaml")


def test_reproduces_sample_report():
    r = report()
    assert r.verdict == "CONDITIONAL_GO"
    assert r.verdict_label == "CONDITIONAL GO"
    assert (r.gates_passed, r.gates_total) == (5, 7)
    got = {g.label: (g.value_text, g.pass_) for g in r.gates}
    assert got == {
        "Availability": ("91.2%", False),
        "MTBF": ("212 h", True),
        "MTTR": ("47 min", True),
        "Mission success": ("96.8%", True),
        "Interventions": ("14.3 / 1,000 tasks", False),
        "Cost per task": ("£0.14", True),
        "Payback": ("22 months", True),
    }
    # Exact floats from the app's TypeScript engine for this file.
    assert r.metrics["availability"] == 0.9119984567901235
    assert r.metrics["mtbf"] == 211.59183673469389
    assert r.metrics["cost_per_task"] == 0.13999315291324435
    assert r.metrics["payback_months"] == 22.01000310513542
    assert r.pilot.weeks == 12 and r.pilot.period_days == 84 and r.pilot.rows == 216


def test_findings_match_report_text():
    r = report()
    assert r.findings.top_failure_cause.cause == "thermal"
    assert round(r.findings.top_failure_cause.share * 100) == 38
    assert round(r.findings.top_intervention_cause.share * 100) == 61
    assert r.findings.avg_temp_c == 31.0
    assert r.findings.intervention_burden_text == (
        "At ~2 minutes per intervention, that's ~305 hours of operator time over 12 weeks — "
        "roughly 68% of a full-time role shifted onto your floor team."
    )
    assert r.conditions == [
        "Vendor to demonstrate availability ≥ 92% (measured 91.2%) at re-measurement.",
        "Vendor to demonstrate interventions ≤ 10 / 1,000 tasks (measured 14.3 / 1,000 tasks) at re-measurement.",
    ]


def test_packaged_examples_match_repo_examples():
    data = ROOT / "src" / "rovidence_eval" / "data"
    for name in ("sample_pilot_log.csv", "acceptance_gates.yaml"):
        assert (data / name).read_bytes() == (EXAMPLES / name).read_bytes(), name
