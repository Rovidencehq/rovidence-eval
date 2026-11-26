"""Detect an increasing package version across a push without importing the package."""
import ast
import os
import subprocess
from pathlib import Path

from packaging.version import Version

VERSION_FILE = "src/rovidence_eval/__init__.py"


def read_version(source):
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
            value = ast.literal_eval(node.value)
            if not isinstance(value, str) or str(Version(value)) != value:
                raise ValueError("__version__ must be a normalized Python package version string")
            return value
    raise ValueError("Missing __version__")


def release_change(current, previous):
    version = read_version(current)
    old = read_version(previous) if previous else None
    if version == old:
        return {"changed": "false"}
    if old is not None and Version(version) <= Version(old):
        raise ValueError("Release version must increase: {} -> {}".format(old, version))
    return {"changed": "true", "tag": "v" + version,
            "prerelease": str(Version(version).is_prerelease or Version(version).is_devrelease).lower()}


def main():
    before = os.environ.get("BEFORE_SHA", "")
    previous = None
    if before and set(before) != {"0"}:
        files = subprocess.check_output(["git", "ls-tree", "--name-only", before, "--", VERSION_FILE], text=True)
        if files.strip():
            previous = subprocess.check_output(["git", "show", before + ":" + VERSION_FILE], text=True)
    outputs = release_change(Path(VERSION_FILE).read_text(encoding="utf-8"), previous)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key, value in outputs.items():
            stream.write("{}={}\n".format(key, value))
    print(outputs)


if __name__ == "__main__":
    main()
