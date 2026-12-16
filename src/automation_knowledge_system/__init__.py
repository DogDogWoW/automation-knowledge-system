"""Local knowledge service and its client interfaces."""
import json
from pathlib import Path

RESOURCES = Path(__file__).resolve().with_name("_bundled")
BUNDLED = RESOURCES / "packages"
if not BUNDLED.is_dir():
    RESOURCES = Path(__file__).resolve().parents[2]
BUILDS = json.loads(Path(__file__).with_name("client_builds.json").read_bytes())
