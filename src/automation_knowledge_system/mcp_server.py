"""Agent-facing MCP tools backed by the same API and principal."""
from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from .cli import DEFAULT_URL
from .sdk import KnowledgeClient


def create_mcp(client: KnowledgeClient) -> FastMCP:
    server = FastMCP("automation-knowledge")

    @server.tool(name="knowledge.search")
    def search(query: str, scope: dict | None = None, project_id: str | None = None, limit: int = 20) -> dict:
        """Find published knowledge with scope and source information."""
        return client.search_knowledge(query, scope=scope or {}, project_id=project_id, limit=limit)

    @server.tool(name="knowledge.get")
    def get(knowledge_id: str, project_id: str | None = None) -> dict:
        """Fetch a published knowledge unit by exact ID."""
        return client.get_knowledge_unit(knowledge_id, **({"project_id": project_id} if project_id else {}))

    @server.tool(name="knowledge.activate")
    def activate(request: dict) -> dict:
        """Activate scoped knowledge for a task within its token budget."""
        return client.activate_knowledge(request)

    @server.tool(name="knowledge.expand")
    def expand(session_id: str, request: dict) -> dict:
        """Expand the current context session with additional knowledge."""
        return client.expand_context(session_id, request)

    @server.tool(name="knowledge.explain_conflict")
    def explain_conflict(request: dict) -> dict:
        """Provide the activation plan and explain unresolved conflicts."""
        return client.create_activation_plan(request)

    @server.tool(name="context.get")
    def context_get(session_id: str, revision: int | None = None) -> dict:
        """Read the assembled bundle for an accessible session."""
        return client.get_context_bundle(session_id, revision=revision)

    @server.tool(name="context.record_usage")
    def record_usage(session_id: str, revision: int, event_id: str, actual_tokens: int) -> dict:
        """Report actual model tokens for an owned context revision using a retry-safe event ID."""
        return client.record_context_usage(session_id, revision=revision, event_id=event_id, actual_tokens=actual_tokens)

    @server.tool(name="context.status")
    def context_status(session_id: str) -> dict:
        """Read the revision and status for an accessible session."""
        return client.get_context_session(session_id)

    return server


def main():
    client = KnowledgeClient(os.environ.get("AUTOMATION_KNOWLEDGE_URL", DEFAULT_URL),
                             os.environ.get("AUTOMATION_KNOWLEDGE_TOKEN", ""))
    create_mcp(client).run(transport="stdio")


if __name__ == "__main__":
    main()
