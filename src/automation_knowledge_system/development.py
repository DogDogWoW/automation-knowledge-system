"""Local-only evidence intake. No merge, publication or reviewer privileges."""
from contextlib import closing, contextmanager
import json
import sqlite3

from .governance import GovernanceStore


@contextmanager
def writer(path):
    """Serialize deduplication and activation across unrelated instance locks."""
    path.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path / "intake.sqlite3", timeout=45)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS intake (proof TEXT PRIMARY KEY, result TEXT NOT NULL)")
        yield db


def collect(db, path, engine, *, proof, title, summary, scope, identity, verdict, verified_pending=False):
    if (verdict not in ("pending", "conflict", "supported") or type(verified_pending) is not bool
            or verified_pending and verdict != "pending"):
        raise ValueError("Invalid evidence verdict")
    row = db.execute("SELECT result FROM intake WHERE proof=?", (proof,)).fetchone()
    if row and not verified_pending:
        return json.loads(row[0])
    actor = dict(principal_id="dev", agent_id="dev", roles=["agent"], workspace_id="local",
                 project_ids=["dnf-dev"], scopes=[], package_ids=["game.dnf", "game.dnf.local"])
    store = GovernanceStore(path, engine)
    if row:
        # A re-read may supply the missing proof for an old pending candidate. Never reset a review.
        result = json.loads(row[0])
        candidate = store.get("candidate", result["candidate_id"], actor)
        if candidate["scope"] != scope or candidate["proposed_knowledge_id"] != identity:
            raise ValueError("Evidence scope mismatch")
        if candidate["status"] != "candidate" or candidate["evidence_refs"]:
            return result
    else:
        candidate = store.create_candidate(dict(title=title, summary=summary, scope=scope,
                                                 proposed_knowledge_id=identity), actor)
    key = candidate["candidate_id"]
    if verdict != "pending" or verified_pending:
        label = "verified_pending_review" if verified_pending else verdict
        artifact = store.create_artifact(dict(artifact_type="test_result", content=f"{label} {proof}"), actor)
        candidate = store.candidate_action(key, "bind-evidence", dict(
            line=1, artifact_id=artifact["artifact_id"],
            stance="refutes" if verdict == "conflict" else "supports"), actor)
        if verdict == "supported":
            store.candidate_action(key, "validation-plan", {"checks": [
                "evidence_integrity", dict(kind="evidence_contains", expected=proof)]}, actor)
            candidate = store.candidate_action(key, "validate", {}, actor)
    result = dict(candidate_id=key, status=candidate["status"])
    if verified_pending:
        result.update(proof=proof, evidence_refs=candidate["evidence_refs"])
    db.execute("INSERT INTO intake VALUES (?,?) ON CONFLICT(proof) DO UPDATE SET result=excluded.result",
               (proof, json.dumps(result)))
    return result


def protocol_level(*, sent=False, observation=False, independent=False,
                   implementation=None, regression=None):
    """Formal evidence is supplied by a trusted adapter after verifying its source and receipt."""
    if not sent or not observation:
        return "candidate"
    if not independent:
        return "observed"
    if not implementation:
        return "verified"
    if not regression or regression.get("status") != "passed" or not regression.get("official"):
        return "implemented"
    for key in ("commit", "build", "template"):
        if not implementation.get(key) or implementation[key] != regression.get(key):
            return "implemented"
    if not regression.get("independent") or not regression.get("run_id"):
        return "implemented"
    return "regression_passed"
