"""Load immutable package snapshots from declarative source files."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from posixpath import normpath
import re
from urllib.parse import unquote, urlsplit

from jsonschema import Draft202012Validator, FormatChecker
from markdown_it import MarkdownIt
from packaging.specifiers import InvalidSpecifier, SpecifierSet
import yaml


_MARKDOWN = MarkdownIt("commonmark", {"html": False})
RELATION_FIELDS = ("depends_on", "related_to", "conflicts_with", "supersedes")
VERSION_SCOPE_FIELDS = ("game_versions", "driver_versions", "backend_versions", "framework_versions", "protocol_versions")


class EngineError(ValueError):
    def __init__(self, code: str, message: str, details=None):
        super().__init__(message)
        self.code = code
        self.details = details


def version_specification(value: str) -> SpecifierSet:
    return SpecifierSet(re.sub(r"(?<=[^\s,])\s+(?=[<>=!~])", ",", value))


def validate_version_ranges(scope):
    for field in VERSION_SCOPE_FIELDS:
        values = scope.get(field, [])
        if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
            raise EngineError("invalid_asset", f"Expected version strings in {field}", {"path": [field]})
        for value in values:
            if value.lstrip().startswith(tuple("<>=!~")):
                try:
                    version_specification(value)
                except InvalidSpecifier as exc:
                    raise EngineError("invalid_asset", f"Invalid version range: {value}", {"path": [field]}) from exc


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise yaml.YAMLError(f"Invalid or duplicate mapping key: {key!r}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def yaml_object(data: bytes) -> dict:
    try:
        result = yaml.load(data, Loader=StrictLoader)
        if not isinstance(result, dict):
            raise ValueError("Expected a YAML mapping")
        json.dumps(result, allow_nan=False)
        return result
    except (yaml.YAMLError, ValueError, TypeError, RecursionError) as exc:
        raise EngineError("invalid_asset", str(exc)) from exc


@dataclass(frozen=True)
class Package:
    manifest: dict
    units: tuple[dict, ...]
    digest: str


class AssetLoader:
    def __init__(self, schema_path: Path):
        self.schema = json.loads(schema_path.read_text(encoding="utf-8"))

    def validate(self, kind: str, value: dict, *, code="invalid_asset") -> None:
        schema = self.schema
        error = next(Draft202012Validator({**schema, "$ref": f"#/$defs/{kind}"}, format_checker=FormatChecker()).iter_errors(value), None)
        if error:
            raise EngineError(code, error.message, {"path": list(error.absolute_path)})

    def validate_draft(self, kind, content):
        result = {"kind": kind, "valid": True}
        if kind == "markdown":
            _MARKDOWN.parse(content)
            result["projections"] = [{"name": "operational", "content": content}]
            return result
        raw = yaml_object(content.encode())
        self.validate("KnowledgeUnit" if kind == "unit" else "PackageManifest", raw)
        if kind == "unit":
            validate_version_ranges(raw["scope"])
            previews = {"summary": {"content": raw["summary"]}}
            if path := raw["content"].get("path"):
                previews["operational"] = {"path": path}
            declared = raw.get("activation", {}).get("projections", {})
            if isinstance(declared, dict):
                previews.update(declared)
            for name, value in raw["content"].get("projections", {}).items():
                if isinstance(value, str):
                    previews[name] = {"content": value}
                elif isinstance(value, dict) and set(value) == {"path"}:
                    self.validate("ProjectionFile", value)
                    previews[name] = value
            result["projections"] = [{"name": name, **preview} for name, preview in previews.items()]
        else:
            validate_version_ranges(raw.get("compatibility", {}))
        return result

    def load(self, root: Path) -> Package:
        root = root.resolve()
        files: dict[str, bytes] = {}

        def read(relative: str, *, optional=False) -> bytes | None:
            path = PurePosixPath(relative)
            if not path.parts or path.is_absolute() or ".." in path.parts or any(ch in relative for ch in "\\:\x00"):
                raise EngineError("invalid_asset_path", f"Invalid package path: {relative}")
            canonical = path.as_posix()
            target = (root / canonical).resolve()
            if not target.is_relative_to(root):
                raise EngineError("invalid_asset_path", f"Package file unavailable: {relative}")
            if optional and not target.exists():
                return None
            if not target.is_file():
                raise EngineError("invalid_asset_path", f"Package file unavailable: {relative}")
            if canonical not in files:
                files[canonical] = target.read_bytes()
            return files[canonical]

        def read_text(path: str, *, optional=False, markdown=False) -> str | None:
            data = read(path, optional=optional)
            if data is None:
                return None
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise EngineError("invalid_asset", f"Content must be UTF-8: {path}") from exc
            if markdown:
                for block in _MARKDOWN.parse(text):
                    for token in block.children or ():
                        attr = {"link_open": "href", "image": "src"}.get(token.type)
                        if attr is None:
                            continue
                        destination = urlsplit(token.attrs[attr])
                        if destination.scheme or destination.netloc or not destination.path:
                            continue
                        linked = unquote(destination.path)
                        read(normpath((PurePosixPath(path).parent / linked).as_posix()))
            return text

        manifest = yaml_object(read("manifest.yaml"))
        self.validate("PackageManifest", manifest)
        validate_version_ranges(manifest.get("compatibility", {}))
        package = manifest["package"]
        units = {}
        for entry in manifest["contents"]:
            raw = yaml_object(read(entry["path"]))
            self.validate("KnowledgeUnit", raw)
            validate_version_ranges(raw["scope"])
            if entry["knowledge_ids"] != [raw["id"]] or raw["id"] in units:
                raise EngineError("invalid_asset", f"Manifest does not uniquely declare {raw['id']}")
            body_path = raw["content"].get("path")
            if body_path and raw["content"]["format"] == "markdown" and not body_path.lower().endswith(".md"):
                raise EngineError("invalid_asset_path", "Markdown content must use .md")
            body = read_text(body_path, markdown=raw["content"]["format"] == "markdown") if body_path else ""
            raw.setdefault("relations", {})
            for name in RELATION_FIELDS:
                raw["relations"].setdefault(name, [])
            for target in raw["relations"].get("external", ()):
                if not any(target in raw["relations"][name] for name in RELATION_FIELDS):
                    raise EngineError("invalid_asset", f"External knowledge {target} has no relation in {raw['id']}")
            raw.setdefault("activation", {"default_projection": "summary", "projections": ["summary"]})
            declared = raw["activation"]["projections"]
            projections = dict(declared) if isinstance(declared, dict) else {}
            for name, value in raw["content"].get("projections", {}).items():
                if isinstance(value, dict) and set(value) == {"path"} and isinstance(value["path"], str):
                    self.validate("ProjectionFile", value)
                    projections[name] = value
            projection_text = {name: read_text(item["path"], optional=True, markdown=item["path"].lower().endswith(".md"))
                               for name, item in projections.items()}
            if rule := raw.get("rule"):
                for operand in (rule["condition"]["left"], rule["condition"]["right"]):
                    if isinstance(operand, str) and operand.startswith("$") and operand[1:] not in rule["inputs"]:
                        raise EngineError("invalid_asset", f"Structured rule uses an undeclared input: {operand}")
            if business := raw.get("business"):
                refs = raw["governance"]["source_refs"]
                for evidence in business["evidence"]:
                    if evidence["source_index"] >= len(refs):
                        raise EngineError("invalid_asset", f"Unknown business source in {raw['id']}")
                    if evidence["grade"] in {"observed", "verified"} and (
                        evidence["kind"] not in {"client", "validation", "counterexample"}
                        or not raw["governance"].get("verified_by")
                    ):
                        raise EngineError("invalid_asset", "Independent evidence is required")
            for source in raw["governance"]["source_refs"]:
                # External source locators remain metadata. Local evidence is part of the snapshot.
                relative = source.get("path")
                if not relative:
                    continue
                local = source.get("type") == "package" or ("commit" in source and (root / relative).is_file())
                if local:
                    content = read(relative)
                    expected = source.get("content_hash")
                    if expected and sha256(content).hexdigest() != expected.removeprefix("sha256:"):
                        raise EngineError("invalid_asset", f"Source digest mismatch: {relative}")
            units[raw["id"]] = {
                **raw, "body": body, "package_id": package["id"],
                "package_version": package["version"], "asset_path": entry["path"],
                "package_compatibility": manifest.get("compatibility", {}),
            }
            if projection_text:
                units[raw["id"]]["projection_text"] = projection_text
        digest = sha256()
        for path, data in sorted(files.items()):
            digest.update(json.dumps([path, sha256(data).hexdigest()]).encode())
        return Package(manifest, tuple(units.values()), digest.hexdigest())
