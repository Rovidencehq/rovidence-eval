"""Version detection must release only actual, increasing version changes."""
import runpy
from pathlib import Path

import pytest

helpers = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "detect_release.py"))
change = helpers["release_change"]


def source(version):
    return '__version__ = {!r}\n'.format(version)


def test_unchanged_version_does_not_release():
    assert change(source("0.1.0") + "# unrelated edit\n", source("0.1.0")) == {"changed": "false"}


def test_bump_and_first_version_create_matching_tag():
    expected = {"changed": "true", "tag": "v0.2.0", "prerelease": "false"}
    assert change(source("0.2.0"), source("0.1.0")) == expected
    assert change(source("0.2.0"), None) == expected


@pytest.mark.parametrize("version", ["0.2.0rc1", "0.2.0.dev1"])
def test_prereleases_are_labelled(version):
    assert change(source(version), source("0.1.0"))["prerelease"] == "true"


def test_downgrade_is_rejected():
    with pytest.raises(ValueError, match="must increase"):
        change(source("0.1.0"), source("0.2.0"))


@pytest.mark.parametrize("value", ["not-a-version", "v0.2.0", 123])
def test_invalid_or_noncanonical_version_is_rejected(value):
    with pytest.raises(ValueError):
        change(source(value), source("0.1.0"))
