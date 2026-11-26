// Generates tests/fixtures/ts_vectors.json by running rovidence.com's own TypeScript metric
// engine and CSV parser. The Python tests assert the package reproduces every value exactly.
//
//   cd rovidence-web && node --import tsx ../rovidence-eval/tools/gen_vectors.mts ../rovidence-eval/tests/fixtures/ts_vectors.json
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";

const WEB = resolve(process.env.ROVIDENCE_WEB ?? process.cwd());
const M = await import(WEB + "/src/lib/metrics.ts");
const P = await import(WEB + "/src/lib/pilot.ts");

let seed = 20261125;
const rand = () => ((seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296);
const pick = <T,>(xs: T[]) => xs[Math.floor(rand() * xs.length)];
const int = (lo: number, hi: number) => lo + Math.floor(rand() * (hi - lo + 1));
const dec = (lo: number, hi: number, dp = 2) => Math.round((lo + rand() * (hi - lo)) * 10 ** dp) / 10 ** dp;
const maybe = <T,>(v: T, p = 0.8): T | null => (rand() < p ? v : null);

const metricCases = [];
for (let i = 0; i < 300; i++) {
  const assigned = int(0, 200000);
  const completed = Math.floor(assigned * (0.85 + rand() * 0.15));
  const hours = pick([0, dec(1, 50000), int(100, 30000)]);
  const failures = pick([0, 0, int(1, 300)]);
  const inputs = {
    operatingHours: hours, assignedTasks: assigned, completedTasks: completed, failures,
    failureCauses: failures ? { thermal: failures } : {}, downtimeMinutes: dec(0, hours * 6), repairMinutes: failures ? dec(0, failures * 90) : 0,
    interventions: int(0, 20000), interventionCauses: {}, chargingEvents: int(0, 5000), chargingMinutesLost: dec(0, hours * 6),
    safetyEvents: int(0, 5), safetyCheckDowntime: dec(0, 2000), supportLaborHours: dec(0, 3000),
  };
  const costs = {
    robotMonthlyCost: maybe(dec(500, 60000)), integrationCost: maybe(dec(0, 200000)), integrationAmortMonths: maybe(pick([0, 12, 24, 36])),
    maintenanceMonthly: maybe(dec(0, 5000)), laborRate: maybe(dec(10, 40)), totalInvestment: maybe(dec(0, 500000)),
  };
  const baseline = { manualThroughputPerHour: maybe(pick([0, dec(10, 200)])), minutesPerIntervention: maybe(dec(0.5, 5, 1), 0.5), fteHoursPerWeek: maybe(37.5, 0.5) };
  const gates = {
    availabilityMin: maybe(dec(80, 99.5, 1)), mtbfMin: maybe(int(10, 1000)), mttrMax: maybe(int(5, 120)), missionSuccessMin: maybe(dec(85, 99.9, 1)),
    interventionsMax: maybe(dec(1, 30, 1)), costPerTaskMax: maybe(dec(0.01, 2)), paybackMax: maybe(int(6, 60)),
  };
  const periodDays = pick([7, 84, int(1, 365)]);
  const m = M.computeMetrics(inputs, costs, baseline, periodDays);
  const g = M.evaluateGates(m, gates);
  const burden = M.interventionBurden(inputs.interventions, int(1, 20), baseline);
  metricCases.push({
    inputs, costs, baseline, gates, periodDays,
    expected: { metrics: m, gates: g.map((r: any) => ({ key: r.def.key, value: r.value, pass: r.pass, note: r.note ?? null })), verdict: M.verdictFor(g), burden: burden ? { ...burden, text: M.describeBurden(burden) } : null },
  });
}

// Exact half-way rounding cases (JS rounds .5 up; Python's round() would not).
const roundCases = [0.5, 1.5, 2.5, 0.125, 91.25, 91.35, 14.25, 0.145, 0.155, 1.005, 2.675, 99.95, 1e-9, 123456.785].flatMap((v) => [0, 1, 2].map((dp) => ({ v, dp, out: M.round(v, dp) })));

const H = [...P.CSV_COLUMNS, ...P.OPTIONAL_COLUMNS].join(",");
const row = (d: string, extra: Partial<Record<string, string | number>> = {}) => {
  const base: Record<string, string | number> = {
    date: d, shift: "Early", operating_hours: 96, assigned_tasks: 2500, completed_tasks: 2400, failures: 2, failure_causes: "thermal:1;software:1",
    downtime_minutes: 120.5, repair_minutes: 80, interventions: 30, intervention_causes: "rescue:10;exception_handling:20", charging_events: 12,
    charging_minutes_lost: 290.25, safety_events: 0, safety_check_downtime: 0, support_labor_hours: 5.3, ambient_temp_c: 27.5, ...extra,
  };
  return [...P.CSV_COLUMNS, ...P.OPTIONAL_COLUMNS].map((c) => base[c] ?? "").join(",");
};
const days = (start: string, n: number, step = 1) => Array.from({ length: n }, (_, i) => new Date(Date.parse(start + "T00:00:00Z") + i * step * 86400000).toISOString().slice(0, 10));

const csvCases: { name: string; csv: string; pilotStart: string | null }[] = [
  { name: "full-weeks", csv: [H, ...days("2026-01-05", 28).map((d) => row(d))].join("\n"), pilotStart: null },
  { name: "mid-week start and end", csv: [H, ...days("2026-01-08", 17).map((d) => row(d))].join("\n"), pilotStart: "2026-01-05" },
  { name: "partial last week", csv: [H, ...days("2026-01-05", 10).map((d) => row(d))].join("\n"), pilotStart: null },
  { name: "weekly summary rows", csv: [H, ...days("2026-01-05", 6, 7).map((d) => row(d, { operating_hours: 672.33, support_labor_hours: 0.1 }))].join("\n"), pilotStart: null },
  { name: "rows before pilot start", csv: [H, ...days("2026-01-01", 14).map((d) => row(d))].join("\n"), pilotStart: "2026-01-05" },
  { name: "three shifts, decimals", csv: [H, ...days("2026-02-02", 9).flatMap((d) => ["Early", "Late", "Night"].map((s, i) => row(d, { shift: s, operating_hours: 7.7 + i * 0.1, downtime_minutes: 3.33, ambient_temp_c: 20 + i })))].join("\n"), pilotStart: null },
  { name: "slash date", csv: [H, row("08/06/2026"), row("2026-06-09")].join("\n"), pilotStart: null },
  { name: "invalid date", csv: [H, row("tomorrow"), row("2026-06-09")].join("\n"), pilotStart: null },
  { name: "cause mismatch", csv: [H, row("2026-06-08", { failures: 3 }), row("2026-06-09", { interventions: 31 })].join("\n"), pilotStart: null },
  { name: "bad numbers", csv: [H, row("2026-06-08", { assigned_tasks: "abc", completed_tasks: -1 }), row("2026-06-09", { failures: 2.5, failure_causes: "" })].join("\n"), pilotStart: null },
  { name: "completed > assigned, zero hours", csv: [H, row("2026-06-08", { completed_tasks: 3000 }), row("2026-06-09", { operating_hours: 0, downtime_minutes: 0, charging_minutes_lost: 0 })].join("\n"), pilotStart: null },
  { name: "lost time exceeds schedule", csv: [H, row("2026-06-08", { operating_hours: 2 })].join("\n"), pilotStart: null },
  { name: "missing columns", csv: "date,shift,operating_hours\n2026-06-08,Early,96", pilotStart: null },
  { name: "header case and spaces, thousands commas, aliases", csv: [H.split(",").map((h) => ` ${h.toUpperCase()} `).join(","), row("2026-06-08", { assigned_tasks: '"2,500"', failure_causes: "Heat=1|WiFi=1", intervention_causes: "rescue;rescue;exceptions:28" })].join("\n"), pilotStart: null },
  { name: "blank optional cells and shift", csv: [H, row("2026-06-08", { shift: "", ambient_temp_c: "", failure_causes: "", intervention_causes: "", support_labor_hours: "" })].join("\n"), pilotStart: null },
  { name: "failure free", csv: [H, ...days("2026-03-02", 14).map((d) => row(d, { failures: 0, failure_causes: "", repair_minutes: 0 }))].join("\n"), pilotStart: null },
];

const csvOut = csvCases.map((c) => {
  const parsed = P.parsePilotCsv(c.csv);
  const start = c.pilotStart ? new Date(c.pilotStart + "T00:00:00Z") : null;
  const weeks = parsed.errors.length || parsed.missingColumns.length ? [] : P.aggregateWeeks(parsed.rows, start);
  return {
    ...c,
    expected: {
      errors: parsed.errors, missingColumns: parsed.missingColumns, rowCount: parsed.rows.length,
      weeks: weeks.map((w: any) => ({ ...w, date: w.date.toISOString().slice(0, 10) })),
    },
  };
});

// A JSON report exported by the web evaluator (/tools/robot-pilot-evaluator) for the sample pilot.
// `rovidence-eval verify` must accept it and reproduce it from examples/sample_pilot_log.csv.
const E = await import(WEB + "/src/lib/pilot-evaluator.ts");
const sample = E.sampleCsv();
const ev = E.evaluatePilot(sample, E.SAMPLE_CONFIG);
const webReport = await E.buildJsonReport(ev, E.SAMPLE_CONFIG, sample, new Date("2026-11-26T00:00:00Z"));

const out = process.argv[2] ?? "tests/fixtures/ts_vectors.json";
writeFileSync(out.replace(/ts_vectors\.json$/, "web_report.json"), JSON.stringify(webReport, null, 2) + "\n");
writeFileSync(out, JSON.stringify({ generatedBy: "tools/gen_vectors.mts", metricCases, roundCases, csvCases: csvOut }) + "\n");
console.log(`wrote ${metricCases.length} metric cases, ${roundCases.length} rounding cases, ${csvOut.length} CSV cases to ${out}`);
