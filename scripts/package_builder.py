"""Assemble text-only packages. Validate a complete preview before updating files."""
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
import sys
from tempfile import TemporaryDirectory

import yaml
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from automation_knowledge_system.corrections import DNF_VERSIONS
from automation_knowledge_system.engine import KnowledgeEngine
from automation_knowledge_system.engine.assets import AssetLoader, yaml_object

SCHEMA = AssetLoader(ROOT / "contracts/schemas/v1.schema.json")

PACKAGES = {"dnf": ("games/dnf", "game.dnf"), "signal-garden": ("games/signal-garden", "game.signal_garden"),
            "driver": ("driver/core", "driver.core"), "framework": ("framework/core", "framework.core")}
FOLDERS = {"游戏服务端": "dnf", "Signal Garden": "signal-garden", "Driver": "driver", "Framework": "framework"}
SIGNAL_GARDEN_VERSION = "2.0.0"


def reference(kind, path, data):
    return dict(type=kind, path=path, content_hash=sha256(data).hexdigest())


def encode(value):
    return yaml.safe_dump(value, allow_unicode=True, sort_keys=False, width=110).encode()


def read(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or "\\" in name or ":" in name or ".." in PurePosixPath(name).parts:
        raise ValueError(f"Invalid asset path: {name}")
    return path.read_bytes()


def article(path, folder, reviewed):
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    head, sep, body = text[4:].partition("\n---\n")
    if not text.startswith("---\n") or not sep or not body.strip():
        raise ValueError(f"Expected YAML front matter and Markdown: {path.name}")
    fields = yaml_object(head.encode())
    SCHEMA.validate("CommunityArticle", fields)
    key = fields["id"]
    group = FOLDERS[folder]
    domain = group if group in ("driver", "framework") else "game"
    scope = dict(domains=[domain])
    if domain == "game" or "versions" in fields or "game" in fields:
        game = "signal_garden" if group == "signal-garden" else "dnf"
        if fields.get("game", game) != game or not fields.get("versions"):
            raise ValueError(f"Specify the matching game and versions: {key}")
        scope.update(game_ids=[game], game_versions=fields["versions"])
        if group == "dnf":
            directory = path.relative_to(ROOT / "knowledge" / folder).parts[0]
            if directory != "公共" and fields["versions"] != [directory]:
                raise ValueError(f"Version directory disagrees with scope: {key}")
        if game == "signal_garden" and fields["versions"] != [SIGNAL_GARDEN_VERSION]:
            raise ValueError(f"Unknown game version: {key}")
    summary = fields.get("summary") or next((s.strip()[:200] for s in body.splitlines()
                                              if s.strip() and not s.startswith("#")), "")
    digest = sha256(raw).hexdigest()
    approved = reviewed.get(key) == digest
    location = f"content/community/{key}.md"
    data = (body.strip() + "\n").encode()
    refs = [reference("package", location, data), *fields.get("sources", [])]
    record = dict(schema_version="1.0", id=key, revision=1, type=fields.get("type", "guidance"),
                  title=fields["title"], summary=summary, scope=scope, tags=fields.get("tags", []),
                  content=dict(format="markdown", path=location),
                  relations=dict(related_to=fields.get("related_to", [])),
                  activation=dict(default_projection="summary", projections=["summary", "detailed", "source"],
                                  priority="conditional", triggers=[key]),
                  governance=dict(status="verified" if approved else "candidate",
                                  confidence="supported" if approved else "unknown",
                                  evidence_grade="documented", source_refs=refs))
    return group, record, data, digest


def snapshot(root):
    if not root.is_dir():
        return {}
    if root.is_symlink() or not root.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Expected a local package directory")
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Unexpected link: {path.name}")
        if path.is_file():
            name = path.relative_to(root).as_posix()
            files[name] = path.read_bytes()
    return files


def technical(folder, group, upstream):
    # Keep upstream knowledge and referenced documentation, never vendor an executable or a source tree.
    raw = yaml_object(read(folder, "manifest.yaml"))
    if raw["package"]["id"] != PACKAGES[group][1]:
        raise ValueError(f"Unexpected technical package: {group}")
    repositories = {"driver": "game-client-driver", "framework": "game-automation-framework"}
    if raw.get("source") and raw["source"].get("repository") != repositories[group]:
        raise ValueError(f"Missing upstream provenance: {group}")
    files, rows = {}, {}
    for entry in raw["contents"]:
        name = entry["path"]
        if name.startswith("units/community/") and not upstream:
            continue
        if not name.startswith("units/") or not name.endswith(".yaml") or name.startswith("units/community/") or name in rows:
            raise ValueError(f"Invalid technical unit path: {name}")
        row = yaml_object(read(folder, name))
        if entry["knowledge_ids"] != [row["id"]]:
            raise ValueError(f"Invalid manifest entry: {name}")
        rows[name] = row
        body = row["content"]["path"]
        if not body.startswith(("docs/", "content/")) or body.startswith("content/community/") or not body.endswith(".md"):
            raise ValueError(f"Unexpected technical content: {body}")
        files[body] = read(folder, body)
    if group == "framework":
        for path in (folder / "docs").rglob("*.md"):
            name = path.relative_to(folder).as_posix()
            files[name] = read(folder, name)
    if upstream:
        upstream_ids = {row["id"] for row in rows.values()}
        canonical = ROOT / "packages" / PACKAGES[group][0] / "manifest.yaml"
        if canonical.is_file():
            old = yaml_object(canonical.read_bytes())
            existing = {entry["knowledge_ids"][0] for entry in old["contents"]
                        if not entry["path"].startswith("units/community/")}
            if missing := existing - upstream_ids:
                raise ValueError(f"Missing stable technical IDs: {sorted(missing)}")
    if not rows:
        raise ValueError(f"Empty technical package: {group}")
    return raw, rows, files


def update(base, rows, files, old):
    previous = yaml_object(old["manifest.yaml"]) if old else None
    contents = []
    for name, unit in sorted(rows.items()):
        if name in old:
            prior = yaml_object(old[name])
            if prior["id"] != unit["id"]:
                raise ValueError(f"Changed stable knowledge ID: {name}")
            updated = dict(unit, revision=prior["revision"]) != prior
            body = unit["content"].get("path")
            if body and files.get(body) != old.get(body):
                updated = True
            unit["revision"] = max(unit["revision"], prior["revision"] + int(updated))
        files[name] = encode(unit)
        contents.append(dict(path=name, knowledge_ids=[unit["id"]]))
    base["contents"] = contents
    upstream = Version(base["package"]["version"])
    if previous:
        base["package"]["version"] = previous["package"]["version"]
    files["manifest.yaml"] = encode(base)
    if files != old:
        current = Version(base["package"]["version"])
        base["package"]["version"] = str(max(upstream, Version(f"{current.major}.{current.minor}.{current.micro + 1}")))
        files["manifest.yaml"] = encode(base)
    return files


def assemble(generated, imports, *, check=False, preview=False):
    groups = {}
    for group, (relative, identity) in PACKAGES.items():
        folder = ROOT / "packages" / relative
        if group in imports:
            groups[group] = technical(imports[group] or folder, group, bool(imports[group]))
        else:
            dnf = group == "dnf"
            compatible = (dict(game_ids=["dnf"], game_versions=sorted(DNF_VERSIONS)) if dnf else
                          dict(game_ids=["signal_garden"], game_versions=[SIGNAL_GARDEN_VERSION],
                               driver_ids=["signal_garden"], backend_ids=["loopback-tcp"]))
            info = dict(id=identity, kind="game", name="游戏服务端领域与客户端验证知识" if dnf else "Signal Garden 原创游戏规则",
                        version="1.0.0")
            groups[group] = (dict(schema_version="1.0", package=info, compatibility=compatible), {}, {})
    for group, name, row in generated:
        _, rows, files = groups[group]
        if name in rows:
            raise ValueError(f"Duplicate generated path: {name}")
        rows[name] = row
        if body := row["content"].get("path"):
            files[body] = read(ROOT / "packages" / PACKAGES[group][0], body)
    reviewed = yaml_object((ROOT / "knowledge/审核清单.json").read_bytes())
    if any(not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) for digest in reviewed.values()):
        raise ValueError("Invalid article approval digest")
    seen = set()
    for path in sorted((ROOT / "knowledge").rglob("*.md")):
        folder = path.relative_to(ROOT / "knowledge").parts[0]
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT / "knowledge") or folder not in FOLDERS:
            raise ValueError(f"Unknown knowledge input: {path.name}")
        group, row, data, digest = article(path, folder, reviewed)
        key = row["id"]
        if key in seen:
            raise ValueError(f"Duplicate article: {key}")
        seen.add(key)
        _, rows, files = groups[group]
        rows[f"units/community/{key}.yaml"] = row
        files[row["content"]["path"]] = data
        print(key, row["governance"]["status"], digest)
    if reviewed.keys() - seen:
        raise ValueError(f"Missing reviewed article: {sorted(reviewed.keys() - seen)}")
    changed, stale = {}, []
    with TemporaryDirectory() as directory:
        stage = Path(directory) / "packages"
        for group, (relative, _) in PACKAGES.items():
            folder = ROOT / "packages" / relative
            old = snapshot(folder)
            files = update(*groups[group], old)
            for name, data in files.items():
                target = stage / relative / name
                if not target.resolve().is_relative_to((stage / relative).resolve()) or "\\" in name or ":" in name:
                    raise ValueError(f"Invalid output path: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if old.get(name) != data:
                    changed[folder / name] = data
            for name in old.keys() - files.keys():
                if not name.startswith(("units/community/", "content/community/")) and not imports.get(group):
                    raise ValueError(f"Unmanaged file: {relative}/{name}")
                stale.append(folder / name)
        engine = KnowledgeEngine(Path(directory) / "preview.sqlite3", stage)
        engine.rebuild()
        for item in engine.list_packages():
            print(item["id"], item["version"], item["unit_count"])
    if check and (changed or stale):
        raise SystemExit(f"Outdated packages: {len(changed)} changed, {len(stale)} removed")
    if not check and not preview:
        for target, data in changed.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        for path in stale:
            path.unlink()
    print(f"Changes: {len(changed)} files, {len(stale)} removals")
