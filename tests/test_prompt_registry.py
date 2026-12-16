"""Check the guidance returned by the in-memory MCP server without vendor calls."""

import ast
import asyncio
import re
import unittest

from mcp import Client
from mcp.types import TextContent, TextResourceContents

from filevine_mcp import server


async def _guidance():
    async with Client(server.mcp, cache=None) as client:
        tools = {t.name: t.input_schema for t in (await client.list_tools()).tools}
        prompts = {}
        for prompt in (await client.list_prompts()).prompts:
            args = {a.name: "42" for a in prompt.arguments or []}
            result = await client.get_prompt(prompt.name, arguments=args)
            parts = []
            for message in result.messages:
                assert isinstance(message.content, TextContent)
                parts.append(message.content.text)
            body = "\n".join(parts)
            prompts[prompt.name] = (prompt.description or "") + "\n" + body
        resources = (await client.list_resources()).resources
        notes = await client.read_resource("filevine://security-notes")
        assert isinstance(notes.contents[0], TextResourceContents)
        return tools, prompts, resources, notes.contents[0].text


class TestPromptRegistry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools, cls.prompts, cls.resources, cls.notes = asyncio.run(_guidance())

    def test_every_call_matches_its_registered_schema(self):
        self.assertEqual(len(self.prompts), 3)
        for name, text in self.prompts.items():
            with self.subTest(prompt=name):
                # Keep calls in inline code so a new bare tool or argument cannot slip by.
                examples = re.findall(r"`([^`]+)`", text)
                self.assertTrue(examples)
                prose = re.sub(r"`[^`]+`", "", text)
                self.assertNotRegex(prose, r"\b\w+_\w+\b|\w+\s*=")
                for example in examples:
                    call = ast.parse(example, mode="eval").body
                    self.assertIsInstance(call, ast.Call)
                    self.assertIsInstance(call.func, ast.Name)
                    self.assertFalse(call.args, example)
                    self.assertIn(call.func.id, self.tools)
                    schema = self.tools[call.func.id]
                    keys = {kw.arg for kw in call.keywords}
                    self.assertEqual(len(keys), len(call.keywords), example)
                    self.assertLessEqual(
                        keys, set(schema.get("properties", {})), example
                    )
                    self.assertLessEqual(set(schema.get("required", [])), keys, example)

    def test_public_resource_and_prompt_descriptions(self):
        self.assertEqual(len(self.resources), 6)
        for resource in self.resources:
            self.assertTrue(resource.title and resource.description)
            self.assertNotRegex(resource.description or "", r"\b\w+_\w+\b|\w+\s*=")
        for text in self.prompts.values():
            for uri in re.findall(r"filevine://[\w-]+", text):
                self.assertIn(uri, {str(r.uri) for r in self.resources})

    def test_confirmation_sections_match_signatures_exactly(self):
        gated = {
            name
            for name, schema in self.tools.items()
            if "confirm" in schema.get("properties", {})
        }
        destructive = {
            n for n in gated if n.startswith(("archive_", "delete_", "remove_"))
        }
        financial = gated - destructive
        self.assertEqual((len(destructive), len(financial)), (15, 6))
        self.assertIn("21 tools require `confirm=True`", self.notes)
        self.assertEqual(set(re.findall(r"\b(\w+)\s*=", self.notes)), {"confirm"})
        self.assertEqual(
            set(re.findall(r"^- `(\w+)`", self.notes, re.M)),
            gated | {"delete_project_deadline"},
        )
        first, second = self.notes.split("### Financial Operations (6 tools)")
        second, ungated = second.split("### Deletes without a confirmation parameter")
        self.assertEqual(
            re.findall(r"^- `(\w+)`", ungated, re.M), ["delete_project_deadline"]
        )
        self.assertIn("### Destructive Operations (15 tools)", first)
        self.assertCountEqual(re.findall(r"^- `(\w+)`", first, re.M), destructive)
        self.assertCountEqual(re.findall(r"^- `(\w+)`", second, re.M), financial)
        for name in (
            "create_invoice",
            "update_invoice",
            "mark_invoice_sent",
            "set_project_rate_schedule",
        ):
            self.assertNotIn("confirm", self.tools[name]["properties"])

    def test_project_scope_and_incomplete_search_results(self):
        text = self.prompts["intake_triage"]
        self.assertIn("get_project_contacts(project_id='42')", text)
        self.assertIn("search_documents(query='intake', project_id='42')", text)
        self.assertIn("ask for one", text)
        self.assertIn("does not prove a document is absent", text)

    def test_billing_does_not_infer_line_items_or_zero_from_missing_data(self):
        for name in ("daily_briefing", "billing_workflow"):
            text = self.prompts[name]
            self.assertIn("get_project_billing_vitals(project_id=", text)
            self.assertIn("get_project_invoices(project_id=", text)
            self.assertIn("cannot enumerate", text)
        self.assertIn("missing amounts as unknown", self.prompts["daily_briefing"])
        billing = self.prompts["billing_workflow"]
        self.assertIn(
            "get_billing_item(project_id='42', billing_item_id=item)", billing
        )
        self.assertIn("If IDs or totals are missing", billing)
        self.assertIn("Never infer zero", billing)
        self.assertIn("wait for explicit approval before each action", billing)
        self.assertIn("lack that flag", billing)
        self.assertNotIn("all financial write operations", billing.lower())
