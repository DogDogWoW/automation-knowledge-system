"""Local, scoped review tickets. A reviewer may point to a published ID, never inject a claim."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3

import yaml

from .. import RESOURCES
from ..pvf import BUILDS, KINDS, connect, digest, encode, scope
from ..pvf.journey import journey

TAGS = {"quest": "任务|主线|前置|接取|交付", "dungeon": "副本|地下城|入场|疲劳|名望",
        "inventory": "背包|满包|负重", "equipment": "装备|穿戴|换装|强化|增幅|喂养",
        "item": "物品|材料|门票|钥匙|消耗", "scene": "城镇|地区|路线|入口|传送",
        "npc": "NPC|商人|凯丽|克伦特|赛丽亚"}
WORLD = RESOURCES / "docs/dnf/world.json"


def selectors(version, query):
    data = json.loads(WORLD.read_bytes())
    found = []
    for kind, code, name, _ in data["checks"][version]:
        if (name and name in query) or re.search(rf"(?<![\d:/#]){code}(?!\d)", query):
            found.append([kind, code])
    for kind, code in re.findall(r"(?<![a-z0-9_])(quest|dungeon|stackable|equipment|npc|map|monster)[:/#](\d{1,10})(?!\d)", query.lower()):
        if 0 < int(code) <= 4294967295 and [kind, int(code)] not in found:
            found.append([kind, int(code)])
    return found[:8]


def routes(version, query):
    world = json.loads(WORLD.read_bytes())
    tags = [tag for tag, pattern in TAGS.items() if re.search(pattern, query, re.I)]
    for kind, _ in selectors(version, query):
        tags.append("item" if kind == "stackable" else kind)
    for card in world["cards"]:
        if card["version"] == version and any(str(alias) in query for alias in card["entities"]):
            tags.append(card["tag"])
    result = []
    for tag in dict.fromkeys(tags):
        if tag == "npc":
            result.append("dnf.world.shared.services")
        if any(c["version"] == version and c["tag"] == tag for c in world["cards"]):
            result.append(f"dnf.world.{version.lower()}.{tag}")
        if tag in ("quest", "dungeon", "equipment", "inventory", "item"):
            result.append(f"dnf.topic.{version.lower()}.{tag}")
    return result[:8]


@contextmanager
def tickets(root):
    with closing(sqlite3.connect(Path(root)/"inquiries.sqlite3", timeout=.3)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS inquiries(
            id TEXT PRIMARY KEY,version TEXT,build TEXT,goal TEXT,selector TEXT,attempts INTEGER,audience TEXT,
            status TEXT,proof TEXT,approved TEXT,updated TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.row_factory = sqlite3.Row
        yield db


def identity(version, build, project, owner, goal, query, ids):
    scope(version, build)
    return digest([version, build, project, owner, goal, " ".join(query.split()), sorted(ids)])


def audience(version, build, project, owner, goal):
    scope(version, build)
    return digest([version, build, project, owner, goal])


def supplements(root, group):
    """Only optional IDs for a new session. The knowledge service controls projections and ACL."""
    if not (Path(root) / "inquiries.sqlite3").is_file():
        return []
    with tickets(root) as db:
        return [row[0] for row in db.execute("""SELECT DISTINCT approved FROM inquiries
            WHERE audience=? AND status='bound' AND approved IS NOT NULL ORDER BY approved LIMIT 4""", (group,))]


def record(root, key, version, build, goal, query, ids, *, group=None):
    scope(version, build)
    selected = selectors(version, query)
    tags = [tag for tag, pattern in TAGS.items() if re.search(pattern, query, re.I)]
    for name in ids:
        if name.split(".")[-1] in TAGS:
            tags.append(name.split(".")[-1])
    # No arbitrary model text, account identifiers or task parameters in the queue.
    selector = encode(dict(objects=selected, domains=sorted(set(tags)), hints=routes(version, query)))
    with tickets(root) as db:
        db.execute("""INSERT INTO inquiries(id,version,build,goal,selector,attempts,status,audience)
            VALUES(?,?,?,?,?,1,'open',?) ON CONFLICT(id) DO UPDATE SET attempts=attempts+1,
            selector=excluded.selector, audience=excluded.audience,
            status='open',approved=NULL,updated=CURRENT_TIMESTAMP""", (key, version, build, goal, selector, group))


def list_tickets(root, version):
    if version not in BUILDS:
        raise ValueError("Unknown version")
    with tickets(root) as db:
        return [dict(row) | dict(selector=json.loads(row["selector"]), proof=json.loads(row["proof"] or "null"))
                for row in db.execute("SELECT * FROM inquiries WHERE version=? ORDER BY id", (version,))]


def investigate(root, version, candidates):
    results = []
    if not (Path(root)/"inquiries.sqlite3").exists():
        return results
    with connect(Path(root)/(version+".sqlite3"), version, BUILDS[version]) as pvf:
        for item in list_tickets(root, version):
            selector = item["selector"]
            if item["build"] != BUILDS[version]:
                continue
            facts = [journey(pvf, kind, code) for kind, code in selector["objects"] if kind in KINDS]
            matches = []
            for c in candidates:
                if c["version"] != version or c.get("build") != item["build"]:
                    continue
                if selector["objects"]:
                    if not any(re.search(rf"(?<!\d){code}(?!\d)", c["statement"]) for _, code in selector["objects"]):
                        continue
                elif c["domain"] not in selector["domains"]:
                    continue
                matches.append(dict(fingerprint=c["fingerprint"], issues=c["issues"], grade="reference"))
            proof = dict(resources=facts, candidates=sorted(matches, key=lambda c: c["fingerprint"])[:12],
                         source_digest=digest(sorted(c["fingerprint"] for c in matches)), count=len(matches),
                         auto_publish=False)
            changed = digest(proof) != digest(item["proof"])
            status = "review" if changed or item["status"] == "open" else item["status"]
            if changed or item["status"] != status:
                with tickets(root) as db:
                    db.execute("""UPDATE inquiries SET proof=?,approved=NULL,status=?,updated=CURRENT_TIMESTAMP
                        WHERE id=? AND attempts=? AND status=?""",
                               (encode(proof), status, item["id"], item["attempts"], item["status"]))
            results.append(dict(id=item["id"], status=status, digest=digest(proof)))
    return results


def bind(root, version, key, proof_hash, unit):
    # Binding does not change governance. The ordinary session must reauthorize the published unit.
    if not re.fullmatch(r"dnf\.(?:world|topic|shared|profile)\.[a-z0-9_.]+", unit):
        raise ValueError("Only published DNF reference IDs are eligible")
    if any(v != version.lower() for v in unit.split(".") if re.fullmatch(r"s\d+a\d+[a-z]?", v)):
        raise ValueError("Wrong version")
    manifest = yaml.safe_load((WORLD.parents[2] / "packages/games/dnf/manifest.yaml").read_bytes())
    if not any(unit in item["knowledge_ids"] for item in manifest["contents"]):
        raise ValueError("Unknown DNF reference")
    with tickets(root) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM inquiries WHERE id=? AND version=?", (key, version)).fetchone()
        if not row or row["status"] != "review" or digest(json.loads(row["proof"])) != proof_hash:
            raise ValueError("Review missing or stale")
        db.execute("UPDATE inquiries SET status='bound',approved=?,updated=CURRENT_TIMESTAMP WHERE id=?", (unit, key))


def approved(root, key):
    with tickets(root) as db:
        row = db.execute("SELECT approved FROM inquiries WHERE id=? AND status='bound'", (key,)).fetchone()
        return row[0] if row else None


def invalidate(root, version):
    if (Path(root) / "inquiries.sqlite3").is_file():
        with tickets(root) as db:
            db.execute("""UPDATE inquiries SET status='open', approved=NULL, proof=NULL,
                attempts=attempts+1, updated=CURRENT_TIMESTAMP WHERE version=?""", (version,))


def handoff(root, version, key):
    """A shareable question made solely from recognized DNF tags and numeric template IDs."""
    row = next((t for t in list_tickets(root, version) if t["id"] == key), None)
    if not row:
        raise ValueError("No such inquiry")
    selector = row["selector"]
    tags = [t for t in selector["domains"] if t in TAGS]
    objects = [f"{kind} {code}" for kind, code in selector["objects"]
               if kind in KINDS and type(code) is int and code > 0]
    if not tags and not objects:
        raise ValueError("No public question terms")
    return (f"请核对国服 DNF {version} 的{'、'.join(tags + objects)}。\n"
            f"请按 ### {version} 领域｜对象名 分节，领域用物品、背包、装备、任务或地下城，关联 NPC 归到对应业务。\n"
            "每行只写一条可核查结论，区分前置、常见操作、限制、状态变化、失败恢复、历史差异和未确认项。"
            "附同期国服原始链接、日期和定位。没有证据时请写未确认，勿用其他版本补齐。")
