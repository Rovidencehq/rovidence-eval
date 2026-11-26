"""rovidence-eval command line: init, run, verify, push, schema."""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.error
import urllib.request
from enum import Enum
from importlib import resources
from pathlib import Path
from typing import List, Optional

import typer
from pydantic import ValidationError
from rich.console import Console

from . import __version__
from .csvlog import CSV_COLUMNS, COLUMN_HELP, OPTIONAL_COLUMNS, parse_pilot_csv, rows_to_csv
from .evaluator import PilotDataError, evaluate_csv_text, load_config, report_digest, _canonical
from .report import render_table, to_json, to_markdown
from .schemas import PilotConfig, PilotReport

EXIT_GO, EXIT_NO_GO, EXIT_CONDITIONAL, EXIT_BAD_DATA, EXIT_NO_GATES, EXIT_USAGE = 0, 1, 2, 3, 4, 64
VERDICT_EXIT = {"GO": EXIT_GO, "NO_GO": EXIT_NO_GO, "CONDITIONAL_GO": EXIT_CONDITIONAL}
WEB_TOOL = "https://rovidence.com/tools/robot-pilot-evaluator"
DEFAULT_GATES = "acceptance_gates.yaml"
PUSH_MAX_ROWS = 250

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    rich_markup_mode=None,
    help=(
        "Score a robot pilot against its acceptance gates using Rovidence's published methodology.\n\n"
        f"Exit codes for `run`: 0 GO, 2 CONDITIONAL GO, 1 NO-GO, 3 invalid data, 4 no gates.\n\nPrefer a browser? {WEB_TOOL}"
    ),
)
out = Console()
err = Console(stderr=True)


class Format(str, Enum):
    table = "table"
    json = "json"
    markdown = "markdown"


def _version(value: bool) -> None:
    if value:
        out.print(f"rovidence-eval {__version__}")
        raise typer.Exit()


@app.callback()
def _main(version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="Show the version and exit.")) -> None:
    pass


def _read_log(log: str) -> bytes:
    if log == "-":
        return sys.stdin.buffer.read()
    p = Path(log)
    if not p.is_file():
        err.print(f"[red]No such file:[/red] {log}")
        raise typer.Exit(EXIT_USAGE)
    return p.read_bytes()


def _load_config(gates: Optional[Path]) -> PilotConfig:
    path = gates
    if path is None and Path(DEFAULT_GATES).is_file():
        path = Path(DEFAULT_GATES)
    if path is None:
        return PilotConfig()
    if not path.is_file():
        err.print(f"[red]No such file:[/red] {path}")
        raise typer.Exit(EXIT_USAGE)
    try:
        return load_config(path)
    except ValidationError as e:
        err.print(f"[red]{path} is not a valid pilot config:[/red]")
        for x in e.errors():
            loc = ".".join(str(p) for p in x["loc"])
            hint = " (unknown key — check the spelling; `rovidence-eval schema config` lists every key)" if x["type"] == "extra_forbidden" else ""
            err.print(f"  {loc}: {x['msg']}{hint}")
        raise typer.Exit(EXIT_BAD_DATA)
    except Exception as e:  # YAML/JSON syntax
        err.print(f"[red]Could not read {path}:[/red] {e}")
        raise typer.Exit(EXIT_BAD_DATA)


def _print_data_errors(e: PilotDataError, source: str) -> None:
    err.print(f"[red]{source} failed validation ({len(e.errors)} problem{'s' if len(e.errors) != 1 else ''}). Nothing was evaluated.[/red]")
    for line in e.errors[:50]:
        err.print(f"  {line}", highlight=False)
    if len(e.errors) > 50:
        err.print(f"  … and {len(e.errors) - 50} more")
    if e.result.missing_columns:
        err.print("Run `rovidence-eval schema columns` to see the expected columns.")


@app.command()
def run(
    log: str = typer.Argument(..., help="Pilot log CSV (one row per shift or day). Use - for stdin."),
    gates: Optional[Path] = typer.Option(None, "--gates", "-g", help=f"Pilot config YAML/JSON. Defaults to ./{DEFAULT_GATES} if present."),
    fmt: Format = typer.Option(Format.table, "--format", "-f", help="Output on stdout."),
    out_path: Optional[Path] = typer.Option(None, "--out", "-o", help="Also write the report to a file: .md for Markdown, anything else JSON."),
    weeks: bool = typer.Option(False, "--weeks", "-w", help="Show the week-by-week table (table format)."),
) -> None:
    """Evaluate a pilot log against its acceptance gates and print a Go/No-Go scorecard."""
    raw = _read_log(log)
    config = _load_config(gates)
    try:
        report = evaluate_csv_text(raw.decode("utf-8-sig"), config, input_bytes=raw)
    except UnicodeDecodeError:
        err.print("[red]The log isn't UTF-8 text. Export it from Excel as 'CSV UTF-8'.[/red]")
        raise typer.Exit(EXIT_BAD_DATA)
    except PilotDataError as e:
        _print_data_errors(e, "stdin" if log == "-" else log)
        raise typer.Exit(EXIT_BAD_DATA)

    if fmt is Format.json:
        sys.stdout.write(to_json(report))
    elif fmt is Format.markdown:
        sys.stdout.write(to_markdown(report))
    else:
        render_table(report, out, show_weeks=weeks)
    if out_path:
        out_path.write_text(to_markdown(report) if out_path.suffix.lower() in (".md", ".markdown") else to_json(report), encoding="utf-8")
        err.print(f"Report written to {out_path}", style="dim")
    global _verdict_exit
    _verdict_exit = True
    if report.verdict is None:
        raise typer.Exit(EXIT_NO_GATES)
    raise typer.Exit(VERDICT_EXIT[report.verdict])


@app.command()
def init(
    directory: Path = typer.Argument(Path("."), help="Where to write the files."),
    blank: bool = typer.Option(False, "--blank", help="Write an empty log template and gates skeleton instead of the sample pilot."),
    force: bool = typer.Option(False, "--force", help="Overwrite existing files."),
) -> None:
    """Write a starter acceptance_gates.yaml and pilot log CSV."""
    directory.mkdir(parents=True, exist_ok=True)
    files = {
        DEFAULT_GATES: _resource("blank_gates.yaml" if blank else "acceptance_gates.yaml"),
        "pilot_log.csv" if blank else "sample_pilot_log.csv": ",".join([*CSV_COLUMNS, *OPTIONAL_COLUMNS]) + "\n" if blank else _resource("sample_pilot_log.csv"),
    }
    for name, content in files.items():
        p = directory / name
        if p.exists() and not force:
            err.print(f"[yellow]Skipped {p}: it already exists (use --force to overwrite).[/yellow]")
            continue
        p.write_text(content, encoding="utf-8")
        out.print(f"Wrote {p}")
    if not blank:
        out.print("\nTry it:  rovidence-eval run sample_pilot_log.csv --gates acceptance_gates.yaml")
        out.print("The sample is generated demo data for a 12-week AMR pilot (it reproduces rovidence.com/sample-report).", style="dim")


def _resource(name: str) -> str:
    return resources.files("rovidence_eval").joinpath("data").joinpath(name).read_text(encoding="utf-8")


@app.command()
def verify(
    report_path: Path = typer.Argument(..., help="A JSON report written by `run --out` or the web tool."),
    log: Optional[str] = typer.Option(None, "--log", "-l", help="The pilot log the report claims to be built from."),
    gates: Optional[Path] = typer.Option(None, "--gates", "-g", help="Config to re-run with. Defaults to the config embedded in the report."),
) -> None:
    """Check a report hasn't been edited, and (with --log) that it reproduces from the log."""
    try:
        raw_json = json.loads(report_path.read_text(encoding="utf-8"))
        report = PilotReport.model_validate(raw_json)
    except Exception as e:
        err.print(f"[red]Not a rovidence-eval report:[/red] {e}")
        raise typer.Exit(EXIT_BAD_DATA)
    ok = True
    if not report.integrity or report.integrity.report_sha256 != report_digest(raw_json):
        err.print("[red]✗ Report hash does not match its contents: the report was edited after it was generated.[/red]")
        ok = False
    else:
        out.print("✓ Report hash matches its contents.")
    embedded_config = PilotConfig.model_validate(report.config)
    expected_config_hash = hashlib.sha256(_canonical(embedded_config.model_dump(mode="json"))).hexdigest()
    if not report.integrity or report.integrity.config_sha256 != expected_config_hash:
        err.print("[red]✗ Config hash does not match the report's config.[/red]")
        ok = False
    if log:
        raw = _read_log(log)
        if report.integrity and report.integrity.input_sha256 and report.integrity.input_sha256 != hashlib.sha256(raw).hexdigest():
            err.print("[red]✗ The log's SHA-256 differs from the one in the report: this is not the same file.[/red]")
            ok = False
        config = _load_config(gates) if gates else PilotConfig.model_validate(report.config)
        try:
            again = evaluate_csv_text(raw.decode("utf-8-sig"), config, input_bytes=raw)
        except PilotDataError as e:
            _print_data_errors(e, log)
            raise typer.Exit(EXIT_BAD_DATA)
        original = report.model_dump(mode="json", by_alias=True)
        reproduced = again.model_dump(mode="json", by_alias=True)
        # These describe the producer, not the evaluated pilot. All other fields must reproduce.
        excluded = {"tool", "generated_at", "evidence_note", "integrity"}
        differences = [key for key in original if key not in excluded and original[key] != reproduced[key]]
        if not differences:
            out.print(f"✓ Re-running the log gives the same verdict ({again.verdict_label}) and all calculated report results.")
        else:
            err.print(f"[red]✗ Re-running the log differs in: {', '.join(differences)}.[/red]")
            ok = False
    raise typer.Exit(0 if ok else 1)


@app.command()
def push(
    log: str = typer.Argument(..., help="Pilot log CSV to send to your Rovidence evaluation."),
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="ROVIDENCE_API_KEY", help="Evaluation API key (or set ROVIDENCE_API_KEY)."),
    url: str = typer.Option("https://rovidence.com", "--url", envvar="ROVIDENCE_URL", help="Rovidence base URL."),
    mapping: Optional[str] = typer.Option(None, "--mapping", help="Name of a column mapping saved in Rovidence; sends the file as-is."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate and show what would be sent, without sending."),
) -> None:
    """Send pilot rows to a private Rovidence evaluation via the upload API.

    Rows go to the one evaluation the key belongs to; nothing is published. Create a key on the
    evaluation's scorecard page. Resending the same rows is safe (same date and shift replaces).
    """
    raw = _read_log(log)
    text = raw.decode("utf-8-sig")
    if mapping:
        lines = text.strip().splitlines()
        header, body = lines[0], [x for x in lines[1:] if x.strip()]
        chunks = ["\n".join([header, *body[i : i + PUSH_MAX_ROWS]]) + "\n" for i in range(0, len(body), PUSH_MAX_ROWS)]
    else:
        parsed = parse_pilot_csv(text)
        if not parsed.ok or not parsed.rows:
            if parsed.ok:
                parsed.errors.append("No data rows.")
            _print_data_errors(PilotDataError(parsed), log)
            raise typer.Exit(EXIT_BAD_DATA)
        chunks = [rows_to_csv(parsed.rows[i : i + PUSH_MAX_ROWS]) for i in range(0, len(parsed.rows), PUSH_MAX_ROWS)]
    endpoint = url.rstrip("/") + "/api/v1/pilot-data"
    out.print(f"{len(chunks)} request{'s' if len(chunks) != 1 else ''} to {endpoint}")
    if dry_run:
        raise typer.Exit(0)
    if not api_key:
        err.print("[red]No API key. Pass --api-key or set ROVIDENCE_API_KEY.[/red]")
        raise typer.Exit(EXIT_USAGE)
    for i, chunk in enumerate(chunks, 1):
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "text/csv", "X-Source-System": f"rovidence-eval/{__version__}"}
        if mapping:
            headers["X-Rovidence-Mapping"] = mapping
        req = urllib.request.Request(endpoint, data=chunk.encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read().decode("utf-8") or "{}")
            except ValueError:
                body = {}
            err.print(f"[red]Request {i} rejected ({e.code}): {body.get('error', e.reason)}[/red]")
            for d in body.get("details", []):
                err.print(f"  {d}")
            raise typer.Exit(1)
        except urllib.error.URLError as e:
            err.print(f"[red]Could not reach {endpoint}: {e.reason}[/red]")
            raise typer.Exit(1)
        out.print(f"  {i}/{len(chunks)}: stored {body.get('rowsStored')} rows; weeks updated {body.get('weeksUpdated')}")


class SchemaKind(str, Enum):
    config = "config"
    columns = "columns"
    report = "report"


@app.command()
def schema(kind: SchemaKind = typer.Argument(SchemaKind.columns, help="columns (the CSV), config (acceptance_gates.yaml) or report (JSON output).")) -> None:
    """Print the JSON Schema for the pilot log columns, the config, or the report."""
    if kind is SchemaKind.config:
        doc = PilotConfig.model_json_schema(by_alias=False)
    elif kind is SchemaKind.report:
        doc = PilotReport.model_json_schema(by_alias=True)
    else:
        doc = log_row_schema()
    sys.stdout.write(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def log_row_schema() -> dict:
    integer = {"assigned_tasks", "completed_tasks", "failures", "interventions", "charging_events", "safety_events"}
    props = {}
    for c in [*CSV_COLUMNS, *OPTIONAL_COLUMNS]:
        if c == "date":
            props[c] = {"type": "string", "format": "date", "description": COLUMN_HELP[c]}
        elif c in ("shift", "failure_causes", "intervention_causes"):
            props[c] = {"type": "string", "description": COLUMN_HELP[c]}
        elif c == "ambient_temp_c":
            props[c] = {"type": ["number", "null"], "description": COLUMN_HELP[c]}
        else:
            props[c] = {"type": "integer" if c in integer else "number", "minimum": 0, "description": COLUMN_HELP[c]}
    props["operating_hours"]["exclusiveMinimum"] = 0
    props["operating_hours"].pop("minimum")
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Rovidence pilot log row",
        "description": "One row of a pilot log CSV: one shift or one day, fleet totals. Same format as the Rovidence scorecard import.",
        "type": "object",
        "required": list(CSV_COLUMNS),
        "properties": props,
    }


_verdict_exit = False


def main(argv: Optional[List[str]] = None) -> None:
    """Entry point. Command-line usage errors exit 64, so they never look like CONDITIONAL GO (2)."""
    try:
        app(args=argv, prog_name="rovidence-eval")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if code == 2 and not _verdict_exit:
            code = EXIT_USAGE
        sys.exit(code)


if __name__ == "__main__":  # pragma: no cover
    main()
