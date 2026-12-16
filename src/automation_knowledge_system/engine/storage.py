"""SQLite index generations. Source packages remain authoritative."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from .assets import EngineError, Package


MIGRATIONS = (
    (
        "CREATE TABLE package_versions (id TEXT, version TEXT, digest TEXT NOT NULL, manifest TEXT NOT NULL, units TEXT NOT NULL, PRIMARY KEY(id,version))",
        "CREATE TABLE generations (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)",
        "CREATE TABLE active_generation (singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER REFERENCES generations(id))",
        "CREATE TABLE generation_packages (generation INTEGER REFERENCES generations(id), id TEXT, version TEXT, PRIMARY KEY(generation,id), FOREIGN KEY(id,version) REFERENCES package_versions(id,version))",
        "CREATE TABLE units (generation INTEGER REFERENCES generations(id), id TEXT, payload TEXT NOT NULL, PRIMARY KEY(generation,id))",
        "CREATE VIRTUAL TABLE unit_fts USING fts5(generation UNINDEXED, id UNINDEXED, title, aliases, body, heading UNINDEXED, line_start UNINDEXED, line_end UNINDEXED, snippet_text UNINDEXED, tokenize='unicode61')",
    ),
    (
        """CREATE TABLE unit_fts_refs (
            generation INTEGER NOT NULL, id TEXT NOT NULL, indexed_generation INTEGER NOT NULL,
            digest TEXT NOT NULL, PRIMARY KEY(generation,id),
            FOREIGN KEY(generation,id) REFERENCES units(generation,id),
            FOREIGN KEY(indexed_generation,id) REFERENCES units(generation,id)
        )""",
        """INSERT INTO unit_fts_refs (generation,id,indexed_generation,digest)
           SELECT generation,id,generation,fts_content_hash(payload) FROM units""",
    ),
    (
        """CREATE TABLE unit_links (
            generation INTEGER, kind TEXT, target TEXT, id TEXT,
            PRIMARY KEY(generation,kind,target,id), FOREIGN KEY(generation,id) REFERENCES units(generation,id)
        )""",
        """INSERT OR IGNORE INTO unit_links
            SELECT u.generation,'source_id',json_extract(e.value,'$.source_id'),u.id
            FROM units u,json_each(u.payload,'$.business.evidence') e
            UNION ALL SELECT u.generation,'source_id',json_extract(s.value,'$.path'),u.id
            FROM units u,json_each(u.payload,'$.governance.source_refs') s WHERE json_extract(s.value,'$.path') IS NOT NULL
            UNION ALL SELECT u.generation,r.key,t.value,u.id
            FROM units u,json_each(u.payload,'$.relations') r,json_each(r.value) t""",
    ),
)


def markdown_sections(body: str):
    """Yield headings and original line ranges for Markdown sections."""
    fenced = None
    lines = body.splitlines()
    start = 0
    heading = ""
    for index, line in enumerate(lines):
        marker = re.match(r"^ {0,3}([\x60]{3,}|~{3,})(.*)$", line)
        if marker:
            token, tail = marker.groups()
            if fenced is None:
                fenced = token
            elif token[0] == fenced[0] and len(token) >= len(fenced) and not tail.strip():
                fenced = None
        heading_match = re.match(r"^ {0,3}#{1,6} +(.+)$", line) if not fenced else None
        if heading_match:
            if index > start:
                yield heading, start + 1, index, "\n".join(lines[start:index])
            start = index
            heading = heading_match[1].strip()
    if len(lines) > start:
        yield heading, start + 1, len(lines), "\n".join(lines[start:])


def terms(text: str) -> list[str]:
    result = []
    for piece in re.findall(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+", text.casefold()):
        if "\u3400" <= piece[0] <= "\u9fff":
            result.extend(piece)
            result.extend(piece[i:i + 2] for i in range(len(piece) - 1))
        else:
            result.append(piece)
    return result


def _fts_fields(unit: dict) -> tuple[str, str, str, str]:
    return (f"{unit['id']} {unit['title']}", " ".join(unit.get("aliases", []) + unit.get("tags", [])),
            unit["summary"], unit["body"] or (json.dumps(unit["content"]["data"], ensure_ascii=False)
                                               if unit.get("business") else ""))


def _fts_digest(fields: tuple[str, str, str, str]) -> str:
    return sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class Index:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")
            version = db.execute("SELECT coalesce(max(version),0) FROM schema_migrations").fetchone()[0]
            if version > len(MIGRATIONS):
                raise EngineError("unsupported_index", "Index was created by a newer service")
            if version < 2:
                db.create_function("fts_content_hash", 1, lambda payload: _fts_digest(_fts_fields(json.loads(payload))),
                                   deterministic=True)
            for number, migration in enumerate(MIGRATIONS[version:], version + 1):
                for statement in migration:
                    db.execute(statement)
                db.execute("INSERT INTO schema_migrations VALUES (?)", (number,))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def active(db) -> int:
        row = db.execute("SELECT generation FROM active_generation WHERE singleton=1").fetchone()
        return row[0] if row else 0

    @staticmethod
    def _insert(db, package: Package):
        info = package.manifest["package"]
        key = (info["id"], info["version"])
        row = db.execute("SELECT digest FROM package_versions WHERE id=? AND version=?", key).fetchone()
        if row and row[0] != package.digest:
            raise EngineError("immutable_package", f"Package {key[0]}@{key[1]} already has different content")
        if not row:
            db.execute("INSERT INTO package_versions VALUES (?,?,?,?,?)", (
                *key, package.digest, json.dumps(package.manifest, ensure_ascii=False),
                json.dumps(package.units, ensure_ascii=False),
            ))

    def import_package(self, package: Package):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._insert(db, package)

    @staticmethod
    def _index_unit(db, generation: int, unit_id: str, fields: tuple[str, str, str, str]):
        title, aliases, summary, body = fields
        indexed_title = " ".join(terms(title))
        indexed_aliases = " ".join(terms(aliases))
        sections = [("", None, None, summary), *markdown_sections(body)]
        db.executemany("INSERT INTO unit_fts VALUES (?,?,?,?,?,?,?,?,?)", (
            (generation, unit_id, indexed_title, indexed_aliases, " ".join(terms(text)), heading, first, last, text)
            for heading, first, last, text in sections
        ))

    def activate(self, packages: list[Package], *, expected: int | None = None, force_new: bool = False) -> int:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.active(db)
            if expected is not None and current != expected:
                raise EngineError("generation_changed", "Active generation changed during package assembly")
            if not force_new and current and {p.digest for p in self.stored_packages(db, current)} == {p.digest for p in packages}:
                return current
            previous = {key: (indexed, digest) for key, indexed, digest in db.execute(
                "SELECT id,indexed_generation,digest FROM unit_fts_refs WHERE generation=?", (current,)
            )}
            generation = db.execute("INSERT INTO generations DEFAULT VALUES").lastrowid
            for package in packages:
                self._insert(db, package)
                info = package.manifest["package"]
                db.execute("INSERT INTO generation_packages VALUES (?,?,?)", (generation, info["id"], info["version"]))
                for unit in package.units:
                    unit_id = unit["id"]
                    db.execute("INSERT INTO units VALUES (?,?,?)", (generation, unit_id, json.dumps(unit, ensure_ascii=False)))
                    links = {(kind, target) for kind, targets in unit.get("relations", {}).items() for target in targets}
                    links.update(("source_id", e["source_id"]) for e in unit.get("business", {}).get("evidence", ()))
                    links.update(("source_id", s["path"]) for s in unit.get("governance", {}).get("source_refs", ())
                                 if "path" in s)
                    db.executemany("INSERT INTO unit_links VALUES (?,?,?,?)",
                                   ((generation, kind, target, unit_id) for kind, target in links))
                    fields = _fts_fields(unit)
                    digest = _fts_digest(fields)
                    reused = previous.get(unit_id)
                    if reused is not None and reused[1] == digest:
                        indexed = reused[0]
                    else:
                        indexed = generation
                        self._index_unit(db, generation, unit_id, fields)
                    db.execute("INSERT INTO unit_fts_refs VALUES (?,?,?,?)", (generation, unit_id, indexed, digest))
            indexed_count = db.execute(
                """SELECT count(DISTINCT ref.id) FROM unit_fts CROSS JOIN unit_fts_refs AS ref
                   WHERE ref.generation=? AND ref.id=unit_fts.id AND ref.indexed_generation=unit_fts.generation""",
                (generation,),
            ).fetchone()[0]
            if indexed_count != sum(len(p.units) for p in packages):
                raise EngineError("index_failed", "FTS smoke check failed")
            self._point(db, generation)
            return generation

    @staticmethod
    def _point(db, generation: int):
        if not db.execute("SELECT 1 FROM generations WHERE id=?", (generation,)).fetchone():
            raise EngineError("generation_not_found", "Index generation does not exist")
        db.execute("INSERT INTO active_generation VALUES (1,?) ON CONFLICT(singleton) DO UPDATE SET generation=excluded.generation", (generation,))

    def rollback(self, generation: int):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._point(db, generation)

    @staticmethod
    def stored_packages(db, generation: int) -> list[Package]:
        rows = db.execute(
            "SELECT manifest, units, digest FROM package_versions JOIN generation_packages USING(id,version) WHERE generation=? ORDER BY id",
            (generation,),
        )
        return [Package(json.loads(manifest), tuple(json.loads(units)), digest) for manifest, units, digest in rows]

    @staticmethod
    def snapshot(db, generation=None):
        resolved = Index.active(db) if generation is None else generation
        if resolved and not db.execute("SELECT 1 FROM generations WHERE id=?", (resolved,)).fetchone():
            raise EngineError("generation_not_found", "Index generation does not exist")
        units = {key: json.loads(payload) for key, payload in db.execute(
            "SELECT id,payload FROM units WHERE generation=? ORDER BY id", (resolved,)
        )}
        return resolved, units

    @staticmethod
    def matches(db, generation: int, query: str, allowed: set[str]) -> dict[str, dict[str, str | int | None]]:
        tokens = list(dict.fromkeys(terms(query)))[:64]
        if not tokens or not allowed:
            return {}
        expression = " OR ".join(f'"{token}"' for token in tokens)
        best = {}
        words = set(tokens)
        rows = db.execute(
            """SELECT unit_fts.id,heading,line_start,line_end,snippet_text FROM unit_fts
               JOIN unit_fts_refs AS ref ON ref.id=unit_fts.id AND ref.indexed_generation=unit_fts.generation
               WHERE unit_fts MATCH ? AND ref.generation=? ORDER BY unit_fts.rowid""",
            (expression, generation),
        )
        for key, heading, first, last, snippet in rows:
            if key not in allowed:
                continue
            match_count = len(words.intersection(terms(snippet)))
            if key not in best or match_count > best[key][0]:
                best[key] = (match_count, {"heading": heading, "line_start": first, "line_end": last,
                                          "snippet": snippet[:280]})
        return {key: result for key, (_, result) in best.items()}
