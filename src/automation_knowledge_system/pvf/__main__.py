"""Offline PVF lookup, incremental sync and scoped inspection."""
import argparse
import json
import os
from pathlib import Path

from . import BUILDS, KINDS
from .inspection import command


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("sync", "weekly", "query", "changes", "status"))
    parser.add_argument("--root", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--game-version", choices=BUILDS)
    group.add_argument("--all", action="store_true")
    parser.add_argument("--kind", choices=KINDS)
    parser.add_argument("--id", type=int)
    parser.add_argument("--name")
    parser.add_argument("--attribute")
    parser.add_argument("--value", type=json.loads, help="JSON integer or quoted string")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--limit", type=int, default=10)
    opt = parser.parse_args(argv)
    if opt.mode == "query" and (not opt.kind or opt.reverse and opt.id is None):
        parser.error("query requires --kind and reverse requires --id")
    os.environ.setdefault("DNF_KNOWLEDGE_CORRECTIONS", str(opt.root.resolve()/"corrections.sqlite3"))
    result = command(opt.root, opt.mode, opt.game_version, all_versions=opt.all,
                     kind=opt.kind, code=opt.id, name=opt.name, attribute=opt.attribute,
                     value=opt.value, reverse=opt.reverse, limit=opt.limit)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
