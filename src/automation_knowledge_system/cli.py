"""Operate the local knowledge server or call its authenticated API."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import BUNDLED
from .sdk import KnowledgeAPIError, KnowledgeClient, is_loopback


DEFAULT_URL = "http://127.0.0.1:8765"


def cli():
    parser = argparse.ArgumentParser(prog="automation-knowledge")
    parser.add_argument("--url", default=os.environ.get("AUTOMATION_KNOWLEDGE_URL", DEFAULT_URL))
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--data-dir", type=Path, required=True)
    serve.add_argument("--packages", type=Path, default=BUNDLED, help="package tree (default: installed wheel)")
    serve.add_argument("--principals", type=Path, required=True)
    serve.add_argument("--staging", type=Path)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8765, type=int)
    serve.add_argument("--build-index", action="store_true")
    commands.add_parser("health")
    commands.add_parser("rebuild")
    commands.add_parser("packages")
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--game-id")
    search.add_argument("--game-version")
    search.add_argument("--driver-id")
    search.add_argument("--driver-version")
    search.add_argument("--backend-id")
    search.add_argument("--backend-version")
    search.add_argument("--framework-version")
    search.add_argument("--protocol-version")
    search.add_argument("--project-id")
    search.add_argument("--limit", type=int, default=20)
    get = commands.add_parser("get")
    get.add_argument("knowledge_id")
    get.add_argument("--project-id")
    bundle = commands.add_parser("bundle")
    bundle.add_argument("session_id")
    bundle.add_argument("--revision", type=int)
    usage = commands.add_parser("record-usage")
    usage.add_argument("session_id")
    usage.add_argument("revision", type=int)
    usage.add_argument("event_id")
    usage.add_argument("actual_tokens", type=int)
    for name in ("plan", "activate"):
        cmd = commands.add_parser(name)
        cmd.add_argument("request_file", type=Path)
    return parser


def main(argv=None):
    parser = cli()
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            if not args.packages.is_dir():
                parser.error("provide --packages with the path to the knowledge packages")
            from .api import create_app
            from .governance import GovernanceError
            import uvicorn

            if not is_loopback(args.host):
                parser.error("serve accepts loopback hosts only")
            app = create_app(args.data_dir, args.packages, args.principals, staging_path=args.staging)
            if args.build_index:
                try:
                    app.state.governance.rebuild()
                except GovernanceError as exc:
                    parser.exit(1, f"{exc.code}: {exc}\n")
            uvicorn.run(app, host=args.host, port=args.port)
            return
        client = KnowledgeClient(args.url, os.environ.get("AUTOMATION_KNOWLEDGE_TOKEN", ""))
        if args.command == "health":
            result = client.request("GET", "system/health")
        elif args.command == "rebuild":
            result = client.request("POST", "index/rebuild", {})
        elif args.command == "packages":
            result = client.list_packages()
        elif args.command == "search":
            scope = {name: value for name, value in vars(args).items() if value and name in {
                "game_id", "game_version", "driver_id", "driver_version", "backend_id", "backend_version",
                "framework_version", "protocol_version",
            }}
            result = client.search_knowledge(args.query, scope=scope, project_id=args.project_id, limit=args.limit)
        elif args.command == "get":
            result = client.get_knowledge_unit(args.knowledge_id, **({"project_id": args.project_id} if args.project_id else {}))
        elif args.command == "bundle":
            result = client.get_context_bundle(args.session_id, revision=args.revision)
        elif args.command == "record-usage":
            result = client.record_context_usage(args.session_id, revision=args.revision, event_id=args.event_id,
                                                 actual_tokens=args.actual_tokens)
        else:
            request = json.loads(args.request_file.read_text(encoding="utf-8"))
            if not isinstance(request, dict):
                parser.error("Request file must contain a JSON object")
            result = client.create_activation_plan(request) if args.command == "plan" else client.activate_knowledge(request)
    except (KnowledgeAPIError, OSError, ValueError) as exc:
        parser.exit(1, f"{getattr(exc, 'code', 'error')}: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
