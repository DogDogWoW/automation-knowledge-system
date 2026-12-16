"""Read-only player progression evidence from a single game build."""
import json

from . import metadata, related


def journey(db, kind, code, *, level=None, completed=(), inventory=None, depth=8):
    if (kind not in ("quest", "dungeon", "equipment", "stackable", "npc", "map", "monster")
            or type(code) is not int or code < 1 or type(depth) is not int or not 1 <= depth <= 16):
        raise ValueError("Invalid journey selector")
    if level is not None and (type(level) is not int or level < 1):
        raise ValueError("Invalid player level")
    if not isinstance(completed, (tuple, list)) or any(type(q) is not int or q <= 0 for q in completed):
        raise ValueError("Invalid quest state")
    if inventory is not None and (not isinstance(inventory, dict) or any(
            not isinstance(k, str) or not k.isascii() or not k.isdigit() or type(v) is not int or v < 0
            for k, v in inventory.items())):
        raise ValueError("Invalid inventory")
    info = metadata(db)
    result = dict(scope=info["scope"], generation=info["generation"], grade="inspected",
                  nodes=[], missing=[], checks=[], auto_publish=False, requires_readback=True)
    seen = set()

    def visit(group, ident, chain):
        key = (group, ident)
        if key in chain:
            result["missing"].append(["cycle", group, ident])
            return
        if key in seen:
            return
        if len(chain) >= depth or len(seen) >= 32:
            result["missing"].append(["limit", group, ident])
            return
        seen.add(key)
        row = db.execute("SELECT status,name,fields,hash FROM objects WHERE kind=? AND id=?", key).fetchone()
        if not row or row[0] == "missing":
            result["missing"].append(["unlisted", group, ident])
            return
        fields = json.loads(row[2])
        # Keep prerequisites and costs ahead of large reward or monster lists.
        links = sorted(related(db, group, ident, limit=-1),
                       key=lambda edge: edge["tag"] not in ("pre required quest", "npc index",
                                                            "complete npc index", "int data"))
        if len(links) > 64:
            result["missing"].append(["truncated", group, ident])
        links = links[:64]
        node = dict(kind=group, id=ident, name=row[1], hash=row[3], status=row[0], links=links)
        for edge in links:
            if edge["resolution"] != "resolved":
                result["missing"].append([edge["resolution"], edge["kind"], edge["id"]])
            elif (edge["tag"] == "pre required quest" and ident not in completed
                  and edge["id"] not in completed):
                visit("quest", edge["id"], chain + (key,))
        result["nodes"].append(node)
        if row[0] != "parsed":
            result["missing"].append(["directory_only", group, ident])
        if group == "quest" and ident in completed:
            return
        bounds = fields.get("level" if group == "quest" else "minimum required level", [])
        if group in ("quest", "dungeon"):
            if len(bounds) == 1 and len(bounds[0]) in (1, 2) and all(type(v) is int for v in bounds[0]):
                lo, *hi = bounds[0]
                node["level"] = bounds[0]
                if level is None or level < lo or (hi and hi[0] > 0 and level > hi[0]):
                    result["checks"].append(dict(action="check_level", id=ident, required=bounds[0], actual=level))
            else:
                result["missing"].append(["level", group, ident])
        if group == "quest":
            required = {}
            ambiguous = set()
            for edge in links:
                if edge["tag"] == "int data" and edge["resolution"] == "resolved":
                    item = str(edge["id"])
                    if item in required or item in ambiguous or edge["detail"][0] != 0:
                        result["missing"].append(["ambiguous_cost", group, ident])
                        ambiguous.add(item)
                        required.pop(item, None)
                        continue
                    required[item] = edge["detail"][1]
            for item, count in required.items():
                owned = inventory.get(item) if inventory is not None else None
                if owned is None or owned < count:
                    result["checks"].append(dict(action="check_item" if owned is None else "collect",
                                                 quest=ident, item=int(item), amount=None if owned is None else count-owned))
            result["checks"].append(dict(action="check_quest", id=ident,
                                         npcs=[e["id"] for e in links if e["tag"] == "npc index"
                                               and e["resolution"] == "resolved"]))
        elif group == "dungeon":
            result["checks"].append(dict(action="check_entrance", id=ident,
                                         conditions={tag: fields[tag] for tag in (
                                             "enter item", "minimum enter fatigue", "fame info", "need item",
                                             "enter condition", "enter limit anti evil") if tag in fields}))

    visit(kind, code, ())
    result["reverse"] = list(related(db, kind, code, reverse=True, limit=33))
    if len(result["reverse"]) > 32:
        result["reverse"].pop()
        result["missing"].append(["reverse_truncated", kind, code])
    return result
