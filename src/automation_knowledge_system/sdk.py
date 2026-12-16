"""Python client for the authenticated localhost API."""
from __future__ import annotations

from ipaddress import ip_address
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class KnowledgeAPIError(RuntimeError):
    def __init__(self, code, message, *, status=0, details=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details


def is_loopback(hostname):
    if hostname == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class KnowledgeClient:
    def __init__(self, base_url, token, *, timeout=15):
        url = urlsplit(base_url)
        if (url.scheme not in {"http", "https"} or not url.hostname or not is_loopback(url.hostname)
                or url.username is not None or url.query or url.fragment or url.path not in {"", "/"}):
            raise ValueError("Knowledge API URL must point to a loopback address")
        if not token:
            raise ValueError("Knowledge API token is required")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, operation, params=None, *, query=None):
        suffix = f"?{urlencode(query, doseq=True)}" if query else ""
        url = f"{self.base_url}/api/v1/{operation.lstrip('/')}{suffix}"
        data = None if params is None else json.dumps({**params, "schema_version": "1.0"}).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        status = 0
        try:
            with self._opener.open(request, timeout=self.timeout) as stream:
                status = stream.status
                payload = json.load(stream)
        except HTTPError as exc:
            status = exc.code
            try:
                with exc:
                    payload = json.load(exc)
            except (ValueError, UnicodeError) as decode_error:
                raise KnowledgeAPIError("invalid_response", f"Knowledge API HTTP {status}", status=status) from decode_error
        except (OSError, URLError) as exc:
            raise KnowledgeAPIError("transport_error", f"Knowledge API is unreachable: {exc}") from exc
        except (ValueError, UnicodeError) as exc:
            raise KnowledgeAPIError("invalid_response", "Knowledge API returned invalid JSON", status=status) from exc
        if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
            raise KnowledgeAPIError("invalid_response", "Knowledge API envelope is invalid", status=status)
        if "error" in payload and isinstance(payload["error"], dict):
            error = payload["error"]
            raise KnowledgeAPIError(error.get("code", "unknown_error"), error.get("message", "Knowledge API error"),
                                    status=status, details=error.get("details"))
        if "result" not in payload or not 200 <= status < 300:
            raise KnowledgeAPIError("invalid_response", "Knowledge API did not return a result", status=status)
        return payload["result"]

    def list_packages(self, project_id=None):
        return self.request("GET", "packages", query={"project_id": project_id} if project_id else None)

    def get_package(self, package_id, project_id=None):
        return self.request("GET", f"packages/{quote(package_id, safe='')}",
                            query={"project_id": project_id} if project_id else None)

    def validate_package(self, path):
        return self.request("POST", "packages/validate", {"path": path})

    def import_package(self, path):
        return self.request("POST", "packages/import", {"path": path})

    def activate_package(self, package_id, version):
        return self.request("POST", f"packages/{quote(package_id, safe='')}/{quote(version, safe='')}/activate", {})

    def update_packages(self, packages):
        return self.request("POST", "packages/update", {"packages": packages})

    def rollback_packages(self, generation):
        return self.request("POST", "index/rollback", {"generation": generation})

    def restore_bundled(self):
        return self.request("POST", "index/restore-bundled", {})

    def publish_package(self, package_id, version, *, change_set_id, revision):
        return self.request("POST", f"packages/{quote(package_id, safe='')}/{quote(version, safe='')}/publish",
                            {"change_set_id": change_set_id, "revision": revision})

    def resolve_dependencies(self, knowledge_ids, scope, *, project_id=None):
        return self.request("POST", "knowledge/resolve-dependencies",
                            {"knowledge_ids": knowledge_ids, "scope": scope, "project_id": project_id})

    def search_knowledge(self, query, **params):
        return self.request("POST", "knowledge/search", {"query": query, **params})

    def get_knowledge_unit(self, knowledge_id, **filters):
        return self.request("GET", f"knowledge/{quote(knowledge_id, safe='')}", query=filters)

    def create_activation_plan(self, request):
        return self.request("POST", "activation/plan", request)

    def activate_knowledge(self, request):
        return self.request("POST", "activation/execute", request)

    def create_context_session(self, request):
        return self.request("POST", "context/sessions", request)

    def get_context_session(self, session_id):
        return self.request("GET", f"context/sessions/{quote(session_id, safe='')}")

    def get_context_bundle(self, session_id, *, revision=None):
        return self.request("GET", f"context/sessions/{quote(session_id, safe='')}/bundle",
                            query={"revision": revision} if revision is not None else None)

    def record_context_usage(self, session_id, *, revision, event_id, actual_tokens):
        return self.request("POST", f"context/sessions/{quote(session_id, safe='')}/usage",
                            {"revision": revision, "event_id": event_id, "actual_tokens": actual_tokens})

    def expand_context(self, session_id, request):
        return self.request("POST", f"context/sessions/{quote(session_id, safe='')}/expand", request)

    def refresh_context(self, session_id, request):
        return self.request("POST", f"context/sessions/{quote(session_id, safe='')}/refresh", request)

    def deactivate_knowledge(self, session_id, request):
        return self.request("POST", f"context/sessions/{quote(session_id, safe='')}/deactivate", request)

    def close_context_session(self, session_id, request):
        return self.request("POST", f"context/sessions/{quote(session_id, safe='')}/close", request)

    def get_activation_history(self, session_id):
        return self.request("GET", f"context/sessions/{quote(session_id, safe='')}/events")
