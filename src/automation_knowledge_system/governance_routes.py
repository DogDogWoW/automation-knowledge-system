"""Routes for work-state governance and Git-backed release publication."""
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from .governance import GovernanceError


def route(category, operation):
    async def handle(request):
        from .api import body, error_response, response, visible

        store = request.app.state.governance
        actor = request.state.principal
        key = request.path_params.get("knowledge_id", request.path_params.get("id"))
        try:
            params = await body(request) if request.method in {"POST", "PATCH"} else {}
            status = 200
            if operation == "get":
                callback, args = store.get, (category, key, actor)
            elif operation == "audit":
                callback, args = store.audit, (actor, request.query_params.get("project_id"))
            elif operation == "list":
                project = request.query_params.get("project_id")
                return response({"items": await run_in_threadpool(store.list, category, actor, project)})
            elif operation == "create":
                callback = {
                    "change_set": store.create_change, "artifact": store.create_artifact,
                    "job": store.create_acquisition, "candidate": store.create_candidate,
                }[category]
                args, status = (params, actor), 201
            elif operation == "patch":
                callback, args = store.patch_change, (key, params, actor)
            elif category == "revalidation":
                callback, args = store.validate_revalidation, (key, params, actor)
            elif category == "change_set":
                target = None
                if "package_id" in request.path_params:
                    key = params.get("change_set_id")
                    if not isinstance(key, str):
                        raise GovernanceError("invalid_request", "Expected change_set_id")
                    target = (request.path_params["package_id"], request.path_params["version"])
                return response(await run_in_threadpool(
                    store.transition_change, key, operation, params, actor, target,
                    sessions=request.app.state.sessions,
                ))
            elif category == "candidate":
                return response(await run_in_threadpool(
                    store.candidate_action, key, operation, params, actor,
                    visible=visible(request, params.get("project_id")), sessions=request.app.state.sessions,
                ))
            else:
                project_id = request.query_params.get("project_id")
                return response(await run_in_threadpool(
                    store.impact, key, visible=visible(request, project_id),
                    sessions=request.app.state.sessions, principal=actor, project_id=project_id,
                ))
            return response(await run_in_threadpool(callback, *args), status)
        except GovernanceError as error:
            return error_response(error.code, error.message, error.http_status, error.details)
    return handle


def endpoint(path, category, operation, method="GET"):
    return Route("/api/v1/" + path, route(category, operation), methods=[method])


routes = [
    endpoint("governance/audit", "governance", "audit"),
    endpoint("change-sets", "change_set", "list"),
    endpoint("change-sets", "change_set", "create", "POST"),
    endpoint("change-sets/{id}", "change_set", "get"),
    endpoint("change-sets/{id}", "change_set", "patch", "PATCH"),
    *[endpoint(f"change-sets/{{id}}/{action}", "change_set", action, "POST")
      for action in ("validate", "submit-review", "approve", "reject", "publish", "abandon")],
    endpoint("packages/{package_id}/{version}/publish", "change_set", "publish", "POST"),
    endpoint("artifacts", "artifact", "create", "POST"),
    endpoint("artifacts/{id}", "artifact", "get"),
    endpoint("evidence/{id}", "evidence", "get"),
    endpoint("revalidations", "revalidation", "list"),
    endpoint("revalidations/{id}", "revalidation", "get"),
    endpoint("revalidations/{id}/validate", "revalidation", "validate", "POST"),
    endpoint("acquisition/jobs", "job", "create", "POST"),
    endpoint("acquisition/jobs/{id}", "job", "get"),
    endpoint("candidates", "candidate", "list"),
    endpoint("candidates", "candidate", "create", "POST"),
    endpoint("candidates/{id}", "candidate", "get"),
    *[endpoint(f"candidates/{{id}}/{action}", "candidate", action, "POST")
      for action in ("deduplicate", "bind-evidence", "resolve-conflict", "validation-plan", "validate", "submit-review")],
    endpoint("knowledge/{knowledge_id}/impact", "impact", "get_impact"),
]
