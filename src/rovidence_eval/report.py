"""Render a PilotReport as a terminal scorecard (rich), Markdown, or JSON."""

from __future__ import annotations

import json
from typing import Optional

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .evaluator import fmt_num
from .schemas import PilotReport

VERDICT_STYLE = {"GO": "bold white on green4", "CONDITIONAL_GO": "bold black on gold1", "NO_GO": "bold white on red3", None: "bold white on grey35"}


def to_json(report: PilotReport, indent: Optional[int] = 2) -> str:
    return json.dumps(report.model_dump(mode="json", by_alias=True), indent=indent, ensure_ascii=False) + "\n"


def _pct(v: Optional[float], dp: int = 1) -> str:
    return "—" if v is None else f"{fmt_num(v * 100, dp)}%"


def _period(report: PilotReport) -> str:
    p = report.pilot
    span = f"{p.start_date} → {p.end_date}" if p.start_date and p.end_date else ""
    bits = [f"{p.weeks} week{'s' if p.weeks != 1 else ''}", f"{p.period_days} days", f"{p.rows} rows"]
    if p.rows_skipped_before_start:
        bits.append(f"{p.rows_skipped_before_start} rows before pilot start ignored")
    return " · ".join(bits) + (f" · {span}" if span else "")


def _findings_lines(report: PilotReport) -> list:
    f = report.findings
    out = []
    if f.top_failure_cause:
        c = f.top_failure_cause
        temp = f" (site averaged {fmt_num(f.avg_temp_c, 1)}°C)" if f.avg_temp_c is not None else ""
        total = sum(b.count for b in report.failure_breakdown)
        out.append(f"#1 failure cause: {c.label}, {fmt_num(c.share * 100)}% of {fmt_num(total)} failure events{temp}.")
    if f.top_intervention_cause:
        c = f.top_intervention_cause
        total = sum(b.count for b in report.intervention_breakdown)
        out.append(f"#1 intervention cause: {c.label}, {fmt_num(c.share * 100)}% of {fmt_num(total)} interventions.")
    if f.intervention_burden_text:
        out.append(f.intervention_burden_text)
    if f.safety_events:
        out.append(f"{fmt_num(f.safety_events)} safety event{'s' if f.safety_events != 1 else ''} logged; safety checks took {fmt_num(f.safety_check_minutes)} minutes of scheduled time.")
    return out


def render_table(report: PilotReport, console: Console, show_weeks: bool = False) -> None:
    title = " · ".join(x for x in [report.pilot.name, report.pilot.vendor] if x) or "Pilot evaluation"
    console.print()
    console.print(Text("ROVIDENCE PILOT EVALUATION", style="bold"), Text(f"  rovidence-eval {report.tool['version']}", style="dim"))
    console.print(Text(title, style="bold cyan"))
    console.print(Text(_period(report), style="dim"))

    t = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style="bold")
    t.add_column("Gate")
    t.add_column("Target", justify="right")
    t.add_column("Measured", justify="right")
    t.add_column("Result", justify="center")
    for g in report.gates:
        t.add_row(g.label, g.threshold_text, g.value_text, Text(" PASS ", style="bold green") if g.pass_ else Text(" MISS ", style="bold red"))
    if report.gates:
        console.print()
        console.print(t)
    else:
        console.print(Text("\nNo acceptance gates set. Add gates to acceptance_gates.yaml to get a verdict.", style="yellow"))

    m = report.metrics
    k = Table.grid(padding=(0, 3))
    for _ in range(4):
        k.add_column()
    k.add_row(
        Text.assemble(("Availability ", "dim"), _pct(m["availability"])),
        Text.assemble(("Mission success ", "dim"), _pct(m["mission_success"])),
        Text.assemble(("MTBF ", "dim"), "—" if m["mtbf"] is None else f"{fmt_num(m['mtbf'])} h"),
        Text.assemble(("MTTR ", "dim"), "—" if m["mttr"] is None else f"{fmt_num(m['mttr'])} min"),
    )
    console.print(k)

    label = f" {report.verdict_label} "
    sub = f"{report.gates_passed} of {report.gates_total} acceptance gates met" if report.gates_total else "no gates"
    body = [Text.assemble((label, VERDICT_STYLE.get(report.verdict, VERDICT_STYLE[None])), "  ", (sub, "bold")), Text(""), Text(report.recommendation)]
    if report.conditions:
        body.append(Text("\nConditions", style="bold"))
        body.extend(Text(f"• {c}") for c in report.conditions)
    console.print(Panel(Group(*body), box=box.ROUNDED, padding=(1, 2), width=min(console.width, 88)))

    lines = _findings_lines(report)
    if lines:
        console.print()
        console.print(Text("What the numbers show", style="bold"))
        for line in lines:
            console.print(f"• {line}", highlight=False)

    if show_weeks:
        w = Table(title="Weekly", box=box.SIMPLE_HEAD, show_edge=False, header_style="bold", title_justify="left")
        for col in ("Wk", "Week of", "Days", "Temp", "Avail.", "Success", "MTBF h", "MTTR m", "Int./1k"):
            w.add_column(col, justify="right", no_wrap=True)
        for x in report.weeks:
            w.add_row(
                str(x.week), str(x.start_date), str(x.period_days), "—" if x.avg_temp_c is None else f"{x.avg_temp_c}°C",
                _pct(x.availability), _pct(x.mission_success), "—" if x.mtbf is None else fmt_num(x.mtbf),
                "—" if x.mttr is None else fmt_num(x.mttr), "—" if x.intervention_rate is None else fmt_num(x.intervention_rate, 1),
            )
        console.print(w)

    console.print()
    console.print(Text(report.evidence_note, style="dim"))
    console.print(Text("Formulas: https://rovidence.com/methodology", style="dim"))


def to_markdown(report: PilotReport) -> str:
    title = " · ".join(x for x in [report.pilot.name, report.pilot.vendor] if x) or "Pilot evaluation"
    out = [f"# Pilot evaluation: {title}", "", f"_{_period(report)}_", ""]
    out += [f"**Verdict: {report.verdict_label}** — {report.gates_passed} of {report.gates_total} acceptance gates met.", "", report.recommendation, ""]
    if report.gates:
        out += ["| Gate | Target | Measured | Result |", "|---|---|---|---|"]
        out += [f"| {g.label} | {g.threshold_text} | {g.value_text} | {'Pass' if g.pass_ else 'Miss'} |" for g in report.gates]
        out.append("")
    if report.conditions:
        out += ["## Conditions", ""] + [f"- {c}" for c in report.conditions] + [""]
    lines = _findings_lines(report)
    if lines:
        out += ["## What the numbers show", ""] + [f"- {x}" for x in lines] + [""]
    if report.weeks:
        out += ["## Weekly", "", "| Week | Start | Days | Avg temp | Availability | Mission success | MTBF (h) | MTTR (min) | Interventions / 1,000 |", "|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
        for x in report.weeks:
            out.append(
                f"| {x.week} | {x.start_date} | {x.period_days} | {'—' if x.avg_temp_c is None else str(x.avg_temp_c) + '°C'} | {_pct(x.availability)} | "
                f"{_pct(x.mission_success)} | {'—' if x.mtbf is None else fmt_num(x.mtbf)} | {'—' if x.mttr is None else fmt_num(x.mttr)} | "
                f"{'—' if x.intervention_rate is None else fmt_num(x.intervention_rate, 1)} |"
            )
        out.append("")
    out += ["## Methodology", ""] + [f"- **{m['metric']}**: {m['formula']}" for m in report.methodology] + [""]
    out += [f"> {report.evidence_note}", ">", f"> Generated {report.generated_at} by rovidence-eval {report.tool['version']}. Report SHA-256 `{report.integrity.report_sha256 if report.integrity else ''}`.", ""]
    return "\n".join(out)
