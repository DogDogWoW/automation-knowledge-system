"""Build, preview or check the four packaged knowledge snapshots."""
import argparse
import json
from pathlib import Path

from package_builder import ROOT, assemble, reference

VERSIONS = ("S9A5",)


def source_file(path):
    data = (ROOT / path).read_bytes()
    return json.loads(data), reference("file", path, data)


def source(stem):
    return source_file(f"docs/dnf/{stem}.json")


def unit(key, title, summary, details, ref, versions, related=()):
    return {
        "schema_version": "1.0", "id": key, "revision": 1, "type": "guidance", "title": title,
        "scope": dict(domains=["game"], game_ids=["dnf"], game_versions=list(versions)),
        "summary": summary,
        "content": {"format": "structured", "data": details},
        "relations": dict(depends_on=["dnf.domain"], related_to=[f"dnf.shared.{item}" for item in related]),
        "activation": dict(default_projection="summary", projections=["summary", "detailed", "source"],
                           triggers=[key], priority="conditional"),
        "governance": dict(status="verified", confidence="supported", evidence_grade="documented", source_refs=[ref]),
    }


def catalog():
    builds, build_ref = source_file("src/automation_knowledge_system/client_builds.json")
    common, ref = source("common")
    topics, guide = source("topics")
    for name, (title, summary, before, change, verify, exception, related) in common.items():
        details = dict(concept=summary, precondition=before, change=change, verification=verify, exception=exception)
        record = unit(f"dnf.shared.{name}", title, summary, details, ref, VERSIONS, related)
        if name == "dungeon":
            record.update(aliases=["地下城", "地下城通关"], revision=2)
        yield f"shared/domain/{name}", record
    for version in VERSIONS:
        profile, ref = source(version)
        if profile["version"] != version or profile["region"] != "CN" or profile["domains"].keys() != common.keys():
            raise ValueError(f"Invalid version, region or domain set in {ref['path']}")
        title = f"{version} 国服{profile['title']}"
        summary = f"{title}，{profile['level']} 级，项目基准 {profile['baseline']}。仅供查阅。"
        details = {k: profile[k] for k in ("version", "title", "region", "level", "baseline")}
        details["status"] = {name: obj["status"] for name, obj in profile["domains"].items()}
        profile_key = f"dnf.profile.{version.lower()}"
        record = unit(profile_key, title, summary, details, ref, [version])
        if version in topics:
            details["domains"] = profile["domains"]
            record["revision"] = 2
        yield f"{version}/profile", record
        if version not in topics:
            continue
        sources = {s["id"]: s for s in profile["sources"]}
        for name, (entity, method, history, gap) in topics[version].items():
            label, concept, before, change, verify, failure, related = common[name]
            alias, purpose, flow, invariant, boundary = topics["common"][name]
            row = profile["domains"][name]
            data = dict(concept=concept, purpose=purpose, flow=flow, precondition=before, change=change,
                        invariant=invariant, recovery=failure, boundary=boundary, related=related,
                        version_rule=row["summary"], verification=verify + "。" + method, history=history,
                        gap=gap, sources=row["sources"])
            key = f"dnf.topic.{version.lower()}.{name}"
            topic = unit(key, f"{version} {label}验证", row["summary"] + " 待核范围：" + gap, data, ref,
                         [version], related)
            topic["scope"]["client_builds"] = [builds[version]]
            topic["relations"]["depends_on"] = [profile_key, f"dnf.shared.{name}"]
            topic["aliases"] = [alias, entity]
            topic["governance"]["source_refs"].extend([guide, build_ref])
            evidence = [dict(kind="gap", grade="documented", statement=gap, source_id="topics", source_index=1)]
            for source_id in row["sources"]:
                src = sources[source_id]
                kind = ("expectation" if src.get("url") else "validation"
                        if src["grade"] in ("verified", "observed") else "implementation")
                grade = src["grade"] if src["grade"] in ("reference", "inspected") else "documented"
                evidence.append(dict(kind=kind, grade=grade, source_id=source_id,
                                     source_index=len(topic["governance"]["source_refs"]), statement=src["summary"]))
                fields = ("type", "repository", "commit", "path", "content_hash", "url", "description")
                topic["governance"]["source_refs"].append({k: src[k] for k in fields if src.get(k)})
            topic["business"] = dict(domain=name, entities=[entity], evidence=evidence)
            yield f"{version}/topics/{name}", topic

    world, world_ref = source("world")
    for card in world["cards"]:
        version, tag, domain = card["version"], card["tag"], card["domain"]
        versions = list(world["checks"]) if version == "shared" else [version]
        key = f"dnf.world.{version.lower()}.{tag}"
        if any(name not in world["checks"] for name in versions):
            raise ValueError("Unknown game version")
        if any(name not in world["sources"] for name in card["sources"]):
            raise ValueError("Missing world reference")
        details = {k: card[k] for k in ("summary", "flow", "gap", "sources")}
        record = unit(key, "玩家指引 · " + " / ".join(card["entities"][:3]), card["summary"], details,
                      world_ref, versions)
        deps = [f"dnf.shared.{domain}"]
        if version != "shared":
            record["scope"]["client_builds"] = [builds[version]]
            record["governance"]["source_refs"].append(build_ref)
            deps.insert(0, "dnf.profile." + version.lower())
        record["relations"]["depends_on"] = deps
        record["aliases"] = card["entities"]
        record["business"] = dict(domain=domain, entities=card["entities"], evidence=[
            dict(kind="expectation", grade="documented", statement=card["summary"], source_id="world", source_index=0),
            dict(kind="gap", grade="documented", statement=card["gap"], source_id="world", source_index=0),
        ])
        yield f"{version}/world/{tag}", record


def generate():
    for name, record in catalog():
        yield "dnf", "units/" + name + ".yaml", record
    workflows, template = source("workflows")
    for path, record in workflows.items():
        game, name = path.split("/", 1)
        body = record["content"]["path"]
        raw = (ROOT / "packages/games" / game / body).read_bytes()
        record["governance"]["source_refs"] = [reference("package", body, raw), template]
        yield game, name, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail on stale generated files")
    mode.add_argument("--preview", action="store_true", help="validate changes without updating the checkout")
    parser.add_argument("--driver-package", type=Path, help="public upstream Driver export")
    parser.add_argument("--framework-package", type=Path, help="public upstream Framework export")
    args = parser.parse_args()
    assemble(generate(), {"driver": args.driver_package, "framework": args.framework_package},
             check=args.check, preview=args.preview)


if __name__ == "__main__":
    main()
