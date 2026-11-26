"""rovidence-eval: vendor-neutral robot pilot acceptance checks, using Rovidence's published methodology."""

__version__ = "0.1.0"

from .calculator import Baseline, Costs, Metrics, PilotInputs, compute_metrics, js_round, sum_inputs  # noqa: E402
from .csvlog import CSV_COLUMNS, OPTIONAL_COLUMNS, aggregate_weeks, parse_pilot_csv  # noqa: E402
from .evaluator import (  # noqa: E402
    GATE_DEFS,
    PilotDataError,
    evaluate_csv_text,
    evaluate_gates,
    evaluate_pilot_csv,
    evaluate_rows,
    load_config,
    verdict_for,
)
from .schemas import PilotConfig, PilotReport  # noqa: E402

__all__ = [
    "__version__",
    "Baseline",
    "Costs",
    "Metrics",
    "PilotInputs",
    "compute_metrics",
    "js_round",
    "sum_inputs",
    "CSV_COLUMNS",
    "OPTIONAL_COLUMNS",
    "aggregate_weeks",
    "parse_pilot_csv",
    "GATE_DEFS",
    "PilotDataError",
    "evaluate_csv_text",
    "evaluate_gates",
    "evaluate_pilot_csv",
    "evaluate_rows",
    "load_config",
    "verdict_for",
    "PilotConfig",
    "PilotReport",
]
