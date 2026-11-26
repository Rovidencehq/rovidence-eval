"""Check built metadata and an optional GitHub release tag before publishing."""
import os
import zipfile
from email.parser import Parser
from pathlib import Path

root = Path(__file__).resolve().parents[1]
wheels = list((root / "dist").glob("*.whl"))
if len(wheels) != 1:
    raise SystemExit("Expected exactly one wheel in dist/. Clean dist/ and rebuild.")
with zipfile.ZipFile(wheels[0]) as wheel:
    metadata = Parser().parsestr(wheel.read(next(n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))).decode())
version = metadata["Version"]
tag = os.environ.get("RELEASE_TAG", "")
if tag and tag != "v" + version:
    raise SystemExit("Release tag {!r} must match built version v{}".format(tag, version))
print("Distribution version {}{}".format(version, " matches " + tag if tag else " (no release tag to check)"))
