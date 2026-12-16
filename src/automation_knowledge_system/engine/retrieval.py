"""Scope matching and lexical search over one immutable generation."""
from __future__ import annotations

from typing import Protocol, TypedDict

from packaging.specifiers import InvalidSpecifier
from packaging.version import InvalidVersion

from .assets import version_specification
from .storage import Index, terms


DIMENSIONS = ("game", "driver", "backend", "framework", "protocol")
PUBLISHED = {"verified", "published", "active"}


class EmbeddingProvider(Protocol):
    provider_id: str
    model_id: str
    model_revision: str | None
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class VectorRecord(TypedDict):
    vector_id: str
    knowledge_id: str
    revision: int
    package_id: str
    package_version: str
    chunk_id: str
    scope: dict
    model_id: str
    model_revision: str | None
    content_hash: str
    vector: list[float]


class VectorMatch(TypedDict):
    vector_id: str
    score: float


class VectorStore(Protocol):
    def upsert(self, generation: int, records: list[VectorRecord]) -> None: ...

    def search(self, generation: int, query: list[float], *, scope: dict, limit: int) -> list[VectorMatch]: ...

    def delete_by_knowledge_ids(self, generation: int, ids: list[str]) -> None: ...

    def health(self) -> dict: ...


def version_matches(value: str, requirement: str) -> bool:
    if value.casefold() == requirement.casefold() or requirement == "*":
        return True
    try:
        return version_specification(requirement).contains(value, prereleases=True)
    except (InvalidSpecifier, InvalidVersion):
        return False


def scope_matches(asset: dict, scope: dict, *, require_complete=True) -> bool:
    builds = asset.get("client_builds")
    if builds and (require_complete or "client_build" in scope) and scope.get("client_build") not in builds:
        return False
    for dimension in DIMENSIONS:
        ids = asset.get(f"{dimension}_ids")
        versions = asset.get(f"{dimension}_versions")
        identifier = scope.get(f"{dimension}_id")
        if ids and (require_complete or identifier is not None) and identifier not in ids:
            return False
        version = scope.get(f"{dimension}_version")
        if versions and (require_complete or version is not None) and (
            version is None or not any(version_matches(version, item) for item in versions)
        ):
            return False
    domains = scope.get("domains")
    return not domains or not asset.get("domains") or not set(domains).isdisjoint(asset["domains"])


def eligible(unit: dict, scope: dict, statuses=PUBLISHED, *, require_complete=True) -> bool:
    return (unit["governance"]["status"] in statuses
            and (not scope.get("knowledge_package_version") or version_matches(unit["package_version"], scope["knowledge_package_version"]))
            and scope_matches(unit["scope"], scope, require_complete=require_complete)
            and scope_matches(unit["package_compatibility"], scope, require_complete=require_complete))


def item_identity(unit: dict) -> dict:
    return {
        "knowledge_id": unit["id"],
        "revision": unit["revision"],
        "package_id": unit["package_id"],
        "package_version": unit["package_version"],
        "source_refs": unit["governance"]["source_refs"],
        **{field: unit[field] for field in ("correction_id", "supersedes") if field in unit},
        **({"evidence_grade": unit["governance"]["evidence_grade"]} if "evidence_grade" in unit["governance"] else {}),
    }


def business_matches(unit, filters):
    business = unit.get("business", {})
    return (("domain" not in filters or filters["domain"] == business.get("domain"))
            and ("entity" not in filters or filters["entity"] in business.get("entities", ()))
            and ("evidence_grade" not in filters or filters["evidence_grade"] == unit["governance"].get("evidence_grade")
                 or any(e["grade"] == filters["evidence_grade"] for e in business.get("evidence", ()))))


def rank(db, generation, query, candidates, *, metrics, include_matches=False):
    with metrics.measure("fts_query"):
        matched = Index.matches(db, generation, query, set(candidates))
    normalized = query.strip().casefold()
    words = set(terms(normalized))
    # The immutable generation still indexes the superseded text and its snippets.
    for key, unit in candidates.items():
        if "correction_id" in unit:
            matched.pop(key, None)
            metadata = " ".join([key, unit["title"], *unit.get("aliases", ()), *unit.get("tags", ())])
            if words.intersection(terms(f"{metadata} {unit['summary']}")):
                matched[key] = {"snippet": unit["summary"][:280], "line_start": None}

    def order(unit):
        exact = bool(normalized) and normalized == unit["id"].casefold()
        alias = bool(normalized) and any(normalized == value.casefold() for value in unit.get("aliases", []))
        title = set(terms(unit["title"]))
        metadata = set(terms(" ".join(unit.get("aliases", []) + unit.get("tags", []))))
        body = set(terms(f"{unit['summary']} {unit['body']}"))
        score = 5 * len(words & title) + 4 * len(words & metadata) + len(words & body)
        return (-exact, -alias, -score, unit["id"])

    items = (
        unit for key, unit in candidates.items()
        if not normalized or key in matched or key.casefold() == normalized
        or any(value.casefold() == normalized for value in unit.get("aliases", []))
    )
    ranked = sorted(items, key=order)
    return (ranked, matched) if include_matches else ranked
