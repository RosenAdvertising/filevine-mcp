"""Keep the documented Filevine surface aligned with the in-process server."""

import asyncio
import json
from pathlib import Path
import re

from mcp import Client
from mcp.types import TextResourceContents

from fakes import Response, Session, make_client
from filevine_mcp import __version__, server
from test_logging_privacy import CONFIRMATION_GATES

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def table(name):
    section = README.split(f"<!-- {name}:start -->")[1].split(f"<!-- {name}:end -->")[0]
    entries = {}
    for line in section.splitlines():
        if line.startswith("| `"):
            key, *values = [cell.strip() for cell in line.strip("|").split("|")]
            key = key.strip("`")
            assert key not in entries
            entries[key] = values
    return entries


def test_registry_and_readme_agree_on_effects_and_inputs():
    async def check():
        async with Client(server.mcp, cache=None) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            prompts = (await client.list_prompts()).prompts
            resources = (await client.list_resources()).resources
            templates = (await client.list_resource_templates()).resource_templates
            response = await client.read_resource("filevine://capabilities")
            assert isinstance(response.contents[0], TextResourceContents)
            data = json.loads(response.contents[0].text)
            assert data["counts"] == {
                "R": 71,
                "W": 60,
                "D": 16,
                "U": 0,
                "prompts": 3,
                "resources": 6,
            }
            assert data["version"] == __version__ == "0.4.0"
            assert table("resources").keys() == (
                {str(r.uri) for r in resources} | {t.uri_template for t in templates}
            )
            documented_prompts = table("prompts")
            assert documented_prompts.keys() == {p.name for p in prompts}
            for p in prompts:
                assert (
                    re.findall(r"`(\w+)`", documented_prompts[p.name][0])
                    == data["prompts"][p.name]
                )
            documented = table("tools")
            assert data["tools"].keys() == tools.keys() == documented.keys()
            expected_confirm = {name for name, _ in CONFIRMATION_GATES}
            assert len(expected_confirm) == 21
            for name, tool in tools.items():
                props = tool.input_schema["properties"]
                assert tool.title and all(p.get("description") for p in props.values())
                hints = tool.annotations
                assert hints is not None
                assert hints.open_world_hint is True
                if name.startswith(("get_", "list_", "search_")):
                    effect = "Read"
                    assert (
                        hints.read_only_hint
                        and hints.idempotent_hint
                        and not hints.destructive_hint
                    )
                elif name.startswith(("archive_", "delete_", "remove_")):
                    effect = "Delete"
                    assert hints.destructive_hint and not hints.read_only_hint
                else:
                    effect = "Write"
                    assert not hints.read_only_hint
                    if name.startswith(("update_", "set_")):
                        assert hints.destructive_hint and hints.idempotent_hint
                    if name.startswith("create_payment"):
                        assert hints.destructive_hint and not hints.idempotent_hint
                assert data["tools"][name]["class"] == effect[0]
                assert documented[name][0] == effect
                assert ("confirm" in props) == (name in expected_confirm)
                assert documented[name][2] == (
                    "Yes" if name in expected_confirm else "No"
                )
                if name in expected_confirm:
                    assert props["confirm"]["type"] == "boolean"
                    assert props["confirm"]["default"] is False

    asyncio.run(check())


def test_local_write_schema_uses_registered_parameters_only(monkeypatch):
    session = Session([])
    monkeypatch.setattr(server, "_c", lambda: make_client(session))

    async def check():
        async with Client(server.mcp, cache=None) as client:
            schema = await client.read_resource("filevine://schema/project")
            assert isinstance(schema.contents[0], TextResourceContents)
            data = json.loads(schema.contents[0].text)
            assert set(data["tools"]) == {"create_project", "update_project"}
            assert data["tools"]["update_project"]["required"] == ["project_id"]
            assert "fields_json" in data["tools"]["create_project"]["properties"]

    asyncio.run(check())
    assert not session.calls


def test_readme_invoice_example_matches_offline_result(monkeypatch):
    first = " ".join(README.split()[:150])
    assert "utm_campaign=filevine-mcp" in README.splitlines()[0]
    assert 'get_project_invoices(project_id="42", limit=50, offset=0)' in first
    assert '"invoiceId": "17"' in first
    example = json.loads(README.split("```json\n")[1].split("```")[0])
    session = Session([Response(body={"Items": example["Items"]})])
    monkeypatch.setattr(server, "_c", lambda: make_client(session))
    assert (
        json.loads(server.get_project_invoices(project_id="42", limit=50, offset=0))
        == example
    )
    assert session.calls[0][1].endswith("/billing/projects/42/invoices")


def test_package_version_and_environment_metadata():
    registry = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    (package,) = registry["packages"]
    assert package["version"] == registry["version"] == __version__
    assert package["transport"]["type"] == "stdio"
    for name in ("pyproject.toml", "uv.lock"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert f'name = "filevine-mcp"\nversion = "{__version__}"' in text
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    keys = set(re.findall(r"^([A-Z_]+)=", env, re.M))
    assert keys == {item["name"] for item in package["environmentVariables"]}
    assert keys == set(
        re.findall(r"^\| `([A-Z_]+)` +\|", README.split("### Error handling")[0], re.M)
    )
