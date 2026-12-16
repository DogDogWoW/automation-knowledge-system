"""REST entry points for knowledge sessions and snapshots."""

from starlette.concurrency import run_in_threadpool
from starlette.routing import Route


def endpoint(path, operation, method="GET"):
    async def handle(request):
        from .api import body, response
        from .engine import EngineError

        store = request.app.state.sessions
        args = [request.state.principal, *request.path_params.values()]
        status = 200
        if method == "POST":
            args.append(await body(request))
        elif operation == "bundle" and "revision" in request.query_params:
            revision = request.query_params["revision"]
            if not revision.isascii() or not revision.isdecimal() or len(revision) > 19:
                raise EngineError("invalid_request", "An integer revision is required")
            args.append(int(revision))
        if operation in {"refresh", "deactivate", "rebuild"}:
            callback = store.update
            args.append(operation)
        else:
            callback = getattr(store, operation)
        if operation in {"create", "snapshot"}:
            status = 201
        kwargs = {"governance": request.app.state.governance} if operation in {"snapshot", "get_snapshot"} else {}
        return response(await run_in_threadpool(callback, *args, **kwargs), status)

    return Route("/api/v1/context/" + path, handle, methods=[method])


routes = [
    endpoint("sessions", "list"),
    endpoint("sessions", "create", "POST"),
    endpoint("sessions/{session_id}", "get"),
    endpoint("sessions/{session_id}/bundle", "bundle"),
    endpoint("sessions/{session_id}/usage", "usage", "POST"),
    endpoint("sessions/{session_id}/events", "events"),
    *[endpoint(f"sessions/{{session_id}}/{operation}", operation, "POST")
      for operation in ("expand", "refresh", "deactivate", "rebuild", "close")],
    endpoint("sessions/{session_id}/share", "snapshot", "POST"),
    endpoint("sessions/{session_id}/snapshots", "snapshot", "POST"),
    endpoint("snapshots/{snapshot_id}", "get_snapshot"),
    endpoint("snapshots/{snapshot_id}/revoke", "revoke_snapshot", "POST"),
]
