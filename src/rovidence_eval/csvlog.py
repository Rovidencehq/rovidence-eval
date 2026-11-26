"""Pilot log CSV parsing and weekly aggregation: a port of rovidence.com's ``src/lib/pilot.ts``.

The CSV format is the one the Rovidence scorecard imports (one row per shift or per day,
fleet totals). Validation rules and messages match the app, so a file that passes here
imports cleanly on rovidence.com, and the reverse.
"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence

from .calculator import CauseCounts, PilotInputs, add_causes, js_round

CSV_COLUMNS = (
    "date",
    "shift",
    "operating_hours",
    "assigned_tasks",
    "completed_tasks",
    "failures",
    "failure_causes",
    "downtime_minutes",
    "repair_minutes",
    "interventions",
    "intervention_causes",
    "charging_events",
    "charging_minutes_lost",
    "safety_events",
    "safety_check_downtime",
    "support_labor_hours",
)
OPTIONAL_COLUMNS = ("ambient_temp_c",)

COLUMN_HELP: Dict[str, str] = {
    "date": "YYYY-MM-DD. Slash dates are rejected because 08/06/2026 means different days in the UK and the US.",
    "shift": "Shift name, e.g. Early / Late / Night, or 'All' for a daily row.",
    "operating_hours": "Required (scheduled) robot operating hours, fleet total. Must be > 0.",
    "assigned_tasks": "Tasks/missions dispatched to the fleet. Whole number.",
    "completed_tasks": "Tasks completed. Whole number, ≤ assigned_tasks.",
    "failures": "Failure events that stopped a robot. Whole number.",
    "failure_causes": "cause:count;cause:count — mechanical, software, connectivity, thermal, charging, operator_override. Must sum to failures.",
    "downtime_minutes": "Failure / stoppage downtime minutes, fleet total.",
    "repair_minutes": "Minutes spent repairing failures, fleet total.",
    "interventions": "Human interventions (rescues, exception handling, restocks). Whole number.",
    "intervention_causes": "cause:count;… — rescue, exception_handling, restock_support, other. Must sum to interventions.",
    "charging_events": "Charging events during the schedule. Whole number.",
    "charging_minutes_lost": "Scheduled minutes lost to charging, fleet total.",
    "safety_events": "Safety events / near-misses. Whole number.",
    "safety_check_downtime": "Scheduled minutes lost to safety checks, fleet total.",
    "support_labor_hours": "Labour hours spent supporting the robots.",
    "ambient_temp_c": "Optional. Ambient temperature in °C, used for thermal context.",
}

INTEGER_COLUMNS = ("assigned_tasks", "completed_tasks", "failures", "interventions", "charging_events", "safety_events")

_CAUSE_ALIASES = {
    "exception": "exception_handling",
    "exceptions": "exception_handling",
    "restock": "restock_support",
    "override": "operator_override",
    "operator": "operator_override",
    "network": "connectivity",
    "wifi": "connectivity",
    "heat": "thermal",
    "overheating": "thermal",
}


def normalize_cause(label: str) -> str:
    k = re.sub(r"[^a-z0-9]+", "_", label.strip().lower())
    k = re.sub(r"^_|_$", "", k)
    return _CAUSE_ALIASES.get(k, k)


def parse_causes(raw: Optional[str]) -> CauseCounts:
    """Parse "thermal:3;software:2", "thermal=3|software=2" or repeated labels "thermal;thermal"."""
    out: CauseCounts = {}
    if not raw:
        return out
    for part in re.split(r"[;|,]", str(raw)):
        p = part.strip()
        if not p:
            continue
        m = re.match(r"^(.+?)\s*[:=]\s*(\d+(?:\.\d+)?)$", p)
        key = normalize_cause(m.group(1) if m else p)
        count = _num_literal(m.group(2)) if m else 1
        out[key] = out.get(key, 0) + count
    return out


def format_causes(c: CauseCounts) -> str:
    return ";".join(f"{k}:{_fmt_num(v)}" for k, v in c.items() if v > 0)


def _num_literal(s: str):
    x = float(s)
    return int(x) if x.is_integer() else x


def _fmt_num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


@dataclass
class PilotRow(PilotInputs):
    date: date = date.min
    shift: str = "All"
    ambient_temp_c: Optional[float] = None
    line: int = 0


@dataclass
class CsvParseResult:
    rows: List[PilotRow] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    missing_columns: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.missing_columns


_SLASH_DATE = re.compile(r"^\s*\d{1,2}[/.]\d{1,2}[/.]\d{2,4}")
_ISO_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
_JS_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def parse_pilot_csv(text: str) -> CsvParseResult:
    """Validate and parse a pilot log. Nothing is returned as usable unless ``result.ok``."""
    text = text.lstrip("﻿").strip()
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        records = [r for r in reader]
    except csv.Error as e:  # pragma: no cover - malformed quoting
        return CsvParseResult(errors=[f"Row {reader.line_num}: {e}"])
    if not records:
        return CsvParseResult(missing_columns=list(CSV_COLUMNS))
    headers = [h.strip().lower() for h in records[0]]
    missing = [c for c in CSV_COLUMNS if c not in headers]
    errors: List[str] = []
    data = [r for r in records[1:] if r != []]  # blank lines are skipped, like Papa's skipEmptyLines
    for i, r in enumerate(data):
        if len(r) != len(headers) and len(errors) < 10:
            kind = "few" if len(r) < len(headers) else "many"
            errors.append(f"Row {i + 2}: Too {kind} fields: expected {len(headers)} fields but parsed {len(r)}")
    if missing:
        return CsvParseResult(errors=errors, missing_columns=missing)

    rows: List[PilotRow] = []
    for i, values in enumerate(data):
        line = i + 2
        rec: Dict[str, str] = {}
        for h, v in zip(headers, values):
            rec.setdefault(h, v)  # first column wins on duplicate headers
        row_errors: List[str] = []

        def err(msg: str) -> None:
            m = f"Row {line}: {msg}"
            if m not in row_errors:
                row_errors.append(m)

        raw_date = rec.get("date", "")
        if _SLASH_DATE.match(raw_date or ""):
            errors.append(f'Row {line}: ambiguous date "{raw_date}" (use YYYY-MM-DD, or choose the date format when mapping columns)')
            continue
        m = _ISO_DATE.fullmatch(raw_date or "")
        try:
            d = date.fromisoformat(m.group(1)) if m else None
        except ValueError:
            d = None
        if d is None:
            errors.append(f'Row {line}: invalid date "{raw_date}" (use YYYY-MM-DD)')
            continue

        def num(col: str) -> float:
            v = rec.get(col)
            if v is None or str(v).strip() == "":
                return 0
            s = str(v).replace(",", "").strip()
            if s == "":
                return 0
            x = float(s) if _JS_NUMBER.match(s) else math.nan
            if not math.isfinite(x) or x < 0:
                err(f'"{col}" must be a non-negative number (got "{v}")')
                return 0
            return int(x) if x.is_integer() else x

        failure_causes = parse_causes(rec.get("failure_causes"))
        intervention_causes = parse_causes(rec.get("intervention_causes"))
        failures = num("failures")
        interventions = num("interventions")
        fc_sum = sum(failure_causes.values())
        ic_sum = sum(intervention_causes.values())
        if fc_sum > 0 and fc_sum != failures:
            err(f"failure_causes sum to {_fmt_num(fc_sum)} but failures = {_fmt_num(failures)}")
        if ic_sum > 0 and ic_sum != interventions:
            err(f"intervention_causes sum to {_fmt_num(ic_sum)} but interventions = {_fmt_num(interventions)}")
        raw_temp = rec.get("ambient_temp_c")
        temp: Optional[float] = None
        if raw_temp is not None and raw_temp.strip() != "":
            t = raw_temp.strip()
            temp = float(t) if _JS_NUMBER.match(t) else None
        operating_hours = num("operating_hours")
        assigned = num("assigned_tasks")
        completed = num("completed_tasks")
        if operating_hours <= 0:
            err("operating_hours must be greater than zero")
        if completed > assigned:
            err("completed_tasks cannot exceed assigned_tasks")
        for col in INTEGER_COLUMNS:
            if not float(num(col)).is_integer():
                err(f"{col} must be a whole number")
        lost = num("downtime_minutes") + num("charging_minutes_lost") + num("safety_check_downtime")
        if lost > operating_hours * 60:
            err("total lost minutes cannot exceed operating time")
        rows.append(
            PilotRow(
                date=d,
                shift=(rec.get("shift") or "").strip() or "All",
                operating_hours=operating_hours,
                assigned_tasks=assigned,
                completed_tasks=completed,
                failures=failures,
                failure_causes=failure_causes,
                downtime_minutes=num("downtime_minutes"),
                repair_minutes=num("repair_minutes"),
                interventions=interventions,
                intervention_causes=intervention_causes,
                charging_events=num("charging_events"),
                charging_minutes_lost=num("charging_minutes_lost"),
                safety_events=num("safety_events"),
                safety_check_downtime=num("safety_check_downtime"),
                support_labor_hours=num("support_labor_hours"),
                ambient_temp_c=temp if temp is not None and math.isfinite(temp) else None,
                line=line,
            )
        )
        errors.extend(row_errors)
    return CsvParseResult(rows=rows, errors=errors, missing_columns=[])


@dataclass
class WeekAggregate(PilotInputs):
    week_number: int = 0
    date: date = date.min  # first day of the pilot week
    shift: str = ""
    avg_temp_c: Optional[float] = None
    row_count: int = 0
    period_days: int = 7  # calendar days of cost this week carries (1–7)


_ROUNDED_FIELDS = ("operating_hours", "support_labor_hours", "downtime_minutes", "repair_minutes", "charging_minutes_lost", "safety_check_downtime")
_SUM_FIELDS = (
    "operating_hours", "assigned_tasks", "completed_tasks", "failures", "downtime_minutes", "repair_minutes", "interventions",
    "charging_events", "charging_minutes_lost", "safety_events", "safety_check_downtime", "support_labor_hours",
)


def aggregate_weeks(rows: Sequence[PilotRow], pilot_start: Optional[date] = None) -> List[WeekAggregate]:
    """Group rows into pilot weeks counted from the pilot start date (or the earliest row)."""
    if not rows:
        return []
    start = (pilot_start or min(r.date for r in rows)).toordinal()
    groups: Dict[int, List[PilotRow]] = {}
    for r in rows:
        wk = (r.date.toordinal() - start) // 7 + 1
        if wk < 1:
            continue
        groups.setdefault(wk, []).append(r)
    weeks: List[WeekAggregate] = []
    for wn in sorted(groups):
        group = groups[wn]
        temps = [g.ambient_temp_c for g in group if g.ambient_temp_c is not None]
        shifts = list(dict.fromkeys(g.shift for g in group))
        agg = WeekAggregate(
            week_number=wn,
            date=date.fromordinal(start + (wn - 1) * 7),
            shift=shifts[0] if len(shifts) == 1 else f"{len(shifts)} shifts",
            avg_temp_c=js_round(sum(temps) / len(temps), 1) if temps else None,
            row_count=len(group),
        )
        for g in group:
            for f in _SUM_FIELDS:
                setattr(agg, f, getattr(agg, f) + getattr(g, f))
            agg.failure_causes = add_causes(agg.failure_causes, g.failure_causes)
            agg.intervention_causes = add_causes(agg.intervention_causes, g.intervention_causes)
        for f in _ROUNDED_FIELDS:  # avoid float drift from summing decimals
            setattr(agg, f, js_round(getattr(agg, f), 2))
        weeks.append(agg)
    _set_period_days(weeks, groups, start)
    return weeks


def _set_period_days(weeks: List[WeekAggregate], groups: Dict[int, List[PilotRow]], start: int) -> None:
    """A full week carries 7 days of cost even if the site doesn't run every day: the fleet is paid for
    regardless. Only the first and last week are shortened, and only when they have fewer operating
    days than the fullest week (a pilot that started or ended mid-week)."""
    if not weeks:
        return
    days = [sorted({r.date.toordinal() for r in groups[w.week_number]}) for w in weeks]
    full_week = max(len(d) for d in days)
    first = min(min(d) for d in days)
    last = max(max(d) for d in days)
    for i, w in enumerate(weeks):
        if len(days[i]) >= full_week or (i != 0 and i != len(weeks) - 1):
            continue
        frm = max(start + (w.week_number - 1) * 7, first)
        to = min(start + w.week_number * 7, last + 1)
        w.period_days = min(7, max(1, to - frm))


def rows_to_csv(rows: Sequence[PilotRow]) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow([*CSV_COLUMNS, *OPTIONAL_COLUMNS])
    for r in rows:
        w.writerow([
            r.date.isoformat(), r.shift, _fmt_num(r.operating_hours), _fmt_num(r.assigned_tasks), _fmt_num(r.completed_tasks),
            _fmt_num(r.failures), format_causes(r.failure_causes), _fmt_num(r.downtime_minutes), _fmt_num(r.repair_minutes),
            _fmt_num(r.interventions), format_causes(r.intervention_causes), _fmt_num(r.charging_events),
            _fmt_num(r.charging_minutes_lost), _fmt_num(r.safety_events), _fmt_num(r.safety_check_downtime),
            _fmt_num(r.support_labor_hours), "" if r.ambient_temp_c is None else _fmt_num(r.ambient_temp_c),
        ])
    return out.getvalue()
