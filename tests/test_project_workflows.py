"""Project-level workflows exercised through MCP with synthetic Filevine data."""

import ast
import asyncio
import json
import re

import pytest
from mcp import Client
from mcp.types import ContentBlock, TextContent

from fakes import Response, Session, make_client
from filevine_mcp import server


def content_text(block: ContentBlock) -> str:
    assert isinstance(block, TextContent)
    return block.text


async def read(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return json.loads(content_text(result.content[0]))


def test_billing_project_with_no_line_items(monkeypatch):
    session = Session(
        [
            Response(body={"currency": "USD"}),
            Response(body={"Items": []}),
            Response(body={"unbilledAmount": None, "lineItems": []}),
            Response(body={"Items": []}),
        ]
    )
    monkeypatch.setattr(server, "_c", lambda: make_client(session))

    async def review():
        async with Client(server.mcp, cache=None) as client:
            prompt = await client.get_prompt("billing_workflow", {"project_id": "42"})
            body = content_text(prompt.messages[0].content)
            assert "Only for a known item ID" in body
            assert "Never infer zero" in body
            assert "report them as unknown" in body
            steps = body.split("Steps\n")[1].split("\nCoverage")[0]
            results = {}
            for example in re.findall(r"`([^`]+)`", steps):
                call = ast.parse(example, mode="eval").body
                if call.func.id == "get_billing_item":
                    assert not results["get_project_billing_vitals"]["lineItems"]
                    continue
                args = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
                results[call.func.id] = await read(client, call.func.id, **args)
            assert results["get_project_billing_vitals"]["unbilledAmount"] is None
            assert results["get_project_invoices"]["Items"] == []
            assert results["get_project_invoices"]["meta"]["returned"] == 0

    asyncio.run(review())
    assert [(method, url.split("/v2/")[1]) for method, url, _ in session.calls] == [
        ("GET", "Billing/projects/42/billingsettings"),
        ("GET", "Billing/42/AvailableBillingCodes"),
        ("GET", "Billing/projects/42/billingVitals"),
        ("GET", "billing/projects/42/invoices"),
    ]


def test_intake_uses_linked_contacts_and_nonblank_project_search(monkeypatch):
    session = Session(
        [Response(body={"Items": [{"contactId": "7"}]}), Response(body=[])]
    )
    monkeypatch.setattr(server, "_c", lambda: make_client(session))

    async def check():
        async with Client(server.mcp, cache=None) as client:
            contacts = await read(client, "get_project_contacts", project_id="42")
            assert contacts["Items"][0]["contactId"] == "7"
            for query in ("", "  "):
                result = await client.call_tool(
                    "search_documents", {"query": query, "project_id": "42"}
                )
                assert result.is_error and "query" in content_text(result.content[0])
            page = await read(
                client, "search_documents", query="intake", project_id="42"
            )
            assert page["Items"] == []

    asyncio.run(check())
    assert len(session.calls) == 2
    assert session.calls[0][1].endswith("/projects/42/contacts")
    method, url, kwargs = session.calls[1]
    assert method == "GET" and url.endswith("/DocumentSearch")
    assert kwargs["params"] == {
        "searchTerm": "intake",
        "projectId": "42",
        "limit": 50,
        "offset": 0,
    }


@pytest.mark.parametrize("interrupted", [False, True])
def test_invoice_pages_cover_201_records_or_report_partial(monkeypatch, interrupted):
    invoices = [{"invoiceId": str(i)} for i in range(201)]
    session = Session(
        [
            Response(body={"Items": invoices[:200], "totalCount": 201}),
            Response(status=503)
            if interrupted
            else Response(body={"Items": invoices[200:]}),
            Response(body={"Items": []}),
        ]
    )
    monkeypatch.setattr(server, "_c", lambda: make_client(session))

    async def review():
        async with Client(server.mcp, cache=None) as client:
            first = await read(
                client, "get_project_invoices", project_id="42", limit=200
            )
            assert first["totalCount"] == 201
            assert first["meta"] == {
                "requested_limit": 200,
                "returned": 200,
                "has_more": True,
                "next_offset": 200,
            }
            args = {
                "project_id": "42",
                "limit": 200,
                "offset": first["meta"]["next_offset"],
            }
            result = await client.call_tool("get_project_invoices", args)
            if interrupted:
                assert result.is_error
                assert "UPSTREAM_ERROR" in content_text(result.content[0])
                prompt = await client.get_prompt(
                    "billing_workflow", {"project_id": "42"}
                )
                assert "Mark totals partial" in content_text(prompt.messages[0].content)
                return
            assert not result.is_error
            second = json.loads(content_text(result.content[0]))
            assert first["Items"] + second["Items"] == invoices
            args["offset"] = second["meta"]["next_offset"]
            last = await read(client, "get_project_invoices", **args)
            assert last["meta"]["has_more"] is False
            assert "next_offset" not in last["meta"]

    asyncio.run(review())
    offsets = [kwargs["params"]["offset"] for _, _, kwargs in session.calls]
    assert offsets == ([0, 200] if interrupted else [0, 200, 201])
    assert all(method == "GET" for method, _, _ in session.calls)


def test_archive_and_deadline_deletion_keep_their_distinct_inputs(monkeypatch):
    session = Session([Response(204), Response(204)])
    monkeypatch.setattr(server, "_c", lambda: make_client(session))

    async def check():
        async with Client(server.mcp, cache=None) as client:
            refused = await client.call_tool("archive_project", {"project_id": "42"})
            assert refused.is_error and not session.calls
            archive = await client.call_tool(
                "archive_project", {"project_id": "42", "confirm": True}
            )
            assert not archive.is_error
            deadline = await client.call_tool(
                "delete_project_deadline", {"project_id": "42", "deadline_id": "7"}
            )
            assert not deadline.is_error

    asyncio.run(check())
    assert [(method, url.split("/v2/")[1]) for method, url, _ in session.calls] == [
        ("DELETE", "projects/42"),
        ("DELETE", "projects/42/deadlines/7"),
    ]
