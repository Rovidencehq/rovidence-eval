"""Exercise an installed wheel outside the checkout, including bundled examples."""
import json
import subprocess
import tempfile
from importlib.metadata import version
from pathlib import Path

import rovidence_eval


def run(*args, expected=0, cwd):
    result = subprocess.run(["rovidence-eval", *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != expected:
        raise AssertionError(result.stdout + result.stderr)
    return result.stdout


assert rovidence_eval.__version__ == version("rovidence-eval")
with tempfile.TemporaryDirectory() as directory:
    cwd = Path(directory)
    assert version("rovidence-eval") in run("--version", cwd=cwd)
    run("init", cwd=cwd)
    output = run("run", "sample_pilot_log.csv", "--gates", "acceptance_gates.yaml",
                 "--format", "json", "--out", "report.json", expected=2, cwd=cwd)
    assert json.loads(output)["verdict"] == "CONDITIONAL_GO"
    run("verify", "report.json", "--log", "sample_pilot_log.csv", cwd=cwd)
    assert json.loads(run("schema", "config", cwd=cwd))["type"] == "object"
print("Installed distribution smoke test passed.")
