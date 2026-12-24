from pathlib import Path

from automation_knowledge_system.engine import KnowledgeEngine


def test_s9a5_workflows_are_searchable_activatable_and_version_scoped(tmp_path):
    root = Path(__file__).resolve().parents[1] / "packages"
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", root)
    engine.rebuild([root / "games/dnf"])
    scope = {"game_id": "dnf", "game_version": "S9A5", "driver_id": "s9a5"}
    request = {"schema_version": "1.0", "scope": scope, "token_budget": 1500, "mode": "automatic"}
    assert [v["knowledge_id"] for v in engine.plan(request)["items"]] == ["dnf.domain"]
    historical = "dnf.s9a5.workshop"
    assert engine.plan(dict(request, mandatory_ids=[historical]))["blocked"]
    assert engine.get(historical, scope=scope, catalog=True)["governance"]["status"] == "deprecated"
    cases = {"雾神版本 创建角色": "lifecycle", "个人金库": "inventory", "护石符文": "wear",
             "雾神版本 主线任务": "quests", "直接切房": "rooms", "清怪超时": "recovery", "剧情首领": "story"}
    for term, key in cases.items():
        unit = "dnf.s9a5." + key
        matches = engine.search({"query": term, "scope": scope})["items"]
        assert matches[0]["knowledge_id"] == unit
        plan = engine.plan(dict(request, mode="explicit", mandatory_ids=[unit]))
        assert not plan["blocked"]
        assert {v["knowledge_id"] for v in plan["items"] if v["decision"] == "activated"} == {"dnf.domain", unit}
        for version in ("fixture-a", "fixture-b"):
            other = {"game_id": "dnf", "game_version": version}
            assert engine.plan(dict(request, scope=other, mandatory_ids=[unit]))["blocked"]
    assert engine.plan(dict(request, mandatory_ids=["dnf.dungeon.entry_rules"]))["blocked"]
    found = [row["knowledge_id"] for row in engine.search({"query": "副本", "scope": scope})["items"]]
    assert found[0] == "dnf.s9a5.rooms"
    assert "dnf.shared.dungeon" in found and historical not in found
    for key in found:
        assert engine.get(key, scope=scope)["scope"]["game_versions"] == ["S9A5"]
    for version in ("fixture-a", "fixture-b"):
        assert not engine.search({"query": "副本", "scope": dict(scope, game_version=version)})["items"]


def test_inventory_window_and_data_have_separate_evidence(tmp_path):
    root = Path(__file__).resolve().parents[1] / "packages"
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", root)
    engine.rebuild([root / "games/dnf"])
    scope = {"game_id": "dnf", "game_version": "S9A5"}
    request = {"schema_version": "1.0", "scope": scope, "mode": "automatic", "token_budget": 2000}
    cases = {
        "verification.strategy": ("动作证据策略", "客户端回执核验", "独立观察策略", "dnf.contracts"),
        "inventory.workflow": ("背包开关", "开关背包后读回", "混版背包", "ui.panel_state", "ui.set_panel_open"),
        "inventory.readback": ("背包数据读取", "雾神背包栏位", "背包独立读回", "panel.read", "panels.read",
                               "inventory.wearable_slots"),
    }
    for trigger, aliases in cases.items():
        key = "dnf." + trigger
        for alias in aliases:
            items = engine.search({"query": alias, "scope": scope})["items"]
            assert items[0]["knowledge_id"] == key, alias
        plan = engine.plan(dict(request, skill_ids=[trigger]))
        assert not plan["blocked"]
        assert {v["knowledge_id"] for v in plan["items"] if v["decision"] == "activated"} == {"dnf.domain", key}
        for other in (dict(scope, game_id="signal_garden"), dict(scope, game_version="fixture-other")):
            assert engine.plan(dict(request, scope=other, mandatory_ids=[key]))["blocked"]


def test_build_is_used_for_matching_only(tmp_path):
    from automation_knowledge_system import BUILDS
    from automation_knowledge_system.acquisition import discover

    root = Path(__file__).resolve().parents[1]
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", root / "packages")
    engine.rebuild([root / "packages/games/dnf"])
    version = "S9A5"
    scope = {"game_id": "dnf", "game_version": version}
    profile = engine.get("dnf.profile.s9a5", scope=scope)
    assert BUILDS[version] not in profile["summary"]
    assert "build" not in profile["content"]["data"]
    topic = engine.get("dnf.topic.s9a5.item", scope=dict(scope, client_build=BUILDS[version]))
    assert topic["scope"]["client_builds"] == [BUILDS[version]]
    repos = {name: root.parent / name for name in ("game-client-driver", "game-automation-framework")}
    sources = list(discover(root / "docs/dnf", repos))
    assert {s["repository"] for s in sources} == set(repos)
    assert all(s["build"] == s["applies"] == BUILDS[version] for s in sources)


def test_projection_rules_reference_current_topics():
    from automation_knowledge_system.pvf.inspection import topics
    from automation_knowledge_system.pvf.checks import baseline

    current = topics("S9A5")
    for rule in baseline("S9A5"):
        topic = current[rule["domain"]]
        assert topic["id"] == rule["knowledge_id"]
        assert topic["revision"] == rule["revision"]
        assert topic["package"].partition("@")[0] == rule["origin"]
