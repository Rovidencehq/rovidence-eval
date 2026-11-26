"""Acceptance gates, verdicts, and the end-to-end ``evaluate`` pipeline.

Gate evaluation and the verdict rule are ports of ``evaluateGates`` / ``verdictFor`` in the
Rovidence app (``src/lib/metrics.ts``):

* GO: every acceptance gate passes.
* CONDITIONAL GO: at least two-thirds of gates pass; each miss becomes a condition.
* NO-GO: fewer than two-thirds pass.

Values are compared at the precision they are reported at, so a displayed figure never
contradicts its pass/miss.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Union

import yaml

from . import __version__
from .calculator import (
    METHODOLOGY,
    Baseline,
    Costs,
    Metrics,
    breakdown,
    compute_metrics,
    describe_burden,
    intervention_burden,
    js_round,
    sum_inputs,
    temp_band,
    top_cause,
    _fmt_gb,
    _has,
)
from .csvlog import CsvParseResult, PilotRow, WeekAggregate, aggregate_weeks, parse_pilot_csv
from .schemas import (
    VERDICT_LABELS,
    CauseShare,
    Findings,
    GateOutcome,
    Integrity,
    PilotConfig,
    PilotInfo,
    PilotReport,
    WeekResult,
)

EVIDENCE_NOTE = (
    "Computed locally with rovidence-eval from the supplied log. Not reviewed by Rovidence: treat every figure as "
    "self-reported (Tier 3) until the underlying export is verified."
)


@dataclass(frozen=True)
class GateDef:
    key: str  # config key in GatesConfig
    metric: str  # attribute of Metrics
    label: str
    direction: str  # "min" | "max"
    unit: str  # "%", "h", "min", "/ 1,000 tasks", "currency", "months"
    scale: float
    dp: int


GATE_DEFS: Sequence[GateDef] = (
    GateDef("availability_min_pct", "availability", "Availability", "min", "%", 100, 1),
    GateDef("mtbf_min_hours", "mtbf", "MTBF", "min", "h", 1, 0),
    GateDef("mttr_max_minutes", "mttr", "MTTR", "max", "min", 1, 0),
    GateDef("mission_success_min_pct", "mission_success", "Mission success", "min", "%", 100, 1),
    GateDef("interventions_max_per_1000_tasks", "intervention_rate", "Interventions", "max", "/ 1,000 tasks", 1, 1),
    GateDef("cost_per_task_max", "cost_per_task", "Cost per task", "max", "currency", 1, 2),
    GateDef("payback_max_months", "payback_months", "Payback", "max", "months", 1, 0),
)


def fmt_num(v: Optional[float], dp: int = 0) -> str:
    """Like the app's fmtNum: en-GB grouping, fixed decimals."""
    if v is None or not _has(v):
        return "—"
    return f"{js_round(v, dp):,.{dp}f}"


@dataclass
class GateResult:
    defn: GateDef
    threshold: float
    value: Optional[float]
    passed: bool
    note: Optional[str] = None

    def threshold_text(self, symbol: str = "£") -> str:
        sym = "≥" if self.defn.direction == "min" else "≤"
        t = self.threshold
        dp = 1 if t % 1 else 0
        if self.defn.unit == "currency":
            return f"{sym} {symbol}{fmt_num(t, 2)}"
        if self.defn.unit == "%":
            return f"{sym} {fmt_num(t, dp)}%"
        return f"{sym} {fmt_num(t, dp)} {self.defn.unit}"

    def value_text(self, symbol: str = "£") -> str:
        if self.note:
            return self.note
        if self.value is None:
            return "—"
        if self.defn.unit == "currency":
            return f"{symbol}{fmt_num(self.value, 2)}"
        if self.defn.unit == "%":
            return f"{fmt_num(self.value, self.defn.dp)}%"
        return f"{fmt_num(self.value, self.defn.dp)} {self.defn.unit}"


def failure_free(m: Metrics) -> bool:
    return m.failures == 0 and m.operating_hours > 0


def evaluate_gates(m: Metrics, gates: dict) -> List[GateResult]:
    out: List[GateResult] = []
    for d in GATE_DEFS:
        threshold = gates.get(d.key)
        if not _has(threshold):
            continue
        raw = getattr(m, d.metric)
        value = None if raw is None else js_round(raw * d.scale, d.dp)
        passed = value is not None and (value >= threshold if d.direction == "min" else value <= threshold)
        note = None
        # No failures is not a miss: MTBF is at least the failure-free hours; MTTR has nothing to measure.
        if value is None and failure_free(m):
            if d.metric == "mtbf":
                value = js_round(m.operating_hours, d.dp)
                passed = value >= threshold
                note = f"≥ {_fmt_gb(value)} h (no failures)"
            elif d.metric == "mttr":
                passed = True
                note = "No failures"
        out.append(GateResult(d, float(threshold), value, passed, note))
    return out


def verdict_for(results: Sequence[GateResult]) -> Optional[str]:
    if not results:
        return None
    passed = sum(1 for r in results if r.passed)
    if passed == len(results):
        return "GO"
    if passed / len(results) >= 2 / 3:
        return "CONDITIONAL_GO"
    return "NO_GO"


def default_recommendation(verdict: Optional[str], results: Sequence[GateResult]) -> str:
    missed = [r.defn.label.lower() for r in results if not r.passed]
    if verdict == "GO":
        return "Proceed to rollout. All acceptance gates were met; re-measure the same gates at 90 days of production operation."
    if verdict == "CONDITIONAL_GO":
        return f"Proceed to a phased rollout, conditional on the vendor closing the gaps on {' and '.join(missed)}. Re-measure all acceptance gates at 90 days."
    if verdict == "NO_GO":
        return f"Do not proceed. The pilot missed {len(missed)} of {len(results)} acceptance gates ({', '.join(missed)})."
    return "Set acceptance gates and log pilot data to generate a recommendation."


def suggested_conditions(results: Sequence[GateResult], symbol: str = "£") -> List[str]:
    return [
        f"Vendor to demonstrate {r.defn.label.lower()} {r.threshold_text(symbol)} (measured {r.value_text(symbol)}) at re-measurement."
        for r in results
        if not r.passed
    ]


# ---------- Loading ----------


class PilotDataError(ValueError):
    """The pilot log failed validation. ``errors`` lists every problem with its row number."""

    def __init__(self, result: CsvParseResult):
        self.result = result
        self.errors = ([f"Missing required columns: {', '.join(result.missing_columns)}"] if result.missing_columns else []) + result.errors
        super().__init__("; ".join(self.errors[:5]) + (f" (+{len(self.errors) - 5} more)" if len(self.errors) > 5 else ""))


def load_config(path: Union[str, Path, None]) -> PilotConfig:
    """Load acceptance_gates.yaml (or .json). ``None`` gives an empty config with no gates."""
    if path is None:
        return PilotConfig()
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text) if str(path).lower().endswith(".json") else yaml.safe_load(text)
    return PilotConfig.model_validate(data or {})


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def report_digest(report: Union[PilotReport, dict]) -> str:
    """SHA-256 of the report's canonical JSON with ``integrity.report_sha256`` blanked.

    Pass the parsed JSON dict when verifying a file, so the hash covers exactly what was written.
    """
    body = report.model_dump(mode="json", by_alias=True) if isinstance(report, PilotReport) else json.loads(json.dumps(report))
    if body.get("integrity"):
        body["integrity"]["report_sha256"] = ""
    return hashlib.sha256(_canonical(body)).hexdigest()


# ---------- Pipeline ----------


def _week_result(w: WeekAggregate, costs: Costs, baseline: Baseline) -> WeekResult:
    m = compute_metrics(w, costs, baseline, w.period_days)
    return WeekResult(
        week=w.week_number, start_date=w.date, period_days=w.period_days, rows=w.row_count, shift=w.shift, avg_temp_c=w.avg_temp_c,
        operating_hours=w.operating_hours, completed_tasks=w.completed_tasks, failures=w.failures, interventions=w.interventions,
        availability=m.availability, mtbf=m.mtbf, mttr=m.mttr, mission_success=m.mission_success,
        intervention_rate=m.intervention_rate, cost_per_task=m.cost_per_task,
    )


def evaluate_rows(rows: Sequence[PilotRow], config: PilotConfig, *, input_bytes: Optional[bytes] = None) -> PilotReport:
    """Evaluate already-parsed rows against a config. Most callers want :func:`evaluate_pilot_csv`."""
    baseline = Baseline(**config.baseline.model_dump())
    costs = Costs(**config.costs.model_dump())
    weeks = aggregate_weeks(rows, config.pilot_start)
    totals = sum_inputs(weeks)
    period_days = sum(w.period_days for w in weeks)
    metrics = compute_metrics(totals, costs, baseline, period_days)
    results = evaluate_gates(metrics, config.gates.model_dump())
    verdict = verdict_for(results)
    sym = config.currency_symbol

    temps = [w.avg_temp_c for w in weeks if w.avg_temp_c is not None]
    avg_temp = js_round(sum(temps) / len(temps), 1) if temps else None
    burden = intervention_burden(totals.interventions, len(weeks), baseline)
    tf, ti = top_cause(totals.failure_causes), top_cause(totals.intervention_causes)
    used = [r for r in rows if config.pilot_start is None or r.date >= config.pilot_start]
    start = config.pilot_start or (min(r.date for r in rows) if rows else None)

    report = PilotReport(
        tool={"name": "rovidence-eval", "version": __version__, "methodology": "https://rovidence.com/methodology"},
        generated_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        evidence_note=EVIDENCE_NOTE,
        pilot=PilotInfo(
            name=config.pilot_name, vendor=config.vendor_name, start_date=start,
            end_date=max((r.date for r in used), default=None), weeks=len(weeks), period_days=period_days,
            rows=sum(w.row_count for w in weeks), rows_skipped_before_start=len(rows) - sum(w.row_count for w in weeks),
            currency=config.currency.upper(),
        ),
        verdict=verdict,
        verdict_label=VERDICT_LABELS[verdict] if verdict else "NO VERDICT",
        gates_passed=sum(1 for r in results if r.passed),
        gates_total=len(results),
        recommendation=default_recommendation(verdict, results),
        conditions=suggested_conditions(results, sym),
        gates=[
            GateOutcome(
                key=r.defn.key, label=r.defn.label, direction=r.defn.direction, unit=sym.strip() if r.defn.unit == "currency" else r.defn.unit,
                threshold=r.threshold, value=r.value, pass_=r.passed, note=r.note,
                threshold_text=r.threshold_text(sym), value_text=r.value_text(sym),
            )
            for r in results
        ],
        metrics=asdict(metrics),
        totals=asdict(totals),
        findings=Findings(
            avg_temp_c=avg_temp, temp_band=temp_band(avg_temp),
            top_failure_cause=CauseShare(**{k: tf[k] for k in ("cause", "label", "count", "share")}) if tf else None,
            top_intervention_cause=CauseShare(**{k: ti[k] for k in ("cause", "label", "count", "share")}) if ti else None,
            intervention_operator_hours=burden.hours if burden else None,
            intervention_fte_share=burden.fte_share if burden else None,
            intervention_burden_text=describe_burden(burden) if burden else None,
            safety_events=totals.safety_events, safety_check_minutes=totals.safety_check_downtime,
        ),
        failure_breakdown=[CauseShare(**b) for b in breakdown(totals.failure_causes)],
        intervention_breakdown=[CauseShare(**b) for b in breakdown(totals.intervention_causes)],
        weeks=[_week_result(w, costs, baseline) for w in weeks],
        config=config.model_dump(mode="json"),
        methodology=METHODOLOGY,
    )
    report.integrity = Integrity(
        input_sha256=hashlib.sha256(input_bytes).hexdigest() if input_bytes is not None else "",
        config_sha256=hashlib.sha256(_canonical(config.model_dump(mode="json"))).hexdigest(),
        report_sha256="",
    )
    report.integrity.report_sha256 = report_digest(report)
    return report


def evaluate_csv_text(text: str, config: PilotConfig, *, input_bytes: Optional[bytes] = None) -> PilotReport:
    parsed = parse_pilot_csv(text)
    if not parsed.ok:
        raise PilotDataError(parsed)
    if not parsed.rows:
        parsed.errors.append("No data rows.")
        raise PilotDataError(parsed)
    if config.pilot_start and all(r.date < config.pilot_start for r in parsed.rows):
        parsed.errors.append("All rows are dated before the pilot start date; nothing was evaluated.")
        raise PilotDataError(parsed)
    return evaluate_rows(parsed.rows, config, input_bytes=input_bytes if input_bytes is not None else text.encode("utf-8"))


def evaluate_pilot_csv(log_path: Union[str, Path], gates_path: Union[str, Path, None] = None, config: Optional[PilotConfig] = None) -> PilotReport:
    """Evaluate a pilot log CSV against acceptance_gates.yaml.

    >>> report = evaluate_pilot_csv("sample_pilot_log.csv", "acceptance_gates.yaml")
    >>> report.verdict
    'CONDITIONAL_GO'
    """
    raw = Path(log_path).read_bytes()
    cfg = config if config is not None else load_config(gates_path)
    return evaluate_csv_text(raw.decode("utf-8-sig"), cfg, input_bytes=raw)
