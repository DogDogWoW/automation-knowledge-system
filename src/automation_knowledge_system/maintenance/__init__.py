"""Incremental, local candidate queue. Changes never alter published knowledge."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
import subprocess

from .. import corrections
from ..acquisition import read
from ..extraction import external
from ..engine.storage import markdown_sections
from ..extraction import claims, digest, VERSIONS

HK = timezone(timedelta(hours=8))


def sections(source, text, old):
    seen, result, changed = {}, {}, 0
    for heading, first, _, body in markdown_sections(text):
        topic = None
        if source["kind"] == "markdown" and source.get("format") == "dnf-topics":
            topic = external.TOPIC.match(heading)
            if not topic:
                continue
        seen[heading] = seen.get(heading, 0) + 1
        key = digest(heading + "/" + str(seen[heading]))
        previous = old.get(key)
        fingerprint = digest(body)
        if previous and previous["digest"] == fingerprint:
            result[key] = dict(previous, start=first)
            continue
        changed += 1
        items = list(claims(body, version=source.get("version"),
                            domain=external.DOMAINS[topic[2]] if topic else source.get("domain")))
        for item in items:
            item["grade"] = "inspected" if source["kind"] == "git" else "reference"
            item["status"] = "candidate"
            if topic:
                external.annotations(item, body)
            elif source["kind"] == "markdown":
                item["citations"] = re.findall(r"https://[^\s）)]+", body)[:10]
            if source["kind"] == "markdown" and not item["citations"]:
                item["issues"].append("missing_source")
            if source["kind"] == "public" and (not source.get("published") or not source.get("period")
                    or source["published"][:7] > source["period"][:7]):
                item["issues"].append("period")
        result[key] = dict(start=first, digest=fingerprint, items=items)
    return result, changed + len(old.keys() - result.keys())


def update(db, source, *, inspect=False):
    key = source["id"]
    row = db.execute("SELECT payload FROM sources WHERE id=?", (key,)).fetchone()
    old = json.loads(row[0]) if row else {}
    identity = {k: v for k, v in source.items() if k not in ("root", "revision")}
    identity["extractor_revision"] = 4
    if source.get("version") not in VERSIONS and not (source["kind"] == "markdown" and not source.get("version")):
        raise ValueError("Unsupported version")
    same = old.get("identity") == identity
    text, cursor = read(source, old["cursor"] if same else {})
    data = old.get("sections", {}) if same else {}
    changed = 0
    if text is not None:
        data, changed = sections(source, text, data)
    if source["kind"] == "markdown" and source.get("format") == "dnf-topics" and not data:
        raise ValueError("No supported version topics")
    result = dict(identity=identity, cursor=cursor, sections=data)
    # Queue only affected business domains, including removed sections and prior relationships.
    if changed:
        previous = old.get("sections", {})
        keys = {k for k in data.keys() | previous.keys()
                if data.get(k, {}).get("digest") != previous.get(k, {}).get("digest") or not same}
        affected = {d for snapshot in (data, previous) for k in keys for part in snapshot.get(k, {}).get("items", ())
                    for d in (part["domain"], *part["related"])}
        result["revalidate"] = sorted(affected)
    else:
        result["revalidate"] = old.get("revalidate", [])
    if inspect or changed:
        result["checks"] = {"locations": all(s["start"] > 0 for s in data.values()),
                            "scoped": all(c["version"] for s in data.values() for c in s["items"])}
        result["review"] = "directed_offline" if all(result["checks"].values()) else "scope_review"
    else:
        for field in ("review", "checks"):
            if field in old:
                result[field] = old[field]
    if result != old:
        db.execute("INSERT OR REPLACE INTO sources VALUES (?,?)", (key, json.dumps(result, ensure_ascii=False)))
    return changed


def run(path, sources, *, mode="sync", now=None, selected_only=False):
    moment = (now or datetime.now(HK)).astimezone(HK)
    with closing(sqlite3.connect(":memory:" if mode == "preview" else path)) as db:
        if mode == "preview" and path.exists():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as current:
                current.backup(db)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sources(id PRIMARY KEY,payload);
            CREATE TABLE IF NOT EXISTS jobs(id PRIMARY KEY,status,changed,stamp);
            CREATE TABLE IF NOT EXISTS revisions(id,stamp,old);
            CREATE TRIGGER IF NOT EXISTS remember BEFORE DELETE ON sources BEGIN
                INSERT INTO revisions VALUES (old.id,datetime('now'),old.payload);
            END;
            PRAGMA recursive_triggers=ON;
        """)
        updated = set()
        for source in sources if mode != "status" else ():
            updated.add(source["id"])
            try:
                with db:
                    changed = update(db, source, inspect=mode == "weekly")
                    db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)",
                               (source["id"], "ready", changed, moment.isoformat()))
            except (ValueError, OSError, KeyError, LookupError, subprocess.SubprocessError) as exc:
                with db:
                    db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)",
                               (source["id"], "failed:" + type(exc).__name__, None, moment.isoformat()))
        jobs = {key: dict(status=status, changed=changed, stamp=stamp)
                for key, status, changed, stamp in db.execute("SELECT * FROM jobs ORDER BY id")}
        unique, assertions, pending = {}, {}, []
        for key, raw in db.execute("SELECT * FROM sources ORDER BY id"):
            if jobs[key]["status"] != "ready" or selected_only and key not in updated:
                continue
            data = json.loads(raw)
            jobs[key].update(review=data.get("review"), cursor=data["cursor"], source=data["identity"],
                             checks=data.get("checks"), revalidate=data.get("revalidate", []))
            if key in updated and (jobs[key]["changed"] or mode == "weekly"):
                pending.extend(dict(source=key, domain=domain, action="offline_review")
                               for domain in data.get("revalidate", []))
            for section in data["sections"].values():
                for candidate in section["items"]:
                    ref = dict(source=key, line=section["start"] + candidate["line"] - 1,
                               grade=candidate["grade"], issues=candidate["issues"].copy())
                    if "category" in candidate:
                        ref.update(category=candidate["category"], cited_numbers=candidate["cited_numbers"])
                    if candidate.get("citations"):
                        ref["citations"] = candidate["citations"]
                    build = data["identity"].get("build")
                    if "category" in candidate and not build:
                        from ..pvf import BUILDS
                        build = BUILDS.get(candidate["version"])
                    identity = (candidate["fingerprint"], build)
                    entry = unique.setdefault(identity, dict(candidate, references=[], build=identity[1]))
                    entry["references"].append(ref)
                    entry["issues"] = sorted(set(entry["issues"]) | set(candidate["issues"]))
                    rule = re.fullmatch(r"([^=。]+)=(.+)", entry["statement"])
                    if rule:
                        assertions.setdefault((entry["version"], identity[1], entry["domain"], rule[1]), {})[rule[2]] = entry
        for group in assertions.values():
            if len(group) > 1:
                for item in group.values():
                    item["issues"].append("conflict")
        if mode == "weekly":
            for version in VERSIONS:
                pending.extend(dict(version=version, knowledge_id=r["knowledge_id"], action="review")
                               for r in corrections.history(game_version=version, pending=True))
        return dict(schedule="Mon 04:00 Asia/Hong_Kong", jobs=jobs, candidates=list(unique.values()), pending=pending,
                    revisions=db.execute("SELECT count(*) FROM revisions").fetchone()[0])
