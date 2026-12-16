"""Exercise discovery and reads against an isolated HTTP transport."""

import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from mcp import Client
from mcp.types import TextContent

# Both fakes and server import the client, which resolves credentials on import.
os.environ.update(
    FILEVINE_MCP_USE_KEYRING="0",
    FILEVINE_CLIENT_ID="offline-client",
    FILEVINE_CLIENT_SECRET="offline-secret",
    FILEVINE_ORG_ID="offline-org",
    FILEVINE_REGION="us",
    FILEVINE_PAT="offline-pat",
)

from fakes import Response, make_client
from filevine_mcp import catalog, client, server


class OfflineSession:
    def __init__(self):
        self.headers = {}
        self.calls = []
        self.mutations = []
        self.failure: Exception | Response | None = None

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if method not in ("GET", "HEAD"):
            self.mutations.append((method, url, kwargs))
            raise AssertionError("Unexpected mutation")
        if isinstance(self.failure, Exception):
            raise self.failure
        return self.failure or Response(body={"Items": []})


@pytest.fixture
def gold_adapter(monkeypatch, tmp_path):
    @asynccontextmanager
    async def factory(contract):
        session = OfflineSession()
        api = make_client(session)
        monkeypatch.setattr(server, "_c", lambda: api)
        tools = await server.mcp.list_tools()
        samples = {
            tool.name: {key: "42" for key in tool.input_schema.get("required", [])}
            for tool in tools
            if tool.name.startswith(("get_", "list_", "search_"))
        }
        samples["search_documents"]["query"] = "intake"
        async with Client(server.mcp, cache=None) as client:

            async def error_probe(code, marker):
                statuses = {
                    "AUTH_FAILED": 401,
                    "PERMISSION_DENIED": 403,
                    "NOT_FOUND": 404,
                    "VALIDATION_ERROR": 422,
                    "RATE_LIMITED": 429,
                    "UPSTREAM_ERROR": 500,
                    "UNSUPPORTED": 405,
                }
                session.failure = (
                    requests.Timeout(marker)
                    if code == "TIMEOUT"
                    else Response(
                        statuses[code], {"detail": marker}, {"Retry-After": "61"}
                    )
                )
                try:
                    result = await client.call_tool("get_current_user", {})
                    assert result.is_error
                    assert isinstance(result.content[0], TextContent)
                    return result.content[0].text
                finally:
                    session.failure = None

            yield SimpleNamespace(
                server=server.mcp,
                client=client,
                prompt_samples={
                    "daily_briefing": {},
                    "intake_triage": {"project_id": "42"},
                    "billing_workflow": {"project_id": "42"},
                },
                tool_samples=samples,
                mutations=session.mutations,
                error_probe=error_probe,
                metadata={t.name: catalog.tool_metadata(t) for t in tools},
                stdio_env={
                    "HOME": str(tmp_path),
                    "USERPROFILE": str(tmp_path),
                    "FILEVINE_MCP_USE_KEYRING": "0",
                    "FILEVINE_MCP_TRANSPORT": "stdio",
                    "TMPDIR": str(tmp_path),
                },
            )
            assert not session.mutations
            assert len(samples) == 71

    return factory


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv(
        "FILEVINE_ALLOWED_DESTINATION_HOSTS",
        ".example.com,8.8.8.8,2606:4700:4700::1111",
    )
    instance = object.__new__(client.FileVineClient)
    instance.post = Mock(return_value={"ok": True})
    instance.put = Mock(return_value={"ok": True})
    monkeypatch.setattr(server, "FileVineClient", lambda: instance)
    return instance
