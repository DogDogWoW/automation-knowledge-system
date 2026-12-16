"""Scoped, local PVF configuration evidence. A row never asserts gameplay support."""
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from .. import BUILDS

KINDS = ("stackable", "equipment", "quest", "dungeon", "map", "npc", "monster")
FIELDS = frozenset((
    "name|grade|rarity|stackable type|stack limit|attach type|weight|price|minimum level|maximum level|"
    "usable job|usable growtype|useable growtype|equipment type|mounting slot|durability|type|sub type|level|job|"
    "grow type|npc index|complete npc index|pre required quest|dungeon info|int data|reward type|reward int data|"
    "reward selection int data|reward select int data|minimum required level|basis level|difficulty|quest connection|"
    "map specification|size|start map|boss map|item index|monster reward item|import script|import ability script|"
    "minimum enter fatigue|use fatigue only start dungeon|use fatigue only first enter|no fatigue|enter without fatigue|"
    "enter limit anti evil|fame info|hell party required item count add|enter item|enter condition|need item"
).split("|"))
FORMAT = 3


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def fingerprint(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def scope(version, build):
    if not build or BUILDS.get(version) != build:
        raise ValueError("Expected a registered version and matching client build")
    return dict(version=version, build=build)


def rows(blocks, width):
    for group, block in enumerate(blocks):
        if len(block) % width == 0:
            for i in range(0, len(block), width):
                yield group, block[i:i + width]


def links(kind, fields):
    # Preserve group/position and operands. A reference is not a guarantee of availability.
    if kind == "quest":
        if fields.get("type") == [["[seeking]"]]:
            for group, (code, count) in rows(fields.get("int data", []), 2):
                if type(code) is int and type(count) is int and count > 0:
                    yield "int data", "item", code, [group, count]
        for tag, target in (("npc index", "npc"), ("complete npc index", "npc"),
                            ("pre required quest", "quest"), ("dungeon info", "dungeon")):
            for group, row in rows(fields.get(tag, []), 2 if target == "dungeon" else 1):
                if all(type(v) is int for v in row):
                    yield tag, target, row[0], [group, *row[1:]]
        if fields.get("reward type") == [["[item]"]]:
            for group, block in enumerate(fields.get("reward int data", [])):
                i, items = 0, []
                while i < len(block):
                    width = 5 if block[i+1:i+2] == ["[job]"] else 2
                    row = block[i:i+width]
                    if len(row) != width or any(type(v) is not int for v in (row[:1]+row[2:] if width == 5 else row)):
                        break
                    if row[0] > 0 and row[-1] > 0:
                        items.append(("reward int data", "item", row[0], [group, *row[1:]]))
                    i += width
                else:
                    yield from items
        for group, row in rows(fields.get("monster reward item", []), 7):
            if all(type(v) is int for v in row):
                for target, index in (("monster", 0), ("dungeon", 1), ("item", 3)):
                    yield "monster reward item", target, row[index], [group, *row]
    if kind == "dungeon":
        for group, (role, x, y, code) in rows(fields.get("map specification", []), 4):
            if role in ("map", "boss", "layered") and all(type(v) is int for v in (x, y, code)):
                yield "map specification", "map", code, [group, role, x, y]
        for group, row in enumerate(fields.get("quest connection", [])):
            if len(row) in (2, 3) and row[0] in (0, 1) and all(type(v) is int for v in row):
                yield "quest connection", "quest", row[1], [group, row[0], *row[2:]]


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(info TEXT);
CREATE TABLE IF NOT EXISTS objects(
 kind TEXT,id INTEGER,path TEXT,status TEXT,name TEXT,fields TEXT,hash TEXT,
 PRIMARY KEY(kind,id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS names ON objects(kind,name);
CREATE INDEX IF NOT EXISTS equipment_path ON objects(path) WHERE kind='equipment';
CREATE TABLE IF NOT EXISTS imports(id,tag,path,PRIMARY KEY(id,tag,path)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS edges(kind,id,tag,target,code,detail);
CREATE INDEX IF NOT EXISTS forward ON edges(kind,id);
CREATE INDEX IF NOT EXISTS backward ON edges(target,code);
CREATE TABLE IF NOT EXISTS delta(kind,id,change,PRIMARY KEY(kind,id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS history(generation INTEGER PRIMARY KEY,info TEXT);
"""


def metadata(db):
    row = db.execute("SELECT info FROM meta").fetchone()
    return json.loads(row[0]) if row else {}


@contextmanager
def connect(path, version, build, *, write=False):
    target = scope(version, build)
    uri = Path(path).resolve().as_uri() + ("?mode=rwc" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
        db.execute("PRAGMA temp_store=MEMORY")
        if write:
            db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        info = metadata(db)
        if (not info and not write) or (info and info["scope"] != target):
            raise ValueError("Missing index or incorrect PVF scope")
        yield db


def replace(db, source, lines):
    """In one transaction update only changed records. EOF without the reader footer is fatal."""
    previous = metadata(db)
    if previous and source["scope"] != previous["scope"]:
        raise ValueError("Source scope mismatch")
    version = source["scope"]["version"]
    counts, missing = Counter(), Counter()
    db.execute("DELETE FROM delta")
    db.execute("CREATE TEMP TABLE seen(kind,id,PRIMARY KEY(kind,id)) WITHOUT ROWID")
    footer = None
    for line in lines:
        record = json.loads(line)
        if footer is not None:
            raise ValueError("Data after PVF footer")
        if len(record) == 2:
            footer = record
            continue
        kind, code, path, status, raw = record
        if (kind not in KINDS or type(code) is not int or not isinstance(path, str) or not path
                or status not in ("missing", "listed" if kind in KINDS[4:] else "parsed")
                or not isinstance(raw, dict) or status != "parsed" and raw):
            raise ValueError("Invalid PVF object")
        counts[kind] += 1
        if status == "missing":
            missing[kind] += 1
        fields = {}
        for tag, groups in raw.items():
            key = tag[1:-1]
            if (tag != f"[{key}]" or key not in FIELDS or not isinstance(groups, list)
                    or any(not isinstance(row, list) or any(type(v) not in (str, int, type(None))
                                                            for v in row) for row in groups)):
                raise ValueError("Unexpected attribute")
            fields[key] = groups
        name = next((v for block in fields.get("name", []) for v in block if isinstance(v, str)), None)
        signature = digest([path, status, fields])
        db.execute("INSERT INTO seen VALUES(?,?)", (kind, code))
        old = db.execute("SELECT hash FROM objects WHERE kind=? AND id=?", (kind, code)).fetchone()
        if old == (signature,) and (previous.get("format") == FORMAT or kind not in ("quest", "dungeon")):
            continue
        if old != (signature,):
            db.execute("INSERT INTO delta VALUES(?,?,?)", (kind, code, "changed" if old else "added"))
        elif previous.get("format") != FORMAT:
            db.execute("INSERT INTO delta VALUES(?,?,?)", (kind, code, "reprojected"))
        db.execute("INSERT OR REPLACE INTO objects VALUES(?,?,?,?,?,?,?)",
                   (kind, code, path, status, name, encode(fields), signature))
        if old:
            db.execute("DELETE FROM edges WHERE kind=? AND id=?", (kind, code))
        if kind == "equipment":
            if old:
                db.execute("DELETE FROM imports WHERE id=?", (code,))
            for tag in ("import script", "import ability script"):
                for row in fields.get(tag, []):
                    if row and isinstance(row[-1], str) and row[-1]:
                        ref = row[-1].lower().replace("\\", "/").strip("/")
                        if not ref.startswith(("equipment/", "contents/", "live/")):
                            ref = "equipment/"+ref
                        db.execute("INSERT OR IGNORE INTO imports VALUES(?,?,?)", (code, tag, ref))
        if kind in ("quest", "dungeon"):
            db.executemany("INSERT INTO edges VALUES(?,?,?,?,?,?)", (
                (kind, code, tag, target, linked, encode(detail))
                for tag, target, linked, detail in links(kind, fields) if linked > 0))
    if footer != [version, counts] or set(counts) != set(KINDS) or any(missing[k] == counts[k] for k in KINDS):
        raise ValueError("Incomplete PVF projection or wrong version")
    db.execute("INSERT INTO delta SELECT kind,id,'removed' FROM objects WHERE (kind,id) NOT IN seen")
    db.execute("DROP TABLE seen")
    db.execute("DELETE FROM objects WHERE (kind,id) IN (SELECT kind,id FROM delta WHERE change='removed')")
    db.execute("DELETE FROM edges WHERE (kind,id) IN (SELECT kind,id FROM delta WHERE change='removed')")
    # Resolve imports only after the full directory is available. Never pick between aliases.
    if db.execute("SELECT 1 FROM delta WHERE kind='equipment' LIMIT 1").fetchone():
        db.execute("DELETE FROM imports WHERE id IN (SELECT id FROM delta WHERE kind='equipment' AND change='removed')")
        db.execute("DELETE FROM edges WHERE kind='equipment'")
        db.execute("""INSERT INTO edges
            SELECT 'equipment',i.id,i.tag,'equipment',CASE WHEN count(o.id)=1 THEN min(o.id) END,
                   json_array(i.path,count(o.id))
            FROM imports i LEFT JOIN objects o ON o.kind='equipment' AND o.path=i.path AND o.status='parsed'
            GROUP BY i.id,i.tag,i.path""")
    changes = dict(db.execute("SELECT change,count(*) FROM delta GROUP BY change"))
    info = dict(source, generation=previous.get("generation", 0)+1, counts=dict(counts), missing=dict(missing),
                changes=changes, edges=db.execute("SELECT count(*) FROM edges").fetchone()[0])
    db.execute("DELETE FROM meta")
    db.execute("INSERT INTO meta VALUES(?)", (encode(info),))
    db.execute("INSERT INTO history VALUES(?,?)", (info["generation"], encode(info)))
    return info


def sync(path, *, version, build, archive, reader, reader_sha256):
    """The native reader belongs to trusted local configuration, never to an imported article."""
    target = scope(version, build)
    archive, reader = Path(archive).resolve(strict=True), Path(reader).resolve(strict=True)
    expected = "pvf-s9a5.exe"
    if reader.name != expected or fingerprint(reader) != reader_sha256:
        raise ValueError("Reader does not match trusted local configuration")
    files = [reader]
    source = dict(scope=target, format=FORMAT, archive_sha256=fingerprint(archive),
                  reader=digest([fingerprint(p) for p in files]), fields=digest(sorted(FIELDS)))
    with connect(path, version, build, write=True) as db:
        previous = metadata(db)
        if all(previous.get(k) == value for k, value in source.items()):
            return dict(previous, reused=True)
        cmd = [str(reader)]
        cmd += [str(archive), "|".join(f"[{tag}]" for tag in sorted(FIELDS))]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL) as process:
            try:
                info = replace(db, source, process.stdout)
            except BaseException:
                process.kill()
                raise
            if process.wait() or fingerprint(archive) != source["archive_sha256"]:
                raise ValueError("PVF reader failed or source changed while reading")
        return dict(info, reused=False)


def related(db, kind, code, *, reverse=False, limit=50):
    if reverse:
        rows = db.execute("""SELECT tag,kind,id,detail FROM edges WHERE code=? AND target IN (?,?)
            ORDER BY tag,kind,id,detail LIMIT ?""", (code, kind, "item" if kind in KINDS[:2] else kind, limit))
    else:
        rows = db.execute("""SELECT tag,target,code,detail FROM edges WHERE kind=? AND id=?
            ORDER BY tag,target,code,detail LIMIT ?""", (kind, code, limit))
    for tag, target, linked, detail in rows:
        if linked is None:
            info = json.loads(detail)
            yield dict(tag=tag, kind=target, id=None, detail=info,
                       resolution="ambiguous" if info[-1] else "unlisted")
            continue
        kinds = KINDS[:2] if target == "item" else (target, target)
        matches = db.execute("SELECT kind,hash FROM objects WHERE kind IN (?,?) AND id=? AND status!='missing'",
                             (*kinds, linked)).fetchall()
        yield dict(tag=tag, kind=matches[0][0] if len(matches) == 1 else target, id=linked,
                   detail=json.loads(detail), resolution=("missing", "resolved", "ambiguous")[len(matches)])


def label_status(label):
    if not label:
        return "unknown"
    if re.search(r"<\d+::|^name_", label, re.I):
        return "reference"
    return "literal"


def query(db, kind, *, code=None, name=None, attribute=None, value=None, reverse=False, limit=10):
    if kind not in KINDS or not 1 <= limit <= 100 or code is not None and type(code) is not int:
        raise ValueError("Invalid object selector")
    sql, args = "SELECT id,path,status,name,fields,hash FROM objects WHERE kind=?", [kind]
    if code is not None:
        sql += " AND id=?"
        args.append(code)
    if name:
        sql += " AND instr(name,?)>0"
        args.append(name)
    if attribute is not None:
        if attribute not in FIELDS or value is not None and type(value) not in (str, int):
            raise ValueError("Invalid attribute filter")
        sql += " AND EXISTS (SELECT 1 FROM json_tree(fields,?) WHERE type IN ('text','integer')"
        args.append('$."' + attribute + '"')
        if value is not None:
            sql += " AND atom=?"
            args.append(value)
        sql += ")"
    elif value is not None:
        raise ValueError("Specify attribute")
    result = []
    for ident, path, status, label, fields, signature in db.execute(sql+" ORDER BY id LIMIT ?", [*args, limit]):
        row = dict(kind=kind, id=ident, name=label, path=path, status=status, hash=signature)
        row["name_status"] = label_status(label)
        if code is not None:
            refs = list(related(db, kind, ident, reverse=reverse, limit=101))
            row.update(attributes=json.loads(fields), links=refs[:100], truncated=len(refs) > 100)
        result.append(row)
    return dict(source=metadata(db), grade="inspected", reverse=reverse, objects=result)
