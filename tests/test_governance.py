"""Exercise fixed Git baselines, review gates, and isolated acquisition."""
import hashlib
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from automation_knowledge_system.engine import EngineError, KnowledgeEngine
from automation_knowledge_system.governance import GovernanceError, GovernanceStore, PUBLISH_REF


ROOT = Path(__file__).parents[1]


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args]).decode().strip()


def principal(name, role="agent", scopes=()):
    return {
        "principal_id": name, "agent_id": name, "workspace_id": "w",
        "project_ids": ["p"], "package_ids": ["game.dnf"], "roles": [role], "scopes": list(scopes),
    }


AUTHOR = principal("author")
REVIEWER = principal("reviewer", "maintainer")
PUBLISHER = principal("publisher", "maintainer", ["knowledge:publish"])


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "authority"
    path.mkdir()
    package = path / "packages" / "games" / "dnf"
    shutil.copytree(ROOT / "packages" / "games" / "dnf", package)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "core.autocrlf", "false")
    git(path, "add", "packages")
    git(path, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "fixture")
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", path / "packages", ROOT / "contracts")
    engine.rebuild()
    return path, package, engine, GovernanceStore(tmp_path, engine)


def changes(package, version):
    manifest = yaml.safe_load((package / "manifest.yaml").read_text(encoding="utf-8"))
    manifest["package"]["version"] = version
    return [{"path": "manifest.yaml", "operation": "update",
             "content": yaml.safe_dump(manifest, allow_unicode=True)}]


def draft(store, package, version):
    return store.create_change({"title": "Release", "package_path": "games/dnf",
                                "changes": changes(package, version)}, AUTHOR)


def transition(store, record, operation, actor):
    return store.transition_change(record["change_set_id"], operation, {"revision": record["revision"],
                                   "reason": "审核了定向证据和差异"}, actor)


def reviewed(store, record):
    record = transition(store, record, "validate", AUTHOR)
    assert record["validation"]["valid"], record
    record = transition(store, record, "submit-review", AUTHOR)
    assert record["status"] == "in_review"
    return transition(store, record, "approve", REVIEWER)


def test_git_cas_staging_and_release_preserve_the_worktree(repository, tmp_path):
    repo, package, engine, store = repository
    first = reviewed(store, draft(store, package, "1.1.1"))
    competing = reviewed(store, draft(store, package, "1.2.0"))
    with pytest.raises(GovernanceError, match="authorization"):
        transition(store, first, "publish", REVIEWER)
    base = git(repo, "rev-parse", "HEAD")
    generation = engine.status()["active_generation"]
    assert engine.list_packages()[0]["version"] == first["base_version"]
    stage = tmp_path / "prior-import"
    store._materialize(stage, base, first["package_path"])
    store._edit(stage, first["changes"])
    assert engine.import_package(stage)["digest"] == first["validation"]["digest"]
    released = transition(store, first, "publish", PUBLISHER)
    assert released["status"] == "active", released
    assert released["publish"]["resulting_commit"] == git(repo, "rev-parse", PUBLISH_REF)
    assert git(repo, "rev-parse", "HEAD") == base
    assert git(repo, "status", "--porcelain") == ""
    assert engine.list_packages()[0]["version"] == "1.1.1"
    assert engine.status()["active_generation"] != generation
    assert transition(store, competing, "publish", PUBLISHER)["publish"]["error"]["code"] == "base_commit_changed"
    history = store.get("change_set", first["change_set_id"], AUTHOR)["history"]
    assert [item["event"] for item in history] == ["created", "validate", "submit-review", "approve", "publish"]
    assert store.rebuild()["generation"] > generation
    assert engine.list_packages()[0]["version"] == "1.1.1"
    with pytest.raises(GovernanceError, match="unavailable"):
        store.get("change_set", first["change_set_id"], {**AUTHOR, "package_ids": []})


def test_index_failure_leaves_generation_and_git_release_can_retry(repository, monkeypatch):
    repo, package, engine, store = repository
    record = reviewed(store, draft(store, package, "1.1.1"))
    old = engine.status()["active_generation"]
    activate = engine.activate_package

    def failure(*args):
        raise EngineError("index_failed", "fixture")

    monkeypatch.setattr(engine, "activate_package", failure)
    failed = transition(store, record, "publish", PUBLISHER)
    assert failed["status"] == "index_failed", failed
    assert failed["publish"]["status"] == "published"
    assert engine.status()["active_generation"] == old
    first_commit = git(repo, "rev-parse", PUBLISH_REF)
    monkeypatch.setattr(engine, "activate_package", activate)
    assert transition(store, failed, "publish", PUBLISHER)["status"] == "active"
    assert git(repo, "rev-parse", PUBLISH_REF) == first_commit


def test_scan_detects_an_external_git_change_without_activating_it(repository):
    repo, package, engine, store = repository
    before = engine.status()["active_generation"]
    manifest = package / "manifest.yaml"
    manifest.write_text(changes(package, "1.1.1")[0]["content"], encoding="utf-8")
    git(repo, "add", "packages")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "external edit")
    scan = store.scan()
    assert scan["git_commit"] == git(repo, "rev-parse", "HEAD")
    assert scan["packages"][0]["change"] == "modified"
    assert scan["packages"][0]["manifest"]["package"]["version"] == "1.1.1"
    assert engine.status()["active_generation"] == before


def test_external_git_changes_need_independent_review_and_respect_existing_release(repository):
    repo, package, engine, store = repository
    base = git(repo, "rev-parse", "HEAD")
    before = store.rebuild()["generation"]
    manifest = package / "manifest.yaml"
    manifest.write_text(changes(package, "1.1.1")[0]["content"], encoding="utf-8")
    git(repo, "add", "packages")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "external proposal")
    source = git(repo, "rev-parse", "HEAD")
    scan = store.scan()
    assert scan["authority_commit"] == base and scan["git_commit"] == source
    assert scan["packages"][0]["change"] == "modified"
    assert store.rebuild()["generation"] == before
    assert engine.list_packages()[0]["version"] != "1.1.1"

    author = principal("maintainer-author", "maintainer")
    draft = store.create_change({"title": "External change", "package_path": "games/dnf", "source_commit": source}, author)
    assert draft["source_commit"] == source and draft["base_commit"] == base
    assert '+  version: 1.1.1' in store.get("change_set", draft["change_set_id"], author)["diff"][0]["text"]
    draft = transition(store, draft, "validate", author)
    draft = transition(store, draft, "submit-review", author)
    with pytest.raises(GovernanceError) as same:
        transition(store, draft, "approve", author)
    assert same.value.code == "independent_review_required"
    with pytest.raises(GovernanceError, match="reason"):
        store.transition_change(draft["change_set_id"], "approve", {"revision": draft["revision"]}, REVIEWER)
    draft = transition(store, draft, "approve", REVIEWER)
    assert draft["review"]["decision"] == "approve"
    release = transition(store, draft, "publish", PUBLISHER)
    assert release["status"] == "active"
    assert f"Source-Commit: {source}" in git(repo, "show", "--format=%B", "--no-patch", PUBLISH_REF)
    assert git(repo, "rev-parse", "HEAD") == source

    manifest.write_text(changes(package, "1.2.0")[0]["content"], encoding="utf-8")
    git(repo, "add", "packages")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "overlapping proposal")
    with pytest.raises(GovernanceError) as collision:
        store.create_change({"title": "Overlapping attempt", "package_path": "games/dnf",
                             "source_commit": git(repo, "rev-parse", "HEAD")}, author)
    assert collision.value.code == "source_conflict"
    assert "manifest.yaml" in collision.value.details["paths"]
    conflict = collision.value.details["diffs"][0]
    assert "1.1.1" in conflict["authority"] and "1.2.0" in conflict["source"]


def test_old_index_is_not_replaced_by_unverified_git_bootstrap(repository):
    repo, package, engine, store = repository
    before = engine.status()["active_generation"]
    manifest = package / "manifest.yaml"
    manifest.write_text(changes(package, "1.1.1")[0]["content"], encoding="utf-8")
    git(repo, "add", "packages")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "uncertified baseline")
    with pytest.raises(GovernanceError) as error:
        store.rebuild()
    assert error.value.code == "authority_baseline_unverified"
    assert engine.status()["active_generation"] == before


def test_package_change_requires_revision_before_review(repository):
    _, package, _, store = repository
    record = draft(store, package, "1.1.1")
    body_path = "content/shared/automation/domain.md"
    source = (package / body_path).read_text(encoding="utf-8") + "\nEdited."
    unit_path = "units/shared/automation/domain.yaml"
    unit = yaml.safe_load((package / unit_path).read_bytes())
    # Keep the digest valid so validation reaches the independent revision guard.
    ref = next(s for s in unit["governance"]["source_refs"] if s["path"] == body_path)
    ref["content_hash"] = hashlib.sha256(source.encode()).hexdigest()
    patch = store.patch_change(record["change_set_id"], {
        "revision": 1, "changes": [
            *changes(package, "1.1.1"), {"path": body_path, "operation": "update", "content": source},
            {"path": unit_path, "operation": "update", "content": yaml.safe_dump(unit, allow_unicode=True)},
        ]
    }, AUTHOR)
    with pytest.raises(GovernanceError, match="Refresh"):
        transition(store, record, "validate", AUTHOR)
    failed = transition(store, patch, "validate", AUTHOR)
    assert failed["validation"]["error"]["code"] == "unit_revision_required"
    with pytest.raises(GovernanceError, match="current status"):
        transition(store, failed, "submit-review", AUTHOR)


def test_acquisition_evidence_scope_and_checker_allowlist(repository):
    _, _, engine, store = repository
    log = store.create_artifact({
        "artifact_type": "runtime_log", "title": "Transport startup",
        "content": "transport connected\nAuthorization: Bearer SAMPLE_TOKEN\n",
    }, AUTHOR)
    assert "SAMPLE_TOKEN" not in log["content"]
    assert log["content_hash"] == hashlib.sha256(log["content"].encode()).hexdigest()
    with pytest.raises(GovernanceError, match="unavailable"):
        store.get("artifact", log["artifact_id"], REVIEWER)
    with pytest.raises(GovernanceError, match="Share the source"):
        store.create_acquisition({"artifact_refs": [log["artifact_id"]], "visibility": "project"}, AUTHOR)
    sources = [
        store.create_artifact({"artifact_type": "source_file", "content": "def ready(): return True"}, AUTHOR),
        store.create_artifact({"artifact_type": "test_result", "content": "test result: ok. 3 passed; 0 failed"}, AUTHOR),
        log,
    ]
    job = store.create_acquisition({"artifact_refs": [item["artifact_id"] for item in sources]}, AUTHOR)
    assert job["status"] == "completed" and len(job["candidate_ids"]) == 3
    candidate = store.get("candidate", job["candidate_ids"][1], AUTHOR)
    key = candidate["candidate_id"]
    evidence = store.get("evidence", candidate["evidence_refs"][0], AUTHOR)
    assert evidence["excerpt"].startswith("test result: ok")
    with pytest.raises(GovernanceError, match="registered checker"):
        store.candidate_action(key, "validation-plan", {"checks": ["powershell"]}, AUTHOR)
    store.candidate_action(key, "validation-plan", {"checks": ["evidence_integrity", "test_passed"]}, AUTHOR)
    assert store.candidate_action(key, "validate", {}, AUTHOR)["validation"]["passed"]
    assert store.candidate_action(key, "submit-review", {}, AUTHOR)["status"] == "needs_review"
    assert all("test result" not in item["title"] for item in engine.search({"query": "test result"})["items"])
    impact = store.impact("dnf.domain")
    assert any(item["revalidation_required"] for item in impact["affected"])
    with pytest.raises(GovernanceError, match="unavailable"):
        store.impact("dnf.domain", visible=lambda unit: False)


def test_governance_route_envelopes_and_principal_boundary(repository, tmp_path):
    import json

    from starlette.applications import Starlette
    from starlette.middleware import Middleware
    from starlette.testclient import TestClient

    from automation_knowledge_system.api import AuthMiddleware, handle_error
    from automation_knowledge_system.governance_routes import routes
    from automation_knowledge_system.sessions import SessionStore

    _, _, engine, store = repository
    principals_file = tmp_path / "principals.json"
    principals = [
        {**actor, "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
        for actor, token in [(AUTHOR, "test-author-token"), (REVIEWER, "test-reviewer-token")]
    ]
    principals_file.write_text(json.dumps({"principals": principals}), encoding="utf-8")
    app = Starlette(routes=routes, middleware=[Middleware(AuthMiddleware)],
                    exception_handlers={EngineError: handle_error})
    app.state.governance = store
    app.state.sessions = SessionStore(tmp_path, engine, principals_file)
    with TestClient(app) as client:
        actor = {"Authorization": "Bearer test-author-token"}
        created = client.post("/api/v1/artifacts", headers=actor, json={
            "schema_version": "1.0", "artifact_type": "runtime_log", "content": "runtime started",
        })
        assert created.status_code == 201
        payload = created.json()
        assert payload["schema_version"] == "1.0"
        path = f"/api/v1/artifacts/{payload['result']['artifact_id']}"
        assert client.get(path, headers=actor).status_code == 200
        denied = client.get(path, headers={"Authorization": "Bearer test-reviewer-token"})
        assert denied.status_code == 404 and denied.json()["error"]["code"] == "artifact_not_found"


def test_acquisition_claims_are_located_idempotent_and_conflicts_blocked(repository):
    _, _, _, store = repository
    doc = store.create_artifact(dict(artifact_type="agent_artifact",
                                     content="## S9A5 装备\n穿戴后复读。检查装备位。\n反例 只返回按钮消失。"), AUTHOR)
    params = dict(artifact_refs=[doc["artifact_id"]], scope={"game_id": "dnf"})
    ids = store.create_acquisition(params, AUTHOR)["candidate_ids"]
    assert len(ids) == 3 and store.create_acquisition(params, AUTHOR)["candidate_ids"] == ids
    last = store.get("candidate", ids[-1], AUTHOR)
    assert last["status"] == "conflict" and last["scope"]["game_version"] == "S9A5"
    assert store.get("evidence", last["evidence_refs"][0], AUTHOR)["line"] == 3
    with pytest.raises(GovernanceError, match="conflicting"):
        store.candidate_action(ids[-1], "validation-plan", dict(checks=["evidence_integrity"]), AUTHOR)
