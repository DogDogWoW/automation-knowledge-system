"""Owned, revisioned knowledge sessions and explicitly shared snapshots."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from hmac import compare_digest
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from . import corrections
from .engine import EngineError
from .engine.retrieval import eligible
from .redaction import redact

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ACTIVE = {"activated", "already_active"}
_ROLES = {"agent", "maintainer", "admin", "reviewer"}
_INTENT_FIELDS = {"query", "mandatory_ids", "explicit_ids", "excluded_ids", "mode", "skill_ids",
                  "projection_overrides"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _ids(values, *, wildcard=False):
    return isinstance(values, list) and all(isinstance(value, str) and (
        _ID.fullmatch(value) or wildcard and value == "*") for value in values)


def _ordered(*groups):
    return list(dict.fromkeys(item for group in groups for item in group))


class SessionStore:
    def __init__(self, data_path, engine, principals_path):
        self.path = Path(data_path) / "sessions.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = engine
        self.principals_path = Path(principals_path)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL, state TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS session_owner ON sessions(workspace, owner);
                CREATE TABLE IF NOT EXISTS session_events (
                    sequence INTEGER PRIMARY KEY, session TEXT NOT NULL, event TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS session_event ON session_events(session, sequence);
                CREATE TABLE IF NOT EXISTS session_snapshots (id TEXT PRIMARY KEY, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_history (
                    session TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
                    PRIMARY KEY(session, revision)
                );
                CREATE TABLE IF NOT EXISTS session_token_usage (
                    session TEXT NOT NULL, event_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    actual_tokens INTEGER NOT NULL, PRIMARY KEY(session, event_id)
                );
                CREATE INDEX IF NOT EXISTS token_usage_revision ON session_token_usage(session, revision);
                INSERT OR IGNORE INTO session_history
                    SELECT id, json_extract(state, '$.session.context_revision'), state FROM sessions;
            """)

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _principals(self):
        try:
            data = json.loads(self.principals_path.read_text(encoding="utf-8"))
            entries = data["principals"]
            if not isinstance(entries, list):
                return []
        except (OSError, ValueError, TypeError, KeyError):
            return []
        valid = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            digest = entry.get("token_sha256")
            if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
                continue
            if not _ids([entry.get(key) for key in ("principal_id", "agent_id", "workspace_id")]):
                continue
            projects, packages = entry.get("project_ids"), entry.get("package_ids", [])
            roles, scopes = entry.get("roles"), entry.get("scopes", [])
            if not (_ids(projects, wildcard=True) and _ids(packages, wildcard=True)
                    and isinstance(roles, list) and all(isinstance(role, str) and role in _ROLES for role in roles)
                    and isinstance(scopes, list) and all(isinstance(scope, str) for scope in scopes)):
                continue
            if "expires_at" in entry:
                try:
                    if datetime.fromisoformat(entry["expires_at"]) <= datetime.now(timezone.utc):
                        continue
                except (TypeError, ValueError):
                    continue
            valid.append(entry)
        return valid

    def authenticate(self, token):
        digest = sha256(token.encode("utf-8")).hexdigest()
        matches = [entry for entry in self._principals() if compare_digest(entry["token_sha256"], digest)]
        if len(matches) != 1:
            return None
        return {key: value for key, value in matches[0].items() if key != "token_sha256"}

    @staticmethod
    def _project(principal, project_id):
        projects = principal["project_ids"]
        return project_id is None or project_id in projects or "*" in projects

    def visible(self, principal, project_id=None):
        if not self._project(principal, project_id):
            raise EngineError("forbidden", "Project access is unavailable")
        package_ids = set(principal.get("package_ids", ()))
        return lambda unit: "*" in package_ids or unit["package_id"] in package_ids

    def _get(self, db, principal, session_id):
        row = db.execute("SELECT state FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row:
            state = json.loads(row[0])
            session = state["session"]
            if (session["workspace_id"] == principal["workspace_id"]
                    and session["owner_principal_id"] == principal["principal_id"]
                    and self._project(principal, session["project_id"])):
                return state
        raise EngineError("session_not_found", "Session is unavailable")

    def _event(self, db, session, action, actor, **params):
        event = {"event_id": uuid4().hex, "session_id": session["session_id"],
                 "context_revision": session["context_revision"], "event_type": action,
                 "principal_id": actor["principal_id"], "created_at": _now(), **params}
        db.execute("INSERT INTO session_events(session,event) VALUES(?,?)", (session["session_id"], _json(event)))

    def _save(self, db, state):
        db.execute("UPDATE sessions SET state=? WHERE id=?", (_json(state), state["session"]["session_id"]))
        self._save_revision(db, state)

    def _save_revision(self, db, state):
        session = state["session"]
        db.execute("INSERT INTO session_history VALUES(?,?,?)",
                   (session["session_id"], session["context_revision"], _json(state)))

    def _new_session(self, db, principal, payload, generation):
        if not generation:
            raise EngineError("index_unavailable", "No active knowledge generation")
        stamp = _now()
        session = {key: payload[key] for key in ("task_id", "scope", "token_budget", "project_id")}
        session.update(session_id=uuid4().hex, context_revision=0, status="created",
                       workspace_id=principal["workspace_id"], owner_principal_id=principal["principal_id"],
                       generation=generation, created_at=stamp, updated_at=stamp)
        state = {"session": session, "intent": {}, "items": [], "budget": session["token_budget"]}
        db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (
            session["session_id"], session["workspace_id"], session["owner_principal_id"], _json(state)))
        self._save_revision(db, state)
        self._event(db, session, "create", principal)
        return state

    def create(self, principal, payload):
        self.engine.loader.validate("CreateContextSession", payload, code="invalid_request")
        self.visible(principal, payload["project_id"])
        generation = self.engine.status()["active_generation"]
        with self._db(write=True) as db:
            return self._new_session(db, principal, payload, generation)["session"]

    def execute(self, principal, payload):
        fields = ("schema_version", "task_id", "scope", "token_budget", "project_id")
        self.engine.loader.validate("CreateContextSession", {key: payload[key] for key in fields if key in payload},
                                    code="invalid_request")
        plan = self.engine.plan(payload, visible=self.visible(principal, payload["project_id"]))
        if plan["blocked"]:
            raise EngineError("unresolved_activation", "Mandatory knowledge could not be activated", plan)
        with self._db(write=True) as db:
            state = self._new_session(db, principal, payload, plan["generation"])
            intent = {key: payload[key] for key in _INTENT_FIELDS if key in payload}
            self._apply_plan(db, principal, state, plan, intent, state["budget"], "expand")
            return self._bundle(principal, state)

    def list(self, principal):
        with self._db() as db:
            rows = db.execute("SELECT state FROM sessions WHERE workspace=? AND owner=? ORDER BY rowid DESC",
                              (principal["workspace_id"], principal["principal_id"])).fetchall()
        sessions = [json.loads(row[0])["session"] for row in rows]
        return {"items": [session for session in sessions if self._project(principal, session["project_id"])]}

    def knowledge_history(self, principal, knowledge_id, project_id=None, limit=20):
        if not _ids([knowledge_id]) or (project_id is not None and not _ids([project_id])):
            raise EngineError("invalid_request", "Invalid knowledge ID or project ID")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise EngineError("invalid_request", "limit must be 1–100")
        self.visible(principal, project_id)
        projects = principal["project_ids"]
        result = []
        with self._db() as db:
            rows = db.execute("""
                SELECT history.state FROM sessions
                JOIN session_history AS history ON history.session=sessions.id
                WHERE sessions.workspace=? AND sessions.owner=?
                  AND (? IS NULL OR json_extract(sessions.state, '$.session.project_id')=?)
                  AND (? OR json_extract(sessions.state, '$.session.project_id') IN (SELECT value FROM json_each(?)))
                  AND EXISTS (
                    SELECT 1 FROM json_each(history.state, '$.items')
                    WHERE json_extract(value, '$.knowledge_id')=?
                  )
                ORDER BY json_extract(history.state, '$.session.updated_at') DESC, history.revision DESC, history.session
            """, (principal["workspace_id"], principal["principal_id"], project_id, project_id,
                  "*" in projects, _json(projects), knowledge_id))
            for (payload,) in rows:
                state = json.loads(payload)
                try:
                    bundle = self._assemble_bundle(principal, state, history=True)
                except EngineError as exc:
                    if exc.code != "unresolved_activation":
                        raise
                    continue
                item = next((item for item in bundle["knowledge_references"] if item["knowledge_id"] == knowledge_id), None)
                if item is None:
                    continue
                session = state["session"]
                result.append({
                    **{key: session[key] for key in ("session_id", "task_id", "project_id", "context_revision")},
                    "package_id": item["package_id"], "package_version": item["package_version"],
                    "knowledge_revision": item["revision"], "projection": item["projection"],
                    "created_at": session["updated_at"],
                })
                if len(result) == limit:
                    break
        return {"items": result}

    def get(self, principal, session_id):
        with self._db() as db:
            state = self._get(db, principal, session_id)
        session = state["session"]
        if session["status"] == "active" and self._has_updates(principal, state):
            session["new_revision_available"] = True
        return session

    def _has_updates(self, principal, state):
        session = state["session"]
        visible = self.visible(principal, session["project_id"])
        if self._revoked(state):
            return True
        with self.engine.index.connect() as db:
            active = self.engine.index.active(db)
            if active == session["generation"]:
                return False
            _, units = self.engine.index.snapshot(db, active)
            units, _ = corrections.apply(units, session["scope"])
        for item in state["items"]:
            unit = units.get(item["knowledge_id"])
            if unit and visible(item) and visible(unit) and eligible(unit, session["scope"]):
                if (unit["package_version"], unit["revision"]) != (item["package_version"], item["revision"]):
                    return True
        return False

    def events(self, principal, session_id):
        with self._db() as db:
            self._get(db, principal, session_id)
            rows = db.execute("SELECT event FROM session_events WHERE session=? ORDER BY sequence",
                              (session_id,)).fetchall()
        return {"items": [json.loads(row[0]) for row in rows]}

    def _bundle(self, principal, state):
        with self.engine.metrics.measure("context_assembly"):
            return self._assemble_bundle(principal, state)

    def _revoked(self, state):
        scope = state["session"]["scope"]
        revoked = corrections.blocked_ids(state["items"], game_version=scope.get("game_version"),
                                          build=scope.get("client_build"))
        if revoked:
            # A dependency shared between roots appears only once in the stored plan.
            with self.engine.index.connect() as db:
                _, units = self.engine.index.snapshot(db, state["session"]["generation"])
            revoked = corrections.dependents(units, revoked)
        return revoked

    def _assemble_bundle(self, principal, state, *, history=False):
        session = state["session"]
        visible = self.visible(principal, session["project_id"])
        items = state["items"]
        hidden = {item["knowledge_id"] for item in items if not visible(item)}
        if not history:
            hidden.update(self._revoked(state))
        # One dependency may be shared by several otherwise independent roots.
        if hidden:
            hidden = corrections.dependents({r["knowledge_id"]: {"relations": {"depends_on": r.get("depends_on", ())}}
                                              for r in items}, hidden)
        blocked = hidden | {item["dependency_path"][0] for item in items
                            if item["knowledge_id"] in hidden and item.get("dependency_path")}
        references = [item for item in items if item["knowledge_id"] not in blocked
                      and not blocked.intersection(item.get("dependency_path", ()))]
        if len(references) != len(items) and any(item["priority"] == "mandatory" for item in items
                                                if item not in references):
            raise EngineError("unresolved_activation", "Mandatory knowledge is no longer available")
        return {
            "session_id": session["session_id"], "context_revision": session["context_revision"],
            "scope": session["scope"], "generation": session["generation"],
            "projection_revisions": {r["knowledge_id"]: [r["revision"], r["projection"]] for r in references},
            "knowledge_references": references, "observed_facts": [], "derived_facts": [],
            "token_usage": {"estimated": sum(item["estimated_tokens"] for item in references),
                            "budget": state["budget"]},
        }

    @staticmethod
    def _historical_state(db, session_id, revision):
        if type(revision) is not int or not 0 <= revision <= 2**63 - 1:
            raise EngineError("invalid_request", "An integer revision is required")
        row = db.execute("SELECT state FROM session_history WHERE session=? AND revision=?",
                         (session_id, revision)).fetchone()
        if not row:
            raise EngineError("revision_not_found", "The context revision is unavailable")
        return json.loads(row[0])

    @staticmethod
    def _actual(db, session_id, revision):
        rows = db.execute("SELECT actual_tokens FROM session_token_usage WHERE session=? AND revision=?",
                          (session_id, revision)).fetchall()
        return sum(row[0] for row in rows) if rows else None

    def bundle(self, principal, session_id, revision=None):
        with self._db() as db:
            state = self._get(db, principal, session_id)
            if revision is not None:
                state = self._historical_state(db, session_id, revision)
            bundle = self._bundle(principal, state)
            actual = self._actual(db, session_id, bundle["context_revision"])
            if actual is not None:
                bundle["token_usage"]["actual"] = actual
            return bundle

    def usage(self, principal, session_id, payload):
        revision, event_id, actual = (payload.get(key) for key in ("revision", "event_id", "actual_tokens"))
        if (not isinstance(event_id, str) or len(event_id) > 128 or not _ID.fullmatch(event_id)
                or type(actual) is not int or not 0 <= actual <= 2**63 - 1):
            raise EngineError("invalid_request", "An event ID and a non-negative integer token count are required")
        with self._db(write=True) as db:
            self._get(db, principal, session_id)
            state = self._historical_state(db, session_id, revision)
            row = db.execute("SELECT revision,actual_tokens FROM session_token_usage WHERE session=? AND event_id=?",
                             (session_id, event_id)).fetchone()
            if row is not None and row != (revision, actual):
                raise EngineError("usage_conflict", "Usage event already has a different revision or token count")
            if row is None:
                db.execute("INSERT INTO session_token_usage VALUES(?,?,?,?)", (session_id, event_id, revision, actual))
                self._event(db, state["session"], "record_usage", principal, usage_event_id=event_id, actual_tokens=actual)
            total = self._actual(db, session_id, revision)
        if row is None:
            self.engine.metrics.count("actual_tokens", actual)
        return {"session_id": session_id, "context_revision": revision, "event_id": event_id,
                "actual_tokens": actual, "total_actual_tokens": total}

    @staticmethod
    def _require_revision(session, payload, *, optional=False):
        revision = payload.get("revision")
        if optional and revision is None:
            return
        if type(revision) is not int or revision < 0:
            raise EngineError("invalid_request", "An integer revision is required")
        if revision != session["context_revision"]:
            raise EngineError("revision_conflict", "Context revision has changed",
                              {"context_revision": session["context_revision"]})

    def update(self, principal, session_id, payload, operation):
        with self._db() as db:
            state = self._get(db, principal, session_id)
        session = state["session"]
        self._require_revision(session, payload)
        if session["status"] == "closed":
            raise EngineError("session_closed", "Session has already closed")
        if payload.get("scope", session["scope"]) != session["scope"]:
            raise EngineError("invalid_request", "Session scope cannot change")
        if payload.get("project_id", session["project_id"]) != session["project_id"]:
            raise EngineError("invalid_request", "Session project cannot change")
        budget = payload.get("token_budget", state["budget"])
        if type(budget) is not int or not 0 <= budget <= session["token_budget"]:
            raise EngineError("invalid_request", "Requested budget exceeds the session allocation")
        intent = state["intent"]
        incoming = {key: payload[key] for key in _INTENT_FIELDS if key in payload}
        plan_request = {"schema_version": "1.0", "scope": session["scope"], "token_budget": budget}
        self.engine.loader.validate("ActivationRequest", {**plan_request, **incoming}, code="invalid_request")
        if operation == "expand":
            for key in ("mandatory_ids", "explicit_ids", "excluded_ids", "skill_ids"):
                incoming[key] = _ordered(intent.get(key, []), incoming.get(key, []))
            if "projection_overrides" in incoming:
                incoming["projection_overrides"] = {
                    **intent.get("projection_overrides", {}), **incoming["projection_overrides"],
                }
            excluded = set(incoming["excluded_ids"])
            formerly_active = (item["knowledge_id"] for item in state["items"]
                               if item["knowledge_id"] not in excluded and len(item.get("dependency_path", ())) <= 1)
            incoming["explicit_ids"] = _ordered(incoming["explicit_ids"], formerly_active)
            intent = {**intent, **incoming}
        elif operation == "deactivate":
            ids = payload.get("knowledge_ids")
            if not _ids(ids) or not ids:
                raise EngineError("invalid_request", "knowledge_ids must contain at least one knowledge ID")
            intent["excluded_ids"] = _ordered(intent.get("excluded_ids", []), ids)
            intent["explicit_ids"] = [key for key in intent.get("explicit_ids", []) if key not in ids]
        generation = (self.engine.status()["active_generation"] if operation == "refresh" else session["generation"])
        if not generation:
            raise EngineError("index_unavailable", "No active knowledge generation")
        plan = self.engine.plan({**plan_request, **intent}, generation=generation,
                                visible=self.visible(principal, session["project_id"]))
        if plan["unresolved"]:
            with self._db(write=True) as db:
                current = self._get(db, principal, session_id)["session"]
                self._require_revision(current, payload)
                self._event(db, session, f"{operation}_blocked", principal, unresolved=len(plan["unresolved"]))
            raise EngineError("unresolved_activation", "Mandatory knowledge could not be activated",
                              {"unresolved": plan["unresolved"], "token_usage": plan["token_usage"]})
        old_revision = session["context_revision"]
        with self._db(write=True) as db:
            current = self._get(db, principal, session_id)["session"]
            self._require_revision(current, {"revision": old_revision})
            self._apply_plan(db, principal, state, plan, intent, budget, operation)
        if operation == "expand":
            self.engine.metrics.count("dynamic_activations")
        return self._bundle(principal, state)

    def _apply_plan(self, db, principal, state, plan, intent, budget, operation):
        state.update(items=[item for item in plan["items"] if item["decision"] in _ACTIVE], intent=intent, budget=budget)
        session = state["session"]
        generation = plan["generation"]
        session.update(context_revision=session["context_revision"] + 1, status="active", generation=generation,
                       updated_at=_now())
        self._save(db, state)
        self._event(db, session, operation, principal, count=len(state["items"]), generation=generation)

    def expand(self, principal, session_id, payload):
        return self.update(principal, session_id, payload, "expand")

    def close(self, principal, session_id, payload):
        summary = payload.get("summary")
        if "summary" in payload and (not isinstance(summary, str) or len(summary) > 4000):
            raise EngineError("invalid_request", "Invalid session summary")
        with self._db(write=True) as db:
            state = self._get(db, principal, session_id)
            session = state["session"]
            if session["status"] == "closed":
                return session
            self._require_revision(session, payload, optional=True)
            stamp = _now()
            session.update(status="closed", updated_at=stamp, closed_at=stamp,
                           context_revision=session["context_revision"] + 1)
            if summary is not None:
                session["summary"] = summary
            self._save(db, state)
            self._event(db, session, "close", principal)
        return session

    def snapshot(self, principal, session_id, payload, *, governance=None):
        summary = payload.get("summary", "")
        recipients = payload.get("principal_ids", [])
        ids = payload.get("knowledge_ids", [])
        evidence_ids = payload.get("evidence_ids", [])
        redactions = payload.get("redaction_report", [])
        visibility = payload.get("visibility", "shared")
        if (not isinstance(summary, str) or len(summary) > 4000 or not _ids(recipients) or not _ids(ids)
                or not _ids(evidence_ids) or len(evidence_ids) > 32
                or not isinstance(redactions, list) or len(redactions) > 32
                or any(not isinstance(note, str) or len(note) > 512 for note in redactions)
                or visibility not in ("project", "shared")):
            raise EngineError("invalid_request", "Invalid snapshot sharing request")
        with self._db(write=True) as db:
            state = self._get(db, principal, session_id)
            session = state["session"]
            self._require_revision(session, payload)
            if recipients and any(not any(entry["principal_id"] == recipient
                                          and entry["workspace_id"] == session["workspace_id"]
                                          and self._project(entry, session["project_id"])
                                          for entry in self._principals()) for recipient in set(recipients)):
                raise EngineError("forbidden", "A snapshot recipient is unavailable")
            permitted = {item["knowledge_id"]: item for item in self._bundle(principal, state)["knowledge_references"]}
            if not set(ids) <= permitted.keys():
                raise EngineError("knowledge_not_found", "A snapshot knowledge reference is unavailable")
            references = [{key: permitted[knowledge_id][key] for key in (
                "knowledge_id", "revision", "package_id", "package_version")} for knowledge_id in _ordered(ids)]
            evidence_ids = _ordered(evidence_ids)
            permitted_evidence = governance.visible_evidence(evidence_ids, principal, session["project_id"]) if governance else []
            if permitted_evidence != evidence_ids:
                raise EngineError("evidence_not_found", "A snapshot evidence reference is unavailable")
            snapshot = {"snapshot_id": uuid4().hex, "source_session_id": session_id,
                        "context_revision": session["context_revision"], "created_by": principal["principal_id"],
                        "workspace_id": session["workspace_id"], "project_id": session["project_id"],
                        "visibility": visibility, "principal_ids": recipients, "generation": session["generation"],
                        "source_scope": session["scope"],
                        "summary": redact(summary), "knowledge_references": references,
                        "evidence_references": permitted_evidence,
                        "redaction_report": [redact(note) for note in redactions], "created_at": _now()}
            db.execute("INSERT INTO session_snapshots VALUES(?,?)", (snapshot["snapshot_id"], _json(snapshot)))
            self._event(db, session, "publish_snapshot", principal, snapshot_id=snapshot["snapshot_id"])
        return self._snapshot_view(principal, snapshot, governance=governance)

    def _snapshot_view(self, principal, snapshot, *, governance=None):
        active_visible = self.visible(principal, snapshot["project_id"])
        references = []
        for reference in snapshot["knowledge_references"]:
            if not active_visible(reference):
                continue
            try:
                unit = self.engine.get(reference["knowledge_id"], visible=active_visible,
                                       scope=snapshot.get("source_scope"), generation=snapshot["generation"])
            except EngineError as error:
                if error.code != "knowledge_not_found":
                    raise
                continue
            if all(unit[key] == reference[key] for key in ("revision", "package_version", "package_id")):
                references.append(reference)
        evidence = governance.visible_evidence(snapshot["evidence_references"], principal, snapshot["project_id"]) if governance else []
        return {**{key: value for key, value in snapshot.items() if key not in ("principal_ids", "source_scope")},
                "knowledge_references": references, "evidence_references": evidence}

    def get_snapshot(self, principal, snapshot_id, *, governance=None):
        with self._db(write=True) as db:
            row = db.execute("SELECT state FROM session_snapshots WHERE id=?", (snapshot_id,)).fetchone()
            if not row:
                raise EngineError("snapshot_not_found", "Snapshot is unavailable")
            snapshot = json.loads(row[0])
            actor = principal["principal_id"]
            if (snapshot.get("revoked_at") or snapshot["workspace_id"] != principal["workspace_id"]
                    or not self._project(principal, snapshot["project_id"])
                    or snapshot["visibility"] != "project"
                    and actor not in {snapshot["created_by"], *snapshot["principal_ids"]}):
                raise EngineError("snapshot_not_found", "Snapshot is unavailable")
            dbsession = db.execute("SELECT state FROM sessions WHERE id=?",
                                   (snapshot["source_session_id"],)).fetchone()
            result = self._snapshot_view(principal, snapshot, governance=governance)
            self._event(db, json.loads(dbsession[0])["session"], "read_snapshot", principal,
                        snapshot_id=snapshot_id)
        return result

    def revoke_snapshot(self, principal, snapshot_id, payload):
        with self._db(write=True) as db:
            row = db.execute("SELECT state FROM session_snapshots WHERE id=?", (snapshot_id,)).fetchone()
            snapshot = json.loads(row[0]) if row else None
            if (not snapshot or snapshot["created_by"] != principal["principal_id"]
                    or snapshot["workspace_id"] != principal["workspace_id"]
                    or not self._project(principal, snapshot["project_id"])):
                raise EngineError("snapshot_not_found", "Snapshot is unavailable")
            session = self._get(db, principal, snapshot["source_session_id"])["session"]
            if not snapshot.get("revoked_at"):
                snapshot["revoked_at"] = _now()
                db.execute("UPDATE session_snapshots SET state=? WHERE id=?", (_json(snapshot), snapshot_id))
                self._event(db, session, "revoke_snapshot", principal, snapshot_id=snapshot_id)
        return {"snapshot_id": snapshot_id, "revoked_at": snapshot["revoked_at"]}
