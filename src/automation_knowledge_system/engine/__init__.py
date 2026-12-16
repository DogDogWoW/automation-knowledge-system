"""Public index, retrieval, and activation entry points."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from .. import corrections
from .activation import build_plan
from .assets import RELATION_FIELDS, AssetLoader, EngineError, Package
from .metrics import Metrics
from .retrieval import business_matches, eligible, item_identity, rank, version_matches
from .storage import Index


class KnowledgeEngine:
    def __init__(self, index_path, packages_path, contracts_path=None):
        self.packages_path = Path(packages_path).resolve()
        contracts = Path(contracts_path or Path(__file__).resolve().parents[3] / "contracts")
        schema_path = contracts / "schemas" / "v1.schema.json"
        if contracts_path is None and not schema_path.is_file():
            schema_path = Path(__file__).resolve().parents[1] / "v1.schema.json"
        self.loader = AssetLoader(schema_path)
        self.index = Index(Path(index_path))
        self.metrics = Metrics()

    def _load(self, path):
        try:
            package = self.loader.load(Path(path))
            corrections.validate_package(package)
            return package
        except (OSError, UnicodeError) as exc:
            raise EngineError("invalid_asset", str(exc)) from exc

    def _load_visible(self, path, visible):
        package = self._load(path)
        if visible is not None and not visible({"package_id": package.manifest["package"]["id"]}):
            raise EngineError("package_not_found", "Package is unavailable")
        return package

    def validate_package(self, path, *, visible=None):
        package = self._load_visible(path, visible)
        return {"valid": True, "manifest": package.manifest, "digest": package.digest,
                "knowledge_ids": [unit["id"] for unit in package.units]}

    def import_package(self, path, *, visible=None):
        package = self._load_visible(path, visible)
        self.index.import_package(package)
        return {"manifest": package.manifest, "digest": package.digest}

    def scan(self):
        return {"packages": [self.validate_package(path.parent) for path in
                             sorted(self.packages_path.rglob("manifest.yaml"))]}

    @staticmethod
    def _validate_generation(packages):
        by_id = {}
        unit_ids = set()
        for package in packages:
            corrections.validate_package(package)
            info = package.manifest["package"]
            if info["id"] in by_id:
                raise EngineError("duplicate_package", f"Duplicate active package: {info['id']}")
            by_id[info["id"]] = info["version"]
            for unit in package.units:
                if unit["id"] in unit_ids:
                    raise EngineError("duplicate_knowledge", f"Duplicate active knowledge: {unit['id']}")
                unit_ids.add(unit["id"])
        for package in packages:
            for dependency in package.manifest.get("dependencies", {}).get("packages", []):
                key, spec = (dependency, "*") if isinstance(dependency, str) else (dependency["id"], dependency["version_range"])
                if key not in by_id or not version_matches(by_id[key], spec):
                    raise EngineError("package_dependency_unresolved", f"Missing compatible package {key} {spec}")
            for unit in package.units:
                relations = unit["relations"]
                for field in RELATION_FIELDS:
                    missing = set(relations[field]).difference(unit_ids, relations.get("external", ()))
                    if missing:
                        raise EngineError("relation_unresolved", f"Missing knowledge relation in {unit['id']}",
                                          {"knowledge_id": unit["id"], "relation": field, "targets": sorted(missing)})

    def _activate(self, packages, *, expected, force_new=False):
        with self.metrics.measure("index_build"):
            self._validate_generation(packages)
            try:
                generation = self.index.activate(packages, expected=expected, force_new=force_new)
            except sqlite3.Error as exc:
                raise EngineError("index_failed", "Could not build index generation") from exc
        return {"generation": generation}

    def rebuild(self, roots=None, *, preserve_other=False, force_new=False):
        with self.index.connect() as db:
            active = self.index.active(db)
            previous = self.index.stored_packages(db, active) if preserve_other else []
        if roots is None:
            roots = [path.parent for path in sorted(self.packages_path.rglob("manifest.yaml"))]
        packages = [self._load(path) for path in roots]
        loaded_ids = {package.manifest["package"]["id"] for package in packages}
        packages.extend(package for package in previous if package.manifest["package"]["id"] not in loaded_ids)
        if not packages:
            raise EngineError("empty_index", "No package manifests found")
        return self._activate(packages, expected=active, force_new=force_new)

    def update_packages(self, entries, *, visible):
        with self.index.connect() as db:
            active = self.index.active(db)
            previous = self.index.stored_packages(db, active)
        packages = []
        for path, package_id, version, digest in entries:
            package = self._load_visible(path, visible)
            info = package.manifest["package"]
            if ((info["id"], info["version"]) != (package_id, version)
                    or (digest is not None and package.digest != digest)):
                raise EngineError("invalid_asset", "Staged package does not match its declared identity")
            packages.append(package)
        replaced = {package.manifest["package"]["id"] for package in packages}
        packages.extend(package for package in previous if package.manifest["package"]["id"] not in replaced)
        return self._activate(packages, expected=active)

    def activate_package(self, package_id, version):
        with self.index.connect() as db:
            active = self.index.active(db)
            packages = [p for p in self.index.stored_packages(db, active) if p.manifest["package"]["id"] != package_id]
            stored = db.execute("SELECT manifest,units,digest FROM package_versions WHERE id=? AND version=?",
                                (package_id, version)).fetchone()
        if not stored:
            raise EngineError("package_not_found", "Package version is unavailable")
        manifest, units, digest = stored
        packages.append(Package(json.loads(manifest), tuple(json.loads(units)), digest))
        return self._activate(packages, expected=active)

    def rollback(self, generation):
        self.index.rollback(generation)
        return {"generation": generation}

    def status(self):
        with self.index.connect() as db:
            return {"active_generation": self.index.active(db), "generations": [
                {"generation": generation, "created_at": created_at} for generation, created_at in db.execute(
                    "SELECT id,created_at FROM generations ORDER BY id DESC"
                )
            ]}

    def list_packages(self, *, visible=None, generation=None, all_versions=False):
        with self.index.connect() as db:
            active = self.index.active(db) if generation is None else generation
            selected = self.index.stored_packages(db, active)
            active_keys = {(p.manifest["package"]["id"], p.manifest["package"]["version"]) for p in selected}
            indexed = set(db.execute("SELECT DISTINCT id,version FROM generation_packages")) if all_versions else active_keys
            if all_versions:
                selected = [Package(json.loads(manifest), tuple(json.loads(units)), digest)
                            for manifest, units, digest in db.execute(
                                "SELECT manifest,units,digest FROM package_versions ORDER BY id,version"
                            )]
            result = []
            for package in selected:
                units = [unit for unit in package.units if visible is None or visible(unit)]
                if visible is not None and not units:
                    continue
                info = package.manifest["package"]
                key = (info["id"], info["version"])
                refs = {(ref["repository"], ref["commit"]) for unit in units
                        for ref in unit["governance"]["source_refs"] if "commit" in ref}
                entry = dict(info, digest=package.digest, active=key in active_keys,
                             index_status="active" if key in active_keys else "indexed" if key in indexed else "imported",
                             unit_count=len(units), source_commits=[{"repository": repo, "commit": commit}
                                                                  for repo, commit in sorted(refs)])
                if "source" in package.manifest:
                    entry["source"] = package.manifest["source"]
                result.append(entry)
            return result

    @staticmethod
    def _scoped(units, visible):
        return units if visible is None else {key: unit for key, unit in units.items() if visible(unit)}

    def search(self, request, *, visible=None, generation=None):
        scope = request.get("scope", request.get("filters", {}))
        metadata = request.get("metadata_filters", {})
        self.loader.validate("SearchMetadataFilters", metadata, code="invalid_request")
        tags = set(metadata.get("tags", ()))
        catalog = request.get("catalog", False)
        if type(catalog) is not bool:
            raise EngineError("invalid_request", "catalog must be a boolean")
        limit = request.get("limit", 20)
        offset = request.get("offset", 0)
        query = request.get("query", "")
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise EngineError("invalid_request", "limit must be 1–100 and offset must be nonnegative")
        if not isinstance(query, str) or not isinstance(scope, dict):
            raise EngineError("invalid_request", "Expected a string query and object scope")
        statuses = metadata.get("statuses", scope.get("statuses", ["verified"]))
        if not isinstance(statuses, list) or not all(isinstance(status, str) for status in statuses):
            raise EngineError("invalid_request", "statuses must be a list of strings")
        statuses = set(statuses) & ({"verified", "deprecated", "conflicted"} if catalog else {"verified"})
        self.loader.validate("Scope", {key: value for key, value in scope.items() if key != "statuses"}, code="invalid_request")
        with self.index.connect() as db:
            generation, units = self.index.snapshot(db, generation)
            units, hidden = corrections.apply(units, scope)
            for kind in ("source_id", "related_to"):
                if kind in metadata:
                    linked = {row[0] for row in db.execute(
                        "SELECT id FROM unit_links WHERE generation=? AND kind=? AND target=?",
                        (generation, kind, metadata[kind]))}
                    units = {k: u for k, u in units.items() if k in linked and "correction_id" not in u}
            candidates = {key: unit for key, unit in self._scoped(units, visible).items()
                          if key not in hidden and eligible(unit, scope, statuses, require_complete=not catalog)
                          and ("package_id" not in metadata or unit["package_id"] == metadata["package_id"])
                          and ("type" not in metadata or unit["type"] == metadata["type"])
                          and ("confidence" not in metadata or unit["governance"]["confidence"] == metadata["confidence"])
                          and business_matches(unit, metadata) and tags.issubset(unit.get("tags", ()))}
            ranked, matches = rank(db, generation, query, candidates, include_matches=True, metrics=self.metrics)
            items = []
            for unit in ranked[offset:offset + limit]:
                item = dict(item_identity(unit), title=unit["title"], summary=unit["summary"],
                            type=unit["type"], scope=unit["scope"], status=unit["governance"]["status"],
                            confidence=unit["governance"]["confidence"], tags=unit.get("tags", []))
                key = unit["id"]
                normalized = query.strip().casefold()
                if normalized == key.casefold():
                    item["match"] = "exact_id"
                elif any(normalized == alias.casefold() for alias in unit.get("aliases", [])):
                    item["match"] = "exact_alias"
                else:
                    item["match"] = "lexical" if normalized else "browse"
                if request.get("include_snippets"):
                    snippet = matches.get(key)
                    item["snippet"] = snippet["snippet"] if snippet else unit["summary"][:280]
                    if snippet and snippet["line_start"] is not None:
                        item["location"] = {field: snippet[field] for field in ("heading", "line_start", "line_end")}
                        item["location"]["path"] = unit["content"].get("path")
                items.append(item)
            return {"generation": generation, "items": items, "total": len(ranked)}

    def get(self, knowledge_id, *, scope=None, visible=None, generation=None, catalog=False):
        with self.metrics.measure("exact_lookup"), self.index.connect() as db:
            _, units = self.index.snapshot(db, generation)
            units, hidden = corrections.apply(units, scope or {})
            unit = None if knowledge_id in hidden else units.get(knowledge_id)
        statuses = {"verified", "deprecated", "conflicted"} if catalog else {"verified"}
        if not unit or (visible is not None and not visible(unit)) or unit["governance"]["status"] not in statuses:
            raise EngineError("knowledge_not_found", "Knowledge is unavailable")
        if scope is not None and not eligible(unit, scope, statuses, require_complete=not catalog):
            raise EngineError("knowledge_not_found", "Knowledge is unavailable")
        return dict(unit)

    def revisions(self, knowledge_id, *, scope=None, visible=None, catalog=False):
        results = {}
        for entry in self.status()["generations"]:
            try:
                unit = self.get(knowledge_id, scope=scope, visible=visible, generation=entry["generation"], catalog=catalog)
            except EngineError as exc:
                if exc.code != "knowledge_not_found":
                    raise
                continue
            results.setdefault((unit["revision"], unit["package_version"]), item_identity(unit))
        return list(results.values())

    def plan(self, request, *, visible=None, generation=None):
        self.loader.validate("ActivationRequest", request, code="invalid_request")
        with self.metrics.measure("activation_plan"), self.index.connect() as db:
            generation, units = self.index.snapshot(db, generation)
            if not generation:
                raise EngineError("index_unavailable", "No active knowledge generation")
            units, hidden = corrections.apply(units, request["scope"])
            result = build_plan(db, generation, self._scoped(units, visible), request, self.metrics, hidden)
            self.loader.validate("ActivationPlan", result)
            return result

    def resolve_dependencies(self, knowledge_ids, *, scope, visible=None, generation=None):
        return self.plan({
            "schema_version": "1.0", "scope": scope, "mandatory_ids": knowledge_ids,
            "mode": "explicit", "token_budget": 2**31 - 1,
        }, visible=visible, generation=generation)


__all__ = ["KnowledgeEngine", "EngineError"]
