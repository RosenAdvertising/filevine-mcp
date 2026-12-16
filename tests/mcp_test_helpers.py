"""Invoke registered MCP handlers without opening a transport."""

import asyncio
from typing import Any
from unittest.mock import Mock

from mcp.server.context import ServerRequestContext
from mcp.server.session import ServerSession
from mcp.types import LATEST_PROTOCOL_VERSION
from mcp_types import CallToolRequestParams, CallToolResult, TextContent

from filevine_mcp import server


def request_context(method: str) -> ServerRequestContext:
    return ServerRequestContext(
        session=Mock(spec=ServerSession),
        lifespan_context={},
        protocol_version=LATEST_PROTOCOL_VERSION,
        method=method,
        request_id=1,
    )


def invoke(name: str, arguments: dict[str, Any]) -> CallToolResult:
    result = asyncio.run(
        server.mcp._handle_call_tool(
            request_context("tools/call"),
            CallToolRequestParams(name=name, arguments=arguments),
        )
    )
    assert isinstance(result, CallToolResult)
    return result


def text(result: CallToolResult) -> str:
    return " ".join(
        part.text for part in result.content if isinstance(part, TextContent)
    )


def first_text(result: CallToolResult) -> str:
    part = result.content[0]
    assert isinstance(part, TextContent)
    return part.text
