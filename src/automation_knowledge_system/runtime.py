"""Operation records live separately from the rebuildable index."""
from contextlib import closing
from pathlib import Path
import json
import logging
import sqlite3
from uuid import uuid4

from .engine import EngineError
from .governance import GovernanceError


log = logging.getLogger(__name__)


class Runtime:
    def __init__(self, directory):
        self.path = Path(directory) / "operations.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS index_jobs (
                id TEXT PRIMARY KEY, operation TEXT NOT NULL, principal TEXT NOT NULL,
                status TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, workspace TEXT
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS index_audit (
                principal TEXT NOT NULL, operation TEXT NOT NULL, details TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, workspace TEXT
            )""")
            for table in ("index_jobs", "index_audit"):
                if not any(row[1] == "workspace" for row in db.execute(f"PRAGMA table_info({table})")):
                    db.execute(f"ALTER TABLE {table} ADD COLUMN workspace TEXT")

    def submit(self, operation, principal):
        job_id = uuid4().hex
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO index_jobs (id,operation,principal,status,workspace) VALUES (?,?,?,?,?)",
                       (job_id, operation, principal["principal_id"], "queued", principal["workspace_id"]))
        return {"job_id": job_id, "operation": operation, "status": "queued"}

    def _update(self, job_id, status, result=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE index_jobs SET status=?,result=? WHERE id=?",
                       (status, json.dumps(result, ensure_ascii=False) if result is not None else None, job_id))

    def run(self, job_id, callback):
        self._update(job_id, "running")
        try:
            result = callback()
        except (EngineError, GovernanceError) as exc:
            result = {"code": exc.code, "message": str(exc)}
            if exc.details is not None:
                result["details"] = exc.details
            self._update(job_id, "failed", result)
        except Exception:
            log.exception("Index operation %s failed", job_id)
            self._update(job_id, "failed", {"code": "index_failed", "message": "Index operation failed"})
        else:
            self._update(job_id, "succeeded", result)

    def get(self, job_id, principal):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT operation,status,result,created_at FROM index_jobs "
                             "WHERE id=? AND workspace=? AND principal=?",
                             (job_id, principal["workspace_id"], principal["principal_id"])).fetchone()
        if not row:
            raise EngineError("job_not_found", "Index job is unavailable")
        operation, status, result, created_at = row
        return {"job_id": job_id, "operation": operation, "status": status, "created_at": created_at,
                "result": json.loads(result) if result is not None else None}

    def summary(self, principal):
        owner = (principal["workspace_id"], principal["principal_id"])
        with closing(sqlite3.connect(self.path)) as db:
            pending = db.execute("SELECT count(*) FROM index_jobs WHERE workspace=? AND principal=? "
                                 "AND status IN ('queued','running')", owner).fetchone()[0]
            jobs = {}
            for operation in ("scan", "rebuild"):
                row = db.execute("SELECT id,status,created_at FROM index_jobs WHERE workspace=? AND principal=? "
                                 "AND operation=? ORDER BY rowid DESC LIMIT 1", (*owner, operation)).fetchone()
                if row:
                    jobs[operation] = dict(zip(("job_id", "status", "created_at"), row))
        return {"pending": pending, "latest": jobs}

    def audit(self, principal, operation, details):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO index_audit (principal,operation,details,workspace) VALUES (?,?,?,?)",
                       (principal["principal_id"], operation, json.dumps(details, ensure_ascii=False),
                        principal["workspace_id"]))

    def audit_entries(self, principal):
        packages = set(principal.get("package_ids", ()))
        items = []
        with closing(sqlite3.connect(self.path)) as db:
            for actor, operation, payload, created_at in db.execute(
                "SELECT principal,operation,details,created_at FROM index_audit "
                "WHERE workspace=? ORDER BY rowid DESC", (principal["workspace_id"],)
            ):
                details = json.loads(payload)
                package = details.get("package_id") or details.get("manifest", {}).get("package", {}).get("id")
                if package and package not in packages and "*" not in packages:
                    continue
                items.append({"principal_id": actor, "operation": operation, "details": details,
                              "created_at": created_at})
                if len(items) == 100:
                    break
        return {"items": items}
