"""Local DNF corrections. Immutable package generations are never edited."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from .engine.assets import EngineError
from .engine.retrieval import eligible
from .redaction import redact


DNF_VERSIONS = frozenset(json.loads(Path(__file__).with_name("knowledge_versions.json").read_bytes()))
EVIDENCE_GRADES = ("reference", "documented", "inspected", "observed", "verified")
_LOCAL = 1_000_000_000
_PENDING = {"pending", "conflicted"}


def validate_package(package):
    """Require explicit collection scopes, including for a previously imported package."""
    name = package.manifest["package"]["id"]
    compatibility = package.manifest.get("compatibility", {})
    dnf = name == "game.dnf" or name.startswith("game.dnf.") or "dnf" in compatibility.get("game_ids", ())
    for scope in (compatibility, *(unit["scope"] for unit in package.units)):
        if dnf or "dnf" in scope.get("game_ids", ()):
            versions = scope.get("game_versions", compatibility.get("game_versions"))
            if versions is None and not dnf and name in ("driver.core", "framework.core"):
                continue
            if not versions or not set(versions) <= DNF_VERSIONS:
                raise EngineError("invalid_asset", "DNF knowledge must declare supported game versions")
    if dnf and any(unit["revision"] >= _LOCAL for unit in package.units):
        raise EngineError("invalid_asset", "DNF revision is reserved for local corrections")


def _scope(game_version, build):
    if not isinstance(game_version, str) or game_version not in DNF_VERSIONS or build is not None and (
        not isinstance(build, str) or not build.strip() or build.strip() != build or build == "*"
    ):
        raise EngineError("invalid_request", "Unsupported DNF version or build")
    scope = {"game_id": "dnf", "game_version": game_version}
    if build:
        scope["client_build"] = build
    return scope


def ledger_identity(scope):
    """Report which ledger was used without exposing or opening its local path."""
    if scope not in ("resource_inspection", "business_correction"):
        raise ValueError("Unknown correction ledger scope")
    name = os.environ.get("DNF_KNOWLEDGE_CORRECTIONS")
    if name and not Path(name).is_absolute():
        raise EngineError("corrections_unavailable", "Correction database path must be absolute")
    path = os.path.normcase(Path(name).resolve()) if name else None
    return dict(scope=scope, ledger_sha256=sha256(path.encode()).hexdigest() if path else None)


@contextmanager
def _ledger(*, write=False):
    name = os.environ.get("DNF_KNOWLEDGE_CORRECTIONS")
    if not name:
        if write:
            raise EngineError("corrections_unavailable", "Configure DNF_KNOWLEDGE_CORRECTIONS before writing")
        yield None
        return
    path = Path(name)
    if not path.is_absolute():
        raise EngineError("corrections_unavailable", "Correction database path must be absolute")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=15)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS corrections (
                seq INTEGER PRIMARY KEY, version TEXT NOT NULL, id TEXT NOT NULL, event TEXT NOT NULL)""")
            yield db
    except (sqlite3.Error, OSError, json.JSONDecodeError) as exc:
        raise EngineError("corrections_unavailable", "Could not read or update the local correction ledger") from exc


def _read(db, game_version, knowledge_id=None, build=None):
    if db is None:
        return []
    rows = db.execute("""SELECT event FROM corrections WHERE (? IS NULL OR version=?)
                         AND (? IS NULL OR id=?) ORDER BY seq""",
                      (game_version, game_version, knowledge_id, knowledge_id))
    return [r for (raw,) in rows if (r := json.loads(raw)) and (not build or r["build"] in (None, build))]


def _append(db, record):
    seq = db.execute("SELECT coalesce(max(seq),0)+1 FROM corrections").fetchone()[0]
    event = dict(record, created_at=datetime.now(timezone.utc).isoformat(), event_id=seq)
    if record["status"] == "active":
        event.update(new_revision=_LOCAL + seq, supersedes=record["revision"])
    db.execute("INSERT INTO corrections VALUES(?,?,?,?)", (
        seq, event["game_version"], event["knowledge_id"], json.dumps(event, ensure_ascii=False)))
    return event


def _latest(events):
    return {(r["knowledge_id"], r["source_revision"]): r for r in events if r["status"] != "noted"}


def history(*, game_version, knowledge_id=None, build=None, pending=False):
    _scope(game_version, build)
    with _ledger() as db:
        events = _read(db, game_version, knowledge_id, build)
    if pending:
        current = {}
        for r in events:
            if r["status"] == "noted":
                continue
            key = (r["knowledge_id"], r["source_revision"])
            if not r["build"]:
                current = {k: v for k, v in current.items() if k[:2] != key}
            current[(*key, None if build else r["build"])] = r
        return [r for r in current.values() if r["status"] in _PENDING]
    return events


def dependents(units, roots):
    affected = set(roots)
    while True:
        more = {key for key, unit in units.items() if key not in affected
                and affected.intersection(unit["relations"]["depends_on"])}
        if not more:
            return affected
        affected.update(more)


def _snapshot(engine, knowledge_id, game_version, build):
    scope = _scope(game_version, build)
    with engine.index.connect() as db:
        generation, units = engine.index.snapshot(db)
    units = {k: u for k, u in units.items() if "dnf" in u["scope"].get(
        "game_ids", u["package_compatibility"].get("game_ids", ())) and eligible(u, scope, require_complete=False)}
    if knowledge_id not in units:
        raise EngineError("knowledge_not_found", "Knowledge is not available for this DNF target")
    return generation, units


def impact(engine, *, knowledge_id, game_version, build=None):
    generation, units = _snapshot(engine, knowledge_id, game_version, build)
    affected = dependents(units, {knowledge_id})
    sessions = engine.index.path.parent / "sessions.sqlite3"
    tasks = set()
    if sessions.is_file():
        with closing(sqlite3.connect(sessions.as_uri() + "?mode=ro", uri=True)) as db:
            for (raw,) in db.execute("SELECT state FROM session_history"):
                state = json.loads(raw)
                session = state["session"]
                scope = session["scope"]
                if scope.get("game_version") == game_version and (
                    not build or scope.get("client_build") in (None, build)
                ) and affected.intersection(item["knowledge_id"] for item in state["items"]):
                    tasks.add(session["task_id"])
    return dict(generation=generation, game_version=game_version, build=build, knowledge_id=knowledge_id,
                revision=units[knowledge_id]["revision"], affected=sorted(affected - {knowledge_id}),
                historical_tasks=sorted(tasks))


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 8000:
        raise EngineError("invalid_request", "Expected nonempty correction text up to 8000 characters")
    return redact(value.strip())


def report(engine, *, knowledge_id, revision, game_version, reason, build=None, kind="rule",
           replacement=None, evidence=None, resolves=None):
    """Quarantine a revision immediately. A timeout alone is only an observation."""
    if kind not in {"rule", "behavior", "fact", "conflict", "timeout"} or type(revision) is not int:
        raise EngineError("invalid_request", "Expected a correction kind and an integer revision")
    _, units = _snapshot(engine, knowledge_id, game_version, build)
    unit = units[knowledge_id]
    if kind == "fact" and (knowledge_id != f"dnf.profile.{game_version.lower()}" or unit.get("rule") or unit.get("rules")):
        raise EngineError("invalid_request", "Only the matching project profile accepts immediate fact updates")
    proposal = dict(knowledge_id=knowledge_id, revision=revision, game_version=game_version, build=build,
                    source_revision=unit["revision"], reason=_text(reason), kind=kind,
                    replacement=_text(replacement) if replacement is not None else None,
                    evidence=_text(evidence) if evidence is not None else None, resolves=resolves)
    digest = sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest()
    with _ledger(write=True) as db:
        events = _read(db, game_version, knowledge_id, build)
        for r in reversed(events):
            if r["correction_id"] == digest:
                return r
        current = _latest(events).get((knowledge_id, unit["revision"]))
        accepted = current.get("new_revision") if current else None
        previous = current["revision"] if current else unit["revision"]
        if revision not in (accepted, previous) or revision >= _LOCAL and not build and current["build"]:
            raise EngineError("revision_conflict", "The targeted knowledge revision has changed")
        status = "pending"
        if resolves is not None:
            if (not current or resolves != current["correction_id"] or current["status"] != "conflicted"
                    or current["build"] != build or kind != "fact" or not proposal["replacement"]):
                raise EngineError("revision_conflict", "Reference the current project fact conflict and matching scope")
            status = "active"
        elif kind == "timeout":
            status = "noted"
        elif kind == "conflict" or (current and revision == previous and (
            current["status"] == "conflicted" or current["replacement"] != proposal["replacement"]
        )):
            status = "conflicted"
        elif kind == "fact" and proposal["replacement"]:
            status = "active"
        return _append(db, dict(proposal, correction_id=digest, status=status,
                                evidence_grade="documented" if kind == "fact" else "reference"))


def verify(engine, *, correction_id, game_version, build, proof, validator, replacement=None):
    """Only the trusted adapter validates a directed result, never a caller-supplied status."""
    events = history(game_version=game_version, build=build)
    row = next((r for r in reversed(events) if r["correction_id"] == correction_id), None)
    if not row or row["status"] == "noted":
        raise EngineError("correction_not_found", "No correction at the requested scope")
    if row["kind"] != "fact" and not build:
        raise EngineError("invalid_request", "A business revalidation requires a build")
    key = row["knowledge_id"], row["source_revision"]
    if _latest(events).get(key) != row:
        raise EngineError("revision_conflict", "Another correction superseded this report")
    if row["status"] == "active":
        return row
    _, units = _snapshot(engine, key[0], game_version, build)
    unit = units[key[0]]
    if unit["revision"] != key[1]:
        raise EngineError("revision_conflict", "Source revision changed before verification")
    if unit.get("rule") or unit.get("rules"):
        raise EngineError("invalid_request", "Structured rules require a reviewed package revision")
    text = _text(row["replacement"] if replacement is None else replacement)
    if not isinstance(proof, dict) or not callable(validator):
        raise EngineError("invalid_request", "Expected a trusted validator and evidence reference")
    evidence_id = _text(proof.get("evidence_id"))
    proposed = dict(row, build=build, replacement=text)
    if validator(dict(proposed), proof) is not True:
        raise EngineError("verification_failed", "Targeted independent verification did not pass")
    with _ledger(write=True) as db:
        current = _latest(_read(db, game_version, key[0], build)).get(key)
        if current != row:
            if current and current.get("evidence_id") == evidence_id and current["correction_id"] == correction_id:
                return current
            raise EngineError("revision_conflict", "Correction changed during verification")
        return _append(db, dict(proposed, status="active", evidence_id=evidence_id, evidence_grade="verified"))


def _restrictions(game_version, build):
    with _ledger() as db:
        events = _read(db, game_version, build=build)
    revoked = {}
    for r in events:
        if r["status"] == "noted":
            continue
        blocked = revoked.setdefault(r["knowledge_id"], set())
        blocked.update((r["revision"], r["source_revision"], r.get("new_revision")))
    replacements = {}
    for key, event in _latest(events).items():
        if event["status"] == "active" and game_version and (not event["build"] or build):
            revoked[key[0]].discard(event["new_revision"])
            replacements[key] = event
    return revoked, replacements


def blocked_ids(references, *, game_version, build=None):
    """Check pinned items again at the action boundary, including dependent paths."""
    revoked, replacements = _restrictions(game_version, build)
    items = list(references)
    active = {(r["knowledge_id"], r["new_revision"]) for r in replacements.values()}
    blocked = {item["knowledge_id"] for item in items if item["knowledge_id"] in revoked
               and (not item.get("revision") or item["revision"] in revoked[item["knowledge_id"]])}
    blocked.update(item["knowledge_id"] for item in items if type(item.get("revision")) is int
                   and item["revision"] >= _LOCAL and (item["knowledge_id"], item["revision"]) not in active)
    if not blocked:
        return set()
    for item in items:
        if item["knowledge_id"] in blocked:
            blocked.update(item.get("dependency_path", ()))
    if any("depends_on" in item for item in items):
        blocked = dependents({item["knowledge_id"]: {"relations": {"depends_on": item.get("depends_on", ())}}
                              for item in items}, blocked)
    return blocked | {item["knowledge_id"] for item in items if blocked.intersection(item.get("dependency_path", ()))}


def is_blocked(knowledge_id, revision, game_version, build=None):
    return bool(blocked_ids([dict(knowledge_id=knowledge_id, revision=revision)],
                            game_version=game_version, build=build))


def apply(units, scope):
    """Resolve the current view for this request. Raw units remain available for auditing."""
    if scope.get("game_id") not in (None, "dnf"):
        return units, set()
    version = scope.get("game_version")
    if scope.get("game_id") == "dnf" and version and version not in DNF_VERSIONS:
        return {}, set(units)
    revoked, replacements = _restrictions(version, scope.get("client_build"))
    if not revoked:
        return units, set()
    result = units.copy()
    hidden = set()
    for key in revoked.keys() & units.keys():
        unit = units[key]
        if unit["revision"] not in revoked[key]:
            continue
        event = replacements.get((key, unit["revision"]))
        if not event:
            hidden.add(key)
            continue
        text = event["replacement"]
        governance = dict(unit["governance"], evidence_grade=event["evidence_grade"],
                          verified_by=[{"type": "local_correction", "correction_id": event["correction_id"]}])
        result[key] = dict(unit, revision=event["new_revision"], title=key, aliases=[], tags=[], governance=governance,
                           summary=text, body=text, projection_text={},
                           content={"format": "markdown"}, correction_id=event["correction_id"],
                           evidence_grade=event["evidence_grade"], supersedes=event["supersedes"])
        # The old structured claims and their source links do not describe the replacement.
        result[key].pop("business", None)
    return result, dependents(units, hidden)
