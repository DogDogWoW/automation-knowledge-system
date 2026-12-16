"""Exercise the public build path with synthetic contributions and no upstream checkouts."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest
import yaml

from automation_knowledge_system.engine import EngineError, KnowledgeEngine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_domains
import package_builder as builder


def test_article_sync_review_and_rebuild(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    for name in ("packages", "knowledge", "docs/dnf"):
        shutil.copytree(ROOT / name, repo / name)
    src = repo / "src/automation_knowledge_system"
    src.mkdir(parents=True)
    shutil.copy(ROOT / "src/automation_knowledge_system/client_builds.json", src)
    monkeypatch.setattr(builder, "ROOT", repo)
    monkeypatch.setattr(build_domains, "ROOT", repo)
    monkeypatch.setenv("PATH", "")
    path = repo / "knowledge/Driver/示例.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("""---
id: driver.community.sample
title: 示例读回
sources:
  - type: manual
    description: 示例约定
related_to: [driver.protocol.agent_api]
---

读取本次会话的能力声明。
""", encoding="utf8")
    base = repo / "packages/driver/core"
    original = tmp_path / "export"
    shutil.copytree(base, original)
    target = base / "units/community/driver.community.sample.yaml"
    imports = {"driver": None, "framework": None}

    def build(**flags):
        builder.assemble(build_domains.generate(), imports, **flags)

    build(preview=True)
    assert not target.exists()
    build()
    first = yaml.safe_load(target.read_bytes())
    assert first["governance"]["status"] == "candidate"
    engine = KnowledgeEngine(tmp_path / "read.sqlite3", repo / "packages")
    engine.rebuild()
    with pytest.raises(EngineError, match="unavailable"):
        engine.get(first["id"])
    approvals = repo / "knowledge/审核清单.json"
    entries = json.loads(approvals.read_bytes())
    entries[first["id"]] = hashlib.sha256(path.read_bytes()).hexdigest()
    approvals.write_text(json.dumps(entries), encoding="utf8")
    imports["driver"] = original
    build()
    build(check=True)
    engine.rebuild()
    approved = engine.get(first["id"], scope={"protocol_version": "1.2.0"})
    assert approved["revision"] == first["revision"] + 1
    assert "能力声明" in approved["body"]
    assert engine.list_packages()
    with pytest.raises(EngineError):
        engine.get(first["id"], scope={"protocol_version": "2.0.0"})
    path.write_text(path.read_text(encoding="utf8") + "内容更新。\n", encoding="utf8")
    build()
    assert yaml.safe_load(target.read_bytes())["governance"]["status"] == "candidate"
    shutil.copyfile(path, path.with_name("副本.md"))
    with pytest.raises(ValueError, match="Duplicate article"):
        build(preview=True)


def test_article_templates_and_scope():
    for template in sorted((ROOT / "templates").glob("*.md")):
        text = template.read_text("utf8")
        _, header, _ = text.split("---", 2)
        builder.SCHEMA.validate("CommunityArticle", yaml.safe_load(header))
    with pytest.raises(EngineError):
        builder.SCHEMA.validate("CommunityArticle", {"id": "demo.topic", "title": "ok", "status": "verified"})


def test_source_contract_and_package_digest(tmp_path):
    folder = tmp_path / "garden"
    shutil.copytree(ROOT / "packages/games/signal-garden", folder)
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", folder)
    validate = engine.loader.validate
    for ref in (dict(type="manual", description="示例"), dict(type="url", url="https://example.org/doc"),
                dict(type="validation", description="模拟场景"), dict(type="file", path="doc.md", content_hash="0"*64)):
        validate("SourceRef", ref)
    for ref in (dict(type="manual"), dict(repository="fixture", path="docs.md"),
                dict(type="package", path="../outside", content_hash="0"*64)):
        with pytest.raises(EngineError):
            validate("SourceRef", ref)
    engine.rebuild()
    assert not engine.list_packages()[0]["source_commits"]
    (folder / "content/rules.lamps.md").write_text("changed", encoding="utf8")
    with pytest.raises(EngineError, match="digest mismatch"):
        engine.rebuild()


def test_technical_packages_use_contract_scope(tmp_path):
    engine = KnowledgeEngine(tmp_path / "index.sqlite3", ROOT / "packages")
    engine.rebuild()
    packages = {p["id"] for p in engine.list_packages()}
    assert {"driver.core", "framework.core", "game.dnf", "game.signal_garden"} <= packages
    scope = {"game_id": "dnf", "game_version": "S9A5", "protocol_version": "1.2.0",
             "framework_version": "7.8.0", "driver_version": "4.2.1"}
    keys = ["driver.interfaces.s9a5.client", "framework.runtime.lifecycle", "dnf.s9a5.inventory"]
    request = dict(schema_version="1.0", scope=scope, token_budget=4000, mode="explicit", mandatory_ids=keys)
    assert not engine.plan(request)["blocked"]
    for change in (dict(protocol_version="2.0.0"), dict(game_version="fixture")):
        assert engine.plan(dict(request, scope={**scope, **change}))["blocked"]
