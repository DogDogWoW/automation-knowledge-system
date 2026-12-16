"""Directed offline checks. No executors, SQL, paths or approvals come from a claim."""
from collections import Counter
import json
import re

from . import FIELDS, KINDS, digest, encode, label_status, metadata, related
from .. import corrections


# Reviewed topic revisions, independent of releases of unrelated knowledge.
TOPIC_REVISIONS = {"S9A5": {"item": 2, "inventory": 2, "equipment": 2, "quest": 2, "dungeon": 2}}


def baseline(version):
    # Offline fixture expectations, independent of live game state.
    for domain, kind, code, tag, expected in (
        ("item", "stackable", 1, "stackable type", [["[etc]", 0]]),
        ("inventory", "stackable", 10000158, "stack limit", [[1]]),
        ("equipment", "equipment", 10000, "equipment type", [["[coat]", 14]]),
        ("equipment", "equipment", 10000, "usable job", [["[all]"]]),
        ("quest", "quest", 3170, "level", [[16, 10000]]),
        ("quest", "quest", 3170, "npc index", [[1250]]),
        ("quest", "quest", 3170, "pre required quest", {"kind": "quest", "id": 3169}),
        ("dungeon", "dungeon", 3, "basis level", [[3]]),
        ("dungeon", "dungeon", 3, "map specification", {"kind": "map", "id": 58548}),
    ):
        yield dict(id=f"{kind}/{code}/{tag}", domain=domain, kind=kind, code=code, tag=tag,
                   expected=expected, op="link" if isinstance(expected, dict) else "equals",
                   knowledge_id=f"dnf.topic.{version.lower()}.{domain}", revision=TOPIC_REVISIONS[version][domain],
                   origin="game.dnf")


def candidate_rules(candidates, target):
    for item in candidates:
        if item.get("version") != target["version"] or not re.match(r"^PVF [a-z]+ [0-9]+ ", item["statement"]):
            continue
        rule = dict(id="candidate/"+digest([item["fingerprint"], item.get("build")]), origin="candidate", domain=item["domain"],
                    issues=list(item["issues"]), references=item["references"])
        match = re.fullmatch(r"PVF ([a-z]+) ([0-9]{1,10}) \[([a-z ]+)\]\s*=\s*(.{1,512})", item["statement"])
        if item.get("build") != target["build"]:
            rule["issues"].append("build")
        if match and match[1] in KINDS[:4] and match[3] in FIELDS:
            try:
                value = json.loads(match[4])
                if type(value) in (int, str):
                    value = [[value]]
                if (not isinstance(value, list) or not value or
                        any(not isinstance(b, list) or not b or any(type(v) not in (int, str) for v in b)
                            for b in value)):
                    raise ValueError
                rule.update(kind=match[1], code=int(match[2]), tag=match[3], expected=value, op="equals")
            except ValueError:
                rule["issues"].append("syntax")
        else:
            rule["issues"].append("syntax")
        yield rule


def comparisons(plans, target, cursors):
    """Only an operator's scoped comparison plan can bind free text to a PVF selector."""
    for plan in plans:
        for row in plan["checks"]:
            version, line, kind, code, tag, expected = row
            if version != target["version"]:
                continue
            if kind not in KINDS[:4] or tag not in FIELDS or type(code) is not int or type(line) is not int:
                raise ValueError("Invalid comparison selector")
            issues = []
            if cursors.get(plan["source"], {}).get("sha256") != plan["sha256"]:
                issues.append("changed_source")
            domain = "item" if kind == "stackable" else kind
            yield dict(id="comparison/"+digest([plan["source"], row]), origin="external", domain=domain,
                       kind=kind, code=code, op="equals", tag=tag, expected=expected, issues=issues,
                       source=plan["source"], line=line, sha256=plan["sha256"])


def observation(db, rule):
    if rule.get("issues"):
        return dict(blocked="source_review")
    kind, code, tag = (rule[k] for k in ("kind", "code", "tag"))
    row = db.execute("SELECT path,status,hash,fields FROM objects WHERE kind=? AND id=?", (kind, code)).fetchone()
    if not row or row[1] != "parsed":
        return dict(blocked="missing_object")
    path, _, signature, raw = row
    result = dict(path=path, object_hash=signature)
    blocks = json.loads(raw).get(tag)
    if not blocks or any(not block or None in block for block in blocks):
        return dict(result, blocked="missing_or_unsupported_field")
    if tag == "name" and any(not isinstance(x, str) or label_status(x) != "literal" for b in blocks for x in b):
        return dict(result, blocked="unresolved_label")
    if rule["op"] == "equals":
        return dict(result, actual=blocks)
    if rule["op"] != "link":
        raise ValueError("Unsupported validator")
    target = rule["expected"]
    match = next((edge for edge in related(db, kind, code, limit=-1)
                  if edge["tag"] == tag and edge["kind"] == target["kind"] and edge["id"] == target["id"]), None)
    if not match:
        return dict(result, actual=None)
    if match["resolution"] != "resolved":
        return dict(result, blocked=match["resolution"])
    signature, = db.execute("SELECT hash FROM objects WHERE kind=? AND id=?",
                            (target["kind"], target["id"])).fetchone()
    return dict(result, actual=target, target_hash=signature, detail=match["detail"])


def recheck(db, candidates=(), *, force=False, topics=None, probes=()):
    """Store history by rule and inputs. Retire old results even when a candidate disappears."""
    info = metadata(db)
    scope = info["scope"]
    version = scope["version"]
    held = corrections.history(game_version=version, build=scope["build"], pending=True)
    subjects = ["dnf.domain", "dnf.verification.strategy", f"dnf.profile.{version.lower()}"]
    for domain in ("inventory", "equipment", "item", "quest", "dungeon"):
        subjects.extend([f"dnf.topic.{version.lower()}.{domain}", f"dnf.shared.{domain}"])
    blocked = corrections.blocked_ids([dict(knowledge_id=k) for k in subjects],
                                      game_version=version, build=scope["build"])
    db.execute("CREATE TABLE IF NOT EXISTS checks(id PRIMARY KEY,generation,signature,result)")
    db.execute("CREATE TABLE IF NOT EXISTS attempts(id,generation,signature,result,stamp DEFAULT CURRENT_TIMESTAMP)")
    previous = {key: (signature, json.loads(result)) for key, signature, result in
                db.execute("SELECT id,signature,result FROM checks")}
    results, rerun, compared = [], 0, 0
    db.execute("DELETE FROM checks")
    for rule in (*baseline(version), *candidate_rules(candidates, scope), *probes):
        key, domain = rule["id"], rule["domain"]
        deps = {"dnf.domain", "dnf.verification.strategy", f"dnf.profile.{version.lower()}",
                f"dnf.shared.{domain}", f"dnf.topic.{version.lower()}.{domain}"}
        evidence = observation(db, rule)
        if topics and rule["origin"] == "game.dnf":
            topic = topics[domain]
            if (rule["knowledge_id"], rule["revision"], rule["origin"]) != (
                    topic["id"], topic["revision"], topic["package"].partition("@")[0]):
                evidence = dict(blocked="topic_changed")
        if deps & blocked:
            evidence = dict(blocked="correction_pending", affected=sorted(deps & blocked))
        signature = digest([1, scope, info["format"], info["reader"], (topics or {}).get(domain), rule, evidence])
        if not force and key in previous and previous[key][0] == signature:
            result = previous[key][1]
        else:
            status = ("review" if "blocked" in evidence else
                      "matched" if evidence["actual"] == rule["expected"] else "counterexample")
            result = dict(rule=rule, evidence=evidence, status=status, grade="inspected", auto_publish=False)
            db.execute("INSERT INTO attempts(id,generation,signature,result) VALUES(?,?,?,?)",
                       (key, info["generation"], signature, encode(result)))
            if rule["origin"] == "external":
                compared += 1
            else:
                rerun += 1
        db.execute("INSERT INTO checks VALUES(?,?,?,?)", (key, info["generation"], signature, encode(result)))
        results.append(result)
    external = [r for r in results if r["rule"]["origin"] == "external"]
    registered = [r for r in results if r["rule"]["origin"] != "external"]
    return dict(checked=len(registered), rerun=rerun, counts=dict(Counter(r["status"] for r in registered)),
                compared=compared, comparisons=dict(Counter(r["status"] for r in external)),
                results=results, pending=[dict(knowledge_id=r["knowledge_id"], correction_id=r["correction_id"],
                action="independent_receipt") for r in held])
