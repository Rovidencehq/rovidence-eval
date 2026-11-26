import json
import subprocess
import sys

import pytest

from .conftest import EXAMPLES


def cli(*args, cwd=None, stdin=None):
    return subprocess.run(
        [sys.executable, "-c", "from rovidence_eval.cli import main; main()", *args],
        cwd=cwd, input=stdin, capture_output=True, text=True,
    )


def test_run_exit_code_conditional_go():
    p = cli("run", str(EXAMPLES / "sample_pilot_log.csv"), "-g", str(EXAMPLES / "acceptance_gates.yaml"))
    assert p.returncode == 2, p.stderr
    assert "CONDITIONAL GO" in p.stdout and "5 of 7" in p.stdout


@pytest.mark.parametrize(
    "gates,code,verdict",
    [
        ("gates:\n  availability_min_pct: 90\n  mission_success_min_pct: 95\n", 0, "GO"),
        ("gates:\n  availability_min_pct: 95\n  mission_success_min_pct: 99\n  mtbf_min_hours: 200\n", 1, "NO_GO"),
        ("pilot_name: x\n", 4, None),
    ],
)
def test_run_exit_codes(tmp_path, gates, code, verdict):
    g = tmp_path / "g.yaml"
    g.write_text(gates)
    p = cli("run", str(EXAMPLES / "sample_pilot_log.csv"), "-g", str(g), "--format", "json")
    assert p.returncode == code, p.stderr
    assert json.loads(p.stdout)["verdict"] == verdict


def test_usage_error_is_not_mistaken_for_conditional_go():
    assert cli("run", "--nope").returncode == 64


def test_bad_data_lists_row_numbers(tmp_path):
    bad = (EXAMPLES / "sample_pilot_log.csv").read_text().replace("2026-06-09,Early", "09/06/2026,Early", 1)
    f = tmp_path / "bad.csv"
    f.write_text(bad)
    p = cli("run", str(f), "-g", str(EXAMPLES / "acceptance_gates.yaml"))
    assert p.returncode == 3
    assert 'Row 5: ambiguous date "09/06/2026"' in p.stderr


def test_unknown_gate_key_is_reported(tmp_path):
    g = tmp_path / "g.yaml"
    g.write_text("gates:\n  min_mmbi: 50\n")
    p = cli("run", str(EXAMPLES / "sample_pilot_log.csv"), "-g", str(g))
    assert p.returncode == 3 and "gates.min_mmbi" in p.stderr


def test_stdin_and_default_gates_file(tmp_path):
    (tmp_path / "acceptance_gates.yaml").write_text((EXAMPLES / "acceptance_gates.yaml").read_text())
    p = cli("run", "-", "-f", "markdown", cwd=tmp_path, stdin=(EXAMPLES / "sample_pilot_log.csv").read_text())
    assert p.returncode == 2 and "**Verdict: CONDITIONAL GO**" in p.stdout


def test_init_then_run(tmp_path):
    assert cli("init", str(tmp_path)).returncode == 0
    p = cli("run", "sample_pilot_log.csv", cwd=tmp_path)
    assert p.returncode == 2
    assert "Skipped" in cli("init", str(tmp_path)).stderr
    blank = tmp_path / "blank"
    assert cli("init", str(blank), "--blank").returncode == 0
    assert (blank / "pilot_log.csv").read_text().startswith("date,shift,operating_hours")


def test_verify_detects_tampering(tmp_path):
    out = tmp_path / "r.json"
    log = str(EXAMPLES / "sample_pilot_log.csv")
    cli("run", log, "-g", str(EXAMPLES / "acceptance_gates.yaml"), "-o", str(out), "-f", "json")
    assert cli("verify", str(out), "--log", log).returncode == 0
    data = json.loads(out.read_text())
    data["verdict"] = "GO"
    out.write_text(json.dumps(data))
    p = cli("verify", str(out))
    assert p.returncode == 1 and "edited" in p.stderr


def test_push_dry_run_chunks():
    p = cli("push", str(EXAMPLES / "sample_pilot_log.csv"), "--dry-run")
    assert p.returncode == 0 and "1 request" in p.stdout


@pytest.mark.parametrize("kind", ["columns", "config", "report"])
def test_schema(kind):
    p = cli("schema", kind)
    assert p.returncode == 0
    assert json.loads(p.stdout)["type"] == "object"


def test_verifies_a_report_exported_by_the_web_evaluator():
    """tests/fixtures/web_report.json comes from rovidence.com/tools/robot-pilot-evaluator's own code."""
    from .conftest import ROOT

    web = ROOT / "tests" / "fixtures" / "web_report.json"
    p = cli("verify", str(web), "--log", str(EXAMPLES / "sample_pilot_log.csv"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert "same verdict (CONDITIONAL GO)" in p.stdout

@pytest.mark.parametrize('column,value', [('repair_minutes', 'abc'), ('support_labor_hours', '-5')])
def test_invalid_repair_and_support_are_rejected(tmp_path, column, value):
    import csv
    import io
    rows = list(csv.reader(io.StringIO((EXAMPLES / 'sample_pilot_log.csv').read_text())))[:2]
    rows[1][rows[0].index(column)] = value
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    log = tmp_path / 'bad.csv'
    log.write_text(out.getvalue())
    p = cli('run', str(log))
    assert p.returncode == 3 and column in p.stderr

@pytest.mark.parametrize('value', ['2026-02-30', '2026-06-08T23:30:00-02:00', '2026-06-08 junk'])
def test_only_real_iso_calendar_dates_are_accepted(tmp_path, value):
    log = tmp_path / 'dates.csv'
    log.write_text((EXAMPLES / 'sample_pilot_log.csv').read_text().replace('2026-06-08', value))
    p = cli('run', str(log))
    assert p.returncode == 3 and 'invalid date' in p.stderr

@pytest.mark.parametrize('field', ['metrics', 'totals', 'findings', 'weeks', 'config_hash'])
def test_verify_rejects_inconsistent_report_even_with_recomputed_hash(tmp_path, field):
    from rovidence_eval.evaluator import evaluate_pilot_csv, report_digest
    report = evaluate_pilot_csv(EXAMPLES / 'sample_pilot_log.csv', EXAMPLES / 'acceptance_gates.yaml').model_dump(mode='json', by_alias=True)
    if field == 'metrics':
        report['metrics']['availability'] = 1
    elif field == 'totals':
        report['totals']['support_labor_hours'] = 0
    elif field == 'findings':
        report['findings']['safety_events'] = 0
    elif field == 'weeks':
        report['weeks'][0]['completed_tasks'] = 0
    else:
        report['integrity']['config_sha256'] = '0' * 64
    report['integrity']['report_sha256'] = report_digest(report)
    path = tmp_path / 'inconsistent.json'
    path.write_text(json.dumps(report))
    p = cli('verify', str(path), '--log', str(EXAMPLES / 'sample_pilot_log.csv'))
    assert p.returncode == 1, p.stdout + p.stderr


def test_verify_still_rejects_line_ending_changes(tmp_path):
    """Git must preserve fixture bytes; verification must not normalize customer files."""
    from .conftest import ROOT

    original = (EXAMPLES / "sample_pilot_log.csv").read_bytes()
    assert b"\r\n" not in original, "The checkout must honor .gitattributes eol=lf"
    changed = tmp_path / "crlf.csv"
    changed.write_bytes(original.replace(b"\n", b"\r\n"))
    p = cli("verify", str(ROOT / "tests" / "fixtures" / "web_report.json"), "--log", str(changed))
    assert p.returncode == 1
    assert "SHA-256 differs" in p.stderr


@pytest.mark.parametrize('gates,verdict,label,exit_code', [
    ('gates:\n  availability_min_pct: 90\n', 'GO', 'GO', 0),
    ('gates:\n  availability_min_pct: 92\n  mission_success_min_pct: 95\n  mtbf_min_hours: 200\n', 'CONDITIONAL_GO', 'CONDITIONAL GO', 2),
    ('gates:\n  availability_min_pct: 99\n', 'NO_GO', 'NO-GO', 1),
    ('gates: {}\n', None, 'NO VERDICT', 4),
])
def test_verdict_values_and_labels_across_output_formats(tmp_path, gates, verdict, label, exit_code):
    config = tmp_path / 'gates.yaml'
    config.write_text(gates)
    args = ('run', str(EXAMPLES / 'sample_pilot_log.csv'), '-g', str(config))
    json_run = cli(*args, '-f', 'json')
    assert json_run.returncode == exit_code
    report = json.loads(json_run.stdout)
    assert report['verdict'] == verdict
    assert report['verdict_label'] == label
    markdown = cli(*args, '-f', 'markdown')
    assert markdown.returncode == exit_code
    assert '**Verdict: {}**'.format(label) in markdown.stdout
    terminal = cli(*args)
    assert terminal.returncode == exit_code
    assert label in terminal.stdout
    if verdict in ('CONDITIONAL_GO', 'NO_GO'):
        assert verdict not in terminal.stdout
        assert verdict not in markdown.stdout


def test_blank_starter_config_is_valid_before_costs_are_entered(tmp_path):
    assert cli("init", str(tmp_path), "--blank").returncode == 0
    p = cli("run", str(EXAMPLES / "sample_pilot_log.csv"), "--gates", str(tmp_path / "acceptance_gates.yaml"), "--format", "json")
    assert p.returncode == 1, p.stdout + p.stderr
    report = json.loads(p.stdout)
    assert report["verdict"] == "NO_GO"
    assert report["gates_total"] == 5
    assert report["config"]["costs"]["robot_monthly_cost"] is None
