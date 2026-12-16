from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree

import yaml
from starlette.testclient import TestClient

from automation_knowledge_system.api import create_app
from automation_knowledge_system.sdk import KnowledgeClient


PACKAGES = Path(__file__).resolve().parents[1] / "packages"


def web(app, token="fixture-token"):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def update(client, entries):
    return client.post("/api/v1/packages/update", json={"schema_version": "1.0", "packages": entries})


def staging_copy(source, parent, version, *, dependency=None):
    name = source.name
    path = copytree(source, parent / name)
    manifest_path = path / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_bytes())
    manifest["package"]["version"] = version
    if dependency:
        manifest["dependencies"] = {"packages": [dependency]}
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return {"path": path.relative_to(parent).as_posix(), "id": manifest["package"]["id"], "version": version}


def test_batch_activation_restart_and_factory_restore(tmp_path, monkeypatch):
    import automation_knowledge_system.governance as governance

    principal = tmp_path / "principals.json"
    actor = dict(principal_id="local-admin", agent_id="local-admin", workspace_id="local",
                 project_ids=["dev"], roles=["admin"], scopes=[], package_ids=["*"],
                 token_sha256=sha256(b"fixture-token").hexdigest())
    principal.write_text(json.dumps({"principals": [actor]}), encoding="utf-8")
    bundled = copytree(PACKAGES, tmp_path / "bundled")
    monkeypatch.setattr(governance, "BUNDLED", bundled)
    staging = tmp_path / "staging"
    state = tmp_path / "state"
    app = create_app(state, bundled, principal, staging_path=staging)
    first = app.state.governance.rebuild()["generation"]
    framework = staging_copy(PACKAGES / "framework/core", staging, "8.0.0")
    driver = staging_copy(PACKAGES / "driver/core", staging / "driver", "8.0.0",
                          dependency={"id": "framework.core", "version_range": ">=8.0.0"})
    driver["path"] = "driver/" + driver["path"]
    with web(app, "wrong-token") as unauthorized:
        assert update(unauthorized, [framework, driver]).status_code == 401
    with web(app) as client:
        assert update(client, [driver]).json()["error"]["code"] == "package_dependency_unresolved"
        assert app.state.engine.status()["active_generation"] == first
        wrong = dict(driver, digest="0" * 64)
        assert update(client, [framework, wrong]).json()["error"]["code"] == "invalid_asset"
        assert app.state.engine.status()["active_generation"] == first
        result = update(client, [framework, driver])
        assert result.status_code == 200, result.text
        new = result.json()["result"]["generation"]
        assert new > first
    restarted = create_app(state, bundled, principal, staging_path=staging)
    assert restarted.state.governance.rebuild()["generation"] == new
    versions = {item["id"]: item["version"] for item in restarted.state.engine.list_packages()}
    assert versions["driver.core"] == versions["framework.core"] == "8.0.0"
    with web(restarted) as client:
        path = "/api/v1/index/restore-bundled"
        response = client.post(path, json={"schema_version": "1.0"})
        factory = response.json()["result"]["generation"]
        assert factory > new
        assert client.post(path, json={"schema_version": "1.0"}).json()["result"]["generation"] > factory
        assert client.post("/api/v1/index/rollback", json={"schema_version": "1.0", "generation": new}).status_code == 200
    assert restarted.state.engine.status()["active_generation"] == new


def test_update_sdk_does_not_use_task_activation(monkeypatch):
    client = KnowledgeClient("http://127.0.0.1:8765", "fixture-token")
    monkeypatch.setattr(client, "request", lambda *args: args)
    entries = [{"path": "candidate", "id": "driver.core", "version": "2.0.0"}]
    assert client.update_packages(entries) == ("POST", "packages/update", {"packages": entries})
    assert client.activate_package("path/with/slash", "2.0.0")[1] == "packages/path%2Fwith%2Fslash/2.0.0/activate"
