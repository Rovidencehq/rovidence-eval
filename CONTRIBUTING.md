# Contributing

Run these commands from the CLI repository root with Python 3.9 or later, preferably in a virtual environment:

```sh
python -m pip install -e ".[test]"
python -m pytest -q
```

The tests compare results against vectors generated from the Rovidence web app’s TypeScript engine (`tests/fixtures/ts_vectors.json`). After changing the methodology, regenerate the vectors and check that the Python implementation matches. With both repositories checked out side by side and the web dependencies installed:

```sh
cd ../rovidence-web
node --import tsx ../rovidence-eval/tools/gen_vectors.mts ../rovidence-eval/tests/fixtures/ts_vectors.json
cd ../rovidence-eval
python -m pytest -q
```

Keep input validation, formulas, verdict values and display labels consistent with the web app. Add regression tests for changes in behavior.

Maintainers: see the [release guide](docs/releasing.md).
