"""Git-backed package releases and isolated evidence work state.

Verified skill, workflow, and activation_profile units declare exact knowledge
targets in relations or structured content.data.knowledge_refs. Their package
provenance follows the same verification rules as any other knowledge unit.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import unified_diff
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import tempfile
from uuid import uuid4

from . import BUNDLED
from .engine import EngineError
from .extraction import claims
from .redaction import redact as _redact


PUBLISH_REF = "refs/heads/knowledge-published"
COMMIT = re.compile(r"[0-9a-f]{40}")
ARTIFACT_TYPES = {"source_file", "git_diff", "test_result", "runtime_log", "protocol_doc",
                  "documentation", "manual_confirmation", "agent_artifact"}


class GovernanceError(Exception):
    def __init__(self, code, message, http_status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details


def _now():
    return datetime.now(timezone.utc).isoformat()


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _text(value, field, maximum=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise GovernanceError("invalid_request", f"Expected nonempty {field} of at most {maximum} characters")
    return value


def _path(value):
    text = _text(value, "relative path")
    parts = text.split("/")
    if (any(not part or part.startswith(".") or part.endswith((" ", ".")) for part in parts)
            or re.search(r'[:\\<>|?*"\x00-\x1f]', text)):
        raise GovernanceError("invalid_asset_path", "Expected a package-relative file path")
    return PurePosixPath(text).as_posix()


def _ids(value, field, *, maximum=32):
    if not isinstance(value, list) or len(value) > maximum:
        raise GovernanceError("invalid_request", f"Expected at most {maximum} {field}")
    return list(dict.fromkeys(_text(item, field, 160) for item in value))


def _role(principal, *values):
    return bool(set(principal["roles"]).intersection(values))


def _project(principal, project):
    return project in principal["project_ids"] or "*" in principal["project_ids"]


def _package_access(principal, package_id):
    packages = principal.get("package_ids", [])
    return package_id in packages or "*" in packages


def _reviewer(principal):
    return _role(principal, "reviewer", "maintainer", "admin")


def _publisher(principal):
    scopes = set(principal.get("scopes", []))
    return _role(principal, "admin") or (_role(principal, "maintainer") and
                                        bool(scopes & {"*", "knowledge:publish", "knowledge.publish", "publish"}))


def _visible(record, principal, *, artifact=False):
    if record["workspace_id"] != principal["workspace_id"] or not _project(principal, record["project_id"]):
        return False
    if record.get("package_id") and not _package_access(principal, record["package_id"]):
        return False
    if record["created_by"] == principal["principal_id"]:
        return True
    if artifact:
        return record["visibility"] == "project"
    return _reviewer(principal) or record.get("visibility") == "project"


class GovernanceStore:
    def __init__(self, data_path, engine):
        self.root = Path(data_path).resolve() / "governance"
        self.root.mkdir(parents=True, exist_ok=True)
        self.engine = engine
        self.checkers = {
            "evidence_integrity": self._check_integrity,
            "evidence_contains": self._check_contains,
            "test_passed": self._check_test,
        }
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (kind, id)
                );
                CREATE TABLE IF NOT EXISTS history (
                    seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, id TEXT NOT NULL,
                    actor TEXT NOT NULL, event TEXT NOT NULL, payload TEXT NOT NULL, recorded_at TEXT
                );
                CREATE TABLE IF NOT EXISTS authority (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), base_commit TEXT NOT NULL
                );
            """)
            if not any(row[1] == "recorded_at" for row in db.execute("PRAGMA table_info(history)")):
                db.execute("ALTER TABLE history ADD COLUMN recorded_at TEXT")

    @contextmanager
    def _db(self, *, write=False):
        db = sqlite3.connect(self.root / "governance.sqlite3", timeout=20)
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _log_access(db, kind, key, principal, event, payload):
        db.execute("INSERT INTO history(kind,id,actor,event,payload,recorded_at) VALUES (?,?,?,?,?,?)",
                   (kind, key, principal["principal_id"], event, payload, _now()))

    def _save(self, db, kind, record, principal, event):
        key = record[f"{kind}_id"]
        payload = _encode(record)
        db.execute("INSERT INTO records VALUES (?, ?, ?) ON CONFLICT(kind, id) "
                   "DO UPDATE SET payload=excluded.payload", (kind, key, payload))
        self._log_access(db, kind, key, principal, event, payload)

    def _lookup(self, db, kind, key, principal):
        row = db.execute("SELECT payload FROM records WHERE kind=? AND id=?", (kind, key)).fetchone()
        obj = json.loads(row[0]) if row else None
        if obj is None or not _visible(obj, principal, artifact=kind in {"artifact", "evidence", "revalidation"}):
            raise GovernanceError(f"{kind}_not_found", "Record is unavailable", 404)
        if kind == "evidence":
            try:
                self._lookup(db, "artifact", obj["artifact_id"], principal)
            except GovernanceError as exc:
                if exc.code != "artifact_not_found":
                    raise
                raise GovernanceError("evidence_not_found", "Record is unavailable", 404) from exc
        return obj

    def visible_evidence(self, identifiers, principal, project):
        visible = []
        with self._db() as db:
            for key in identifiers:
                try:
                    evidence = self._lookup(db, "evidence", key, principal)
                except GovernanceError as exc:
                    if exc.code != "evidence_not_found":
                        raise
                    continue
                if evidence["project_id"] == project:
                    visible.append(key)
        return visible

    @staticmethod
    def _start(kind, data, principal):
        projects = principal["project_ids"]
        project = data.get("project_id", projects[0] if len(projects) == 1 and projects[0] != "*" else None)
        _text(project, "project_id", 160)
        if project == "*" or not _project(principal, project):
            raise GovernanceError("forbidden", "Project access is required", 403)
        visibility = data.get("visibility", "private")
        if visibility not in {"private", "project"}:
            raise GovernanceError("invalid_request", "visibility must be private or project")
        return {f"{kind}_id": uuid4().hex, "workspace_id": principal["workspace_id"], "project_id": project,
                "created_by": principal["principal_id"], "visibility": visibility, "created_at": _now()}

    @staticmethod
    def _owner(record, principal):
        if record["created_by"] != principal["principal_id"] and not _role(principal, "maintainer", "admin"):
            raise GovernanceError("forbidden", "Record editing requires ownership", 403)

    def get(self, kind, key, principal):
        with self._db() as db:
            record = self._lookup(db, kind, key, principal)
            if record["created_by"] != principal["principal_id"] and _reviewer(principal):
                self._log_access(db, kind, key, principal, "reviewer_read", _encode(record))
            if kind == "change_set":
                record["diff"] = self._diff(record)
            if kind in {"change_set", "candidate", "revalidation"}:
                record["history"] = self._history(db, kind, key)
            return self._view_record(kind, record, principal)

    @staticmethod
    def _history(db, kind, key):
        result = []
        for actor, event, at, payload in db.execute(
            "SELECT actor,event,recorded_at,payload FROM history WHERE kind=? AND id=? "
            "AND event <> 'reviewer_read' ORDER BY seq", (kind, key)
        ):
            state = json.loads(payload)
            entry = {"actor": actor, "event": event, "at": at, "revision": state["revision"], "status": state["status"]}
            if event in {"approve", "reject"}:
                entry["reason"] = state["review"]["reason"]
            if event == "validate" and kind in {"candidate", "revalidation"} and "validation" in state:
                entry["validation"] = state["validation"]
            result.append(entry)
        return result

    def list(self, kind, principal, project=None):
        if project is not None and not _project(principal, project):
            raise GovernanceError("forbidden", "Project access is required", 403)
        with self._db() as db:
            return [self._view_record(kind, record, principal)
                    for (payload,) in db.execute("SELECT payload FROM records WHERE kind=? ORDER BY rowid DESC", (kind,))
                    for record in [json.loads(payload)]
                    if (project is None or project == record["project_id"]) and
                    _visible(record, principal, artifact=kind in {"artifact", "evidence", "revalidation"})]

    def _view_record(self, kind, record, principal):
        if kind == "revalidation":
            self._normalize_revalidation(record)
            analysis = record["analysis"]
            if record["created_by"] != principal["principal_id"]:
                analysis["active_sessions"] = []
            analysis["affected"] = [item for item in analysis["affected"] if _package_access(principal, item["package_id"])]
            analysis["references"] = {category: [item for item in entries if _package_access(principal, item["package_id"])]
                                      for category, entries in analysis["references"].items()}
        release = record.get("publish") if kind == "change_set" else record.get("release") if kind == "candidate" else None
        if release and release.get("status") == "published":
            indexed = next((item for item in self.engine.list_packages(all_versions=True)
                            if item["id"] == record["package_id"] and item["version"] == release["package_version"]), None)
            record["index_status"] = (indexed["index_status"] if indexed and indexed["index_status"] != "imported"
                                      else "index_failed" if release.get("index_error") else "not_indexed")
            if kind == "candidate":
                record["status"] = "active" if record["index_status"] == "active" else "published"
        return record

    def audit(self, principal, project):
        _text(project, "project_id", 160)
        if project == "*" or not _project(principal, project) or not _reviewer(principal):
            raise GovernanceError("forbidden", "Project audit requires reviewer access", 403)
        items = []
        with self._db() as db:
            rows = db.execute("""
                SELECT h.kind,h.id,h.actor,h.event,h.recorded_at,h.payload,r.payload
                FROM history h JOIN records r ON r.kind=h.kind AND r.id=h.id
                WHERE json_extract(r.payload, '$.project_id')=?
                  AND json_extract(r.payload, '$.workspace_id')=? ORDER BY h.seq DESC
            """, (project, principal["workspace_id"]))
            for kind, key, actor, event, at, payload, current in rows:
                if not _visible(json.loads(current), principal, artifact=kind in {"artifact", "evidence", "revalidation"}):
                    continue
                if kind == "evidence":
                    try:
                        self._lookup(db, "evidence", key, principal)
                    except GovernanceError as exc:
                        if exc.code == "evidence_not_found":
                            continue
                        raise
                snapshot = json.loads(payload)
                entry = {"kind": kind, "record_id": key, "principal_id": actor, "operation": event,
                         "project_id": project, "created_at": at}
                entry.update({field: snapshot[field] for field in ("revision", "status") if field in snapshot})
                items.append(entry)
                if len(items) == 100:
                    break
        return {"items": items}

    def publication_metadata(self, principal):
        releases = {}
        with self._db() as db:
            rows = db.execute("SELECT payload FROM records WHERE kind='change_set' "
                              "AND json_extract(payload, '$.publish.status')='published' ORDER BY rowid")
            for (payload,) in rows:
                change = json.loads(payload)
                if (change["workspace_id"] != principal["workspace_id"] or not _project(principal, change["project_id"])
                        or not _package_access(principal, change["package_id"])):
                    continue
                publish = change["publish"]
                releases[(change["package_id"], publish["package_version"])] = {
                    "status": "published", "commit": publish["resulting_commit"],
                    **({"published_at": publish["published_at"]} if publish.get("published_at") else {}),
                }
        return releases

    def _git(self, *args, data=None, env=None, absent=(), local=False):
        location = self.engine.packages_path
        if location == BUNDLED:
            if local and 128 in absent:
                return None
            raise GovernanceError("git_unavailable", "Publishing requires a Git package checkout", 409)
        if not local:
            location = self._git("rev-parse", "--show-toplevel", local=True).decode().strip()
        try:
            proc = subprocess.run(
                ["git", "-C", str(location), *args],
                input=data, capture_output=True, timeout=20, env=env,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            if (
                isinstance(exc, FileNotFoundError) and local and 128 in absent
                and not any((path / ".git").exists() for path in (location, *location.parents))
            ):
                return None
            raise GovernanceError("git_unavailable", "Knowledge Git authority is unavailable", 503) from exc
        if proc.returncode:
            if proc.returncode in absent:
                return None
            raise GovernanceError("git_failed", f"Git {args[0]} failed",
                                  409 if args[0] == "update-ref" else 400)
        return proc.stdout

    @staticmethod
    def _base(db):
        row = db.execute("SELECT base_commit FROM authority WHERE singleton=1").fetchone()
        return row[0] if row else None

    def _current(self):
        published = self._git("rev-parse", "--verify", "--quiet", PUBLISH_REF, absent=(1,))
        if published:
            return published.decode().strip(), True
        with self._db() as db:
            base = self._base(db)
        return base or self._git("rev-parse", "HEAD").decode().strip(), False

    def _package_prefix(self, value):
        path = _path(value)
        git_prefix = self._git("rev-parse", "--show-prefix", local=True).decode().strip()
        return f"{git_prefix}{path}"

    def _tree(self, revision, prefix):
        contents = {}
        entries = self._git("ls-tree", "-rz", revision, "--", prefix + "/")
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            blob, location = entry.split(b"\t", 1)
            mode, kind, oid = blob.split()
            if kind != b"blob" or mode not in {b"100644", b"100755"}:
                raise GovernanceError("invalid_asset_path", "A package source must be a regular Git file")
            path = location.decode().removeprefix(prefix + "/")
            contents[_path(path)] = (mode.decode(), oid.decode())
        return contents

    def _materialize(self, destination, revision, prefix):
        files = self._tree(revision, prefix)
        # One Git process per snapshot. Read exact sizes so embedded newlines are preserved.
        request = b"".join(oid.encode() + b"\n" for _, oid in files.values())
        blobs = BytesIO(self._git("cat-file", "--batch", data=request))
        for path, (_, oid) in files.items():
            header = blobs.readline().split()
            if len(header) != 3 or header[:2] != [oid.encode(), b"blob"] or not header[2].isdigit():
                raise GovernanceError("git_failed", "Unexpected Git object in package snapshot")
            data = blobs.read(int(header[2]))
            if blobs.read(1) != b"\n":
                raise GovernanceError("git_failed", "Truncated Git package snapshot")
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return files

    def _git_roots(self, stage, tip):
        prefix = self._git("rev-parse", "--show-prefix", local=True).decode().strip().rstrip("/")
        if not prefix:
            raise GovernanceError("invalid_asset_path", "Configure a Git package subtree as the package root")
        files = self._materialize(stage, tip, prefix)
        return sorted({stage / PurePosixPath(path).parent for path in files
                       if PurePosixPath(path).name == "manifest.yaml"})

    def _file_text(self, entry):
        try:
            return self._git("cat-file", "blob", entry[1]).decode("utf-8") if entry else ""
        except UnicodeError as exc:
            raise GovernanceError("invalid_asset", "A proposed change must be UTF-8 text") from exc

    def _external_changes(self, base, source, prefix):
        if not isinstance(source, str) or not COMMIT.fullmatch(source):
            raise GovernanceError("invalid_request", "Expected a complete source commit hash")
        if self._git("merge-base", "--is-ancestor", source, "HEAD", absent=(1, 128)) is None:
            raise GovernanceError("source_commit_not_found", "Source commit is unavailable from HEAD", 404)
        common = self._git("merge-base", base, source, absent=(1,))
        if not common:
            raise GovernanceError("source_conflict", "Source commit has no common Git base", 409)
        ancestor = common.decode().strip()
        start, current, proposed = (self._tree(commit, prefix) for commit in (ancestor, base, source))
        conflicts, changes = [], []
        for path in sorted(start.keys() | proposed.keys()):
            before, active, after = start.get(path), current.get(path), proposed.get(path)
            if before == after or active == after:
                continue
            if active != before:
                conflicts.append(path)
                continue
            if after is None:
                changes.append({"path": path, "operation": "delete"})
            else:
                changes.append({"path": path, "operation": "update" if active else "create",
                                "content": self._file_text(after)})
        if conflicts:
            raise GovernanceError("source_conflict", "Source changes overlap files already released", 409,
                                  {"base_commit": base, "source_commit": source,
                                   "common_commit": ancestor, "paths": conflicts,
                                   "diffs": [{
                                       "path": path,
                                       "authority": self._file_diff(path, start.get(path), current.get(path)),
                                       "source": self._file_diff(path, start.get(path), proposed.get(path)),
                                   } for path in conflicts]})
        return self._changes(changes)

    def _file_diff(self, path, before, after, content=None):
        new = self._file_text(after) if content is None else content
        return "\n".join(unified_diff(
            self._file_text(before).splitlines(), new.splitlines(),
            fromfile=f"a/{path}" if before else "/dev/null",
            tofile=f"b/{path}" if after or content is not None else "/dev/null", lineterm=""))

    def _diff(self, record):
        base = self._tree(record["base_commit"], record["package_path"])
        return [
            {"path": path, "text": self._file_diff(path, base.get(path), None, change.get("content"))}
            for change in record["changes"] for path in (change["path"],)
        ]

    @staticmethod
    def _changes(value):
        if not isinstance(value, list) or len(value) > 128:
            raise GovernanceError("invalid_request", "Expected up to 128 file changes")
        seen, modifications = set(), []
        for item in value:
            if not isinstance(item, dict):
                raise GovernanceError("invalid_request", "Expected file change objects")
            path = _path(item.get("path"))
            operation = item.get("operation")
            if path in seen or operation not in {"create", "update", "deprecate", "delete"}:
                raise GovernanceError("invalid_request", "Each file change needs a unique path and operation")
            seen.add(path)
            change = {"path": path, "operation": operation}
            if operation != "delete":
                content = item.get("content")
                if not isinstance(content, str) or len(content.encode()) > 1_000_000:
                    raise GovernanceError("invalid_request", "File content must be UTF-8 text up to 1 MB")
                change["content"] = content
            modifications.append(change)
        return modifications

    @staticmethod
    def _edit(root, changes):
        for change in changes:
            target = root / change["path"]
            operation = change["operation"]
            if operation == "create" and target.exists() or operation != "create" and not target.is_file():
                raise GovernanceError("change_path_conflict", f"Invalid {operation}: {change['path']}", 409)
            if operation == "delete":
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(change["content"].encode())

    def create_change(self, data, principal):
        record = self._start("change_set", data, principal)
        commit, _ = self._current()
        base = data.get("base_commit", commit)
        if base != commit:
            raise GovernanceError("base_commit_changed", "Refresh the Git base before proposing changes", 409)
        prefix = self._package_prefix(data.get("package_path"))
        with tempfile.TemporaryDirectory(dir=self.root) as temporary:
            package = Path(temporary)
            self._materialize(package, commit, prefix)
            base_info = self.engine.validate_package(package)["manifest"]["package"]
        if not _package_access(principal, base_info["id"]):
            raise GovernanceError("package_not_found", "Package is unavailable", 404)
        for field, name in [("package_id", "id"), ("base_version", "version")]:
            if field in data and data[field] != base_info[name]:
                raise GovernanceError("package_base_changed", "Package identity or base version changed", 409)
        if "source_commit" in data:
            if "changes" in data:
                raise GovernanceError("invalid_request", "Choose a source commit or manual file changes")
            record["source_commit"] = data["source_commit"]
            changes = self._external_changes(base, data["source_commit"], prefix)
        else:
            changes = self._changes(data.get("changes", []))
        record.update(title=_text(data.get("title"), "title"), description=data.get("description", ""),
                      base_commit=base, package_path=prefix, package_id=base_info["id"],
                      base_version=base_info["version"], changes=changes, revision_actor=principal["principal_id"],
                      revision=1, status="draft")
        with self._db(write=True) as db:
            if self._current()[0] != base:
                raise GovernanceError("base_commit_changed", "Refresh the Git base before proposing changes", 409)
            if data.get("candidate_id"):
                candidate = self._lookup(db, "candidate", data["candidate_id"], principal)
                if candidate["project_id"] != record["project_id"] or candidate["status"] != "needs_review":
                    raise GovernanceError("candidate_not_ready", "Candidate must pass validation and be submitted for review", 409)
                if candidate.get("change_set_id"):
                    raise GovernanceError("candidate_already_linked", "Candidate already has a change set", 409)
                record["candidate_id"] = candidate["candidate_id"]
                candidate.update(change_set_id=record["change_set_id"], package_id=record["package_id"],
                                 revision=candidate["revision"] + 1)
                self._save(db, "candidate", candidate, principal, "link_change_set")
                if candidate.get("proposed_knowledge_id"):
                    record["proposed_knowledge_id"] = candidate["proposed_knowledge_id"]
            self._save(db, "change_set", record, principal, "created")
        return record

    @staticmethod
    def _revision(record, data):
        if type(data.get("revision")) is not int or data["revision"] != record["revision"]:
            raise GovernanceError("revision_changed", "Refresh the change set before acting", 409,
                                  {"current_revision": record["revision"]})

    def patch_change(self, key, data, principal):
        with self._db(write=True) as db:
            record = self._lookup(db, "change_set", key, principal)
            self._owner(record, principal)
            self._revision(record, data)
            if record["status"] not in {"draft", "validated", "rejected", "validation_failed"}:
                raise GovernanceError("invalid_transition", "Change set is not editable", 409)
            if "changes" in data:
                record["changes"] = self._changes(data["changes"])
                record.pop("source_commit", None)
            if "title" in data:
                record["title"] = _text(data["title"], "title")
            if "description" in data:
                record["description"] = _text(data["description"], "description", 5000)
            record.update(revision=record["revision"] + 1, status="draft", revision_actor=principal["principal_id"])
            for field in ("validation", "review"):
                record.pop(field, None)
            self._save(db, "change_set", record, principal, "revised")
            return record

    def _validate_change(self, record, stage):
        current, _ = self._current()
        if current != record["base_commit"]:
            raise GovernanceError("base_commit_changed", "Git authority changed since this draft was created", 409)
        if not record["changes"]:
            raise GovernanceError("change_empty", "Add a file change before validating")
        self._materialize(stage, current, record["package_path"])
        original = self.engine._load(stage)
        self._edit(stage, record["changes"])
        modified = self.engine._load(stage)
        info = modified.manifest["package"]
        if info["id"] != record["package_id"] or info["version"] == record["base_version"]:
            raise GovernanceError("invalid_release", "Keep the package ID and assign a new version")
        before = {unit["id"]: unit for unit in original.units}
        after = {unit["id"]: unit for unit in modified.units}
        for name in before.keys() & after.keys():
            old, new = before[name], after[name]
            metadata = {"package_version", "package_compatibility", "asset_path", "revision"}
            changed = ({key: value for key, value in old.items() if key not in metadata}
                       != {key: value for key, value in new.items() if key not in metadata})
            if changed and new["revision"] <= old["revision"]:
                raise GovernanceError("unit_revision_required", f"Increase the revision for {name}")
        changed = sorted(name for name in before.keys() | after.keys()
                         if name not in before or name not in after or before[name]["revision"] != after[name]["revision"])
        if record.get("proposed_knowledge_id") and record["proposed_knowledge_id"] not in changed:
            raise GovernanceError("candidate_target_unchanged", "The change set does not update the candidate target")
        self._preflight(modified)
        return {"valid": True, "digest": modified.digest, "package_version": info["version"],
                "knowledge_ids": sorted(after), "changed_knowledge": changed}

    def transition_change(self, key, action, data, principal, target=None, *, sessions=None):
        if ((action in {"approve", "reject"} and not _reviewer(principal))
                or (action == "publish" and not _publisher(principal))):
            raise GovernanceError("forbidden", "The requested governance action requires authorization", 403)
        with self._db(write=True) as db:
            record = self._lookup(db, "change_set", key, principal)
            self._revision(record, data)
            if action not in {"approve", "reject", "publish"}:
                self._owner(record, principal)
            if action in {"approve", "reject"} and principal["principal_id"] in {
                    record["created_by"], record.get("revision_actor")}:
                raise GovernanceError("independent_review_required", "A separate reviewer must decide this revision", 403)
            allowed = {
                "validate": {"draft", "validation_failed", "validated"},
                "submit-review": {"validated"},
                "approve": {"in_review"},
                "reject": {"in_review"},
                "publish": {"approved", "publish_failed", "published", "index_failed", "active"},
                "abandon": {"draft", "validation_failed", "validated", "in_review", "rejected", "approved"},
            }
            if record["status"] not in allowed[action]:
                raise GovernanceError("invalid_transition", "Action is unavailable in the current status", 409)
            if target and target != (record["package_id"], record["validation"]["package_version"]):
                raise GovernanceError("package_target_changed", "Change set targets a different release", 409)
            if action == "validate":
                try:
                    with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                        record["validation"] = self._validate_change(record, Path(temporary))
                except (GovernanceError, EngineError) as exc:
                    record["validation"] = {"valid": False, "error": {"code": exc.code, "message": str(exc)}}
                record["status"] = "validated" if record["validation"]["valid"] else "validation_failed"
                if record["validation"]["valid"]:
                    self._record_revalidation(db, record, "change_set", record["validation"]["changed_knowledge"],
                                              principal, sessions)
            elif action in {"approve", "reject"}:
                reason = _redact(_text(data.get("reason"), "review reason", 5000))
                record["review"] = {"actor": principal["principal_id"], "at": _now(), "reason": reason,
                                    "decision": action}
                record["status"] = "approved" if action == "approve" else "rejected"
            elif action == "publish":
                self._publish(record)
            else:
                record["status"] = "in_review" if action == "submit-review" else "abandoned"
            self._save(db, "change_set", record, principal, action)
            self._advance_candidate(db, record, action, principal)
            if action == "validate":
                record["diff"] = self._diff(record)
            return self._view_record("change_set", record, principal)

    def _advance_candidate(self, db, record, action, principal):
        key = record.get("candidate_id")
        if not key or action not in {"submit-review", "approve", "reject", "publish", "abandon"}:
            return
        candidate = self._lookup(db, "candidate", key, principal)
        status = {"submit-review": "needs_review", "approve": "approved", "reject": "rejected",
                  "abandon": "withdrawn"}.get(action)
        if action == "publish":
            status = "published" if record["publish"]["status"] == "published" else candidate["status"]
            candidate["release"] = record["publish"]
        if "review" in record:
            candidate["review"] = record["review"]
        elif action == "submit-review":
            candidate.pop("review", None)
        candidate.update(status=status, revision=candidate["revision"] + 1)
        self._save(db, "candidate", candidate, principal, action)

    def _committed_release(self, record):
        tip, initialized = self._current()
        if not initialized or tip == record["base_commit"]:
            return None
        trailer = f"Change-Set: {record['change_set_id']}"
        matches = self._git("log", "--fixed-strings", f"--grep={trailer}", "--format=%H %P",
                            f"{record['base_commit']}..{tip}").decode().splitlines()
        return next((line.split()[0] for line in matches if line.split()[1:] == [record["base_commit"]]), None)

    def _publish(self, record):
        if record["status"] == "active":
            return
        publication = record.setdefault("publish", {})
        if not publication.get("resulting_commit"):
            try:
                resulting = self._committed_release(record)
                with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                    stage = Path(temporary)
                    if resulting is None:
                        validation = self._validate_change(record, stage / "package")
                        if record["validation"]["digest"] != validation["digest"]:
                            raise GovernanceError("validation_stale", "Validated package digest changed", 409)
                        resulting = self._commit(record, stage / "index")
                publication.update(resulting_commit=resulting, package_version=record["validation"]["package_version"],
                                   status="published", published_at=self._git("show", "-s", "--format=%cI", resulting).decode().strip())
            except (GovernanceError, EngineError) as exc:
                record["status"] = "publish_failed"
                publication.update(status="failed", error={"code": exc.code, "message": str(exc)})
                return
        record["status"] = "published"
        try:
            commit = publication["resulting_commit"]
            tip, _ = self._current()
            prefix = record["package_path"]
            if self._tree(commit, prefix) != self._tree(tip, prefix):
                raise GovernanceError("release_superseded", "A newer Git publication superseded this package", 409)
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                stage = Path(temporary)
                self._materialize(stage, commit, prefix)
                checked = self.engine.validate_package(stage)
                if checked["digest"] != record["validation"]["digest"]:
                    raise GovernanceError("publication_digest_changed", "Published package bytes differ from validation", 409)
                self.engine.import_package(stage)
            result = self.engine.activate_package(record["package_id"], publication["package_version"])
        except (GovernanceError, EngineError) as exc:
            record["status"] = "index_failed"
            publication["index_error"] = {"code": exc.code, "message": str(exc)}
            return
        publication.pop("index_error", None)
        publication.pop("error", None)
        publication["generation"] = result["generation"]
        record["status"] = "active"

    def _preflight(self, package):
        info = package.manifest["package"]
        with self.engine.index.connect() as db:
            generation = self.engine.index.active(db)
            active = self.engine.index.stored_packages(db, generation)
            current = db.execute("SELECT digest FROM package_versions WHERE id=? AND version=?",
                                 (info["id"], info["version"])).fetchone()
        if current and current[0] != package.digest:
            raise GovernanceError("immutable_package", "The package version already has different bytes", 409)
        self.engine._validate_generation([package, *(other for other in active
            if other.manifest["package"]["id"] != info["id"])])

    def scan(self, principal=None):
        with self.engine.metrics.measure("package_scan"):
            active = {item["id"]: item["digest"] for item in self.engine.list_packages()}
            if self._git("rev-parse", "--show-toplevel", local=True, absent=(128,)) is None:
                result = self.engine.scan()
            else:
                head = self._git("rev-parse", "HEAD").decode().strip()
                result = {"git_commit": head, "authority_commit": self._current()[0], "packages": []}
                with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                    stage = Path(temporary)
                    for root in self._git_roots(stage, head):
                        path = root.relative_to(stage).as_posix()
                        try:
                            item = self.engine.validate_package(root)
                        except EngineError as exc:
                            item = {"valid": False, "error": {"code": exc.code, "message": str(exc),
                                                              "details": exc.details}}
                        result["packages"].append({"path": path, **item})
            added, visible_packages = set(), []
            for item in result["packages"]:
                if not item["valid"]:
                    if principal is None or "*" in principal.get("package_ids", ()):
                        visible_packages.append(item)
                    continue
                package_id = item["manifest"]["package"]["id"]
                if principal is not None and not _package_access(principal, package_id):
                    continue
                added.add(package_id)
                visible_packages.append(item)
                item["change"] = ("new" if package_id not in active else
                                  "unchanged" if item["digest"] == active[package_id] else "modified")
            result["packages"] = visible_packages
            result["missing_active_packages"] = sorted(key for key in active.keys() - added
                                                       if principal is None or _package_access(principal, key))
            return result

    def update_packages(self, entries, *, visible):
        with self._db(write=True):
            if self._git("rev-parse", "--show-toplevel", local=True, absent=(128,)) is not None:
                raise GovernanceError("git_authority_required", "Use the Git governance workflow to publish packages", 409)
            return self.engine.update_packages(entries, visible=visible)

    def restore_bundled(self):
        if self.engine.packages_path != BUNDLED:
            raise GovernanceError("bundle_unavailable", "Factory restore requires the wheel's bundled packages", 409)
        with self._db(write=True):
            return self.engine.rebuild(force_new=True)

    def rebuild(self):
        with self._db(write=True) as db:
            if self.engine.packages_path == BUNDLED:
                generation = self.engine.status()["active_generation"]
                return {"generation": generation} if generation else self.engine.rebuild()
            if self._git("rev-parse", "--show-toplevel", local=True, absent=(128,)) is None:
                return self.engine.rebuild(preserve_other=True)
            tip, initialized = self._current()
            bootstrap = not initialized and self._base(db) is None
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                roots = self._git_roots(Path(temporary), tip)
                if bootstrap:
                    current = {item["id"]: item["digest"] for item in self.engine.list_packages()}
                    for root in roots:
                        package = self.engine.validate_package(root)
                        key = package["manifest"]["package"]["id"]
                        if current and current.get(key) != package["digest"]:
                            raise GovernanceError("authority_baseline_unverified",
                                                  "Restore the Git package baseline matching the active index", 409)
                    db.execute("INSERT INTO authority VALUES (1,?)", (tip,))
                return self.engine.rebuild(roots, preserve_other=True)

    def _commit(self, record, index):
        base = record["base_commit"]
        current, initialized = self._current()
        if current != base:
            raise GovernanceError("base_commit_changed", "Git authority changed before publication", 409)
        env = dict(os.environ, GIT_INDEX_FILE=str(index),
                   GIT_AUTHOR_NAME="Knowledge System", GIT_AUTHOR_EMAIL="knowledge@localhost",
                   GIT_COMMITTER_NAME="Knowledge System", GIT_COMMITTER_EMAIL="knowledge@localhost")
        self._git("read-tree", base, env=env)
        files = self._tree(base, record["package_path"])
        for change in record["changes"]:
            path = record["package_path"] + "/" + change["path"]
            if change["operation"] == "delete":
                self._git("update-index", "--force-remove", "--", path, env=env)
            else:
                oid = self._git("hash-object", "-w", "--stdin", data=change["content"].encode()).decode().strip()
                mode = files.get(change["path"], ("100644", ""))[0]
                self._git("update-index", "--add", "--cacheinfo", f"{mode},{oid},{path}", env=env)
        tree = self._git("write-tree", env=env).decode().strip()
        message = f"发布知识包 {record['package_id']}\n\nChange-Set: {record['change_set_id']}\n"
        if record.get("source_commit"):
            message += f"Source-Commit: {record['source_commit']}\n"
        new = self._git("commit-tree", tree, "-p", base, data=message.encode(), env=env).decode().strip()
        if initialized:
            self._git("update-ref", PUBLISH_REF, new, base, env=env)
        else:
            with self._db() as db:
                verify = "" if self._base(db) else f"verify HEAD {base}\n"
            updates = f"start\n{verify}create {PUBLISH_REF} {new}\nprepare\ncommit\n"
            self._git("update-ref", "--stdin", data=updates.encode(), env=env)
        return new

    def create_artifact(self, data, principal):
        artifact = self._start("artifact", data, principal)
        category = data.get("artifact_type")
        if category not in ARTIFACT_TYPES:
            raise GovernanceError("invalid_request", "Unknown artifact type")
        content = _text(data.get("content"), "content", 500_000)
        commit = data.get("commit")
        if commit is not None and (not isinstance(commit, str) or not COMMIT.fullmatch(commit)):
            raise GovernanceError("invalid_request", "Expected a full Git commit SHA")
        sanitized = _redact(content)
        artifact.update(
            artifact_type=category, title=_redact(_text(data.get("title", category), "title")),
            content=sanitized, content_hash=_sha(sanitized.encode()),
            source_hash=_sha(content.encode()), redacted=sanitized != content,
        )
        for field in ("repository", "commit", "path"):
            if data.get(field) is not None:
                artifact[field] = _path(data[field]) if field == "path" else _text(data[field], field, 240)
        with self._db(write=True) as db:
            self._save(db, "artifact", artifact, principal, "registered")
        return artifact

    def create_candidate(self, data, principal):
        with self._db(write=True) as db:
            return self._candidate(db, data, principal)

    def _candidate(self, db, data, principal):
        candidate = self._start("candidate", data, principal)
        artifact_ids = _ids(data.get("artifact_refs", []), "artifact refs")
        artifacts = [self._lookup(db, "artifact", key, principal) for key in artifact_ids]
        if any(item["project_id"] != candidate["project_id"] for item in artifacts):
            raise GovernanceError("project_mismatch", "Candidate and artifacts must share a project")
        if candidate["visibility"] == "project" and any(item["visibility"] != "project" for item in artifacts):
            raise GovernanceError("forbidden", "Share the source artifact before sharing its extraction", 403)
        target = data.get("proposed_knowledge_id")
        if target is not None:
            _text(target, "proposed knowledge ID", 180)
        scope = data.get("scope", {})
        self.engine.loader.validate("Scope", scope, code="invalid_request")
        candidate.update(
            title=_redact(_text(data.get("title"), "title")),
            summary=_redact(_text(data.get("summary", data.get("title")), "summary", 10000)),
            scope=scope, proposed_knowledge_id=target,
            artifact_refs=artifact_ids, evidence_refs=[], revision=1, status="candidate",
        )
        self._save(db, "candidate", candidate, principal, "proposed")
        return candidate

    def create_acquisition(self, data, principal):
        job = self._start("job", data, principal)
        artifact_ids = _ids(data.get("artifact_refs", []), "artifact refs")
        if not artifact_ids:
            raise GovernanceError("invalid_request", "Register at least one acquisition artifact")
        with self._db(write=True) as db:
            artifacts = [self._lookup(db, "artifact", key, principal) for key in artifact_ids]
            items = []
            for artifact in artifacts:
                if artifact["project_id"] != job["project_id"]:
                    raise GovernanceError("project_mismatch", "Acquisition and artifacts must share a project")
                if job["visibility"] == "project" and artifact["visibility"] != "project":
                    raise GovernanceError("forbidden", "Share the source artifact before sharing its extraction", 403)
                scope = data.get("scope", {})
                parts = list(claims(artifact["content"], version=scope.get("game_version")))
                if len(parts) > 512:
                    raise GovernanceError("invalid_request", "Split source into sections of at most 512 claims")
                for part in parts:
                    identity = _sha(_encode([artifact["artifact_id"], job["created_by"], job["visibility"],
                                             scope, data.get("proposed_knowledge_id"), part["fingerprint"]]).encode())
                    prior = db.execute("SELECT id FROM records WHERE kind='candidate' AND "
                                       "json_extract(payload,'$.extraction_id')=?", (identity,)).fetchone()
                    if prior:
                        self._lookup(db, "candidate", prior[0], principal)
                        if prior[0] not in items:
                            items.append(prior[0])
                        continue
                    candidate_scope = dict(scope)
                    if part["version"] and scope.get("game_id") == "dnf":
                        candidate_scope.setdefault("game_version", part["version"])
                    candidate = self._candidate(db, {
                        "project_id": job["project_id"], "visibility": job["visibility"],
                        "title": part["heading"] or artifact["title"], "summary": part["statement"],
                        "artifact_refs": [artifact["artifact_id"]], "scope": candidate_scope,
                        "proposed_knowledge_id": data.get("proposed_knowledge_id"),
                    }, principal)
                    stance = "refutes" if "counterexample" in part["issues"] else "supports"
                    evidence = self._evidence(db, candidate, artifact, {"line": part["line"], "stance": stance}, principal)
                    candidate.update(evidence_refs=[evidence["evidence_id"]], extraction_method="rule_based",
                                     extraction_id=identity, issues=part["issues"], domain=part["domain"])
                    if stance == "refutes" or ("scope" in part["issues"] and scope.get("game_version")):
                        candidate["status"] = "conflict"
                        if candidate["proposed_knowledge_id"]:
                            self._record_revalidation(db, candidate, "candidate",
                                                      [candidate["proposed_knowledge_id"]], principal, None)
                    self._save(db, "candidate", candidate, principal, "evidence_bound")
                    items.append(candidate["candidate_id"])
            job.update(artifact_refs=artifact_ids, candidate_ids=items, status="completed", completed_at=_now())
            self._save(db, "job", job, principal, "completed")
        return job

    def _evidence(self, db, candidate, artifact, data, principal):
        if candidate["project_id"] != artifact["project_id"]:
            raise GovernanceError("project_mismatch", "Evidence must belong to the candidate project")
        if candidate["visibility"] == "project" and artifact["visibility"] != "project":
            raise GovernanceError("forbidden", "Share the source artifact before sharing its evidence", 403)
        stance = data.get("stance", "supports")
        if stance not in ("supports", "refutes"):
            raise GovernanceError("invalid_request", "Evidence stance must be supports or refutes")
        start = data.get("line", 1)
        end = data.get("end_line", start)
        lines = artifact["content"].splitlines()
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines) or end - start >= 100:
            raise GovernanceError("invalid_request", "Evidence requires a valid range of at most 100 lines")
        result = self._start("evidence", {
            "project_id": candidate["project_id"], "visibility": artifact["visibility"],
        }, principal)
        excerpt = "\n".join(lines[start - 1:end])
        if len(excerpt) > 32000:
            raise GovernanceError("invalid_request", "Evidence excerpt exceeds 32 KB")
        result.update(artifact_id=artifact["artifact_id"], candidate_id=candidate["candidate_id"],
                      line=start, end_line=end, excerpt=excerpt, content_hash=_sha(excerpt.encode()), stance=stance)
        for field in ("repository", "commit", "path"):
            if field in artifact:
                result[field] = artifact[field]
        self._save(db, "evidence", result, principal, "bound")
        return result

    @staticmethod
    def _check_integrity(evidence, check):
        return bool(evidence) and all(_sha(item["excerpt"].encode()) == item["content_hash"] for item in evidence)

    @staticmethod
    def _check_contains(evidence, check):
        expected = check["expected"]
        return any(expected in item["excerpt"] for item in evidence)

    @staticmethod
    def _check_test(evidence, check):
        results = [item["excerpt"] for item in evidence if item.get("artifact_type") == "test_result"]
        return any(re.search(r"\b(?:[1-9]\d* passed|test result: ok|tests passed)\b", result, re.I)
                   for result in results) and not any(
            re.search(r"\b(?:[1-9]\d* failed|errors?: [1-9]\d*)\b", result, re.I) for result in results)

    def _plan(self, data):
        checks = data.get("checks", ["evidence_integrity"])
        if not isinstance(checks, list) or not 1 <= len(checks) <= 12:
            raise GovernanceError("invalid_request", "Expected one to twelve checks")
        plan = []
        for item in checks:
            check = {"kind": item} if isinstance(item, str) else item
            if not isinstance(check, dict) or check.get("kind") not in self.checkers:
                raise GovernanceError("unknown_checker", "Validation requires a registered checker")
            kind = check["kind"]
            spec = {"kind": kind}
            if kind == "evidence_contains":
                spec["expected"] = _text(check.get("expected"), "expected evidence text", 200)
            plan.append(spec)
        return plan

    def _validate_evidence(self, entries, checks):
        supporting = [item for item in entries if item.get("stance", "supports") == "supports"]
        results = [{"kind": check["kind"], "passed": bool(self.checkers[check["kind"]](
            entries if check["kind"] == "evidence_integrity" else supporting, check))}
                   for check in checks]
        return {"run_id": uuid4().hex, "passed": bool(supporting) and all(item["passed"] for item in results),
                "checks": results, "at": _now()}

    def validate_revalidation(self, key, data, principal):
        refs = _ids(data.get("artifact_refs"), "artifact refs")
        if not refs:
            raise GovernanceError("invalid_request", "Revalidation requires new verification artifacts")
        checks = self._plan(data)
        with self._db(write=True) as db:
            task = self._lookup(db, "revalidation", key, principal)
            self._normalize_revalidation(task)
            if not _reviewer(principal):
                self._owner(task, principal)
            self._revision(task, data)
            if task["status"] not in {"pending", "failed"}:
                raise GovernanceError("invalid_transition", "This task cannot be validated again", 409)
            entries = []
            for ref in refs:
                artifact = self._lookup(db, "artifact", ref, principal)
                if artifact["project_id"] != task["project_id"]:
                    raise GovernanceError("project_mismatch", "Artifact must belong to the revalidation project")
                if task["visibility"] == "project" and artifact["visibility"] != "project":
                    raise GovernanceError("forbidden", "Share the evidence for the project before using it on this task", 403)
                entries.append({**artifact, "excerpt": artifact["content"]})
            result = self._validate_evidence(entries, checks)
            result.update(artifact_refs=refs, principal_id=principal["principal_id"])
            task.update(validation=result, revision=task["revision"] + 1,
                        status="passed" if result["passed"] else "failed")
            self._save(db, "revalidation", task, principal, "validate")
            return self._view_record("revalidation", task, principal)

    @staticmethod
    def _normalize_revalidation(record):
        if "subject_revision" not in record:
            record.update(subject_revision=record["revision"], revision=1, status="pending")

    def candidate_action(self, key, action, data, principal, *, visible=None, sessions=None):
        with self._db(write=True) as db:
            candidate = self._lookup(db, "candidate", key, principal)
            if action != "resolve-conflict":
                self._owner(candidate, principal)
            if candidate["status"] in {"needs_review", "approved", "published", "rejected", "withdrawn"}:
                raise GovernanceError("invalid_transition", "Candidate is already submitted", 409)
            candidate["revision"] += 1
            if action == "deduplicate":
                candidate["deduplication"] = self._deduplicate(db, candidate, principal, visible)
            elif action == "bind-evidence":
                artifact = self._lookup(db, "artifact", _text(data.get("artifact_id"), "artifact_id"), principal)
                evidence = self._evidence(db, candidate, artifact, data, principal)
                candidate["evidence_refs"].append(evidence["evidence_id"])
                if artifact["artifact_id"] not in candidate["artifact_refs"]:
                    candidate["artifact_refs"].append(artifact["artifact_id"])
                if evidence["stance"] == "refutes" or candidate["status"] == "conflict":
                    candidate["status"] = "conflict"
                    if candidate["proposed_knowledge_id"]:
                        self._record_revalidation(db, candidate, "candidate", [candidate["proposed_knowledge_id"]],
                                                  principal, sessions)
                else:
                    candidate["status"] = "candidate"
                candidate.pop("validation", None)
            elif action == "resolve-conflict":
                if not _reviewer(principal):
                    raise GovernanceError("forbidden", "Resolving evidence requires a reviewer", 403)
                if candidate["status"] != "conflict":
                    raise GovernanceError("invalid_transition", "Candidate has no unresolved evidence conflict", 409)
                candidate["conflict_resolution"] = {"actor": principal["principal_id"], "at": _now(),
                                                    "reason": _redact(_text(data.get("reason"), "reason", 5000))}
                candidate["status"] = "candidate"
            elif action == "validation-plan":
                if candidate["status"] == "conflict":
                    raise GovernanceError("unresolved_conflict", "Resolve conflicting evidence before validation", 409)
                candidate["validation_plan"] = self._plan(data)
                candidate["status"] = "validation_planned"
                candidate.pop("validation", None)
            elif action == "validate":
                if candidate["status"] == "conflict":
                    raise GovernanceError("unresolved_conflict", "Resolve conflicting evidence before validation", 409)
                if "validation_plan" not in candidate:
                    raise GovernanceError("validation_plan_required", "Create a validation plan first", 409)
                evidence = []
                for key in candidate["evidence_refs"]:
                    item = self._lookup(db, "evidence", key, principal)
                    artifact = self._lookup(db, "artifact", item["artifact_id"], principal)
                    evidence.append({**item, "artifact_type": artifact["artifact_type"]})
                candidate["validation"] = self._validate_evidence(evidence, candidate["validation_plan"])
                candidate["status"] = ("validated" if candidate["validation"]["passed"] else
                                       "validation_failed" if evidence else "needs_more_evidence")
                if candidate["proposed_knowledge_id"] and candidate["validation"]["passed"]:
                    self._record_revalidation(db, candidate, "candidate", [candidate["proposed_knowledge_id"]],
                                              principal, sessions)
            elif action == "submit-review":
                if candidate["status"] != "validated":
                    raise GovernanceError("candidate_not_validated", "Candidate must pass validation first", 409)
                candidate["status"] = "needs_review"
            else:
                raise GovernanceError("invalid_request", "Unknown candidate action")
            self._save(db, "candidate", candidate, principal, action)
            return candidate

    def _deduplicate(self, db, candidate, principal, visible):
        normalized = " ".join(candidate["title"].casefold().split())
        related = [record["candidate_id"] for (payload,) in db.execute(
            "SELECT payload FROM records WHERE kind='candidate' AND id<>?", (candidate["candidate_id"],))
            for record in [json.loads(payload)] if _visible(record, principal)
            and record["project_id"] == candidate["project_id"]
            and " ".join(record["title"].casefold().split()) == normalized]
        existing = self.engine.search({"query": candidate["title"], "scope": candidate["scope"], "limit": 10}, visible=visible)
        same_title = [item["knowledge_id"] for item in existing["items"]
                      if " ".join(item["title"].casefold().split()) == normalized]
        target = candidate["proposed_knowledge_id"]
        if target:
            try:
                self.engine.get(target, scope=candidate["scope"], visible=visible)
                same_title.insert(0, target)
            except EngineError as exc:
                if exc.code != "knowledge_not_found":
                    raise
        decision = "update_candidate" if target in same_title else "possible_duplicate" if related or same_title else "new"
        return {"decision": decision, "candidate_ids": related, "knowledge_ids": list(dict.fromkeys(same_title))}

    def _impact_snapshot(self, knowledge_ids, visible, *, sessions=None, principal=None, project_id=None):
        with self.engine.index.connect() as db:
            generation, units = self.engine.index.snapshot(db)
        units = {key: unit for key, unit in units.items()
                 if unit["governance"]["status"] == "verified" and (visible is None or visible(unit))}
        roots = set(knowledge_ids) & units.keys()
        known_kinds = {"skill", "workflow", "activation_profile"}
        reverse = {}
        for key, unit in units.items():
            references = {target for field in ("depends_on", "related_to", "conflicts_with", "supersedes")
                          for target in unit["relations"].get(field, [])}
            if unit["type"] in known_kinds:
                data = unit["content"].get("data")
                declared = data.get("knowledge_refs") if isinstance(data, dict) else None
                if isinstance(declared, list):
                    references.update(target for target in declared if isinstance(target, str))
            for target in references & units.keys():
                reverse.setdefault(target, set()).add(key)
        impacted = {}
        seen, current = set(roots), set(roots)
        while current:
            downstream = {}
            for source in current:
                for dependent in reverse.get(source, set()) - seen:
                    downstream.setdefault(dependent, set()).add(source)
            impacted.update(downstream)
            seen.update(downstream)
            current = set(downstream)
        affected = [
            {"knowledge_id": key, "revision": units[key]["revision"], "package_id": units[key]["package_id"],
             "references": sorted(sources), "revalidation_required": True}
            for key, sources in sorted(impacted.items())
        ]
        references = {kind: [] for kind in sorted(known_kinds)}
        versions = {}
        for key in sorted(seen):
            unit = units[key]
            if key in impacted and unit["type"] in known_kinds:
                references[unit["type"]].append({
                    "id": key, "revision": unit["revision"], "package_id": unit["package_id"],
                    "references": sorted(impacted[key]), "source_refs": unit["governance"]["source_refs"],
                })
            for field in ("driver_versions", "framework_versions", "game_versions", "protocol_versions"):
                versions.setdefault(field, set()).update(unit["scope"].get(field, []))
        active = []
        if sessions is not None and principal is not None and seen:
            for session in sessions.list(principal)["items"]:
                if session["status"] != "active" or project_id is not None and session["project_id"] != project_id:
                    continue
                try:
                    bundle = sessions.bundle(principal, session["session_id"])
                except EngineError as exc:
                    if exc.code in {"unresolved_activation", "session_not_found"}:
                        continue
                    raise
                matched = [item for item in bundle["knowledge_references"] if item["knowledge_id"] in seen]
                if matched:
                    active.append({
                        "session_id": bundle["session_id"], "context_revision": bundle["context_revision"],
                        "generation": bundle["generation"], "knowledge_ids": sorted({item["knowledge_id"] for item in matched}),
                        "snapshot_policy": "pinned", "revalidation_required": True,
                        "new_revision_available": any(
                            item[field] != units[item["knowledge_id"]][field]
                            for item in matched for field in ("revision", "package_version")
                        ),
                    })
        return {
            "generation": generation, "knowledge_ids": sorted(roots), "affected": affected,
            "references": references, "active_sessions": active,
            "versions": {field: sorted(values) for field, values in versions.items() if values},
        }

    def _record_revalidation(self, db, subject, category, knowledge_ids, principal, sessions):
        if not knowledge_ids:
            return
        subject_id = subject[f"{category}_id"]
        if db.execute("""
            SELECT 1 FROM records WHERE kind='revalidation'
              AND json_extract(payload, '$.subject_id')=?
              AND json_extract(payload, '$.subject_revision')=?
        """, (subject_id, subject["revision"])).fetchone():
            return
        run = self._start("revalidation", {"project_id": subject["project_id"],
                                          "visibility": subject["visibility"]}, principal)
        analysis = self._impact_snapshot(
            knowledge_ids, lambda unit: _package_access(principal, unit["package_id"]),
            sessions=sessions, principal=principal, project_id=subject["project_id"],
        )
        run.update(subject_type=category, subject_id=subject_id, subject_revision=subject["revision"], revision=1,
                   status="pending", requested_knowledge_ids=knowledge_ids, analysis=analysis)
        if "package_id" in subject:
            run["package_id"] = subject["package_id"]
        self._save(db, "revalidation", run, principal, "scheduled")

    def impact(self, knowledge_id, *, visible=None, sessions=None, principal=None, project_id=None):
        result = self._impact_snapshot([knowledge_id], visible, sessions=sessions, principal=principal,
                                       project_id=project_id)
        if not result["knowledge_ids"]:
            raise GovernanceError("knowledge_not_found", "Knowledge is unavailable", 404)
        result["knowledge_id"] = knowledge_id
        result["revalidation_runs"] = []
        if principal is not None:
            with self._db() as db:
                for (payload,) in db.execute(
                    "SELECT payload FROM records WHERE kind='revalidation' ORDER BY rowid DESC"):
                    run = json.loads(payload)
                    if (_visible(run, principal, artifact=True)
                            and (project_id is None or run["project_id"] == project_id)
                            and knowledge_id in run["requested_knowledge_ids"]):
                        # The immutable record stays in the audit DB. Recheck current ACL before disclosing metadata.
                        self._normalize_revalidation(run)
                        result["revalidation_runs"].append({
                            **{key: run[key] for key in (
                                "revalidation_id", "subject_type", "subject_id", "revision", "status", "created_at")},
                            "generation": run["analysis"]["generation"],
                        })
        return result
