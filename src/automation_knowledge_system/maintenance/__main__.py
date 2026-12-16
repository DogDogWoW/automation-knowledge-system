"""python -m automation_knowledge_system.maintenance sync --state ... --config ..."""
import argparse
import json
from pathlib import Path

from .. import RESOURCES
from . import run
from ..acquisition import discover

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("mode", choices=("preview", "sync", "weekly", "status"))
parser.add_argument("--state", type=Path, required=True)
parser.add_argument("--config", type=Path)
parser.add_argument("--web", action="store_true")
parser.add_argument("--output", type=Path)
args = parser.parse_args()
config = json.loads(args.config.read_bytes()) if args.config else {}
sources = list(discover(RESOURCES / "docs/dnf", config.get("roots", {}), web=args.web))
sources.extend(s for s in config.get("sources", []) if args.web or s["kind"] != "public")
if len({s["id"] for s in sources}) != len(sources):
    parser.error("Duplicate source ID")
report = run(args.state.resolve(), sources, mode=args.mode)
if args.output:
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
failures = {k: r["status"] for k, r in report["jobs"].items() if r["status"] != "ready"}
print(json.dumps(dict(sources=len(report["jobs"]), failed=failures, candidates=len(report["candidates"]),
                      changed=sum(report["jobs"][s["id"]]["changed"] or 0 for s in sources
                                  if args.mode != "status"), revisions=report["revisions"])))
if args.mode != "status" and any(source["id"] in failures for source in sources):
    raise SystemExit(1)
