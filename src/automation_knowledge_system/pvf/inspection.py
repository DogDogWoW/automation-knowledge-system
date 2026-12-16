"""Offline maintenance orchestration. One isolated writer per version."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from uuid import uuid4

import yaml

from . import BUILDS, connect, digest, encode, metadata, query, sync
from .checks import comparisons, recheck
from .. import RESOURCES as REPO
from ..extraction.external import dossier
from ..acquisition import discover
from ..corrections import ledger_identity
from ..engine.assets import EngineError
from ..maintenance import HK, run
from ..maintenance.inquiries import investigate, invalidate


def topics(version):
    package = REPO / "packages/games/dnf"
    manifest = yaml.safe_load((package / "manifest.yaml").read_bytes())["package"]
    result = {}
    for domain in ("inventory", "item", "equipment", "quest", "dungeon"):
        path = package / "units" / version / "topics" / (domain+".yaml")
        unit = yaml.safe_load(path.read_bytes())
        if (unit["id"] != f"dnf.topic.{version.lower()}.{domain}" or unit["business"]["domain"] != domain
                or unit["scope"]["game_versions"] != [version]
                or unit["scope"]["client_builds"] != [BUILDS[version]]
                or unit["governance"]["status"] != "verified"):
            raise ValueError("Wrong topic scope or status")
        result[domain] = dict(id=unit["id"], revision=unit["revision"], digest=digest(path.read_text(encoding="utf8")),
                              package=manifest["id"]+"@"+manifest["version"])
    return result


def check_world(db):
    """Check published reference anchors without using model candidates or granting approval."""
    version = metadata(db)["scope"]["version"]
    data = json.loads((REPO / "docs/dnf/world.json").read_bytes())
    templates = data["checks"][version]
    errors = []
    for kind, code, name, fields in templates:
        row = db.execute("SELECT name,fields FROM objects WHERE kind=? AND id=? AND status='parsed'",
                         (kind, code)).fetchone()
        if not row or row[0] != name:
            errors.append([kind, code, "name"])
            continue
        found = json.loads(row[1])
        for field, values in fields.items():
            if found.get(field) != [values]:
                errors.append([kind, code, field])
    for code, path in data["npc"].items():
        row = db.execute("SELECT path FROM objects WHERE kind='npc' AND id=? AND status='listed'",
                         (int(code),)).fetchone()
        if not row or row[0] != path:
            errors.append(["npc", int(code), "path"])
    return dict(templates=len(templates), npc=len(data["npc"]), errors=errors, auto_publish=False)


def collect(root, config, weekly):
    sources = list(discover(REPO/"docs/dnf", config.get("roots", {})))
    sources.extend(s for s in config.get("sources", []) if s["kind"] != "public")
    if config.get("inbox"):
        for version in BUILDS:
            folder = root/"inbox"/version
            for path in sorted(folder.glob("*.md")):
                if not path.is_file() or path.resolve().parent != folder.absolute():
                    raise ValueError("Unexpected external document link")
                sources.append(dict(id="inbox/"+version+"/"+digest(path.name), version=version,
                                    build=BUILDS[version], kind="markdown", format="dnf-topics", path=str(path)))
    if len({s["id"] for s in sources}) != len(sources):
        raise ValueError("Duplicate source")
    revisions = {}
    for source in sources:
        if source["kind"] == "git" and source.get("repository") in config.get("follow", []):
            repo = source["root"]
            if repo not in revisions:
                revisions[repo] = subprocess.check_output(
                    ["git", "-C", repo, "rev-parse", "--verify", "HEAD^{commit}"], text=True).strip()
            source["revision"] = revisions[repo]
    report = run(root/"acquisition.sqlite3", sources, selected_only=True, mode="weekly" if weekly else "sync")
    active = {s["id"] for s in sources}
    candidates = report["candidates"]
    feedback = dossier(candidates, {s["id"] for s in sources if s.get("format") == "dnf-topics"})
    if feedback or (root/"feedback.json").exists():
        publish(root, feedback, "feedback.json")
    jobs = {k: v for k, v in report["jobs"].items() if k in active}
    return candidates, dict(sources=len(jobs), candidates=len(candidates),
                            feedback=len(feedback), topics=len({(r["source"], r["heading"]) for r in feedback}),
                            changed=sum(j["changed"] or 0 for j in jobs.values()),
                            revisions=report["revisions"], failed=sorted(k for k, j in jobs.items() if j["status"] != "ready"),
                            review=sum(bool(c["issues"]) for c in candidates),
                            unscoped=sum(c["version"] not in BUILDS for c in candidates),
                            cursors={k: v["cursor"] for k, v in jobs.items() if "cursor" in v})


def audit(db):
    # Group unresolved/ambiguous foreign references; a directory can contain historical IDs.
    results = {}
    for tag, total, unresolved in db.execute("""
        SELECT tag,count(*),sum((SELECT count(*) FROM objects o WHERE o.id=e.code AND o.status!='missing'
           AND o.kind IN (CASE target WHEN 'item' THEN 'equipment' ELSE target END,
                          CASE target WHEN 'item' THEN 'stackable' ELSE target END)) != 1)
        FROM edges e GROUP BY tag ORDER BY tag"""):
        results[tag] = dict(total=total, unresolved=unresolved)
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("Index failed integrity check")
    return results


def inspect(root, versions, *, weekly=False):
    config = json.loads((root/"sources.json").read_text(encoding="utf-8-sig"))
    profiles = {entry["version"]: entry for entry in config["sources"]}
    if len(profiles) != len(config["sources"]) or not set(versions) <= profiles.keys():
        raise ValueError("Missing or duplicate version profile")
    candidates, acquisition = collect(root, config.get("acquisition", {}), weekly)
    result = dict(time=datetime.now(HK).isoformat(), mode="weekly" if weekly else "sync",
                  acquisition=acquisition, versions={}, ok=not acquisition["failed"])
    for version in versions:
        path = root/(version+".sqlite3")
        try:
            source = sync(path, **profiles[version])
            units = topics(version)
            with connect(path, **source["scope"], write=True) as db:
                if metadata(db)["generation"] != source["generation"]:
                    raise ValueError("Concurrent PVF update")
                probes = comparisons(config.get("comparisons", []), source["scope"], acquisition["cursors"])
                checks = recheck(db, candidates, force=weekly, topics=units, probes=probes)
                report = dict(source=source, checks=checks, topics=units, world=check_world(db))
                if weekly:
                    report["relations"] = audit(db)
            report["current"] = not (acquisition["failed"] or report["world"]["errors"] or checks["pending"]
                    or source["missing"] or checks["counts"].get("matched", 0) != checks["checked"]
                    or any("changed_source" in r["rule"].get("issues", ()) for r in checks["results"]))
            if not report["current"]:
                result["ok"] = False
                invalidate(root, version)
                report["inquiries"] = []
            else:
                report["inquiries"] = investigate(root, version, candidates)
            result["versions"][version] = report
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, EngineError, subprocess.SubprocessError) as exc:
            result["ok"] = False
            result["versions"][version] = dict(failed=type(exc).__name__, current=False)
            invalidate(root, version)
    return result


def publish(root, report, name="latest.json"):
    # Write a single complete receipt. On failure do not leave a stale success as latest.
    tmp = root/(uuid4().hex+".tmp")
    tmp.write_text(encode(report)+"\n", encoding="utf8")
    os.replace(tmp, root/name)


def summary(report):
    acquisition = dict(report["acquisition"])
    acquisition.pop("cursors", None)
    versions = {}
    for version, item in report["versions"].items():
        if item.get("failed"):
            versions[version] = item
            continue
        source, checks = item["source"], item["checks"]
        versions[version] = dict(current=item.get("current", report["ok"]),
                                 generation=source["generation"], reused=source["reused"],
                                 objects=sum(source["counts"].values()), edges=source["edges"],
                                 checks=checks["counts"], comparisons=checks["comparisons"],
                                 inquiries=len(item.get("inquiries", [])),
                                 world_errors=len(item["world"]["errors"]) if "world" in item else None,
                                 compared=checks["compared"], rerun=checks["rerun"], pending=len(checks["pending"]))
    return dict(report, acquisition=acquisition, versions=versions)


def command(root, mode, version=None, *, all_versions=False, **selector):
    root = Path(root).resolve(strict=True)
    if bool(version) == all_versions or version and version not in BUILDS:
        raise ValueError("Specify one version or --all")
    if mode in ("sync", "weekly"):
        selected = list(BUILDS) if all_versions else [version]
        ledger = dict(scope="resource_inspection", ledger_sha256=None)
        try:
            ledger = ledger_identity("resource_inspection")
            report = inspect(root, selected, weekly=mode == "weekly")
        except Exception as exc:
            for name in selected:
                invalidate(root, name)
            failed = {name: dict(failed=type(exc).__name__, current=False) for name in selected}
            report = dict(mode=mode, time=datetime.now(HK).isoformat(), acquisition={}, versions=failed,
                          ok=False, failed=type(exc).__name__)
        report["ledger"] = ledger
        report["invalidated_versions"] = [v for v, item in report["versions"].items() if not item["current"]]
        publish(root, report)
        return summary(report)
    if mode == "status":
        report = summary(json.loads((root/"latest.json").read_bytes()))
        if version:
            if version not in report["versions"]:
                return dict(report, ok=False, versions={}, failed=report.get("failed", "not_in_last_run"))
            report["versions"] = {version: report["versions"][version]}
        return report
    if not version:
        raise ValueError("Specify one version")
    with connect(root/(version+".sqlite3"), version, BUILDS[version]) as db:
        if mode == "query":
            result = query(db, **selector)
            latest = root/"latest.json"
            last = json.loads(latest.read_bytes()) if latest.exists() else {}
            receipt = last.get("versions", {}).get(version, {})
            result["last_check"] = ("failed" if receipt and not receipt.get("current", last.get("ok"))
                                     or last.get("failed") and not last.get("versions") else
                                     "indexed" if receipt.get("source", {}).get("generation") ==
                                     result["source"]["generation"] else "historical")
            return result
        if mode == "changes":
            return dict(source=metadata(db), changes=[dict(kind=k, id=i, change=c) for k, i, c in
                db.execute("SELECT * FROM delta ORDER BY kind,id LIMIT 100")])
        raise ValueError("Unknown inspection mode")
