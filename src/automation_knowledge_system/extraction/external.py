"""Untrusted model topics. Preserve headings and locations; never fetch embedded URLs."""
import re
from urllib.parse import urlsplit

DOMAINS = {"场景": "scene", "游戏基础": "overview", "NPC": "npc", "物品": "item", "背包": "inventory", "装备": "equipment", "任务": "quest",
           "地下城": "dungeon", "副本": "dungeon"}
TOPIC = re.compile(r"^(S9A5)\s+(" + "|".join(DOMAINS) + r")(?:[｜|：:\s]|$)")


def annotations(item, body):
    line = body.splitlines()[item["line"]-1]
    citations = []
    for url in re.findall(r"https?://[^\s）)；，。]+", body):
        try:
            parts = urlsplit(url)
            if not parts.hostname or parts.username or parts.password or re.search(
                    r"(?i)token|secret|password|sk-|[a-f0-9]{32,}", url):
                continue
            citations.append(parts._replace(fragment="", query="").geturl())
        except ValueError:
            continue
    item["citations"] = list(dict.fromkeys(citations))[:12]
    item["cited_numbers"] = sorted(set(re.findall(r"\[(\d{1,3})\]", line)))
    item["category"] = "claim"
    if "检查点" in line or "验证建议" in line:
        item["category"] = "test_idea"
    elif re.search("未找到|未确认|尚未|未知|未见|无明文|无证据", line):
        item["category"] = "gap"
    elif "与另两版" in line:
        item["category"] = "comparison"
    if not item["cited_numbers"] and item["category"] == "claim":
        item["issues"].append("no_line_reference")


def dossier(candidates, source_ids):
    records = []
    for item in candidates:
        for ref in item["references"]:
            if ref["source"] not in source_ids:
                continue
            records.append(dict(source=ref["source"], line=ref["line"], version=item["version"], build=item["build"],
                                domain=item["domain"], heading=item["heading"], category=ref.get("category", "claim"),
                                statement=item["statement"], fingerprint=item["fingerprint"], issues=item["issues"],
                                citations=ref.get("citations", []), cited_numbers=ref.get("cited_numbers", []),
                                status="candidate", grade="reference"))
    return sorted(records, key=lambda r: (r["source"], r["line"]))
