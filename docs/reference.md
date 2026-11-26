# Reference

## Pilot log (CSV)

One row per shift or per day. Hours and minutes are fleet totals: for 12 robots on an 8-hour shift, `operating_hours` is 96. Header names are matched case-insensitively.

| Column | Required | Rule |
|---|---|---|
| `date` | yes | `YYYY-MM-DD`. Slash dates are rejected because `08/06/2026` means different days in the UK and the US |
| `shift` | yes | Any label (`Early`, `Late`, `Night`). Leave it blank for a daily row |
| `operating_hours` | yes | Scheduled robot-hours. Must be greater than 0 |
| `assigned_tasks` | yes | Whole number |
| `completed_tasks` | yes | Whole number, no more than `assigned_tasks` |
| `failures` | yes | Whole number |
| `failure_causes` | yes | `cause:count;…` using `mechanical`, `software`, `connectivity`, `thermal`, `charging`, `operator_override`. The counts must add up to `failures`. May be blank |
| `downtime_minutes` | yes | Minutes lost to failures and stoppages |
| `repair_minutes` | yes | Minutes spent repairing failures |
| `interventions` | yes | Times a person had to step in. Whole number |
| `intervention_causes` | yes | `cause:count;…` using `rescue`, `exception_handling`, `restock_support`, `other`. The counts must add up to `interventions`. May be blank |
| `charging_events` | yes | Whole number |
| `charging_minutes_lost` | yes | Scheduled minutes lost to charging |
| `safety_events` | yes | Safety events and near-misses. Whole number |
| `safety_check_downtime` | yes | Scheduled minutes lost to safety checks |
| `support_labor_hours` | yes | Staff hours spent supporting the robots |
| `ambient_temp_c` | no | Site temperature in °C, used for thermal context |

Rows are grouped into weeks counted from `pilot_start` (or from the earliest row), and rows dated before `pilot_start` are ignored. JSON Schema: `rovidence-eval schema columns`.

## Config (`acceptance_gates.yaml`)

```yaml
pilot_name: "AMR each-picking pilot"   # optional, shown in reports
vendor_name: "Vendor A"                # optional
pilot_start: 2026-06-08                # optional; day 1 of week 1
currency: GBP                          # display only

gates:
  availability_min_pct: 92
  mtbf_min_hours: 200
  mttr_max_minutes: 60
  mission_success_min_pct: 95
  interventions_max_per_1000_tasks: 10
  cost_per_task_max: 0.15              # needs costs.robot_monthly_cost and costs.labor_rate
  payback_max_months: 24               # also needs baseline.manual_throughput_per_hour and costs.total_investment

baseline:
  manual_throughput_per_hour: 92       # tasks per labour hour before the robots
  minutes_per_intervention: 2          # default 2
  fte_hours_per_week: 37.5             # default 37.5

costs:
  robot_monthly_cost: 20400            # fleet lease, RaaS fee or capex amortisation
  integration_cost: 84000
  integration_amort_months: 36
  maintenance_monthly: 1950
  labor_rate: 17.8                     # fully loaded, per hour
  total_investment: 273000
```

Unknown keys are rejected, so a typo can't silently turn a gate off. The camelCase keys from the web evaluator's export (`availabilityMin`, `robotMonthlyCost`, …) are also accepted. JSON Schema: `rovidence-eval schema config`.

## Formulas

| Metric | Formula |
|---|---|
| Availability | (operating hours − downtime − charging lost − safety-check downtime) ÷ operating hours |
| MTBF | operating hours ÷ failures. With no failures it is reported as at least the operating hours |
| MTTR | repair minutes ÷ failures |
| Mission success | completed tasks ÷ assigned tasks |
| Interventions | interventions ÷ (completed tasks ÷ 1,000) |
| Cost per task | (robot cost + integration amortisation + maintenance + support labour cost) over the period ÷ completed tasks |
| Payback | total investment ÷ (baseline labour cost for the same tasks − monthly robot cost) |

Each value is rounded to the precision it is reported at before it is compared with its gate, with halves rounded up, so a displayed 91.2% never passes or fails a gate on a hidden decimal. A gate that can't be measured, for example cost per task with no costs entered, counts as a miss. Full methodology: <https://rovidence.com/methodology>.

## JSON report

`run -o report.json` (or `-f json`) writes the gates, every metric, weekly results, cause breakdowns, the config used and an `integrity` block:

- `input_sha256`: SHA-256 hash of the log file
- `config_sha256`: SHA-256 hash of the config used
- `report_sha256`: SHA-256 hash of the report itself, calculated with that field left blank

`rovidence-eval verify report.json` checks `report_sha256`. With `--log pilot.csv` it also checks `input_sha256` and re-runs the evaluation to compare all calculated report results. Verification also checks that `config_sha256` matches the embedded config. These are hashes, not signatures: they show that the report is unchanged and reproducible, but they don't prove that the log itself is genuine. Reports downloaded from the browser evaluator use the same format. JSON Schema: `rovidence-eval schema report`.


### Verdict values and display labels

Python `report.verdict` and JSON `verdict` always use `GO`, `CONDITIONAL_GO`, or `NO_GO`. With no configured gates the value is `None` in Python and `null` in JSON. Use these values for programmatic comparisons.

Python/JSON `verdict_label` is the readable label: `GO`, `CONDITIONAL GO`, `NO-GO`, or `NO VERDICT`. The browser evaluator and main app use the same labels (`verdictLabel` in their internal TypeScript models). Terminal and Markdown output display the label. A space in `CONDITIONAL GO` is presentation; the canonical value remains `CONDITIONAL_GO`.
