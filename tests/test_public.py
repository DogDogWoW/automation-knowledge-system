from pathlib import Path
from automation_knowledge_system.engine import KnowledgeEngine


def test_garden_scope_and_rollback(tmp_path):
    packages = Path(__file__).resolve().parents[1] / "packages"
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", packages)
    generation = engine.rebuild()["generation"]
    scope = {"game_id": "signal_garden", "game_version": "2.0.0", "driver_id": "signal_garden",
             "driver_version": "2.0.0", "backend_id": "loopback-tcp"}
    key = "signal_garden.rules.lamps"
    assert engine.get(key, scope=scope)["id"] == key
    assert not engine.search({"query": key, "scope": dict(scope, game_version="1.0.0")})["items"]
    other = {"game_id": "dnf", "game_version": "fixture-other"}
    assert not engine.search({"query": key, "scope": other})["items"]
    engine.rebuild([packages / "games/dnf"])
    engine.rollback(generation)
    assert engine.status()["active_generation"] == generation


def test_empty_service_with_local_principal(tmp_path):
    import hashlib
    import json
    import secrets

    from starlette.testclient import TestClient
    from automation_knowledge_system.api import create_app

    token = secrets.token_hex(32)
    principals = tmp_path / "principals.json"
    actor = dict(principal_id="local-admin", agent_id="local-admin", workspace_id="local",
                 project_ids=["dnf-dev"], roles=["admin"], scopes=[], package_ids=["*"],
                 token_sha256=hashlib.sha256(token.encode()).hexdigest())
    principals.write_text(json.dumps({"principals": [actor]}), encoding="utf-8")
    packages = Path(__file__).resolve().parents[1] / "packages"
    # Test the current package contents, independent of the checkout's last published Git revision.
    from shutil import copytree
    standalone = copytree(packages, tmp_path / "packages")
    app = create_app(tmp_path / "state", standalone, principals, staging_path=tmp_path / "staging")
    with TestClient(app) as client:
        url = "/api/v1/system/health"
        headers = {"Authorization": "Bearer " + token}
        assert client.get(url).status_code == 401
        assert client.get(url, headers=headers).json()["result"]["status"] == "empty"
        app.state.governance.rebuild()
        assert client.get(url, headers=headers).json()["result"]["status"] == "ready"
        response = client.get("/api/v1/packages", headers=headers)
        assert response.status_code == 200
        envelope = response.json()
        assert envelope["schema_version"] == "1.0"
        items = envelope["result"]["items"]
        assert all(item["version"] and item["active"] is True for item in items)
        assert {"game.dnf", "game.signal_garden", "driver.core", "framework.core"} <= {p["id"] for p in items}


def test_skill_export_without_service(tmp_path):
    from automation_knowledge_system.cli import main

    args = ["skill", "--output", str(tmp_path / "agent")]
    target = tmp_path / "agent/automation-knowledge-system/SKILL.md"
    main([*args, "--dry-run"])
    assert not target.parent.exists()
    main(args)
    assert target.is_file()
    target.write_text("custom", encoding="utf-8")
    import pytest
    with pytest.raises(SystemExit):
        main(args)
    assert target.read_text(encoding="utf-8") == "custom"
