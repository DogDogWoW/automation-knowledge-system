from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml

from automation_knowledge_system import BUILDS, corrections as local
from automation_knowledge_system.engine import EngineError, KnowledgeEngine
from automation_knowledge_system.engine.retrieval import scope_matches
from automation_knowledge_system.sessions import SessionStore


V = "S9A5"
BUILD = BUILDS[V]
ALT = "fixture-build"
SCOPE = {"game_id": "dnf", "game_version": V, "driver_version": "1.0.0", "client_build": BUILD}
TARGET = "dnf.test.trigger"
PROFILE = "dnf.profile.s9a5"
ROOT = "dnf.test.root"
TASK = dict(schema_version="1.0", scope=SCOPE, task_id="fixture", project_id="test",
            mode="explicit", token_budget=1000)
ACTOR = dict(workspace_id="fixture", principal_id="test", project_ids=["test"], package_ids=["*"])


def test_driver_protocol_scope_does_not_require_a_game_build():
    from types import SimpleNamespace
    scope = dict(game_ids=["dnf"], domains=["driver"])
    package = SimpleNamespace(manifest={"package": {"id": "driver.core"}}, units=[{"scope": scope}])
    local.validate_package(package)
    scope["game_versions"] = ["fixture-other"]
    with pytest.raises(EngineError):
        local.validate_package(package)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("DNF_KNOWLEDGE_CORRECTIONS", str(tmp_path / "local" / "corrections.sqlite3"))
    monkeypatch.setattr(local, "DNF_VERSIONS", local.DNF_VERSIONS | {"fixture-other"})
    units = [ROOT, TARGET, PROFILE, "dnf.test.other", "dnf.test.both"]
    versions = sorted(local.DNF_VERSIONS)
    for key in units:
        deps = {TARGET: [ROOT], "dnf.test.both": [TARGET]}.get(key, [])
        unit = dict(schema_version="1.0", id=key, type="guidance", title="staletitle", aliases=["stalealias"], revision=1,
                    scope=dict(domains=["game"], game_ids=["dnf"], game_versions=[V] if key == PROFILE else versions),
                    summary="stalesummary", content=dict(format="structured", data={"source": "stalecontent"},
                                                         projections={"summary": "staleprojection"}),
                    relations=dict(depends_on=deps),
                    activation=dict(triggers=[key], mandatory=key == TARGET, default_projection="operational",
                                    projections=["summary", "operational"]),
                    governance=dict(status="verified", confidence="supported",
                                    source_refs=[dict(repository="fixture", commit="a" * 40, path="test.md")]))
        (tmp_path / f"{key}.yaml").write_text(yaml.safe_dump(unit), encoding="utf-8")
    manifest = dict(schema_version="1.0", package=dict(id="game.dnf", name="fixture", kind="game", version="1.0.7"),
                    compatibility=dict(game_ids=["dnf"], game_versions=versions),
                    contents=[dict(path=f"{key}.yaml", knowledge_ids=[key]) for key in units])
    (tmp_path / "manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", tmp_path)
    engine.rebuild()
    return engine


def submit(engine, **params):
    return local.report(engine, **dict(dict(knowledge_id=TARGET, revision=1, game_version=V, build=BUILD,
                                            reason="user correction", replacement="newcondition"), **params))


def check(engine, report, **params):
    return local.verify(engine, **dict(dict(correction_id=report["correction_id"], game_version=V, build=BUILD,
                                             proof={"evidence_id": "result-1"}, validator=lambda row, proof: True),
                                       **params))


def test_reject_unknown_scope_at_import_and_execution(engine):
    assert V in local.DNF_VERSIONS
    invalid = "unregistered"
    path = engine.packages_path / "manifest.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    manifest["compatibility"]["game_versions"].append(invalid)
    path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    with pytest.raises(EngineError, match="supported game versions"):
        engine.import_package(engine.packages_path)
    with pytest.raises(EngineError):
        submit(engine, game_version=invalid)
    scope = dict(SCOPE, game_version=invalid)
    assert not engine.search({"scope": scope})["items"]
    assert engine.plan(dict(TASK, scope=scope, mandatory_ids=[TARGET]))["blocked"]
    with pytest.raises(EngineError):
        submit(engine, game_version="fixture-other", knowledge_id=PROFILE)


def test_correct_project_fact_and_preserve_immutable_snapshot(engine):
    result = submit(engine, knowledge_id=PROFILE, kind="fact", replacement="newfact", build=None,
                    evidence="document password=private")
    assert result["status"] == "active" and "private" not in result["evidence"]
    assert result["supersedes"] == 1 and result["evidence_grade"] == "documented"
    unit = engine.get(PROFILE, scope=SCOPE)
    assert unit["summary"] == "newfact" and unit["revision"] == result["new_revision"]
    assert not local.is_blocked(PROFILE, unit["revision"], V, BUILD)
    assert local.is_blocked(PROFILE, unit["revision"], "fixture-other", BUILD)
    assert local.is_blocked(PROFILE, 1, V, BUILD)
    assert local.is_blocked(PROFILE, None, V, BUILD)
    assert not local.is_blocked(PROFILE, 1, "fixture-other")
    plan = engine.plan(dict(TASK, mandatory_ids=[PROFILE], projection_overrides={PROFILE: "summary"}))
    assert plan["items"][0]["content"] == "newfact"
    assert plan["items"][0]["evidence_grade"] == "documented"
    search = engine.search(dict(scope=SCOPE, query="newfact", include_snippets=True))
    assert search["items"][0]["snippet"] == "newfact"
    assert PROFILE not in {r["knowledge_id"] for r in engine.search(dict(scope=SCOPE, query="stalesummary"))["items"]}
    with engine.index.connect() as db:
        assert engine.index.snapshot(db)[1][PROFILE]["summary"] == "stalesummary"
    with pytest.raises(EngineError):
        submit(engine, kind="fact")
    second = submit(engine, knowledge_id=PROFILE, kind="fact", revision=unit["revision"], build=None,
                    replacement="secondfact")
    assert engine.get(PROFILE, scope=SCOPE)["summary"] == "secondfact"
    assert local.is_blocked(PROFILE, unit["revision"], V, BUILD)
    assert second["supersedes"] == unit["revision"]


def test_rule_quarantine_rollback_verify_and_triggered_requirements(engine):
    assert submit(engine, kind="timeout")["status"] == "noted"
    assert engine.get(TARGET, scope=SCOPE)["revision"] == 1
    engine.rebuild()
    report = submit(engine)
    engine.rollback(1)
    assert local.history(game_version=V, pending=True) == [report]
    for scope in (dict(SCOPE, game_version="fixture-other"), dict(SCOPE, client_build=ALT)):
        assert engine.get(TARGET, scope=scope)["revision"] == 1
    for scope in (SCOPE, None, {"game_id": "dnf", "game_version": V}):
        with pytest.raises(EngineError, match="unavailable"):
            engine.get(TARGET, scope=scope, catalog=True)
    for params in (dict(skill_ids=[TARGET]), dict(mandatory_ids=[TARGET]), dict(mandatory_ids=["dnf.test.both"])):
        plan = engine.plan(dict(TASK, **params))
        assert plan["blocked"] and plan["unresolved"][0]["code"] == "knowledge_quarantined"
    plan = engine.plan(dict(TASK, explicit_ids=[TARGET]))
    assert not plan["blocked"] and plan["items"][0]["decision"] == "deferred"
    with pytest.raises(EngineError):
        check(engine, report, validator=lambda row, proof: False)
    with pytest.raises(EngineError):
        check(engine, report, build=ALT)
    verified = check(engine, report)
    assert verified["status"] == "active"
    assert verified["evidence_grade"] == "verified"
    assert not local.history(game_version=V, pending=True)
    assert check(engine, report) == verified
    assert len(local.history(game_version=V)) == 3
    assert local.is_blocked(TARGET, 1, V, BUILD)
    plan = engine.plan(dict(TASK, mandatory_ids=[TARGET]))
    assert not plan["blocked"] and plan["items"][-1]["content"] == "newcondition"
    assert plan["items"][-1]["revision"] == verified["new_revision"]
    assert "stale" not in str(engine.get(TARGET, scope=SCOPE))


def test_build_specific_evidence_does_not_release_the_whole_version(engine):
    report = submit(engine, build=None)
    check(engine, report)
    assert engine.get(TARGET, scope=SCOPE)["summary"] == "newcondition"
    assert not local.history(game_version=V, build=BUILD, pending=True)
    assert local.history(game_version=V, build=ALT, pending=True) == [report]
    with pytest.raises(EngineError):
        engine.get(TARGET, scope=dict(SCOPE, client_build=ALT))
    with pytest.raises(EngineError):
        engine.get(TARGET, scope={"game_id": "dnf", "game_version": V})
    assert scope_matches({"client_builds": [BUILD]}, SCOPE)
    assert not scope_matches({"client_builds": [BUILD]}, dict(SCOPE, client_build=ALT))
    assert not scope_matches({"client_builds": [BUILD]}, {"driver_version": BUILD})


def test_conflicting_project_revisions_require_explicit_resolution(engine):
    first = submit(engine, knowledge_id=PROFILE, kind="fact", replacement="version A")
    second = submit(engine, knowledge_id=PROFILE, kind="fact", replacement="version B")
    assert second["status"] == "conflicted"
    with pytest.raises(EngineError):
        engine.get(PROFILE, scope=SCOPE)
    with pytest.raises(EngineError):
        submit(engine, knowledge_id=PROFILE, kind="fact", replacement="resolved", resolves=first["correction_id"])
    result = submit(engine, knowledge_id=PROFILE, kind="fact", replacement="resolved", resolves=second["correction_id"])
    assert result["status"] == "active"
    assert local.is_blocked(PROFILE, first["new_revision"], V, BUILD)
    assert engine.get(PROFILE, scope=SCOPE)["summary"] == "resolved"


def test_old_sessions_remain_auditable_and_recheck_all_dependents(engine, tmp_path):
    sessions = SessionStore(tmp_path, engine, tmp_path / "principals.json")
    required = sessions.execute(ACTOR, dict(TASK, mandatory_ids=["dnf.test.both"]))
    optional = sessions.execute(ACTOR, dict(TASK, explicit_ids=[TARGET, "dnf.test.both", "dnf.test.other"]))
    session_id = required["session_id"]
    report = submit(engine, knowledge_id=ROOT)
    assert sessions.get(ACTOR, session_id)["new_revision_available"]
    for revision in (None, 1):
        with pytest.raises(EngineError):
            sessions.bundle(ACTOR, session_id, revision)
    with pytest.raises(EngineError):
        sessions.expand(ACTOR, session_id, {"revision": 1, "explicit_ids": [TARGET]})
    assert sessions.knowledge_history(ACTOR, ROOT)["items"][0]["knowledge_revision"] == 1
    visible = sessions.bundle(ACTOR, optional["session_id"])
    assert [item["knowledge_id"] for item in visible["knowledge_references"]] == ["dnf.test.other"]
    impact = local.impact(engine, knowledge_id=ROOT, game_version=V, build=BUILD)
    assert sorted(impact["affected"]) == sorted([TARGET, "dnf.test.both"])
    assert impact["historical_tasks"] == ["fixture"]
    check(engine, report)
    with pytest.raises(EngineError):
        sessions.bundle(ACTOR, session_id)
    updated = sessions.expand(ACTOR, session_id, {"revision": 1})
    assert updated["knowledge_references"][0]["content"] == "newcondition"


def test_concurrent_duplicates_and_disagreements(engine):
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: submit(engine), range(15)))
        assert len({r["event_id"] for r in results}) == 1
        list(pool.map(lambda text: submit(engine, replacement=text), ("a", "b")))
    assert len(local.history(game_version=V)) == 3
    pending, = local.history(game_version=V, pending=True)
    assert pending["status"] == "conflicted"
    with pytest.raises(EngineError):
        check(engine, results[0])
    with pytest.raises(EngineError):
        engine.get(TARGET, scope=SCOPE)

    def competing_update(row, proof):
        submit(engine, replacement="counterexample")
        return True

    with pytest.raises(EngineError, match="changed during verification"):
        check(engine, pending, validator=competing_update)
    assert local.is_blocked(TARGET, 1, V, BUILD)


def test_missing_configuration_and_damaged_ledger(engine, monkeypatch, tmp_path):
    monkeypatch.delenv("DNF_KNOWLEDGE_CORRECTIONS")
    with pytest.raises(EngineError):
        submit(engine)
    assert engine.get(TARGET, scope=SCOPE)
    bad = tmp_path / "corrupt.db"
    bad.write_bytes(b"damaged ledger")
    monkeypatch.setenv("DNF_KNOWLEDGE_CORRECTIONS", str(bad))
    with pytest.raises(EngineError, match="local correction ledger"):
        engine.get(TARGET, scope=SCOPE)
