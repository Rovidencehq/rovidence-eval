"""Parity with rovidence.com: every expected value here was produced by the app's own TypeScript
(src/lib/metrics.ts and src/lib/pilot.ts) via tools/gen_vectors.mts. Floats must match exactly."""

from datetime import date

import pytest

from rovidence_eval.calculator import Baseline, Costs, PilotInputs, compute_metrics, describe_burden, intervention_burden, js_round
from rovidence_eval.csvlog import aggregate_weeks, parse_pilot_csv
from rovidence_eval.evaluator import GATE_DEFS, evaluate_gates, verdict_for

from .conftest import snake

GATE_KEYS = {
    "availabilityMin": "availability_min_pct",
    "mtbfMin": "mtbf_min_hours",
    "mttrMax": "mttr_max_minutes",
    "missionSuccessMin": "mission_success_min_pct",
    "interventionsMax": "interventions_max_per_1000_tasks",
    "costPerTaskMax": "cost_per_task_max",
    "paybackMax": "payback_max_months",
}


def _inputs(d):
    return PilotInputs(**{snake(k): v for k, v in d.items()})


def test_rounding_matches_javascript(vectors):
    for c in vectors["roundCases"]:
        assert js_round(c["v"], c["dp"]) == c["out"], c


def test_metrics_gates_and_verdicts_match(vectors):
    assert len(vectors["metricCases"]) >= 100
    for i, c in enumerate(vectors["metricCases"]):
        costs = Costs(**{snake(k): v for k, v in c["costs"].items()})
        baseline = Baseline(**{snake(k): v for k, v in c["baseline"].items()})
        m = compute_metrics(_inputs(c["inputs"]), costs, baseline, c["periodDays"])
        exp = c["expected"]["metrics"]
        for k, v in exp.items():
            got = getattr(m, snake(k))
            if k == "lostHours":
                got = {"downtime": got["downtime"], "charging": got["charging"], "safetyChecks": got["safety_checks"]}
            assert got == v, (i, k, got, v)
        gates = {GATE_KEYS[k]: v for k, v in c["gates"].items()}
        results = evaluate_gates(m, gates)
        got_gates = [{"key": r.defn.key, "value": r.value, "pass": r.passed, "note": r.note} for r in results]
        want = [{**g, "key": GATE_KEYS[g["key"]]} for g in c["expected"]["gates"]]
        assert got_gates == want, i
        assert verdict_for(results) == c["expected"]["verdict"], i
        b = c["expected"]["burden"]
        if b:
            got_b = intervention_burden(c["inputs"]["interventions"], b["weeks"], baseline)
            assert describe_burden(got_b) == b["text"], i
            assert got_b.fte_share == b["fteShare"], i


@pytest.mark.parametrize("idx", range(16))
def test_csv_parsing_and_weeks_match(vectors, idx):
    c = vectors["csvCases"][idx]
    exp = c["expected"]
    parsed = parse_pilot_csv(c["csv"])
    assert parsed.missing_columns == exp["missingColumns"], c["name"]
    # The app can repeat a message for one cell; the package reports it once.
    assert parsed.errors == list(dict.fromkeys(exp["errors"])), c["name"]
    assert len(parsed.rows) == exp["rowCount"], c["name"]
    if exp["errors"] or exp["missingColumns"]:
        return
    start = date.fromisoformat(c["pilotStart"]) if c["pilotStart"] else None
    weeks = aggregate_weeks(parsed.rows, start)
    assert len(weeks) == len(exp["weeks"]), c["name"]
    for w, e in zip(weeks, exp["weeks"]):
        for k, v in e.items():
            got = getattr(w, snake(k))
            if k == "date":
                got = got.isoformat()
            assert got == v, (c["name"], w.week_number, k, got, v)


def test_gate_defs_cover_every_app_gate():
    assert [g.key for g in GATE_DEFS] == list(dict.fromkeys(GATE_KEYS.values()))
