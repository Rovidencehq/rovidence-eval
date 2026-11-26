# Releasing

The package version is defined once, as `__version__` in `src/rovidence_eval/__init__.py`.

1. Increase the version and merge the change into the repository’s default branch.
2. The **Publish to PyPI** workflow runs CI, builds and tests the distributions, checks the version, creates the matching GitHub tag and release, and publishes the tested artifacts to PyPI.
3. Confirm that the workflow succeeded and the new version appears on PyPI.

GitHub’s `pypi` environment must allow deployments from the default branch. PyPI’s Trusted Publisher must match this repository, workflow filename `release.yml`, and environment `pypi`. If the environment requires a reviewer, approve the publishing job.

If publishing fails, inspect the workflow error and rerun failed jobs after fixing the cause. An uploaded PyPI version cannot be replaced; changes to a published package need a new version. Do not move existing release tags to another commit.
