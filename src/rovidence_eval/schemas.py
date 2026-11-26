"""Pydantic models for the pilot config (acceptance gates, baseline, costs) and the JSON report."""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

Verdict = Literal["GO", "CONDITIONAL_GO", "NO_GO"]
VERDICT_LABELS: Dict[str, str] = {"GO": "GO", "CONDITIONAL_GO": "CONDITIONAL GO", "NO_GO": "NO-GO"}

CURRENCY_SYMBOLS = {"GBP": "£", "USD": "$", "EUR": "€", "CAD": "$", "AUD": "$", "JPY": "¥", "CHF": "CHF "}


def _f(snake: str, camel: str, desc: str, **kw):
    return Field(None, validation_alias=AliasChoices(snake, camel), description=desc, **kw)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class GatesConfig(_Strict):
    """Acceptance gates: the buyer's go/no-go thresholds, set before the pilot. Leave a gate out to skip it."""

    availability_min_pct: Optional[float] = _f("availability_min_pct", "availabilityMin", "Minimum availability, % (e.g. 92).", ge=0, le=100)
    mtbf_min_hours: Optional[float] = _f("mtbf_min_hours", "mtbfMin", "Minimum MTBF, fleet operating hours per failure.", ge=0)
    mttr_max_minutes: Optional[float] = _f("mttr_max_minutes", "mttrMax", "Maximum MTTR, minutes per failure.", ge=0)
    mission_success_min_pct: Optional[float] = _f("mission_success_min_pct", "missionSuccessMin", "Minimum mission success, % of assigned tasks completed.", ge=0, le=100)
    interventions_max_per_1000_tasks: Optional[float] = _f("interventions_max_per_1000_tasks", "interventionsMax", "Maximum human interventions per 1,000 completed tasks.", ge=0)
    cost_per_task_max: Optional[float] = _f("cost_per_task_max", "costPerTaskMax", "Maximum fully loaded cost per completed task. Needs costs.", ge=0)
    payback_max_months: Optional[float] = _f("payback_max_months", "paybackMax", "Maximum payback, months. Needs costs and baseline.", ge=0)


class BaselineConfig(_Strict):
    manual_throughput_per_hour: Optional[float] = _f("manual_throughput_per_hour", "manualThroughputPerHour", "Tasks per labour hour in the manual process. Needed for payback.", ge=0)
    error_rate_pct: Optional[float] = _f("error_rate_pct", "errorRatePct", "Manual error rate, % (context only).", ge=0)
    labor_hours_per_shift: Optional[float] = _f("labor_hours_per_shift", "laborHoursPerShift", "Manual labour hours per shift (context only).", ge=0)
    cycle_time_sec: Optional[float] = _f("cycle_time_sec", "cycleTimeSec", "Manual cycle time, seconds (context only).", ge=0)
    minutes_per_intervention: Optional[float] = _f("minutes_per_intervention", "minutesPerIntervention", "Operator minutes per intervention (default 2).", ge=0)
    fte_hours_per_week: Optional[float] = _f("fte_hours_per_week", "fteHoursPerWeek", "Hours in one full-time role (default 37.5).", ge=0)


class CostsConfig(_Strict):
    robot_monthly_cost: Optional[float] = _f("robot_monthly_cost", "robotMonthlyCost", "Fleet lease/RaaS fee or capex amortisation per month.", ge=0)
    integration_cost: Optional[float] = _f("integration_cost", "integrationCost", "One-off integration cost.", ge=0)
    integration_amort_months: Optional[float] = _f("integration_amort_months", "integrationAmortMonths", "Months to amortise integration over.", ge=0)
    maintenance_monthly: Optional[float] = _f("maintenance_monthly", "maintenanceMonthly", "Maintenance per month.", ge=0)
    labor_rate: Optional[float] = _f("labor_rate", "laborRate", "Fully loaded labour rate per hour.", ge=0)
    total_investment: Optional[float] = _f("total_investment", "totalInvestment", "Total upfront investment, used for payback.", ge=0)


class PilotConfig(_Strict):
    """Everything about a pilot except the log itself. Usually stored as acceptance_gates.yaml."""

    pilot_name: Optional[str] = Field(None, validation_alias=AliasChoices("pilot_name", "pilotName"))
    vendor_name: Optional[str] = Field(None, validation_alias=AliasChoices("vendor_name", "vendorName"))
    pilot_start: Optional[date] = Field(
        None,
        validation_alias=AliasChoices("pilot_start", "pilotStart"),
        description="Day 1 of week 1. Rows before it are ignored. Defaults to the earliest row.",
    )
    currency: str = Field("GBP", description="ISO currency code for costs; display only.")
    gates: GatesConfig = Field(default_factory=GatesConfig)
    baseline: BaselineConfig = Field(default_factory=BaselineConfig)
    costs: CostsConfig = Field(default_factory=CostsConfig)

    @property
    def currency_symbol(self) -> str:
        return CURRENCY_SYMBOLS.get(self.currency.upper(), self.currency.upper() + " ")


# ---------- Report ----------


class GateOutcome(BaseModel):
    key: str
    label: str
    direction: Literal["min", "max"]
    unit: str
    threshold: float
    value: Optional[float] = Field(description="Measured value at reporting precision, in the gate's unit.")
    pass_: bool = Field(alias="pass", serialization_alias="pass")
    note: Optional[str] = None
    threshold_text: str
    value_text: str

    model_config = ConfigDict(populate_by_name=True)


class CauseShare(BaseModel):
    cause: str
    label: str
    count: float
    share: float


class WeekResult(BaseModel):
    week: int
    start_date: date
    period_days: int
    rows: int
    shift: str
    avg_temp_c: Optional[float]
    operating_hours: float
    completed_tasks: float
    failures: float
    interventions: float
    availability: Optional[float]
    mtbf: Optional[float]
    mttr: Optional[float]
    mission_success: Optional[float]
    intervention_rate: Optional[float]
    cost_per_task: Optional[float]


class Findings(BaseModel):
    avg_temp_c: Optional[float]
    temp_band: str
    top_failure_cause: Optional[CauseShare]
    top_intervention_cause: Optional[CauseShare]
    intervention_operator_hours: Optional[float]
    intervention_fte_share: Optional[float]
    intervention_burden_text: Optional[str]
    safety_events: float
    safety_check_minutes: float


class Integrity(BaseModel):
    algorithm: Literal["sha256"] = "sha256"
    input_sha256: str = Field(description="SHA-256 of the pilot log bytes as read.")
    config_sha256: str = Field(description="SHA-256 of the canonical JSON of the pilot config.")
    report_sha256: str = Field(description="SHA-256 of this report's canonical JSON with this field blank. `rovidence-eval verify` checks it.")


class PilotInfo(BaseModel):
    name: Optional[str]
    vendor: Optional[str]
    start_date: Optional[date]
    end_date: Optional[date]
    weeks: int
    period_days: int
    rows: int
    rows_skipped_before_start: int
    currency: str


class PilotReport(BaseModel):
    report_version: Literal["1"] = "1"
    tool: Dict[str, str]
    generated_at: str
    evidence_note: str
    pilot: PilotInfo
    verdict: Optional[Verdict]
    verdict_label: str
    gates_passed: int
    gates_total: int
    recommendation: str
    conditions: List[str]
    gates: List[GateOutcome]
    metrics: Dict[str, object]
    totals: Dict[str, object]
    findings: Findings
    failure_breakdown: List[CauseShare]
    intervention_breakdown: List[CauseShare]
    weeks: List[WeekResult]
    config: Dict[str, object]
    methodology: List[Dict[str, str]]
    integrity: Optional[Integrity] = None

    @property
    def passed(self) -> bool:
        return self.verdict == "GO"
