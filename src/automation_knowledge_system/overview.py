"""Read-only dashboard projections over caller-visible knowledge and work records."""
from collections import Counter
from datetime import datetime, timedelta, timezone

from starlette.concurrency import run_in_threadpool


_LIMIT = 10
_OPERATIONS = {"expand", "refresh", "deactivate"}
_CANDIDATE_STATES = {"candidate", "validation_planned", "validated", "validation_failed",
                     "needs_more_evidence", "needs_review", "approved"}
_MIN_TIME = datetime.min.replace(tzinfo=timezone.utc)


def _time(value):
    if not value:
        return _MIN_TIME
    stamp = datetime.fromisoformat(value)
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _recent(records, time_field):
    return sorted(records, key=lambda record: _time(record[time_field]), reverse=True)[:_LIMIT]


def _activation_summary(sessions, principal, project, today):
    trend = {(today - timedelta(days=offset)).isoformat(): {"succeeded": 0, "unresolved": 0}
             for offset in range(6, -1, -1)}
    activations, unresolved = [], []
    active_count = 0
    for session in sessions.list(principal)["items"]:
        if project is not None and session["project_id"] != project:
            continue
        active_count += session["status"] == "active"
        session_id = session["session_id"]
        latest = None
        for event in sessions.events(principal, session_id)["items"]:
            action = event["event_type"]
            operation = action.removesuffix("_blocked")
            if operation not in _OPERATIONS:
                continue
            status = "succeeded" if action == operation else "unresolved"
            stamp = event.get("created_at")
            day = _time(stamp).date().isoformat()
            if day in trend:
                trend[day][status] += 1
            activations.append({"session_id": session_id, "project_id": session["project_id"],
                                "action": operation, "status": status, "created_at": stamp})
            latest = event if status == "unresolved" else None
        if latest is not None and session["status"] != "closed":
            unresolved.append({"session_id": session_id, "project_id": session["project_id"],
                               "revision": session["context_revision"], "unresolved_count": latest["unresolved"],
                               "updated_at": latest.get("created_at")})
    return {
        "active_sessions": active_count,
        "recent_activations": _recent(activations, "created_at"),
        "unresolved_sessions": _recent(unresolved, "updated_at"),
        "activation_trend": [{"date": day, **counts} for day, counts in trend.items()],
    }


def _failed_validations(groups):
    failures = []
    for kind, records in groups:
        for record in records:
            validation = record.get("validation") or {}
            if validation.get("valid") is False or validation.get("passed") is False:
                failures.append({"kind": kind, "record_id": record[f"{kind}_id"],
                                 "title": record.get("title") or "知识复验", "status": record["status"],
                                 "updated_at": validation.get("at") or record.get("updated_at")})
    return _recent(failures, "updated_at")


def _collect(state, principal, project, permitted, today):
    # A generation is immutable, so package counts and distributions use the same snapshot.
    engine = state.engine
    with engine.index.connect() as db:
        generation, units = engine.index.snapshot(db)
    knowledge = engine._scoped(units, permitted).values()
    status_counts = Counter({status: 0 for status in ("verified", "candidate", "draft", "conflicted", "deprecated")})
    status_counts.update(unit["governance"]["status"] for unit in knowledge)
    domain_counts = Counter(domain for unit in knowledge for domain in set(unit["scope"].get("domains", ())))

    governance = state.governance
    candidates = governance.list("candidate", principal, project)
    changes = governance.list("change_set", principal, project)
    revalidations = governance.list("revalidation", principal, project)
    status_counts["candidate"] += sum(record["status"] in _CANDIDATE_STATES for record in candidates)
    status_counts["conflicted"] += sum(record["status"] == "conflict" for record in candidates)
    status_counts["draft"] += sum(record["status"] == "draft" and not record.get("candidate_id")
                                  for record in changes)
    release_principal = principal if project is None else {**principal, "project_ids": [project]}
    releases = [{"package_id": package, "version": version, "published_at": release.get("published_at")}
                for (package, version), release in governance.publication_metadata(release_principal).items()]
    pending = (state.runtime.summary(principal)["pending"]
               if {"maintainer", "admin"}.intersection(principal["roles"]) else 0)
    return {
        "active_generation": generation if knowledge else 0,
        "package_count": len({unit["package_id"] for unit in knowledge}),
        "knowledge_count": len(knowledge),
        "pending_index_jobs": pending,
        "domain_counts": dict(sorted(domain_counts.items())),
        "status_counts": dict(status_counts),
        "recent_releases": _recent(releases, "published_at"),
        "failed_validations": _failed_validations((
            ("candidate", candidates), ("change_set", changes), ("revalidation", revalidations),
        )),
        **_activation_summary(state.sessions, principal, project, today),
    }


async def overview(request):
    from .api import response, visible

    project = request.query_params.get("project_id")
    permitted = visible(request, project)
    result = await run_in_threadpool(_collect, request.app.state, request.state.principal, project,
                                     permitted, datetime.now(timezone.utc).date())
    return response(result)
