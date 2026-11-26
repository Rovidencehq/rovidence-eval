"""Deterministic KPI maths: a line-for-line port of rovidence.com's metric engine.

Every formula here matches ``src/lib/metrics.ts`` in the Rovidence app and the public
methodology page (https://rovidence.com/methodology), so a pilot evaluated with this
package gives the same numbers as the Rovidence scorecard and report.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

FAILURE_CAUSES = ("mechanical", "software", "connectivity", "thermal", "charging", "operator_override")
INTERVENTION_CAUSES = ("rescue", "exception_handling", "restock_support", "other")

CAUSE_LABELS: Dict[str, str] = {
    "mechanical": "Mechanical",
    "software": "Software",
    "connectivity": "Connectivity",
    "thermal": "Thermal faults",
    "charging": "Charging",
    "operator_override": "Operator override",
    "rescue": "Rescue (stuck / lost robot)",
    "exception_handling": "Exception handling (damaged / unreadable items)",
    "restock_support": "Restock support",
    "other": "Other",
}

DAYS_PER_MONTH = 30.4375
DEFAULT_MINUTES_PER_INTERVENTION = 2.0
DEFAULT_FTE_HOURS_PER_WEEK = 37.5

CauseCounts = Dict[str, float]


def js_round(value: float, dp: int = 0) -> float:
    """Round like JavaScript's ``Math.round(v * 10**dp) / 10**dp`` (halves go up, toward +infinity).

    Python's built-in ``round`` uses banker's rounding, which would make a gate pass here
    and miss on rovidence.com for values that sit exactly on a half.
    """
    f = 10 ** dp
    x = value * f
    floor = math.floor(x)
    return (floor + 1 if x - floor >= 0.5 else floor) / f


def _n(v: Optional[float]) -> float:
    return v if _has(v) else 0.0


def _has(v: Optional[float]) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


@dataclass
class PilotInputs:
    """Raw pilot inputs: one row, one week, or a sum of weeks. Fleet totals."""

    operating_hours: float = 0.0  # required (scheduled) robot operating hours
    assigned_tasks: float = 0.0
    completed_tasks: float = 0.0
    failures: float = 0.0
    failure_causes: CauseCounts = field(default_factory=dict)
    downtime_minutes: float = 0.0  # failure / stoppage downtime
    repair_minutes: float = 0.0
    interventions: float = 0.0
    intervention_causes: CauseCounts = field(default_factory=dict)
    charging_events: float = 0.0
    charging_minutes_lost: float = 0.0
    safety_events: float = 0.0
    safety_check_downtime: float = 0.0  # minutes
    support_labor_hours: float = 0.0


NUMERIC_FIELDS = (
    "operating_hours", "assigned_tasks", "completed_tasks", "failures", "downtime_minutes", "repair_minutes",
    "interventions", "charging_events", "charging_minutes_lost", "safety_events", "safety_check_downtime",
    "support_labor_hours",
)


@dataclass
class Baseline:
    manual_throughput_per_hour: Optional[float] = None  # tasks per labour hour, manual process
    error_rate_pct: Optional[float] = None
    labor_hours_per_shift: Optional[float] = None
    cycle_time_sec: Optional[float] = None
    minutes_per_intervention: Optional[float] = None  # operator time per intervention (default 2)
    fte_hours_per_week: Optional[float] = None  # hours in one full-time role (default 37.5)


@dataclass
class Costs:
    robot_monthly_cost: Optional[float] = None  # fleet lease / RaaS fee or capex amortisation, per month
    integration_cost: Optional[float] = None  # one-off
    integration_amort_months: Optional[float] = None
    maintenance_monthly: Optional[float] = None
    labor_rate: Optional[float] = None  # per hour, fully loaded
    total_investment: Optional[float] = None  # upfront, used for payback


@dataclass
class Metrics:
    period_days: float
    months: float
    operating_hours: float
    failures: float
    uptime_hours: float
    availability: Optional[float]  # 0–1
    mtbf: Optional[float]  # hours
    mttr: Optional[float]  # minutes
    mission_success: Optional[float]  # 0–1
    intervention_rate: Optional[float]  # per 1,000 completed tasks
    cost_per_task: Optional[float]
    payback_months: Optional[float]
    monthly_cost: Optional[float]
    monthly_baseline_labor_cost: Optional[float]
    monthly_benefit: Optional[float]
    support_labor_cost: Optional[float]
    lost_hours: Dict[str, float]


def add_causes(a: CauseCounts, b: CauseCounts) -> CauseCounts:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + _n(v)
    return out


def sum_inputs(rows: Iterable[PilotInputs]) -> PilotInputs:
    acc = PilotInputs()
    for r in rows:
        acc = PilotInputs(
            **{f: getattr(acc, f) + _n(getattr(r, f)) for f in NUMERIC_FIELDS},
            failure_causes=add_causes(acc.failure_causes, r.failure_causes or {}),
            intervention_causes=add_causes(acc.intervention_causes, r.intervention_causes or {}),
        )
    return acc


def compute_metrics(inp: PilotInputs, costs: Costs, baseline: Baseline, period_days: float) -> Metrics:
    """Compute Rovidence metrics for a period of ``period_days`` calendar days."""
    months = period_days / DAYS_PER_MONTH
    lost = {
        "downtime": _n(inp.downtime_minutes) / 60,
        "charging": _n(inp.charging_minutes_lost) / 60,
        "safety_checks": _n(inp.safety_check_downtime) / 60,
    }
    uptime = max(0.0, inp.operating_hours - lost["downtime"] - lost["charging"] - lost["safety_checks"])
    availability = uptime / inp.operating_hours if inp.operating_hours > 0 else None
    mtbf = inp.operating_hours / inp.failures if inp.failures > 0 else None
    mttr = inp.repair_minutes / inp.failures if inp.failures > 0 else None
    mission_success = inp.completed_tasks / inp.assigned_tasks if inp.assigned_tasks > 0 else None
    intervention_rate = inp.interventions / (inp.completed_tasks / 1000) if inp.completed_tasks > 0 else None

    costs_known = _has(costs.robot_monthly_cost) and _has(costs.labor_rate)
    support_labor_cost = inp.support_labor_hours * costs.labor_rate if _has(costs.labor_rate) else None
    monthly_cost: Optional[float] = None
    if costs_known and months > 0:
        integration_monthly = (
            costs.integration_cost / _n(costs.integration_amort_months)
            if _has(costs.integration_cost) and _n(costs.integration_amort_months) > 0
            else 0.0
        )
        monthly_cost = (
            _n(costs.robot_monthly_cost) + integration_monthly + _n(costs.maintenance_monthly) + _n(support_labor_cost) / months
        )
    cost_per_task = (monthly_cost * months) / inp.completed_tasks if monthly_cost is not None and inp.completed_tasks > 0 else None

    monthly_baseline: Optional[float] = None
    monthly_benefit: Optional[float] = None
    payback: Optional[float] = None
    if monthly_cost is not None and _n(baseline.manual_throughput_per_hour) > 0 and _has(costs.labor_rate) and months > 0:
        manual_hours = inp.completed_tasks / _n(baseline.manual_throughput_per_hour)
        monthly_baseline = (manual_hours * costs.labor_rate) / months
        monthly_benefit = monthly_baseline - monthly_cost
        if _has(costs.total_investment) and monthly_benefit > 0:
            payback = costs.total_investment / monthly_benefit

    return Metrics(
        period_days=period_days,
        months=months,
        operating_hours=inp.operating_hours,
        failures=inp.failures,
        uptime_hours=uptime,
        availability=availability,
        mtbf=mtbf,
        mttr=mttr,
        mission_success=mission_success,
        intervention_rate=intervention_rate,
        cost_per_task=cost_per_task,
        payback_months=payback,
        monthly_cost=monthly_cost,
        monthly_baseline_labor_cost=monthly_baseline,
        monthly_benefit=monthly_benefit,
        support_labor_cost=support_labor_cost,
        lost_hours=lost,
    )


@dataclass
class InterventionBurden:
    minutes_per_intervention: float
    fte_hours_per_week: float
    hours: float
    weeks: int
    fte_share: float


def intervention_burden(interventions: float, weeks: int, baseline: Baseline) -> Optional[InterventionBurden]:
    """Interventions in human terms: operator hours, and the share of a full-time role they represent."""
    if not interventions or not weeks:
        return None
    mpi = baseline.minutes_per_intervention if _has(baseline.minutes_per_intervention) and baseline.minutes_per_intervention > 0 else DEFAULT_MINUTES_PER_INTERVENTION
    fte = baseline.fte_hours_per_week if _has(baseline.fte_hours_per_week) and baseline.fte_hours_per_week > 0 else DEFAULT_FTE_HOURS_PER_WEEK
    hours = (interventions * mpi) / 60
    return InterventionBurden(mpi, fte, hours, weeks, hours / (fte * weeks))


def _fmt_gb(v: float, max_dp: int = 3) -> str:
    """Format like ``Number.toLocaleString("en-GB")``: thousands commas, up to 3 decimals, no trailing zeros."""
    s = f"{js_round(v, max_dp):,.{max_dp}f}".rstrip("0").rstrip(".")
    return s


def describe_burden(b: InterventionBurden) -> str:
    mins = str(int(b.minutes_per_intervention)) if float(b.minutes_per_intervention).is_integer() else f"{b.minutes_per_intervention:.1f}"
    hrs = _fmt_gb(js_round(b.hours))
    share10 = js_round(b.fte_share * 10) / 10
    if b.fte_share >= 0.95:
        role = f"roughly {_fmt_gb(share10)} full-time role{'' if share10 == 1 else 's'}"
    else:
        role = f"roughly {max(1, int(js_round(b.fte_share * 100)))}% of a full-time role"
    return (
        f"At ~{mins} minute{'' if mins == '1' else 's'} per intervention, that's ~{hrs} hours of operator time over "
        f"{b.weeks} week{'' if b.weeks == 1 else 's'} — {role} shifted onto your floor team."
    )


def top_cause(causes: CauseCounts) -> Optional[dict]:
    entries = [(k, v) for k, v in causes.items() if v > 0]
    total = sum(v for _, v in entries)
    if not total:
        return None
    entries.sort(key=lambda kv: -kv[1])  # stable, like Array.prototype.sort
    k, v = entries[0]
    return {"cause": k, "label": CAUSE_LABELS.get(k, k.replace("_", " ")), "count": v, "share": v / total, "total": total}


def breakdown(causes: CauseCounts) -> List[dict]:
    total = sum(causes.values())
    entries = sorted(((k, v) for k, v in causes.items() if v > 0), key=lambda kv: -kv[1])
    return [
        {"cause": k, "label": CAUSE_LABELS.get(k, k.replace("_", " ")), "count": v, "share": (v / total if total else 0)}
        for k, v in entries
    ]


def temp_band(avg_temp: Optional[float]) -> str:
    if not _has(avg_temp):
        return "Unknown"
    if avg_temp < 25:
        return "<25°C"
    if avg_temp <= 30:
        return "25–30°C"
    return ">30°C"


METHODOLOGY = [
    {
        "metric": "Availability",
        "formula": "uptime ÷ required operating time, where uptime = operating hours − downtime − charging time lost − safety-check downtime",
        "note": "Exclusions: none. Charging and scheduled safety checks count against availability because the robot cannot work during them.",
    },
    {
        "metric": "MTBF",
        "formula": "operating hours ÷ number of failures",
        "note": "Operating hours are fleet robot-hours of required operation. With no failures, MTBF is reported as at least the failure-free operating hours, and passes its gate once those hours reach it.",
    },
    {"metric": "MTTR", "formula": "total repair minutes ÷ number of failures", "note": "With no failures there is nothing to repair, and the MTTR gate passes."},
    {"metric": "Mission success", "formula": "completed tasks ÷ assigned tasks"},
    {"metric": "Intervention rate", "formula": "interventions ÷ (completed tasks ÷ 1,000)"},
    {
        "metric": "Cost per task",
        "formula": "(robot cost + integration amortization + maintenance + support labour cost) ÷ completed tasks, over the measured period",
        "note": "Support labour cost = support labour hours × fully loaded labour rate. Each week carries 7 days of cost, except a first or last week the pilot only partly covered.",
    },
    {
        "metric": "Payback",
        "formula": "total investment ÷ monthly measured benefit, where benefit = baseline labour cost for the same completed tasks − current total monthly cost",
        "note": "Baseline labour cost = completed tasks ÷ manual throughput per labour hour × labour rate.",
    },
]

