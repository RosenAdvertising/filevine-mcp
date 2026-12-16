"""Offline pytest contract for an MCPServer. Configure only the block below.

Supply a gold_adapter fixture that returns an async context manager factory.
factory(CONTRACT) yields an object with server (the real in-process MCPServer),
client (initialized in-memory session), prompt_samples and tool_samples keyed by
name, and mutations (an append-only list recorded by the mock vendor). Its
async error_probe(code, marker) exercises the server with a simulated failure
and returns the public error text. Use synthetic inputs only. Optional fields
are metadata (tool name to group/pagination constants), stdio (module:entry),
stdio_env (synthetic values), readme (Markdown text), name and version.
UNAVAILABLE lists retired names, never live tools. Only sampled reads are
called against the offline mock. No live resource is fetched.
"""

import ast
import asyncio
from collections import Counter
from contextlib import ExitStack, redirect_stderr
from hashlib import sha256
import inspect
import io
import json
import logging
from pathlib import Path
import re
import socket
import sys
from unittest.mock import patch

CONTRACT = {
    "package": "filevine_mcp", "vendor": "filevine",
    "GLOSSARY": set(), "UNAVAILABLE": set(), "READ_POST_ALLOWLIST": set(),
    "WAIVERS": [], "docs": (), "protocol": "2025-11-25",
}

# ----- Shared contract below this line -----
DIGESTS = {
    "4663f8a613799c85f964c3fc5aab100e9d8224a2870c1e24fa97a96668f2a6ab",
    "dfb6680fc01b7a3c1f9f6156a5c52bb90065e68200e21854f5de7ed0134c7cd2",
    "685ec6bb7a54f66616ccff7373f27f4a1292b01860c4dd45954ca286b5e812c1",
    "ef0cab115e46c08b904d1c54a2460a18ff29661bc4d7988f0555cd9394172a7d",
    "7a956318ec1d96b50a967c9d861c2df4d5f0e0f539de0d11814da960c97ad18f",
    "750bd39768d2b52a276a0f16e37e8d89cc51808ed2aee34292a613728c215aec",
    "d64d7197dff235323da087b13e122219b17852a175d3a796e297e04f2e8b62cf",
    "3f40462915a3e6026a4d790127b95ded4d870f6ab18d9af2fcbc454168255237",
    "7ce6fb2138746d68583f3863a7f5833f8610cd6cd5138d1d761783c4d29fe666",
    "1801e92d74034ee202e4f94c1d2c8466fab5261224b050b17476fe1fb735fa14",
    "5eb2ce291c7d227dd684ec83f9ddc05776e2fe9a0c4e62927b4592383e66fb28",
    "a5e7c002443743c5836758c7d1cd8ddefd9fcf2061daa0efaac683fb99966057",
    "693b286515bd1dd00865e7b60e4e53556537bbe4b1cc90ab608d94eb7c56fdc6",
    "2ef4cf1859e8e93f44a120df53ea3e47f6ca31b1b0ebe1247e246bf2b625fae9",
    "6bd3e8a8875cd85147520e6ccf76b5691df64840865363ad878bfdfafc0631f4",
    "84985383f0754b052d0666be08ba1db5a1bb8ca5c20d6bac8bce211a5b308d24",
    "4f6f9cd3c326241103d451520366a9f6b6da16bab3c5f0a424c247d22509152b",
    "6f216e33c5cf9add9d70e7cd8c28e3dafe27e7723ea93918b27c60f118532154",
    "57de4cf40144bdf7d00010f2f5557a7d642c2b9705309bfade167dd313e2ca93",
    "329ca0527b1bef4e77d39d83af99c698839f186b5ad2f02985ffdba2460c72e5",
    "01d37e41891ba39795db77d8fceef46ab04da719e2f2ffbdfc2037e7c0ead5b0",
}

HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
PAGING = {"page", "page_size", "per_page", "limit", "top", "offset", "skip", "cursor"}
REFERENCES = {"capabilities": "application/json", "guide/workflows": "text/markdown",
              "reference/safety": "text/markdown"}
CODES = ("AUTH_FAILED", "PERMISSION_DENIED", "NOT_FOUND", "VALIDATION_ERROR",
         "RATE_LIMITED", "UPSTREAM_ERROR", "TIMEOUT", "UNSUPPORTED")
VERBS = ("list|get|search|find|create|add|update|set|delete|remove|void|cancel|purge|"
         "send|run|start|submit|upload|download|assign|generate|request|who|fetch|"
         "post|edit|patch|archive|query|retrieve|initiate|record|transfer|approve|pay")
TOKEN = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
HEADING = re.compile(r"(?mi)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?"
                     r"(Goal|Steps|Coverage|Output|Limits)\b(?:\*\*)?[ \t]*(?:[:.][ \t]*(?:\*\*)?|$)")
BANNED = re.compile(
    r"(?i)\b(?:full (?:access|crud)|complete access|all operations|everything|unlimited|"
    r"powerful|seamless|comprehensive|robust|best-in-class|cutting-edge|effortless|blazing|"
    r"sec-[a-z]|f0\d|p\d+-\d+|t\d+[a-z]|r\d{2}|tg-\d+|v2-\d{4}-\d{2}-\d{2})\b|"
    r"/(?:users/|home/[^/]+/|private/tmp)|[a-z]:\\users\\|\.claude\b|fix/op|mcp>=1\b|\b1\.30\b")
CLASS_DELETE = re.compile(r"^(?:experimental_|batch_)*(?:delete|remove|void|cancel|purge|"
                          r"destroy|erase|revoke|wipe|drop)_")
MUTATING_NAME = re.compile(
    r"^(?:experimental_|batch_)*(?:create|update|add|set|patch|put|post|edit|send|submit|"
    r"upload|assign|pay|refund|charge|initiate|start|publish|dispatch|invite)_")


def check(ok, rule, where, message):
    if not ok:
        raise AssertionError(f"{rule} {where} · {message}")


def hygiene(text, where):
    check(not BANNED.search(text), "C-05", where, "prohibited phrase or internal identifier")
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    tokens = set(words) | {" ".join(pair) for pair in zip(words, words[1:])}
    tokens.update(re.findall(r"[a-z]+/[a-z-]*|[a-z]+/", text.lower()))
    tokens.update(re.findall(r"[a-z]+/", text.lower()))
    tokens.update(re.sub(r"\d+", "#", word) for word in words)
    tokens.update(re.findall(r"[a-z]+", text.lower()))
    for token in tokens:
        digest = sha256(token.encode()).hexdigest()
        check(digest not in DIGESTS, "C-05", where, "blocked token #" + digest[:10])
    for url in re.findall(r"https?://[^\s<>]+", text, re.I):
        check(any(url.startswith(prefix.rstrip("/") + "/") for prefix in CONTRACT["docs"]),
              "C-05", where, "URL outside documentation")


def call_args(tail, where):
    """Parse a balanced, keyword-only citation without executing any expression."""
    depth = 0
    quote = ""
    escaped = False
    for i, ch in enumerate(tail):
        if quote:
            if not escaped and ch == quote:
                quote = ""
            escaped = not escaped and ch == "\\"
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if not depth:
                source = re.sub(r"<[^<>\n]+>|…", "...", tail[:i+1])
                try:
                    expr = ast.parse("f" + source, mode="eval").body
                except SyntaxError:
                    raise AssertionError(f"C-02 {where} · malformed call") from None
                check(isinstance(expr, ast.Call) and not expr.args and
                      all(k.arg for k in expr.keywords), "C-02", where, "use named parameters")
                check(len({k.arg for k in expr.keywords}) == len(expr.keywords),
                      "C-02", where, "duplicate parameter")
                return {k.arg: k.value for k in expr.keywords}
    raise AssertionError(f"C-02 {where} · unterminated call")


def prose_args(tail, where):
    """Bind explicit assignments only to this mention, stopping at the next call."""
    lead = re.match(r"\s*,?\s*(?:with|passing|using)\s*:?\s*", tail, re.I)
    if not lead:
        return None
    text = re.split(r"(?<=[.?!])\s|\n(?![ \t]*[-*])|;|\bthen\b|"
                    r"\b[a-z]\w*_\w+\s*(?:\(|with\b|passing\b)", tail[lead.end():], maxsplit=1)[0]
    text = re.sub(r'''"[^"]*"|'[^']*'|<[^>]*>|\{[^{}]*\}''', "…", text)
    keys = re.findall(r"(?:^|,|\band\b|\n\s*[-*])\s*`?([a-z]\w*)`?\s*(?:=|:|\bset to\b)", text)
    if not keys:
        return None
    check(len(keys) == len(set(keys)), "C-02", where, "duplicate parameter")
    return dict.fromkeys(keys)


def citations(text, tools, glossary, where):
    hygiene(text, where)
    allowed = set(glossary).union(*(t["properties"] for t in tools.values()))
    cited = set()
    for m in re.finditer(r"\b[a-z][a-z0-9_]*\b", text):
        name = m[0]
        before = text[max(0, m.start()-25):m.start()]
        tail = text[m.end():]
        quoted = before.endswith("`") and tail.startswith("`")
        call = tail.startswith(("(", "`(")) or re.match(r"`?[ \t]+\(\s*(?:\w+\s*=|\))", tail)
        explicit = re.search(r"\b(?:call|invoke|execute|tool|run|use)\s+`?$", before, re.I)
        if name not in tools:
            suspect = (TOKEN.fullmatch(name) and
                       (explicit or ((quoted or re.match(rf"(?:{VERBS})_", name)) and name not in allowed)))
            check(not (call or suspect), "C-01", where, f"unknown tool {name}")
            continue
        cited.add(name)
        after = tail.lstrip("` \t")
        given = call_args(after, where + "/" + name) if call else prose_args(tail.lstrip("`"), where + "/" + name)
        if given is None:
            continue
        schema = tools[name]
        for key in given.keys() - schema["properties"].keys():
            check(False, "C-02", where, f"{name} unknown parameter {key}")
        if not call and given.keys() == {"confirm"}:
            continue  # Legacy retry reminder, not a complete example.
        for key in set(schema.get("required", [])) - given.keys():
            check(False, "C-02", where, f"{name} missing {key}")
        for key, value in given.items():
            choices = schema["properties"][key].get("enum")
            if choices and isinstance(value, ast.Constant) and value.value is not Ellipsis:
                check(value.value in choices, "C-02", where, f"{name} invalid {key}")
    return cited


def check_prompt(text, tools, glossary, where):
    check(len(text) <= 4000, "C-08", where, "body exceeds 4000 characters")
    cited = citations(text, tools, glossary, where)
    lists = {n for n in cited if n.startswith(("list_", "search_"))}
    headings = list(HEADING.finditer(text))
    names = [m[1].lower() for m in headings]
    expected = ["goal", "steps", "coverage", "output", "limits"]
    if not lists and "coverage" not in names:
        expected.remove("coverage")
    check(names == expected, "C-08", where, "expected " + ", ".join(expected))
    blocks = {m[1].lower(): text[m.end():n.start() if n else None].strip()
              for m, n in zip(headings, headings[1:] + [None])}
    check(all(blocks.values()), "C-08", where, "empty section")
    coverage = blocks.get("coverage", "").lower()
    check(len(cited) >= 2 or (lists and re.search(r"\b(?:next|until|each page|every page)\b", coverage)),
          "C-08", where, "workflow needs two tools or a multi-page traversal")
    for name in lists:
        paging = PAGING.intersection(tools[name]["properties"])
        check("partial" in coverage and (not paging or any(re.search(rf"\b{p}\b", coverage) for p in paging)),
              "C-08", where, f"{name} needs partial and paging guidance")
        if not paging.intersection({"page", "cursor", "skip", "offset"}):
            check(not re.search(r"\b(?:all|entire|every|full)\b", blocks["steps"], re.I)
                  and (not paging or "up to" in coverage), "C-08", where, f"{name} capped read")


def instructions(text, classes):
    check(text and len(text.encode()) <= 4096, "C-04", "instructions", "missing or over 4096 bytes")
    lead = re.split(r"\r?\n[ \t]*\r?\n", text, maxsplit=1)[0].lower()
    check(0 < len(lead) <= 512, "C-04", "instructions", "lead must fit in 512 characters")
    opening = re.split(r"[.;\n]", lead, maxsplit=1)[0].strip()
    scope = (re.search(r"\bread[- ]only (?:mcp )?(?:server|integration|connector|service|access)\b|"
                       r"\b(?:server|mcp|connector|integration|service|all tools|this) "
                       r"(?:(?:is|are|remains?|offers?|provides?) )?(?:strictly )?read[- ]only\b|"
                       r"\bno writes?\b", lead)
             or re.search(r"(?:^|[,:(—–]\s*)read[- ]only\b(?! (?:for|on)\b)", opening))
    if {"W", "D"}.intersection(classes.values()):
        check(not scope, "I-05", "lead", "read-only claim conflicts with mutations")
    else:
        check(re.search(r"\bread[- ]only\b", lead), "I-05", "lead", "missing read-only scope")
    if "D" in classes.values():
        check(re.search(r"\bdeletes?\b", lead) and not re.search(r"\b(?:no|zero) deletes?\b", lead),
              "I-05", "lead", "missing or contradictory delete warning")
    if any(n.startswith(("list_", "search_")) for n in classes):
        check(re.search(r"\b(?:pages?|partial)\b", lead), "I-05", "lead", "missing page or partial")


def plain(obj):
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return obj


async def invoke(obj, method, *args):
    result = getattr(obj, method)(*args)
    return plain(await result if inspect.isawaitable(result) else result)


async def listing(obj, kind):
    result = await invoke(obj, "list_" + kind)
    if isinstance(result, dict):
        check(not result.get("nextCursor"), "C-01", kind, "provide a complete listing via adapter")
        result = result[kind]
    rows = {}
    for item in result:
        item = plain(item)
        key = str(item["uri"] if kind == "resources" else item["name"])
        check(key not in rows, "C-01", kind, f"duplicate {key}")
        rows[key] = item
    return rows


def schema(tool):
    return tool.get("inputSchema", tool.get("input_schema"))


def hints(tool):
    return plain(tool.get("annotations")) or {}


def mime(resource):
    return resource.get("mimeType", resource.get("mime_type"))


def prompt_args(prompt):
    return [arg["name"] for arg in prompt.get("arguments") or []]


def classify(name, tool):
    description = (tool.get("description") or "").strip()
    check(name not in CONTRACT["UNAVAILABLE"] and not re.search(
        r"^(?:unavailable|unsupported)\b|\[not in [^\]]+\]|\bfails?[- ]loud(?:ly)?\b|"
        r"\b(?:unimplemented|stub)\b|does not support .{1,50}\. returns instructions", description, re.I),
        "C-12", name, "deregister unavailable operation")
    ann = hints(tool)
    for hint in HINTS:
        check(isinstance(ann, dict) and type(ann.get(hint)) is bool, "C-03", name, "missing explicit " + hint)
    delete = CLASS_DELETE.match(name) or (CONTRACT["vendor"], name) in {
        ("filevine", "archive_project"), ("smokeball", "unsubscribe_from_plugin")}
    if delete:
        check(not ann["readOnlyHint"] and ann["destructiveHint"], "C-03", name, "invalid delete hints")
        return "D"
    if name.startswith(("list_", "get_", "search_")):
        check(ann["readOnlyHint"], "C-03", name, "read prefix marked mutating")
    if ann["readOnlyHint"]:
        check(not MUTATING_NAME.match(name), "C-03", name, "mutation marked read-only")
        check(not ann["destructiveHint"], "C-03", name, "destructive read")
        return "R"
    return "W"


def capabilities(app, tools, prompts, resources, classes):
    """Recompute RS-02 from discovery and server constants, never from the served JSON."""
    counts = Counter(classes.values())
    counts["U"] = len(CONTRACT["UNAVAILABLE"])
    result = {
        "name": getattr(app, "name", None) or app.server.name,
        "version": getattr(app, "version", None) or app.server.version,
        "counts": {**{k: counts[k] for k in "RWDU"}, "prompts": len(prompts), "resources": len(resources)},
        "tools": {}, "prompts": {n: prompt_args(p) for n, p in prompts.items()},
        "resources": sorted(resources),
    }
    if counts["U"]:
        result["unavailable"] = sorted(CONTRACT["UNAVAILABLE"])
    for name, tool in tools.items():
        props = schema(tool)["properties"]
        meta = getattr(app, "metadata", {}).get(name, {})
        paging = meta.get("pagination")
        if name.startswith(("list_", "search_")):
            check(paging and paging["class"] in {"PG-A", "PG-B", "PG-C", "PG-D"},
                  "C-09", name, "missing pagination class in server constants")
            params = paging["parameters"]
            check(PAGING.intersection(props) <= params.keys() <= props.keys(),
                  "C-09", name, "paging parameters disagree with input schema")
            for key, bounds in params.items():
                if key in {"limit", "top", "page_size", "per_page"}:
                    check(0 < bounds["default"] <= bounds["maximum"], "C-09", name, "invalid page bounds")
                for field in ("default", "maximum"):
                    if field in props[key]:
                        check(bounds.get(field) == props[key][field], "C-09", name, f"{key} {field} drift")
        result["tools"][name] = {
            "class": classes[name], "group": meta.get("group", name.partition("_")[2] or name),
            "pagination": paging,
        }
    return result


def compare_capabilities(actual, expected):
    for key in actual.keys() | expected.keys():
        check(key in actual and key in expected and
              json.dumps(actual[key], sort_keys=True) == json.dumps(expected[key], sort_keys=True),
              "C-09", "capabilities", f"{key} differs from discovery")


def content(value):
    value = plain(value)
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "\n".join(content(i) for i in value)
    if isinstance(value, dict):
        for key in ("messages", "contents", "content", "text"):
            if key in value:
                return content(value[key])
    raise AssertionError("C-01 expected text content")


def check_retired_roster():
    retired = set(CONTRACT["UNAVAILABLE"])
    vendor = CONTRACT["vendor"]
    if vendor == "clio":
        check(retired == {"create_bill"}, "C-12", vendor, "expected create_bill in UNAVAILABLE")
    if vendor in {"rocketmatter", "cosmolex"}:
        # Pin the sorted names as well as their count. A substitution would
        # otherwise let a retired operation reappear with a live description.
        digest = sha256("\n".join(sorted(retired)).encode()).hexdigest()
        check(len(retired) == 43 and digest == "a791b2431a88d17b1c69d3d379686deccc870a21820fb58956c98483a4b9bdd5",
              "C-12", vendor, "expected the 43 retired operations in UNAVAILABLE")
    return retired


def unavailable_rows(md):
    """Return operation names and line numbers from a separate Markdown table."""
    rows = {}
    section = False
    lines = md.splitlines()
    table = False
    for line_no, line in enumerate(lines, 1):
        if line.startswith("#"):
            section = bool(re.search(r"\b(?:unavailable|unsupported)\b", line, re.I))
        if not line.lstrip().startswith("|"):
            table = False
            continue
        first = line.strip().strip("|").split("|")[0].strip(" *")
        if re.search(r"\b(?:unavailable|unsupported)\b", first, re.I) or (
                section and first.lower() in {"operation", "operations", "name", "tool", "tools", "tool name"}):
            table = line_no < len(lines) and bool(re.fullmatch(
                r"\s*\|(?:\s*:?-+:?\s*\|)+\s*", lines[line_no]))
        elif table:
            for name in re.findall(r"\b[a-z][a-z0-9_]*\b", first):
                rows[name] = line_no
    return rows


def check_retired_docs(app, safety, retired):
    if not retired:
        return
    readme = getattr(app, "readme", None)
    if readme is None:
        path = Path(__file__).resolve().parents[1] / "README.md"
        check(path.is_file(), "C-12", "README.md", "missing unavailable table")
        readme = path.read_text(encoding="utf-8")
    rows = set(unavailable_rows(readme))
    check(rows == retired, "C-12", "README.md", f"unavailable table differs: {sorted(rows ^ retired)}")
    missing = retired - set(re.findall(r"\b[a-z][a-z0-9_]*\b", safety))
    check(not missing, "C-12", "reference/safety", f"missing unavailable operations: {sorted(missing)}")


def check_capabilities(actual, expected, schemas):
    # Older resources may report parameter presence. Check it only when published.
    check(isinstance(actual, dict) and isinstance(actual.get("tools"), dict),
          "C-09", "capabilities", "expected tools keyed by name")
    for name, entry in actual["tools"].items():
        check(isinstance(entry, dict), "C-09", name, "expected tool metadata")
        if name in schemas and "confirm" in entry:
            expected["tools"][name]["confirm"] = "confirm" in schemas[name]["properties"]
    if "unavailable" in actual:
        expected.setdefault("unavailable", [])
    compare_capabilities(actual, expected)


async def check_read_samples(app, classes):
    for name, sample in getattr(app, "tool_samples", {}).items():
        if classes.get(name) != "R":
            continue
        result = await invoke(app.client, "call_tool", name, sample)
        check(not app.mutations, "C-03", name, "read mutated vendor")
        if isinstance(result, dict):
            check(not result.get("isError", result.get("is_error")), "C-03", name, "read sample failed")


async def check_registry(app):
    retired = check_retired_roster()
    live = {}
    for kind in ("tools", "prompts", "resources"):
        direct = await listing(app.server, kind)
        served = live[kind] = await listing(app.client, kind)
        check(direct.keys() == served.keys(), "C-01", kind, "server/client registry drift")
        for name, row in served.items():
            if kind == "tools":
                classify(name, direct[name])
            fields = {"tools": (schema, hints), "prompts": (prompt_args,), "resources": (mime,)}[kind]
            for field in fields:
                check(field(row) == field(direct[name]), "C-01", name, f"{field.__name__} drift")
    tools, prompts, resources = (live[k] for k in ("tools", "prompts", "resources"))
    check(tools and 3 <= len(prompts) <= 8, "C-08", "registry", "check tool and prompt counts")
    classes = {n: classify(n, t) for n, t in tools.items()}
    schemas = {n: schema(t) for n, t in tools.items()}
    glossary = set(CONTRACT["GLOSSARY"]) | prompts.keys()
    lead = app.server.instructions
    instructions(lead, classes)
    check(len(citations(lead, schemas, glossary, "instructions")) <= 12,
          "C-04", "instructions", "more than 12 tool names")
    for kind, entries in live.items():
        for name, item in entries.items():
            hygiene(name, kind)
            citations(item.get("description") or "", schemas, glossary, name)
    for name, prompt in prompts.items():
        args = prompt.get("arguments") or []
        required = {arg["name"] for arg in args if arg.get("required")}
        check(len(required) <= 5, "PR-11", name, "more than five required arguments")
        sample = app.prompt_samples.get(name, {})
        check(set(prompt_args(prompt)) == sample.keys(), "C-08", name, "supply a sample for every argument")
        allowed = glossary | sample.keys()
        for arg in args:
            citations(arg.get("description") or "", schemas, allowed, name)
        for inputs in ({k: sample[k] for k in required}, sample):
            response = await invoke(app.client, "get_prompt", name, inputs)
            check_prompt(content(response), schemas, allowed, name)
    prefix = CONTRACT["vendor"] + "://"
    bodies = {}
    for path, expected in REFERENCES.items():
        uri = prefix + path
        check(uri in resources and mime(resources[uri]) == expected, "C-09", uri, f"expected {expected}")
        bodies[path] = content(await invoke(app.client, "read_resource", uri))
        hygiene(bodies[path], uri)
        if path != "capabilities":
            check(bodies[path].strip(), "C-09", uri, "empty reference")
            allowed = glossary | retired if path == "reference/safety" else glossary
            citations(bodies[path], schemas, allowed, uri)
    if prefix + "security-notes" in resources:
        alias = prefix + "security-notes"
        check(mime(resources[alias]) == "text/markdown" and
              content(await invoke(app.client, "read_resource", alias)) == bodies["reference/safety"],
              "C-09", alias, "safety alias drift")
    check_retired_docs(app, bodies["reference/safety"], retired)
    check_capabilities(json.loads(bodies["capabilities"]),
                       capabilities(app, tools, prompts, resources, classes), schemas)
    check(not app.mutations, "C-03", "discovery", "unexpected mutation")
    await check_read_samples(app, classes)
    return tools


async def errors(app):
    marker = "synthetic-redaction-probe"
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    logger = logging.getLogger()
    logger.addHandler(handler)
    try:
        with redirect_stderr(output):
            for code in CODES:
                message = await app.error_probe(code, marker)
                check(re.fullmatch(rf"{code}: [^:\n]+\. [^\n]+[.!]", message),
                      "C-13", code, "expected safe explanation and next step")
                output.write(message)
    finally:
        logger.removeHandler(handler)
    check(not re.search(r"synthetic-redaction-probe|authorization\s*:|bearer |traceback|https?://",
                        output.getvalue(), re.I), "C-13", "logs/errors", "unredacted detail")


def frame(line):
    try:
        value = json.loads(line)
    except ValueError:
        raise AssertionError("C-07 stdout · invalid JSON") from None
    check(isinstance(value, dict) and value.get("jsonrpc") == "2.0" and
          (isinstance(value.get("method"), str) or
           ("id" in value and (("result" in value) != ("error" in value)))),
          "C-07", "stdout", "invalid JSON-RPC frame")
    return value


# Run the real entry point in a separate interpreter with only test settings.
BOOT = """
import importlib, runpy, socket, sys
def offline(*args, **kwargs):
    raise AssertionError("external connection")
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = socket.getaddrinfo = offline
module, _, entry = sys.argv[1].partition(":")
if entry:
    getattr(importlib.import_module(module), entry)()
else:
    runpy.run_module(module, run_name="__main__")
"""


async def stdio(app, tools):
    target = getattr(app, "stdio", CONTRACT["package"] + ".server")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-B", "-c", BOOT, target, env=getattr(app, "stdio_env", {}),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=4_000_000)

    async def send(method, params, request_id=None):
        request = dict(jsonrpc="2.0", method=method, params=params)
        if request_id is not None:
            request["id"] = request_id
        proc.stdin.write((json.dumps(request) + "\n").encode())
        await proc.stdin.drain()
        if request_id is not None:
            while True:
                response = frame(await proc.stdout.readline())
                if response.get("id") == request_id:
                    check("result" in response, "C-07", method, "request failed")
                    return response["result"]

    try:
        await send("initialize", {"protocolVersion": CONTRACT["protocol"], "capabilities": {},
                                  "clientInfo": {"name": "contract", "version": "1"}}, 1)
        await send("notifications/initialized", {})
        result = await send("tools/list", {}, 2)
        seen = set()
        request_id = 2
        while True:
            for tool in result.get("tools", []):
                name = tool["name"]
                classify(name, tool)
                check(name in tools and name not in seen and hints(tool) == hints(tools[name]),
                      "C-03", name, "stdio tool or annotation drift")
                seen.add(name)
            if not result.get("nextCursor"):
                break
            request_id += 1
            result = await send("tools/list", {"cursor": result["nextCursor"]}, request_id)
        check(seen == tools.keys(), "C-07", "tools/list", "incomplete stdio registry")
        proc.stdin.close()
        async for line in proc.stdout:
            frame(line)
        check(await proc.wait() == 0, "C-07", "stdio", "abnormal exit")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def run_contract(factory):
    with ExitStack() as stack:
        for owner, attr in ((socket.socket, "connect"), (socket.socket, "connect_ex"),
                            (socket, "create_connection"), (socket, "getaddrinfo")):
            stack.enter_context(patch.object(owner, attr, side_effect=AssertionError("external connection")))
        async with factory(CONTRACT) as app:
            tools = await check_registry(app)
            await errors(app)
            await stdio(app, tools)


def test_gold_standard_contract(gold_adapter):
    asyncio.run(asyncio.wait_for(run_contract(gold_adapter), timeout=10))


def test_negative_controls():
    tools = {
        "create_lead": {"properties": {"full_name": {}}, "required": ["full_name"]},
        "create_agent": {"properties": {"name": {}, "agent_type": {}, "system_prompt": {}},
                         "required": ["name"]},
        "list_tasks": {"properties": {"limit": {}}},
    }
    capped = ("Goal: Review\nSteps: Read all list_tasks(limit=2) and create_lead(full_name=<name>).\n"
              "Coverage: Up to limit, partial.\nOutput: Table.\nLimits: Review.")
    controls = [
        ("C-01", citations, ("list_billing_items()", tools, (), "sample")),
        ("C-02", citations, ("create_lead(name=…)", tools, (), "sample")),
        ("C-02", citations, ("create_agent(agent_type=…, system_prompt=…)", tools, (), "sample")),
        ("C-03", classify, ("get_example", {"annotations": {"readOnlyHint": True}})),
        ("C-12", classify, ("missing_example", {"description": "UNAVAILABLE: no endpoint"})),
        ("C-08", check_prompt, (capped, tools, (), "sample")),
        ("C-09", compare_capabilities, ({"counts": {"R": 2}}, {"counts": {"R": 1}})),
        ("C-07", frame, ("unframed output",)),
        ("C-05", hygiene, ("unlimited", "sample")),
    ]
    for rule, checker, args in controls:
        try:
            checker(*args)
        except AssertionError as failure:
            if str(failure).startswith(rule + " "):
                continue
            raise
        raise AssertionError(f"C-16 {checker.__name__} missed {rule}")
