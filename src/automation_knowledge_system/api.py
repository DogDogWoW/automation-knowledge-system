"""Local ASGI application and engine routes."""
from __future__ import annotations

from pathlib import Path
import re

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

from .engine import EngineError, KnowledgeEngine
from .runtime import Runtime


VERSION = "1.0"


def response(result, status=200, **kwargs):
    return JSONResponse({"schema_version": VERSION, "result": result}, status_code=status, **kwargs)


def error_response(code, message, status, details=None):
    error = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return JSONResponse({"schema_version": VERSION, "error": error}, status_code=status)


def status_for(code):
    if code in {"invalid_token", "unauthenticated"}:
        return 401
    if code in {"forbidden", "permission_denied"}:
        return 403
    if code.endswith("_not_found"):
        return 404
    if code in {"generation_changed", "immutable_package", "index_unavailable", "unresolved_activation",
                "revision_conflict", "session_closed", "usage_conflict"}:
        return 409
    if code == "index_failed":
        return 500
    return 400


async def handle_error(request, exc):
    return error_response(exc.code, str(exc), status_for(exc.code), exc.details)


async def handle_http_error(request, exc):
    return error_response({404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error"),
                          str(exc.detail), exc.status_code)


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/api/"):
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            principal = None
            if scheme.lower() == "bearer" and token:
                principal = await run_in_threadpool(request.app.state.sessions.authenticate, token)
            if principal is None:
                return error_response("invalid_token", "A valid bearer token is required", 401)
            request.state.principal = principal
        return await call_next(request)


async def body(request):
    try:
        request_body = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise EngineError("invalid_request", "Expected a JSON object") from exc
    if not isinstance(request_body, dict) or request_body.get("schema_version") != VERSION:
        raise EngineError("invalid_request", 'Expected a JSON object with schema_version "1.0"')
    return request_body


def visible(request, project_id=None):
    return request.app.state.sessions.visible(request.state.principal, project_id)


def manager(request, *, change_active=False):
    principal = request.state.principal
    if not {"admin", "maintainer"}.intersection(principal["roles"]):
        raise EngineError("forbidden", "Index administration requires a maintainer role")
    if change_active and "admin" not in principal["roles"] and not {
            "*", "knowledge:activate", "knowledge:publish", "knowledge.publish", "publish"
    }.intersection(principal.get("scopes", ())):
        raise EngineError("forbidden", "Changing the active index requires authorization")
    return principal


def staged_package(request, value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise EngineError("invalid_asset_path", "Expected a package directory relative to the configured staging root")
    base = request.app.state.staging_path
    relative = Path(value)
    target = (base / relative).resolve()
    if relative.is_absolute() or not target.is_relative_to(base) or ".." in relative.parts:
        raise EngineError("invalid_asset_path", "Package directory is outside the staging root")
    return target


async def index(request):
    engine = request.app.state.engine
    runtime = request.app.state.runtime
    operation = request.path_params.get("operation", "status")
    if "job_id" in request.path_params:
        principal = manager(request)
        return response(await run_in_threadpool(runtime.get, request.path_params["job_id"], principal))
    if operation == "status":
        principal = manager(request)
        status = await run_in_threadpool(engine.status)
        return response({**status, "metrics": engine.metrics.snapshot(),
                         "jobs": await run_in_threadpool(runtime.summary, principal)})
    if operation == "audit":
        principal = manager(request)
        return response(await run_in_threadpool(runtime.audit_entries, principal))
    principal = manager(request, change_active=operation in {"rollback", "restore_bundled"})
    params = await body(request)
    if operation == "scan":
        callback = lambda: request.app.state.governance.scan(principal)
    elif operation == "rebuild":
        callback = request.app.state.governance.rebuild
    elif operation == "restore_bundled":
        if "*" not in principal.get("package_ids", ()):
            raise EngineError("forbidden", "Factory restore requires access to all packages")
        result = await run_in_threadpool(request.app.state.governance.restore_bundled)
        await run_in_threadpool(runtime.audit, principal, operation, result)
        return response(result)
    elif operation == "rollback":
        if "*" not in principal.get("package_ids", ()):
            raise EngineError("forbidden", "Rolling back an entire generation requires access to all packages")
        generation = params.get("generation")
        if type(generation) is not int or not 0 < generation <= 2**63 - 1:
            raise EngineError("invalid_request", "A positive generation is required")
        try:
            result = await run_in_threadpool(engine.rollback, generation)
        except EngineError as exc:
            await run_in_threadpool(runtime.audit, principal, operation,
                                    {"generation": generation, "error": exc.code})
            raise
        await run_in_threadpool(runtime.audit, principal, operation, result)
        return response(result)
    else:
        raise HTTPException(404)
    job = await run_in_threadpool(runtime.submit, operation, principal)
    await run_in_threadpool(runtime.audit, principal, operation, {"job_id": job["job_id"]})
    return response(job, 202, background=BackgroundTask(runtime.run, job["job_id"], callback))


async def current_principal(request):
    fields = ("principal_id", "agent_id", "workspace_id", "project_ids", "roles", "scopes", "token_id", "expires_at")
    current = request.state.principal
    return response({key: current[key] for key in fields if key in current})


async def health(request):
    status = await run_in_threadpool(request.app.state.engine.status)
    generation = status["active_generation"]
    return response({"status": "ready" if generation else "empty", "active_generation": generation})


async def package_list(request):
    predicate = visible(request, request.query_params.get("project_id"))
    version = request.query_params.get("version")
    all_versions = request.query_params.get("all_versions") == "true" or version is not None
    if all_versions:
        manager(request)
    packages = await run_in_threadpool(request.app.state.engine.list_packages, visible=predicate, all_versions=all_versions)
    releases = await run_in_threadpool(request.app.state.governance.publication_metadata, request.state.principal)
    for package in packages:
        release = releases.get((package["id"], package["version"]))
        if release is not None:
            package["publication"] = release
    package_id = request.path_params.get("package_id")
    if package_id is None:
        return response({"items": packages})
    for package in packages:
        if package["id"] == package_id and (package["version"] == version if version else package["active"]):
            return response(package)
    raise EngineError("package_not_found", "Package is unavailable")


def package_operation(operation):
    async def handle(request):
        principal = manager(request, change_active=operation in {"activate", "rollback"})
        params = await body(request)
        engine = request.app.state.engine
        if operation in {"validate", "import"}:
            path = staged_package(request, params.get("path"))
            callback = engine.validate_package if operation == "validate" else engine.import_package
            result = await run_in_threadpool(callback, path, visible=visible(request))
            audit = result
        else:
            args = request.path_params
            if not visible(request)({"package_id": args["package_id"]}):
                raise EngineError("package_not_found", "Package is unavailable")
            result = await run_in_threadpool(engine.activate_package, args["package_id"], args["version"])
            audit = {**result, "package_id": args["package_id"], "version": args["version"]}
        await run_in_threadpool(request.app.state.runtime.audit, principal, f"package_{operation}", audit)
        return response(result)
    return handle


async def update_packages(request):
    principal = manager(request, change_active=True)
    params = await body(request)
    updates = params.get("packages")
    if not isinstance(updates, list) or not 1 <= len(updates) <= 128:
        raise EngineError("invalid_request", "Provide a list of 1 to 128 staged package updates")
    entries = []
    for item in updates:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) and 0 < len(item[key]) <= 180 for key in ("id", "version")
        ):
            raise EngineError("invalid_request", "Each update requires a package ID and version")
        digest = item.get("digest")
        if digest is not None and (not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise EngineError("invalid_request", "Invalid package digest")
        entries.append((staged_package(request, item.get("path")), item["id"], item["version"], digest))
    governance = request.app.state.governance
    result = await run_in_threadpool(governance.update_packages, entries, visible=visible(request))
    await run_in_threadpool(request.app.state.runtime.audit, principal, "package_update", {
        **result, "packages": [{"id": package_id, "version": version} for _, package_id, version, _ in entries],
    })
    return response(result)


async def validate_draft(request):
    params = await body(request)
    loader = request.app.state.engine.loader
    loader.validate("ValidateDraftRequest", params, code="invalid_request")
    try:
        size = len(params["content"].encode())
    except UnicodeEncodeError as exc:
        raise EngineError("invalid_request", "Draft content must be UTF-8 text") from exc
    if size > 1_000_000:
        raise EngineError("invalid_request", "Draft content must be UTF-8 text up to 1 MB")
    return response(await run_in_threadpool(loader.validate_draft, params["kind"], params["content"]))


async def search(request):
    params = await body(request)
    result = await run_in_threadpool(request.app.state.engine.search, params,
                                    visible=visible(request, params.get("project_id")))
    return response(result)


async def knowledge(request):
    engine = request.app.state.engine
    query = dict(request.query_params)
    predicate = visible(request, query.pop("project_id", None))
    catalog = query.pop("catalog", "false").casefold()
    if catalog not in {"true", "false"}:
        raise EngineError("invalid_request", "catalog must be true or false")
    key = request.path_params["knowledge_id"]
    operation = request.path_params.get("operation")
    if query:
        engine.loader.validate("Scope", query, code="invalid_request")
    if operation == "revisions":
        items = await run_in_threadpool(engine.revisions, key, scope=query or None, visible=predicate,
                                        catalog=catalog == "true")
        if not items:
            raise EngineError("knowledge_not_found", "Knowledge is unavailable")
        return response({"items": items})
    unit = await run_in_threadpool(engine.get, key, scope=query or None, visible=predicate, catalog=catalog == "true")
    if operation == "references":
        return response({"items": unit["governance"]["source_refs"]})
    if operation:
        raise HTTPException(404)
    return response(unit)


async def knowledge_activations(request):
    try:
        limit = int(request.query_params.get("limit", "20"))
    except ValueError as exc:
        raise EngineError("invalid_request", "limit must be 1–100") from exc
    if not 1 <= limit <= 100:
        raise EngineError("invalid_request", "limit must be 1–100")
    history = await run_in_threadpool(request.app.state.sessions.knowledge_history, request.state.principal,
                                      request.path_params["knowledge_id"], project_id=request.query_params.get("project_id"),
                                      limit=limit)
    return response(history)


async def resolve(request):
    params = await body(request)
    ids = params.get("knowledge_ids")
    if not isinstance(ids, list):
        raise EngineError("invalid_request", "knowledge_ids must be a list")
    return response(await run_in_threadpool(request.app.state.engine.resolve_dependencies, ids,
                    scope=params.get("scope", {}), visible=visible(request, params.get("project_id"))))


async def plan(request):
    params = await body(request)
    result = await run_in_threadpool(request.app.state.engine.plan, params,
                                    visible=visible(request, params.get("project_id")))
    return response(result)


async def execute(request):
    params = await body(request)
    result = await run_in_threadpool(request.app.state.sessions.execute, request.state.principal, params)
    return response(result, 201)


def _operation(endpoint, name):
    async def handler(request):
        request.path_params["operation"] = name
        return await endpoint(request)
    return handler


def create_app(data_path, packages_path, principals_path, *, staging_path=None, contracts_path=None):
    from .governance import GovernanceStore
    from .governance_routes import routes as governance_routes
    from .overview import overview
    from .session_routes import routes as session_routes
    from .sessions import SessionStore
    from .ui import routes as ui_routes

    data_path = Path(data_path)
    routes = [
        Route("/api/v1/system/health", health),
        Route("/api/v1/system/overview", overview),
        Route("/api/v1/agents/me", current_principal),
        Route("/api/v1/index/status", index),
        Route("/api/v1/index/audit", _operation(index, "audit")),
        Route("/api/v1/index/jobs/{job_id}", index),
        Route("/api/v1/index/scan", _operation(index, "scan"), methods=["POST"]),
        Route("/api/v1/index/rebuild", _operation(index, "rebuild"), methods=["POST"]),
        Route("/api/v1/index/restore-bundled", _operation(index, "restore_bundled"), methods=["POST"]),
        Route("/api/v1/index/rollback", _operation(index, "rollback"), methods=["POST"]),
        Route("/api/v1/packages", package_list),
        Route("/api/v1/packages/validate", package_operation("validate"), methods=["POST"]),
        Route("/api/v1/packages/update", update_packages, methods=["POST"]),
        Route("/api/v1/packages/import", package_operation("import"), methods=["POST"]),
        Route("/api/v1/packages/{package_id}/{version}/activate", package_operation("activate"), methods=["POST"]),
        Route("/api/v1/packages/{package_id}/{version}/rollback", package_operation("rollback"), methods=["POST"]),
        Route("/api/v1/packages/{package_id}", package_list),
        Route("/api/v1/knowledge/search", search, methods=["POST"]),
        Route("/api/v1/knowledge/validate-draft", validate_draft, methods=["POST"]),
        Route("/api/v1/knowledge/resolve-dependencies", resolve, methods=["POST"]),
        *session_routes,
        *governance_routes,
        Route("/api/v1/knowledge/{knowledge_id}/revisions", _operation(knowledge, "revisions")),
        Route("/api/v1/knowledge/{knowledge_id}/references", _operation(knowledge, "references")),
        Route("/api/v1/knowledge/{knowledge_id}/activations", knowledge_activations),
        Route("/api/v1/knowledge/{knowledge_id}", knowledge),
        Route("/api/v1/activation/plan", plan, methods=["POST"]),
        Route("/api/v1/activation/execute", execute, methods=["POST"]),
        *ui_routes,
    ]
    app = Starlette(routes=routes, middleware=[Middleware(AuthMiddleware)],
                    exception_handlers={EngineError: handle_error, HTTPException: handle_http_error})
    app.state.engine = KnowledgeEngine(data_path / "knowledge-index.sqlite3", packages_path, contracts_path)
    app.state.runtime = Runtime(data_path)
    app.state.staging_path = Path(staging_path or data_path / "staging").resolve()
    app.state.sessions = SessionStore(data_path, app.state.engine, Path(principals_path))
    app.state.governance = GovernanceStore(data_path, app.state.engine)
    return app
