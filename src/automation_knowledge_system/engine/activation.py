"""Build deterministic, dependency-ordered activation plans."""
from __future__ import annotations

import json
import re

from .retrieval import eligible, item_identity, rank


def projections(unit, override=None):
    activation = unit["activation"]
    requested = activation["default_projection"]
    parts = [unit["body"]]
    if "data" in unit["content"]:
        parts.append(json.dumps(unit["content"]["data"], ensure_ascii=False))
    rule = json.dumps(unit["rule"], ensure_ascii=False) if "rule" in unit else ""
    if rule:
        parts.append(rule)
    if unit.get("rules"):
        parts.append(json.dumps(unit["rules"], ensure_ascii=False))
    body = "\n".join(filter(None, parts)) or unit["summary"]
    named = {"summary": unit["summary"], "source": body, "operational": body, "detailed": body}
    for name, value in unit["content"].get("projections", {}).items():
        content = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        named[name] = "\n".join(filter(None, (content, rule))) if name != "summary" else content
    for name, content in unit.get("projection_text", {}).items():
        if content is None:
            named.pop(name, None)
        else:
            named[name] = "\n".join(filter(None, (content, rule))) if name != "summary" else content
    # Keep the original source for inspection. Checkout line endings must not split model prefixes.
    if unit["content"].get("format") == "markdown":
        for name in ("summary", "operational", "detailed"):
            if name in named:
                named[name] = named[name].replace("\r\n", "\n")
    keep_rule = rule or (json.dumps(unit["rules"], ensure_ascii=False) if unit.get("rules") else "")
    if keep_rule and "summary" in named:
        named["summary"] = f"{named['summary']}\n{keep_rule}"
    if (override in named and (override in activation["projections"] or override in unit["content"].get("projections", {}))
            and (override != "summary" or keep_rule or unit["type"] not in {"constraint", "rule", "safety", "safety_rule"})):
        content = named[override]
        return [(override, content, estimate(content))]
    default = next(((name, named[name]) for name in (requested, "operational", "detailed", "source", "summary")
                    if name in named), ("source", body))
    ordered = [default]
    # Only guidance can fall back to a summary when the full projection exceeds budget.
    if default[0] != "summary" and "summary" in named and not rule and not unit.get("rules") and unit["type"] not in {
        "constraint", "rule", "safety", "safety_rule",
    }:
        ordered.append(("summary", named["summary"]))
    return [(projection, content, estimate(content)) for projection, content in ordered]


def estimate(content: str) -> int:
    cjk = len(re.findall(r"[\u3400-\u9fff]", content))
    return max(1, cjk + (len(content) - cjk + 3) // 4)


def build_plan(db, generation, units, request, metrics, hidden=()):
    scope = request["scope"]
    budget = request["token_budget"]
    excluded = set(request.get("excluded_ids", []))
    wanted = dict.fromkeys(request.get("mandatory_ids", []), "required_knowledge")
    overrides = request.get("projection_overrides", {})
    candidates = {key: unit for key, unit in units.items() if eligible(unit, scope)}
    skills = set(request.get("skill_ids", []))
    matched = {key: sorted(skills.intersection(unit["activation"].get("triggers", [])))
               for key, unit in candidates.items()}
    accepted = {}
    unresolved = []
    decisions = {}
    total = 0

    def row(key, decision, priority, reason, path):
        identity = item_identity(candidates[key]) if key in candidates else {"knowledge_id": key}
        return dict(identity, decision=decision, priority=priority, reason=reason,
                    dependency_path=path, estimated_tokens=0)

    def fail(key, priority, code, path, **details):
        if code == "unresolved_conflict":
            metrics.count("conflicts")
        if priority == "mandatory":
            unresolved.append({"knowledge_id": key, "code": code, "dependency_path": path, **details})
        decision = "unresolved" if priority == "mandatory" else "deferred"
        if code == "explicitly_excluded":
            decision = "excluded"
        decisions[key] = row(key, decision, priority, code, path)

    def closure(root):
        ordered = {}
        stack = [(root, (), False)]
        visiting = set()
        while stack:
            key, path, done = stack.pop()
            if done:
                visiting.remove(key)
                ordered[key] = list(path)
                continue
            if key in ordered or key in accepted:
                continue
            if key in visiting:
                return {}, ("dependency_cycle", [*path, key])
            if key not in candidates:
                if path:
                    metrics.count("missing_dependencies")
                safe_path = path if path else (key,)
                return {}, ("knowledge_unavailable", list(safe_path))
            path = (*path, key)
            if key in hidden:
                return {}, ("knowledge_quarantined", list(path))
            if key in excluded:
                return {}, ("explicitly_excluded", list(path))
            visiting.add(key)
            stack.append((key, path, True))
            stack.extend((dep, path, False) for dep in reversed(candidates[key]["relations"]["depends_on"]))
        return ordered, None

    def conflict_keys(keys):
        conflicting = set()
        available = set(keys)
        for key in available:
            conflicts = available.intersection(candidates[key]["relations"]["conflicts_with"])
            if conflicts:
                conflicting.add(key)
                conflicting.update(conflicts)
        return conflicting

    def choices(dep):
        unit = candidates[dep]
        override = overrides.get(dep)
        options = projections(unit, override)
        if (override and override != "summary" and unit.get("business") and unit["type"] == "guidance"
                and dep not in wanted and not unit.get("rules") and not unit.get("rule")):
            options += projections(unit, "summary")
        return options

    def minimum(dep):
        return min(choices(dep), key=lambda value: value[2])

    def select(graph, priority, reasons):
        nonlocal total
        reserved = sum(minimum(dep)[2] for dep in graph)
        for dep, path in graph.items():
            fallback = minimum(dep)
            reserved -= fallback[2]
            default = choices(dep)[0]
            projection, content, cost = default if total + default[2] + reserved <= budget else fallback
            total += cost
            item = row(dep, "activated", priority, reasons.get(dep, "required_dependency"), path)
            item.update(projection=projection, content=content, estimated_tokens=cost,
                        activation_mode="trigger" if matched[dep] else ("dependency" if len(path) > 1 else "direct"),
                        matched_triggers=matched[dep])
            if "dnf" in candidates[dep]["scope"].get("game_ids", ()) and candidates[dep]["relations"]["depends_on"]:
                item["depends_on"] = candidates[dep]["relations"]["depends_on"]
            if dep in overrides:
                item["requested_projection"] = overrides[dep]
            accepted[dep] = item

    for key, unit in candidates.items():
        if matched[key] and (unit["activation"].get("mandatory") or unit["activation"].get("priority") == "mandatory"):
            wanted.setdefault(key, "matched_trigger")

    mandatory_roots = {}
    for key in wanted:
        with metrics.measure("dependency_expansion"):
            graph, failure = closure(key)
        if failure:
            fail(key, "mandatory", *failure)
        else:
            mandatory_roots[key] = graph
    mandatory_keys = set().union(*(set(graph) for graph in mandatory_roots.values()))
    conflicts = conflict_keys(mandatory_keys)
    mandatory = {}
    for key, graph in mandatory_roots.items():
        if conflicts.intersection(graph):
            fail(key, "mandatory", "unresolved_conflict", [key])
        else:
            for dep, path in graph.items():
                mandatory.setdefault(dep, path)
    required_tokens = sum(minimum(dep)[2] for dep in mandatory)
    if required_tokens > budget:
        for key in mandatory_roots:
            if key not in decisions:
                fail(key, "mandatory", "budget_insufficient", [key], minimum_tokens=required_tokens,
                     token_shortfall=required_tokens - budget)
    else:
        select(mandatory, "mandatory", wanted)

    if not unresolved:
        optional = dict.fromkeys(request.get("explicit_ids", []), "explicit_knowledge")
        if request.get("mode") != "explicit":
            for key, matches in matched.items():
                if matches:
                    optional.setdefault(key, "matched_trigger")
            query = request.get("query", "")
            if query.strip():
                for unit in rank(db, generation, query, candidates, metrics=metrics):
                    optional.setdefault(unit["id"], "lexical_match")
        if scope and request.get("mode", "automatic") == "automatic":
            for key, unit in candidates.items():
                if "domain" in unit["activation"].get("triggers", ()):
                    optional.setdefault(key, "domain_background")
        for key, reason in optional.items():
            if key in accepted:
                continue
            with metrics.measure("dependency_expansion"):
                graph, failure = closure(key)
            if failure:
                fail(key, "recommended", *failure)
                continue
            if conflict_keys(accepted.keys() | graph.keys()).intersection(graph):
                fail(key, "recommended", "unresolved_conflict", [key])
                continue
            conditional = candidates[key]["activation"].get("priority") == "conditional"
            if conditional and not matched[key] and reason != "explicit_knowledge":
                fail(key, "conditional", "trigger_not_matched", [key])
                continue
            if total + sum(minimum(dep)[2] for dep in graph) > budget:
                fail(key, "recommended", "budget_insufficient", [key])
                continue
            select(graph, "conditional" if conditional else "recommended", {key: reason})
    metrics.count("estimated_tokens", total)
    return {"generation": generation, "items": [*accepted.values(), *(
                item for key, item in decisions.items() if key not in accepted
            )], "unresolved": unresolved, "blocked": bool(unresolved),
            "token_usage": {"estimated": total, "budget": budget}}
