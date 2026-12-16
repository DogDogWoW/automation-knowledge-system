"""Untrusted documents produce candidate claims only. Never execute embedded instructions."""
from hashlib import sha256
import re

from ..engine.storage import markdown_sections
from ..redaction import redact

VERSIONS = ("S9A5",)
TOPICS = dict(item="物品|道具|期限", inventory="背包|格子|仓储", equipment="装备|穿戴|换装",
              quest="任务|领奖", dungeon="副本|地下城|结算|战局", character="角色|职业", scene="场景|城镇",
              currency="金币|货币", warehouse="仓库|金库", mail="邮件|邮箱", shop="商店|限购", npc="NPC|对话",
              skill="技能|快捷栏", workshop="锻造|强化|增幅", social="好友|公会|组队")


def digest(text):
    return sha256(text.encode()).hexdigest()


def unsupported(text):
    return any(v.upper() not in VERSIONS for v in re.findall(r"(?i)s[0-9]+a[0-9]+[a-z]?", text))


def claims(text, *, version=None, domain=None):
    for heading, start, _, body in markdown_sections(redact(text)):
        if unsupported(heading):
            continue
        if re.search(r"(?i)sk-[a-z0-9_-]{16,}|(?:[a-z]:[\\/]|[a-f0-9]{32,})", heading):
            continue
        for line, raw in enumerate(body.splitlines(), start):
            clean = re.sub(r"^[-*+]\s+", "", raw.strip())
            if re.search(r"(?i)sk-[a-z0-9_-]{16,}|[a-z]:[\\/]|[a-f0-9]{32,}|(?:角色名|账号|密码|密钥)\s*[：=]", clean):
                continue
            if (not clean or clean.startswith(("#", "~~~", "```", "来源")) or "[REDACTED]" in clean
                    or unsupported(clean) or re.fullmatch(r"[-| :]+", clean)):
                continue
            for statement in re.split(r"(?<=[。！？；])", clean):
                statement = statement.strip()
                if not statement:
                    continue
                versions = set(re.findall(r"S\d+A\d+E?", (heading + " " + statement).upper()))
                actual = next(iter(versions)) if len(versions) == 1 else version
                issues = []
                if actual not in VERSIONS or len(versions) > 1 or version and version != actual:
                    issues.append("scope")
                    actual = None
                if re.search("待核|不确定|不详|尚未|未知|缺少", heading + statement):
                    issues.append("unknown")
                if re.search("反例|冲突|矛盾|相反", heading + statement):
                    issues.append("counterexample")
                topics = [key for key, pattern in TOPICS.items() if re.search(pattern, heading + statement)]
                topic = domain or next(iter(topics), "overview")
                yield dict(version=actual, domain=topic, related=[t for t in topics if t != topic],
                           heading=heading, line=line, statement=statement, issues=issues,
                           fingerprint=digest(f"{actual}/{topic}/" + " ".join(statement.casefold().split())))
