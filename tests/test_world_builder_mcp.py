"""World Builder MCP server (spec 101 acceptance criteria 1-10; spec 97
criteria 10 and 20; ADR-0012 decisions 10, 12, 23, 28, 30).

Three ways in:

- raw newline-delimited JSON-RPC over the stdio of a spawned
  `python -m engine.world_builder.mcp` (criteria 1, 2, 3, 5, 6, 7, 8, 9, 10);
- the official MCP Python SDK client over the same stdio (the first of the
  two hosts of criterion 4);
- the official TypeScript SDK client, through
  `tools/wb_mcp_node_host_check.mjs` (the second host), run when
  `WB_MCP_NODE_SDK_DIR` names a directory where `@modelcontextprotocol/sdk`
  is installed; the SDK is not a dependency of this repository;

and in-process tests of the dispatcher and the tool handlers.
"""

from __future__ import annotations

import asyncio
import datetime
import http.client
import http.server
import io
import json
import logging
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

from engine.config.loader import load_config_from_string
from engine.world_builder.editor import companion_fixes as companion_fixes_mod
from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import registry
from engine.world_builder.editor import routes as routes_mod
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.mcp import SERVER_NAME, content
from engine.world_builder.mcp.protocol import (
    INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, LATEST_PROTOCOL_VERSION, METHOD_NOT_FOUND,
    PARSE_ERROR, PROTOCOL_VERSIONS, RESOURCE_NOT_FOUND,
)
from engine.world_builder.mcp.protocol import dumps as protocol_dumps
from engine.world_builder.mcp import __main__ as mcp_main
from engine.world_builder.mcp import server as mcp_server
from engine.world_builder.mcp.server import EditorUiThread, McpServer, tool_result
from engine.world_builder.mcp.tools import ToolHost, result_text

REPO = Path(__file__).resolve().parents[1]
BRIEF_FILE = REPO / "docs" / "spec" / "102-world-builder-learning-path.md"
DEFAULT_WORLD = REPO / "configs" / "prototype_v3_runtime_example.yaml"
TEMPLATE = "prototype_v3_runtime_example"

# Spec 101 §Editor tools, in the order of its table.
EDITOR_TOOLS = [
    "open_session", "get_world_summary", "get_entity", "list_diagnostics", "list_operations",
    "explain_diagnostic", "preview_operations", "apply_preview", "undo_last", "save_draft",
    "list_drafts", "export_world",
]
# Spec 101 §Fee-document tools: handoff 100, not this delivery.
FEE_DOCUMENT_TOOLS = [
    "ingest_local_document", "list_catalogues", "search_catalogue", "get_catalogue_entry",
    "link_billing_extract", "propose_fee_template", "preview_fee_template_import",
]
PROMPTS = ["design_world", "add_party", "fee_from_document"]
MONEY_FACT_WORDS = ["profile and field", "holder", "opening amount", "payment source", "runtime resolution"]


def _default_world() -> dict[str, Any]:
    return yaml.safe_load(DEFAULT_WORLD.read_text(encoding="utf-8"))


ORIGINAL_SEED = _default_world()["scenario"]["seed"]


def _find_key(obj: Any, key: str) -> Any:
    """The first value under `key` anywhere in a JSON object."""
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for value in obj.values():
            found = _find_key(value, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _find_key(value, key)
            if found is not None:
                return found
    return None


def _codes_and_messages(diagnostics: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(d["code"], d["message"]) for d in diagnostics]


def _strict_json(line: Any) -> Any:
    """Parse one stdout line the way a strict JSON parser (a JavaScript host)
    does: UTF-8 without errors, and no bare NaN / Infinity token."""
    def refuse(token: str) -> Any:
        raise AssertionError(f"not JSON: the bare token {token} in {line[:200]!r}")

    text = line.decode("utf-8") if isinstance(line, (bytes, bytearray)) else line
    return json.loads(text, parse_constant=refuse)


# ------------------------------------------------------------- raw stdio host


class RawHost:
    """A host that speaks newline-delimited JSON-RPC to the spawned server and
    keeps every line the server wrote to stdout."""

    def __init__(self, tmp_path: Path, *extra_args: str) -> None:
        self.drafts_dir = tmp_path / "drafts"
        self.stderr_path = tmp_path / "mcp-stderr.log"
        self._stderr = open(self.stderr_path, "wb")
        env = dict(os.environ)
        env[drafts_store.DRAFTS_DIR_ENV] = str(self.drafts_dir)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "engine.world_builder.mcp", *extra_args],
            cwd=str(REPO), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._stderr)
        self.lines: list[bytes] = []
        self._queue: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self._next_id = 0
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.lines.append(line)
            self._queue.put(line)
        self._queue.put(None)

    def send_raw(self, text: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(text.encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def send(self, message: Any) -> None:
        self.send_raw(json.dumps(message))

    def read(self, timeout: float = 90.0) -> Any:
        line = self._queue.get(timeout=timeout)
        assert line is not None, f"the server closed stdout; stderr:\n{self.stderr_text()}"
        return _strict_json(line)

    def request(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        response = self.read()
        assert response.get("id") == self._next_id, response
        return response

    def result(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        response = self.request(method, params)
        assert "result" in response, response
        return response["result"]

    def notify(self, method: str, params: Optional[dict[str, Any]] = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def initialize(self, version: str = "2025-06-18") -> dict[str, Any]:
        result = self.result("initialize", {
            "protocolVersion": version, "capabilities": {},
            "clientInfo": {"name": "raw-test-host", "version": "0"}})
        self.notify("notifications/initialized")
        return result

    def call(self, name: str, arguments: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """`(body, result)` of one tools/call; the body is the JSON text of content[0]."""
        params: dict[str, Any] = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        result = self.result("tools/call", params)
        assert result["content"][0]["type"] == "text"
        body = json.loads(result["content"][0]["text"])
        assert result["structuredContent"] == body
        return body, result

    def close(self) -> int:
        assert self.proc.stdin is not None
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
        code = self.proc.wait(timeout=60)
        self._reader.join(timeout=10)
        self._stderr.close()
        return code

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        if not self._stderr.closed:
            self._stderr.close()

    def stderr_text(self) -> str:
        if not self._stderr.closed:
            self._stderr.flush()
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")

    def assert_stdout_is_only_mcp(self) -> None:
        """Criterion 5: every line on stdout is one JSON-RPC 2.0 message."""
        assert self.lines, "the server wrote nothing"
        for line in self.lines:
            assert line.endswith(b"\n"), line
            parsed = _strict_json(line)
            # One response, or the array that answers a JSON-RPC batch.
            messages = parsed if isinstance(parsed, list) else [parsed]
            assert messages
            for message in messages:
                assert isinstance(message, dict), message
                assert message["jsonrpc"] == "2.0"
                assert "id" in message
                assert ("result" in message) != ("error" in message), message


@pytest.fixture
def host(tmp_path: Path):
    raw = RawHost(tmp_path)
    try:
        yield raw
    finally:
        raw.kill()


def test_stdio_host_reads_previews_and_applies_only_after_confirm(host: RawHost) -> None:
    """Spec 101 criteria 1, 2, 3, 5, 6, 7, 8; spec 97 criteria 10 and 20."""
    # -- criterion 1: initialize ------------------------------------------
    init = host.initialize("2025-06-18")
    assert init["protocolVersion"] == "2025-06-18"
    assert init["serverInfo"]["name"] == SERVER_NAME == "payments-mogul-world-builder"
    assert init["serverInfo"]["version"]
    assert {"tools", "resources", "prompts"} <= set(init["capabilities"])
    assert host.result("ping") == {}

    # -- criterion 2: every editor tool, each with a JSON Schema ------------
    tools = host.result("tools/list")["tools"]
    by_name = {t["name"]: t for t in tools}
    assert list(by_name) == EDITOR_TOOLS
    assert not set(FEE_DOCUMENT_TOOLS) & set(by_name)
    for tool in tools:
        assert tool["description"]
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert set(schema["required"]) <= set(schema["properties"])
        for prop in schema["properties"].values():
            assert prop["description"]
    assert by_name["get_world_summary"]["inputSchema"]["required"] == ["session_id"]
    assert set(by_name["get_entity"]["inputSchema"]["required"]) == {"session_id", "kind", "id"}
    assert "profile_id" in by_name["get_entity"]["inputSchema"]["properties"]
    assert set(by_name["explain_diagnostic"]["inputSchema"]["required"]) == {"session_id", "code"}
    assert set(by_name["preview_operations"]["inputSchema"]["required"]) == {"session_id", "operations"}
    assert set(by_name["apply_preview"]["inputSchema"]["required"]) == {"session_id", "preview_id"}
    assert by_name["apply_preview"]["inputSchema"]["properties"]["confirm"]["type"] == "boolean"
    assert set(by_name["undo_last"]["inputSchema"]["required"]) == {"session_id", "revision", "confirm"}
    assert by_name["undo_last"]["inputSchema"]["properties"]["confirm"]["type"] == "boolean"
    assert by_name["undo_last"]["inputSchema"]["properties"]["revision"]["type"] == "integer"
    assert by_name["export_world"]["inputSchema"]["required"] == ["session_id"]
    assert by_name["list_drafts"]["inputSchema"]["required"] == []

    # -- open, read ---------------------------------------------------------
    opened, result = host.call("open_session", {"template": TEMPLATE})
    assert result["isError"] is False
    session_id = opened["session_id"]
    assert session_id
    assert opened["attached"] is False
    assert "not attached to an editor UI" in opened["note"]
    assert opened["valid"] is True
    assert "yaml_text" not in json.dumps(opened)

    summary, result = host.call("get_world_summary", {"session_id": session_id})
    assert result["isError"] is False
    assert summary["session_id"] == session_id
    assert _find_key(summary, "seed") == ORIGINAL_SEED

    diagnostics, result = host.call("list_diagnostics", {"session_id": session_id})
    assert result["isError"] is False
    assert diagnostics["session_id"] == session_id
    assert diagnostics["valid"] is True and diagnostics["errors"] == []
    assert diagnostics["revision"] == 0
    for warning in diagnostics["warnings"]:
        assert warning["code"].startswith("W_")

    catalog, result = host.call("list_operations", {"session_id": session_id})
    assert result["isError"] is False
    assert catalog["session_id"] == session_id
    names = [op["name"] for op in catalog["operations"]]
    assert "set_scenario" in names
    detailed, _ = host.call("list_operations", {"session_id": session_id, "names": ["set_scenario"]})
    (set_scenario,) = detailed["operations"]
    assert "seed" in set_scenario["arguments"]["properties"]

    # -- criterion 3: a preview does not change the session document -------
    preview, result = host.call("preview_operations", {
        "session_id": session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
    assert result["isError"] is False
    assert preview["session_id"] == session_id
    preview_id = preview["preview_id"]
    assert preview_id and preview["applied"] is False
    assert preview["valid"] is True and preview["validation"]["errors"] == []
    assert preview["diff"] == [
        {"path": "scenario.seed", "change": "changed", "before": ORIGINAL_SEED, "after": 7}]
    for key in ("expanded_operations", "money_facts", "notes", "removed", "rebound", "graph_diff"):
        assert key in preview
    # Spec 101: the route mismatches and companion fixes of the preview. A
    # change of the seed leaves neither.
    assert preview["route_mismatches"] == [] and preview["companion_fixes"] == []
    # Compact: no proposed document, no analysis graph.
    assert "document" not in preview and "analysis" not in preview

    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert _find_key(summary, "seed") == ORIGINAL_SEED
    diagnostics, _ = host.call("list_diagnostics", {"session_id": session_id})
    assert diagnostics["revision"] == 0

    # -- criterion 3 / spec 97 criterion 10: unconfirmed apply is refused ---
    for arguments in (
        {"session_id": session_id, "preview_id": preview_id},
        {"session_id": session_id, "preview_id": preview_id, "confirm": "yes"},
        {"session_id": session_id, "preview_id": preview_id, "confirm": False},
        {"session_id": session_id, "preview_id": preview_id, "confirm": 1},
        {"session_id": session_id, "preview_id": preview_id, "confirm": "true"},
        {"session_id": session_id, "preview_id": preview_id, "confirm_token": "not-the-token"},
    ):
        refused, result = host.call("apply_preview", arguments)
        assert result["isError"] is True, arguments
        assert refused["reason"] == "confirmation_required", arguments
        assert "ask" in refused["message"].lower()
        assert refused["applied"] is False
    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert _find_key(summary, "seed") == ORIGINAL_SEED

    # -- confirm: true applies ---------------------------------------------
    applied, result = host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview_id, "confirm": True})
    assert result["isError"] is False
    assert applied["applied"] is True and applied["session_id"] == session_id
    assert applied["revision"] == 1 and applied["dirty"] is True
    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert _find_key(summary, "seed") == 7

    # The applied preview cannot be applied twice.
    again, result = host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview_id, "confirm": True})
    assert result["isError"] is True and again["reason"] == "stale_preview"

    # -- drafts -------------------------------------------------------------
    saved, result = host.call("save_draft", {"session_id": session_id, "label": "seed seven"})
    assert result["isError"] is False
    assert saved["session_id"] == session_id and saved["draft_id"]
    assert Path(saved["path"]).parent == host.drafts_dir
    drafts, result = host.call("list_drafts")
    assert result["isError"] is False
    assert [d["draft_id"] for d in drafts["drafts"]] == [saved["draft_id"]]
    assert drafts["drafts"][0]["label"] == "seed seven" and drafts["drafts"][0]["valid"] is True
    reopened, _ = host.call("open_session", {"draft_id": saved["draft_id"]})
    assert reopened["session_id"] != session_id
    summary, _ = host.call("get_world_summary", {"session_id": reopened["session_id"]})
    assert _find_key(summary, "seed") == 7

    # -- criterion 7 / spec 97 criterion 20: the brief ----------------------
    resources = host.result("resources/list")["resources"]
    uris = [r["uri"] for r in resources]
    assert "payments-mogul://brief" in uris
    assert "payments-mogul://operations" in uris
    assert f"payments-mogul://session/{session_id}/summary" in uris
    brief = host.result("resources/read", {"uri": "payments-mogul://brief"})["contents"]
    assert len(brief) == 1
    assert brief[0]["uri"] == "payments-mogul://brief"
    assert brief[0]["mimeType"] == "text/markdown"
    assert brief[0]["text"] == BRIEF_FILE.read_bytes().decode("utf-8")

    templates = host.result("resources/templates/list")["resourceTemplates"]
    assert [t["uriTemplate"] for t in templates] == ["payments-mogul://session/{session_id}/summary"]
    served = host.result("resources/read", {"uri": f"payments-mogul://session/{session_id}/summary"})
    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert json.loads(served["contents"][0]["text"]) == summary
    operations = host.result("resources/read", {"uri": "payments-mogul://operations"})["contents"][0]
    assert operations["mimeType"] == "application/json"
    assert "set_scenario" in [op["name"] for op in json.loads(operations["text"])["operations"]]

    # -- criterion 8: prompts -----------------------------------------------
    prompts = host.result("prompts/list")["prompts"]
    assert [p["name"] for p in prompts] == PROMPTS
    for name, arguments in (("design_world", {}), ("add_party", {"kind": "issuer"}), ("fee_from_document", {})):
        prompt = host.result("prompts/get", {"name": name, "arguments": arguments})
        assert prompt["messages"] and prompt["messages"][0]["role"] == "user"
        assert prompt["messages"][0]["content"]["type"] == "text"
        assert "payments-mogul://brief" in prompt["messages"][0]["content"]["text"]

    # -- criterion 5 ---------------------------------------------------------
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()


def test_stdio_host_undoes_only_after_confirm_and_exports_under_the_gate(host: RawHost) -> None:
    """Spec 101 criteria 9 and 10 over stdio."""
    host.initialize()
    opened, _ = host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    assert opened["revision"] == 0 and opened["undo_depth"] == 0

    # -- criterion 10: a valid draft exports YAML the simulation loader loads
    exported, result = host.call("export_world", {"session_id": session_id})
    assert result["isError"] is False
    assert exported["session_id"] == session_id and exported["exported"] is True
    original_yaml = exported["yaml_text"]
    config, _ = load_config_from_string(original_yaml)
    assert config.scenario.seed == ORIGINAL_SEED

    preview, _ = host.call("preview_operations", {
        "session_id": session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
    applied, _ = host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview["preview_id"], "confirm": True})
    assert applied["revision"] == 1 and applied["undo_depth"] == 1
    edited, _ = host.call("export_world", {"session_id": session_id})
    edited_yaml = edited["yaml_text"]
    assert load_config_from_string(edited_yaml)[0].scenario.seed == 7

    def unchanged() -> None:
        diagnostics, _ = host.call("list_diagnostics", {"session_id": session_id})
        assert diagnostics["revision"] == 1
        now, _ = host.call("export_world", {"session_id": session_id})
        assert now["yaml_text"] == edited_yaml

    # -- criterion 9: without confirm it is refused and changes nothing -----
    for arguments in (
        {"session_id": session_id, "revision": 1},
        {"session_id": session_id, "revision": 1, "confirm": False},
        {"session_id": session_id, "revision": 1, "confirm": "true"},
        {"session_id": session_id, "revision": 1, "confirm": 1},
        {"session_id": session_id},
    ):
        refused, result = host.call("undo_last", arguments)
        assert result["isError"] is True, arguments
        assert refused["reason"] == "confirmation_required", arguments
        assert "ask" in refused["message"].lower()
        assert refused["undone"] is None
        unchanged()

    # -- criterion 9: with a stale revision it is refused and changes nothing
    for arguments in (
        {"session_id": session_id, "revision": 0, "confirm": True},
        {"session_id": session_id, "revision": 2, "confirm": True},
        {"session_id": session_id, "revision": "1", "confirm": True},
        {"session_id": session_id, "revision": True, "confirm": True},
        {"session_id": session_id, "confirm": True},
    ):
        refused, result = host.call("undo_last", arguments)
        assert result["isError"] is True, arguments
        assert refused["reason"] == "stale_revision", arguments
        assert refused["revision"] == 1 and refused["undone"] is None
        unchanged()

    # -- criterion 9: with both correct, the document before the last batch -
    undone, result = host.call("undo_last", {"session_id": session_id, "revision": 1, "confirm": True})
    assert result["isError"] is False
    assert undone["session_id"] == session_id
    assert undone["undone"]["operations"] == [{"op": "set_scenario", "args": {"seed": 7}}]
    assert undone["revision"] == 2 and undone["undo_depth"] == 0 and undone["redo_depth"] == 1
    restored, _ = host.call("export_world", {"session_id": session_id})
    assert restored["yaml_text"] == original_yaml
    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert _find_key(summary, "seed") == ORIGINAL_SEED

    # The same call again is stale; with the current revision nothing is left.
    again, result = host.call("undo_last", {"session_id": session_id, "revision": 1, "confirm": True})
    assert result["isError"] is True and again["reason"] == "stale_revision"
    empty, result = host.call("undo_last", {"session_id": session_id, "revision": 2, "confirm": True})
    assert result["isError"] is True and empty["reason"] == "nothing_to_undo"

    # -- criterion 10: a draft with a hard error is refused, with the errors
    blank, _ = host.call("open_session", {"template": "blank_v3"})
    diagnostics, _ = host.call("list_diagnostics", {"session_id": blank["session_id"]})
    assert diagnostics["valid"] is False and diagnostics["errors"]
    refused, result = host.call("export_world", {"session_id": blank["session_id"]})
    assert result["isError"] is True
    assert refused["reason"] == "export_refused" and refused["exported"] is False
    assert _codes_and_messages(refused["errors"]) == _codes_and_messages(diagnostics["errors"])
    assert refused["error_count"] == len(diagnostics["errors"])
    assert "yaml_text" not in refused

    # The tool wrote no file.
    assert not host.drafts_dir.exists() or not list(host.drafts_dir.iterdir())
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()


def test_stdout_stays_json_rpc_after_errors(host: RawHost) -> None:
    """Criterion 5 after a tool error, an unknown method, malformed JSON and
    invalid params; JSON-RPC error codes."""
    host.initialize()

    # Malformed JSON.
    host.send_raw("{this is not json")
    assert host.read() == {"jsonrpc": "2.0", "id": None,
                           "error": {"code": PARSE_ERROR, "message": "Parse error: the line is not JSON"}}
    # Unknown method; also what an auto-negotiating host probes before it
    # falls back to the initialize handshake.
    for method in ("no/such/method", "server/discover", "logging/setLevel"):
        response = host.request(method, {})
        assert response["error"]["code"] == METHOD_NOT_FOUND, response
    # Invalid params.
    assert host.request("tools/call", {"arguments": {}})["error"]["code"] == INVALID_PARAMS
    assert host.request("tools/call", {"name": "no_such_tool"})["error"]["code"] == INVALID_PARAMS
    assert host.request("tools/call", {"name": "list_drafts", "arguments": []})["error"]["code"] == INVALID_PARAMS
    assert host.request("prompts/get", {"name": "no_such_prompt"})["error"]["code"] == INVALID_PARAMS
    assert host.request("prompts/get", {"name": "add_party"})["error"]["code"] == INVALID_PARAMS
    assert host.request("resources/read", {})["error"]["code"] == INVALID_PARAMS
    assert host.request("resources/read", {"uri": "payments-mogul://vault"})["error"]["code"] == RESOURCE_NOT_FOUND
    assert host.request("initialize", {})["error"]["code"] == INVALID_PARAMS
    # Not a request at all.
    host.send_raw("[1, 2]")
    response = host.read()
    assert [r["error"]["code"] for r in response] == [INVALID_REQUEST, INVALID_REQUEST]
    host.send({"jsonrpc": "1.0", "id": 99, "method": "ping"})
    assert host.read()["error"]["code"] == INVALID_REQUEST

    # A notification gets no response, known or not: the next line on stdout
    # answers the ping that follows them.
    host.notify("notifications/cancelled", {"requestId": 1})
    host.notify("notifications/no-such-thing")
    assert host.result("ping") == {}

    # Tool errors are results with isError, and structured.
    body, result = host.call("get_world_summary", {"session_id": "sess_missing"})
    assert result["isError"] is True and body["reason"] == "session_not_found"
    body, result = host.call("get_world_summary", {})
    assert result["isError"] is True and body["reason"] == "invalid_arguments"
    body, result = host.call("open_session", {"template": TEMPLATE, "yaml": "x: 1"})
    assert result["isError"] is True and body["reason"] == "invalid_arguments"
    body, result = host.call("open_session", {"draft_id": "draft_missing"})
    assert result["isError"] is True and body["reason"] == "draft_not_found"

    opened, _ = host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    body, result = host.call("preview_operations", {
        "session_id": session_id, "operations": [{"op": "write_yaml", "args": {"text": "a: 1"}}]})
    assert result["isError"] is True
    assert body["reason"] == "operation_refused"
    assert body["refusal"]["reason"] == "unknown_operation"
    assert body["session_id"] == session_id
    # A tool error carries a reason, not a file.
    text = result["content"][0]["text"]
    assert "yaml_text" not in text and "vendor_agents" not in text
    body, result = host.call("apply_preview", {
        "session_id": session_id, "preview_id": "prev_missing", "confirm": True})
    assert result["isError"] is True and body["reason"] == "preview_not_found"
    body, result = host.call("get_entity", {"session_id": session_id, "kind": "product", "id": "no_such_product_id"})
    assert result["isError"] is True and body["reason"]
    diagnostics, _ = host.call("list_diagnostics", {"session_id": session_id})
    assert diagnostics["revision"] == 0

    assert host.close() == 0
    host.assert_stdout_is_only_mcp()
    assert "Traceback" not in host.stderr_text()


def test_a_dirty_draft_is_autosaved_when_the_host_disconnects(host: RawHost) -> None:
    """ADR-0012 decision 20: closing the process does not discard an unsaved
    draft; nothing can ask, so it is written as an autosave draft."""
    host.initialize(LATEST_PROTOCOL_VERSION)
    opened, _ = host.call("open_session", {"template": TEMPLATE})
    preview, _ = host.call("preview_operations", {
        "session_id": opened["session_id"], "operations": [{"op": "set_scenario", "args": {"seed": 11}}]})
    applied, _ = host.call("apply_preview", {
        "session_id": opened["session_id"], "preview_id": preview["preview_id"], "confirm": True})
    assert applied["dirty"] is True
    assert not host.drafts_dir.exists() or not list(host.drafts_dir.iterdir())
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()
    (draft_file,) = list(host.drafts_dir.glob("*.draft.json"))
    record = json.loads(draft_file.read_text(encoding="utf-8"))
    assert record["autosave"] is True
    assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 11


@pytest.mark.skipif(not Path("/proc/self/fd").exists(), reason="needs /proc")
def test_stdio_server_binds_no_port(host: RawHost) -> None:
    """Spec 101 §Security: the stdio delivery binds no port."""
    host.initialize()
    opened, _ = host.call("open_session", {"template": "blank_v3"})
    assert "ui_url" not in opened
    fd_dir = Path(f"/proc/{host.proc.pid}/fd")
    targets = []
    for fd in fd_dir.iterdir():
        try:
            targets.append(os.readlink(fd))
        except OSError:
            continue
    assert targets and not [t for t in targets if t.startswith("socket:")], targets


def test_a_stray_print_cannot_reach_the_protocol_stream() -> None:
    """Criterion 5: stdout is claimed for the protocol; `print` goes to stderr."""
    code = (
        "import os, sys\n"
        "from engine.world_builder.mcp.server import claim_stdout\n"
        "out = claim_stdout()\n"
        "print('stray print')\n"
        "os.write(1, b'stray write to fd 1\\n')\n"
        "out.write(b'{\"jsonrpc\":\"2.0\"}\\n'); out.flush()\n"
    )
    done = subprocess.run([sys.executable, "-c", code], cwd=str(REPO), capture_output=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout == b'{"jsonrpc":"2.0"}\n'
    assert b"stray print" in done.stderr and b"stray write to fd 1" in done.stderr


# ------------------------------------------------- --with-ui: attach to the UI


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _http(method: str, url: str, body: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def test_with_ui_attaches_to_the_draft_the_editor_ui_has_open(tmp_path: Path) -> None:
    """Spec 101 §Session: an MCP server started from the same World Builder
    process attaches to the draft the editor UI has open. The UI's confirm
    token is accepted in place of `confirm: true`."""
    port = _free_port()
    host = RawHost(tmp_path, "--with-ui", "--port", str(port))
    base = f"http://127.0.0.1:{port}"
    try:
        host.initialize()
        assert _http("GET", f"{base}/health")

        # No draft is open in the UI yet: the host's session becomes the one the UI shows.
        own, _ = host.call("open_session", {"template": "blank_v3"})
        assert own["attached"] is False and own["shown_in_ui"] is True
        assert own["ui_url"] == f"{base}/"
        assert _http("GET", f"{base}/session/current")["session_id"] == own["session_id"]

        # The user opens a draft in the editor UI.
        ui_state = _http("POST", f"{base}/session/open", {"template": TEMPLATE})
        ui_session_id = ui_state["session_id"]
        assert ui_session_id != own["session_id"]

        attached, result = host.call("open_session")
        assert result["isError"] is False
        assert attached["attached"] is True
        assert attached["session_id"] == ui_session_id
        assert attached["origin"] == "ui"

        # The host previews; the UI sees the pending preview and confirms it.
        preview, _ = host.call("preview_operations", {
            "session_id": ui_session_id, "operations": [{"op": "set_scenario", "args": {"seed": 21}}]})
        state = _http("GET", f"{base}/session/{ui_session_id}")
        assert [p["preview_id"] for p in state["pending_previews"]] == [preview["preview_id"]]
        assert state["pending_previews"][0]["origin"] == "mcp"
        assert state["revision"] == 0

        refused, result = host.call("apply_preview", {
            "session_id": ui_session_id, "preview_id": preview["preview_id"]})
        assert result["isError"] is True and refused["reason"] == "confirmation_required"

        token = _http("POST", f"{base}/session/{ui_session_id}/confirm-token",
                      {"preview_id": preview["preview_id"]})["confirm_token"]
        applied, result = host.call("apply_preview", {
            "session_id": ui_session_id, "preview_id": preview["preview_id"], "confirm_token": token})
        assert result["isError"] is False and applied["applied"] is True
        state = _http("GET", f"{base}/session/{ui_session_id}")
        assert state["revision"] == 1
        assert state["document"]["parsed"]["scenario"]["seed"] == 21

        # Spec 101: a change made in the page cannot make the host undo the
        # wrong batch. The user applies a batch of their own in the page.
        paged = _http("POST", f"{base}/session/{ui_session_id}/preview",
                      {"operations": [{"op": "set_scenario", "args": {"seed": 22}}]})
        assert _http("POST", f"{base}/session/{ui_session_id}/apply",
                     {"preview_id": paged["preview_id"]})["revision"] == 2
        stale, result = host.call("undo_last", {
            "session_id": ui_session_id, "revision": applied["revision"], "confirm": True})
        assert result["isError"] is True and stale["reason"] == "stale_revision"
        assert stale["last_applied"]["operations"] == [{"op": "set_scenario", "args": {"seed": 22}}]
        state = _http("GET", f"{base}/session/{ui_session_id}")
        assert state["revision"] == 2 and state["document"]["parsed"]["scenario"]["seed"] == 22

        # With the revision the draft is at, the host undoes the page's batch,
        # and the page sees it.
        undone, result = host.call("undo_last", {
            "session_id": ui_session_id, "revision": 2, "confirm": True})
        assert result["isError"] is False
        assert undone["undone"]["operations"] == [{"op": "set_scenario", "args": {"seed": 22}}]
        state = _http("GET", f"{base}/session/{ui_session_id}")
        assert state["revision"] == undone["revision"] == 3
        assert state["document"]["parsed"]["scenario"]["seed"] == 21
        assert state["undo_depth"] == 1 and state["redo_depth"] == 1

        # export_world is the export of the page.
        exported, result = host.call("export_world", {"session_id": ui_session_id})
        assert result["isError"] is False
        assert exported["yaml_text"] == _http(
            "POST", f"{base}/session/{ui_session_id}/export")["normalized_yaml"]

        assert host.close() == 0
        host.assert_stdout_is_only_mcp()
    finally:
        host.kill()


def test_with_ui_runs_requests_on_the_ui_thread(drafts_dir: Path) -> None:
    """With `--with-ui` an MCP request runs on the thread that serves the
    browser, so the two never change a session at the same moment."""
    ui = EditorUiThread(_free_port())
    assert ui.run(lambda: threading.current_thread().name) == threading.current_thread().name
    try:
        assert ui.start() is True
        assert ui.url.startswith("http://127.0.0.1:")
        assert _http("GET", f"{ui.url}health")
        assert ui.run(lambda: threading.current_thread().name) == "world-builder-ui"
        with pytest.raises(KeyError):
            ui.run(lambda: {}["missing"])
        # The dispatcher sends every request through it.
        tool_host = ToolHost(SessionStore())
        tool_host.run_serialized = ui.run
        seen: list[str] = []
        original = tool_host.list_tools
        tool_host.list_tools = lambda: seen.append(threading.current_thread().name) or original()  # type: ignore[method-assign]
        assert _rpc(McpServer(tool_host), "tools/list")["result"]["tools"]
        assert seen == ["world-builder-ui"]
    finally:
        ui.stop()
    assert ui.run(lambda: threading.current_thread().name) == threading.current_thread().name


def test_with_ui_port_in_use_leaves_the_mcp_server_without_a_ui(drafts_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        ui = EditorUiThread(taken.getsockname()[1])
        assert ui.start() is False and ui.started is False
    assert "was not started" in capsys.readouterr().err


# ------------------------------------------------------ host 1: Python MCP SDK


def test_official_python_sdk_client_drives_the_server(tmp_path: Path) -> None:
    """Criterion 4, first host: the official MCP Python SDK over stdio, with
    the same command a host config names."""
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "engine.world_builder.mcp"], cwd=str(REPO),
        env={drafts_store.DRAFTS_DIR_ENV: str(tmp_path / "drafts")})

    def text_of(result: Any) -> dict[str, Any]:
        return json.loads(result.content[0].text)

    def is_error(result: Any) -> bool:
        return bool(getattr(result, "is_error", getattr(result, "isError", False)))

    async def drive() -> dict[str, Any]:
        seen: dict[str, Any] = {}
        with open(tmp_path / "sdk-stderr.log", "w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    init = await session.initialize()
                    info = getattr(init, "server_info", None) or getattr(init, "serverInfo")
                    seen["server"] = info.name
                    seen["protocol"] = getattr(init, "protocol_version", None) or getattr(init, "protocolVersion")
                    seen["capabilities"] = init.capabilities

                    tools = (await session.list_tools()).tools
                    seen["tools"] = [t.name for t in tools]
                    seen["schemas"] = [getattr(t, "input_schema", None) or getattr(t, "inputSchema") for t in tools]

                    opened = await session.call_tool("open_session", {"template": TEMPLATE})
                    session_id = text_of(opened)["session_id"]
                    seen["opened_error"] = is_error(opened)
                    seen["summary"] = text_of(await session.call_tool("get_world_summary", {"session_id": session_id}))
                    seen["diagnostics"] = text_of(await session.call_tool("list_diagnostics", {"session_id": session_id}))
                    preview = await session.call_tool("preview_operations", {
                        "session_id": session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
                    seen["preview"] = text_of(preview)
                    seen["summary_after_preview"] = text_of(
                        await session.call_tool("get_world_summary", {"session_id": session_id}))
                    refused = await session.call_tool("apply_preview", {
                        "session_id": session_id, "preview_id": seen["preview"]["preview_id"]})
                    seen["refused"] = (is_error(refused), text_of(refused)["reason"])
                    applied = await session.call_tool("apply_preview", {
                        "session_id": session_id, "preview_id": seen["preview"]["preview_id"], "confirm": True})
                    seen["applied"] = (is_error(applied), text_of(applied)["applied"])
                    seen["summary_after_apply"] = text_of(
                        await session.call_tool("get_world_summary", {"session_id": session_id}))
                    unconfirmed = await session.call_tool("undo_last", {"session_id": session_id, "revision": 1})
                    seen["undo_refused"] = (is_error(unconfirmed), text_of(unconfirmed)["reason"])
                    undone = await session.call_tool("undo_last", {
                        "session_id": session_id, "revision": 1, "confirm": True})
                    seen["undone"] = (is_error(undone), text_of(undone)["undone"]["operations"])
                    exported = await session.call_tool("export_world", {"session_id": session_id})
                    seen["exported"] = (is_error(exported), text_of(exported)["yaml_text"])

                    seen["resources"] = [str(r.uri) for r in (await session.list_resources()).resources]
                    brief = await session.read_resource("payments-mogul://brief")
                    seen["brief"] = brief.contents[0].text
                    seen["prompts"] = [p.name for p in (await session.list_prompts()).prompts]
                    prompt = await session.get_prompt("add_party", {"kind": "bank"})
                    seen["prompt_text"] = prompt.messages[0].content.text
        return seen

    seen = asyncio.run(asyncio.wait_for(drive(), timeout=240))
    assert seen["server"] == SERVER_NAME
    assert seen["protocol"] in PROTOCOL_VERSIONS
    assert seen["capabilities"].tools is not None
    assert seen["capabilities"].resources is not None
    assert seen["capabilities"].prompts is not None
    assert seen["tools"] == EDITOR_TOOLS
    assert all(schema["type"] == "object" for schema in seen["schemas"])
    assert seen["opened_error"] is False
    assert _find_key(seen["summary"], "seed") == ORIGINAL_SEED
    assert seen["diagnostics"]["valid"] is True
    assert seen["preview"]["diff"][0]["after"] == 7
    assert _find_key(seen["summary_after_preview"], "seed") == ORIGINAL_SEED
    assert seen["refused"] == (True, "confirmation_required")
    assert seen["applied"] == (False, True)
    assert _find_key(seen["summary_after_apply"], "seed") == 7
    assert seen["undo_refused"] == (True, "confirmation_required")
    assert seen["undone"] == (False, [{"op": "set_scenario", "args": {"seed": 7}}])
    assert seen["exported"][0] is False
    assert load_config_from_string(seen["exported"][1])[0].scenario.seed == ORIGINAL_SEED
    assert "payments-mogul://brief" in seen["resources"]
    assert seen["brief"] == BRIEF_FILE.read_bytes().decode("utf-8")
    assert seen["prompts"] == PROMPTS
    assert "bank" in seen["prompt_text"]


# -------------------------------------------------- host 2: TypeScript MCP SDK


def test_official_typescript_sdk_client_drives_the_server() -> None:
    """Criterion 4, second host: `tools/wb_mcp_node_host_check.mjs` with the
    official TypeScript SDK. The SDK is not a dependency of this repository:
    install it in a scratch directory and name it in WB_MCP_NODE_SDK_DIR."""
    sdk_dir = os.environ.get("WB_MCP_NODE_SDK_DIR")
    node = shutil.which("node")
    if not sdk_dir or node is None:
        pytest.skip("set WB_MCP_NODE_SDK_DIR to a directory with @modelcontextprotocol/sdk installed")
    if not (Path(sdk_dir) / "node_modules" / "@modelcontextprotocol" / "sdk").is_dir():
        pytest.skip(f"@modelcontextprotocol/sdk is not installed in {sdk_dir}")
    env = dict(os.environ, PYTHON=sys.executable)
    done = subprocess.run(
        [node, str(REPO / "tools" / "wb_mcp_node_host_check.mjs"), str(REPO)],
        cwd=sdk_dir, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stdout + done.stderr
    report = json.loads(done.stdout)
    assert report["ok"] is True and report["failures"] == []
    assert report["checks"]["tools_list"]["tools"] == EDITOR_TOOLS
    assert report["checks"]["apply_without_confirm_refused"]["reason"] == "confirmation_required"
    assert report["checks"]["undo_without_confirm_refused"]["reason"] == "confirmation_required"
    assert report["checks"]["undo_stale_revision_refused"]["reason"] == "stale_revision"
    assert report["checks"]["undo_with_confirm"]["passed"] is True
    assert report["checks"]["export_world"]["passed"] is True
    assert report["checks"]["export_refused_on_hard_error"]["reason"] == "export_refused"
    assert report["checks"]["brief_resource"]["passed"] is True
    assert report["checks"]["prompts_list"]["prompts"] == PROMPTS


# ------------------------------------------------------------------ in-process


@pytest.fixture
def drafts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "drafts"
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(directory))
    return directory


@pytest.fixture
def tool_host(drafts_dir: Path) -> ToolHost:
    """The tools over a store of their own, so the tests share no session."""
    return ToolHost(SessionStore())


def _rpc(server: McpServer, method: str, params: Optional[dict[str, Any]] = None, request_id: Any = 1) -> Any:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return server.handle_message(message)


def test_initialize_negotiates_the_protocol_version(tool_host: ToolHost) -> None:
    assert {"2024-11-05", "2025-03-26", "2025-06-18"} <= set(PROTOCOL_VERSIONS)
    for version in PROTOCOL_VERSIONS:
        result = _rpc(McpServer(tool_host), "initialize", {"protocolVersion": version})["result"]
        assert result["protocolVersion"] == version
    for unknown in ("1999-01-01", "2099-12-31"):
        result = _rpc(McpServer(tool_host), "initialize", {"protocolVersion": unknown})["result"]
        assert result["protocolVersion"] == LATEST_PROTOCOL_VERSION
    assert set(result["capabilities"]) == {"tools", "resources", "prompts"}
    assert result["serverInfo"]["name"] == SERVER_NAME


def test_dispatcher_follows_json_rpc(tool_host: ToolHost) -> None:
    server = McpServer(tool_host)
    # Notifications get no response.
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.initialized is True
    assert server.handle_message({"jsonrpc": "2.0", "method": "tools/list"}) is None
    # A response from the host is not answered.
    assert server.handle_message({"jsonrpc": "2.0", "id": 5, "result": {}}) is None
    # String ids are echoed.
    assert _rpc(server, "ping", request_id="abc") == {"jsonrpc": "2.0", "id": "abc", "result": {}}
    # Errors.
    assert _rpc(server, "nope")["error"]["code"] == METHOD_NOT_FOUND
    assert _rpc(server, "ping", request_id=None)["error"]["code"] == INVALID_REQUEST
    assert _rpc(server, "ping", request_id=True)["error"]["code"] == INVALID_REQUEST
    assert server.handle_message("ping")["error"]["code"] == INVALID_REQUEST
    assert server.handle_message([])["error"]["code"] == INVALID_REQUEST
    assert server.handle_message({"jsonrpc": "2.0", "id": 1})["error"]["code"] == INVALID_REQUEST
    assert server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": [1]})["error"]["code"] == INVALID_PARAMS
    assert _rpc(server, "tools/list", {"cursor": "page2"})["error"]["code"] == INVALID_PARAMS
    assert json.loads(server.handle_text("not json"))["error"]["code"] == PARSE_ERROR
    # A batch: responses for the requests, nothing for the notifications.
    batch = server.handle_message([
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "prompts/list"},
    ])
    assert [r["id"] for r in batch] == [1, 2]
    assert server.handle_message([{"jsonrpc": "2.0", "method": "notifications/initialized"}]) is None
    # One line out per line in, whatever the result holds.
    line = server.handle_text(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "resources/read",
                                          "params": {"uri": "payments-mogul://brief"}}))
    assert "\n" not in line and "\r" not in line


def test_tool_schemas_carry_no_host_specific_field(tool_host: ToolHost) -> None:
    """Spec 101: stable tool names, a description and a JSON Schema each, and
    nothing a single host defines."""
    tools = _rpc(McpServer(tool_host), "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == EDITOR_TOOLS
    mcp_tool_fields = {"name", "title", "description", "inputSchema", "annotations"}
    mcp_annotation_fields = {"title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
    json_schema_words = {"type", "description", "enum", "items", "properties", "required", "additionalProperties"}

    def walk(schema: dict[str, Any]) -> None:
        assert set(schema) <= json_schema_words, schema
        for prop in (schema.get("properties") or {}).values():
            walk(prop)
        if isinstance(schema.get("items"), dict):
            walk(schema["items"])

    for tool in tools:
        assert set(tool) <= mcp_tool_fields
        assert set(tool["annotations"]) <= mcp_annotation_fields
        walk(tool["inputSchema"])
    by_name = {t["name"]: t for t in tools}
    read_only = {n for n, t in by_name.items() if t["annotations"]["readOnlyHint"]}
    assert read_only == {"get_world_summary", "get_entity", "list_diagnostics", "list_operations",
                         "explain_diagnostic", "preview_operations", "list_drafts", "export_world"}
    # The two tools that change the draft say so, and neither can be repeated blindly.
    for name in ("apply_preview", "undo_last"):
        annotations = by_name[name]["annotations"]
        assert annotations["destructiveHint"] is True and annotations["idempotentHint"] is False
        assert "confirm" in by_name[name]["inputSchema"]["properties"]
    # No tool takes YAML as an edit or bypasses the preview: only open_session
    # reads a YAML text, and no tool is named for writing one. Redo is deferred.
    takes_yaml = [n for n, t in by_name.items() if "yaml_text" in t["inputSchema"]["properties"]]
    assert takes_yaml == ["open_session"]
    assert not [n for n in by_name if "yaml" in n or "write" in n or "redo" in n]


def test_preview_is_compact_and_leaves_the_session_unchanged(tool_host: ToolHost) -> None:
    opened, is_error = tool_host.call("open_session", {"template": TEMPLATE})
    assert not is_error
    session = tool_host.store.get(opened["session_id"])
    before_text, before_revision = session.yaml_text, session.revision
    preview, is_error = tool_host.call("preview_operations", {
        "session_id": session.session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
    assert not is_error
    assert session.yaml_text == before_text and session.revision == before_revision
    assert session.doc["scenario"]["seed"] == ORIGINAL_SEED
    assert set(preview) >= {"session_id", "preview_id", "valid", "validation", "diff", "expanded_operations",
                            "money_facts", "notes", "removed", "rebound", "graph_diff",
                            "route_mismatches", "companion_fixes"}
    assert preview["route_mismatches"] == [] and preview["companion_fixes"] == []
    assert not {"document", "analysis", "yaml_text"} & set(preview)
    assert set(preview["validation"]) == {"valid", "error_count", "warning_count", "errors", "warnings"}
    assert session.previews[preview["preview_id"]].origin == "mcp"
    # A refused batch is atomic: nothing is kept, no preview is created.
    refused, is_error = tool_host.call("preview_operations", {
        "session_id": session.session_id,
        "operations": [{"op": "set_scenario", "args": {"seed": 9}}, {"op": "no_such_operation", "args": {}}]})
    assert is_error and refused["reason"] == "operation_refused"
    assert refused["refusal"]["reason"] == "unknown_operation" and refused["refusal"]["index"] == 1
    assert list(session.previews) == [preview["preview_id"]]
    assert session.yaml_text == before_text


def test_confirm_token_of_the_editor_ui_is_accepted_in_place_of_confirm(tool_host: ToolHost) -> None:
    """Spec 101: the editor UI confirm token is accepted in place of
    `confirm: true` when the UI issued it."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session = tool_host.store.get(opened["session_id"])
    preview, _ = tool_host.call("preview_operations", {
        "session_id": session.session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
    other, _ = tool_host.call("preview_operations", {
        "session_id": session.session_id, "operations": [{"op": "set_scenario", "args": {"seed": 8}}]})
    preview_id = preview["preview_id"]

    # No token was issued yet: any token is refused.
    refused, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": preview_id, "confirm_token": "guess"})
    assert is_error and refused["reason"] == "confirmation_required"
    refused, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": preview_id, "confirm_token": ""})
    assert is_error and refused["reason"] == "confirmation_required"

    token = session.issue_confirm_token(preview_id)
    # The token confirms its own preview only.
    refused, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": other["preview_id"], "confirm_token": token})
    assert is_error and refused["reason"] == "confirmation_required"
    refused, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": preview_id, "confirm_token": token + "x"})
    assert is_error and refused["reason"] == "confirmation_required"
    assert session.revision == 0 and session.doc["scenario"]["seed"] == ORIGINAL_SEED

    applied, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": preview_id, "confirm_token": token})
    assert not is_error and applied["applied"] is True
    assert session.revision == 1 and session.doc["scenario"]["seed"] == 7
    assert session.undo and session.undo[-1]["operations"] == [{"op": "set_scenario", "args": {"seed": 7}}]

    # The other preview was made on the old revision: stale, even when confirmed.
    stale, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": other["preview_id"], "confirm": True})
    assert is_error and stale["reason"] == "stale_preview"
    assert session.doc["scenario"]["seed"] == 7


# ------------------------------------------- undo and export (decision 30)


def _seed(value: int) -> list[dict[str, Any]]:
    return [{"op": "set_scenario", "args": {"seed": value}}]


def _apply(tool_host: ToolHost, session_id: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    preview, is_error = tool_host.call("preview_operations", {"session_id": session_id, "operations": operations})
    assert not is_error, preview
    applied, is_error = tool_host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview["preview_id"], "confirm": True})
    assert not is_error, applied
    return applied


def test_c09_undo_last_is_refused_without_confirm_or_with_a_stale_revision(tool_host: ToolHost) -> None:
    """Spec 101 criterion 9: `undo_last` without confirm, or with a stale
    `revision`, is refused and changes nothing. With both correct it restores
    the document before the last batch, and names the operations undone."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session = tool_host.store.get(opened["session_id"])
    session_id = session.session_id
    original_text = session.yaml_text
    _apply(tool_host, session_id, _seed(7))
    after_first = session.yaml_text
    second_batch = [*_seed(8), {"op": "set_mal", "args": {"mal_label": "Everyone else"}}]
    applied = _apply(tool_host, session_id, second_batch)
    assert applied["revision"] == 2 and applied["undo_label"] == "set_scenario, set_mal"
    after_second = session.yaml_text
    pending, _ = tool_host.call("preview_operations", {"session_id": session_id, "operations": _seed(9)})

    def state() -> tuple[Any, ...]:
        return (session.yaml_text, session.revision, len(session.undo), len(session.redo),
                list(session.previews), session.dirty)

    before = state()
    assert before[:4] == (after_second, 2, 2, 0)

    # Only the boolean true confirms.
    for confirm in ({}, {"confirm": False}, {"confirm": "true"}, {"confirm": "yes"}, {"confirm": 1},
                    {"confirm": None}, {"confirm": [True]}):
        refused, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 2, **confirm})
        assert is_error, confirm
        assert refused["reason"] == "confirmation_required", (confirm, refused)
        assert refused["undone"] is None
        # The refusal says what the user is asked to confirm.
        assert refused["last_applied"]["operations"] == second_batch
        assert state() == before, confirm
    # Confirmation is asked first, whatever the revision is.
    refused, is_error = tool_host.call("undo_last", {"session_id": session_id})
    assert is_error and refused["reason"] == "confirmation_required"
    refused, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 0})
    assert is_error and refused["reason"] == "confirmation_required"

    # Only the revision the draft is at now is accepted.
    for revision in ({}, {"revision": 1}, {"revision": 0}, {"revision": 3}, {"revision": -1},
                     {"revision": "2"}, {"revision": 2.0}, {"revision": True}, {"revision": None}):
        refused, is_error = tool_host.call("undo_last", {"session_id": session_id, "confirm": True, **revision})
        assert is_error, revision
        assert refused["reason"] == "stale_revision", (revision, refused)
        assert refused["revision"] == 2 and refused["undone"] is None
        assert refused["last_applied"]["operations"] == second_batch
        assert state() == before, revision

    # Both correct: the document before the last batch, and what was undone.
    undone, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 2, "confirm": True})
    assert not is_error, undone
    assert session.yaml_text == after_first
    assert undone["undone"] == {"label": "set_scenario, set_mal", "operations": second_batch}
    assert undone["session_id"] == session_id and undone["revision"] == session.revision == 3
    assert undone["undo_depth"] == 1 and undone["redo_depth"] == 1
    assert undone["undo_label"] == "set_scenario"
    assert undone["valid"] is True and undone["validation"]["errors"] == []
    assert "yaml_text" not in json.dumps(undone)

    # A repeated call does not undo the batch before it.
    again, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 2, "confirm": True})
    assert is_error and again["reason"] == "stale_revision"
    assert again["last_applied"]["operations"] == _seed(7)
    assert session.yaml_text == after_first and session.revision == 3

    # A preview made before the undo is stale.
    stale, is_error = tool_host.call("apply_preview", {
        "session_id": session_id, "preview_id": pending["preview_id"], "confirm": True})
    assert is_error and stale["reason"] == "stale_preview"

    # After a new confirmation the next batch is undone; then nothing is left.
    undone, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 3, "confirm": True})
    assert not is_error and undone["undone"]["operations"] == _seed(7)
    assert session.yaml_text == original_text and undone["undo_depth"] == 0 and undone["undo_label"] is None
    assert undone["dirty"] is False
    empty, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 4, "confirm": True})
    assert is_error and empty["reason"] == "nothing_to_undo"
    assert session.yaml_text == original_text and session.revision == 4

    # The tool is the undo of the session: redo in the page brings the batch back.
    assert session.redo_last()["document"]["yaml_text"] == after_first

    refused, is_error = tool_host.call("undo_last", {"session_id": "sess_missing", "revision": 0, "confirm": True})
    assert is_error and refused["reason"] == "session_not_found"
    refused, is_error = tool_host.call("undo_last", {"revision": 0, "confirm": True})
    assert is_error and refused["reason"] == "invalid_arguments"
    refused, is_error = tool_host.call("undo_last", {
        "session_id": session_id, "revision": session.revision, "confirm": True, "steps": 2})
    assert is_error and refused["reason"] == "invalid_arguments"


def test_undo_last_cannot_undo_what_the_page_changed_since(tool_host: ToolHost) -> None:
    """Spec 101: a change made in the page moves the revision, so the host's
    call for the revision it read is refused."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session = tool_host.store.get(opened["session_id"])
    applied = _apply(tool_host, session.session_id, _seed(7))
    read_revision = applied["revision"]

    # The user applies a batch in the page.
    session.apply(session.preview(_seed(8), origin="ui")["preview_id"])
    refused, is_error = tool_host.call("undo_last", {
        "session_id": session.session_id, "revision": read_revision, "confirm": True})
    assert is_error and refused["reason"] == "stale_revision"
    assert refused["last_applied"]["operations"] == _seed(8)
    assert session.doc["scenario"]["seed"] == 8 and len(session.undo) == 2

    # The user undoes it in the page: the host's revision is stale again.
    session.undo_last()
    refused, is_error = tool_host.call("undo_last", {
        "session_id": session.session_id, "revision": refused["revision"], "confirm": True})
    assert is_error and refused["reason"] == "stale_revision"
    assert session.doc["scenario"]["seed"] == 7 and len(session.undo) == 1


def test_undo_last_reverses_a_batch_of_a_reopened_draft(tool_host: ToolHost) -> None:
    """A saved draft keeps its applied batches; the reopened session undoes
    the last one and names its operations."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    _apply(tool_host, opened["session_id"], _seed(7))
    saved, _ = tool_host.call("save_draft", {"session_id": opened["session_id"], "label": "seed seven"})
    reopened, _ = tool_host.call("open_session", {"draft_id": saved["draft_id"]})
    assert reopened["revision"] == 0 and reopened["undo_depth"] == 1
    assert reopened["undo_label"] == "set_scenario"
    undone, is_error = tool_host.call("undo_last", {
        "session_id": reopened["session_id"], "revision": 0, "confirm": True})
    assert not is_error and undone["undone"]["operations"] == _seed(7)
    assert tool_host.store.get(reopened["session_id"]).doc["scenario"]["seed"] == ORIGINAL_SEED
    assert undone["dirty"] is True  # differs from the saved draft until it is saved again


def test_c10_export_world_is_refused_on_a_hard_error_and_returns_loadable_yaml(
        tool_host: ToolHost, drafts_dir: Path) -> None:
    """Spec 101 criterion 10: `export_world` is refused on a draft with a hard
    error and returns loadable YAML for a valid one. The gate is the one of
    `POST /session/{id}/export`; the tool writes no file."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session = tool_host.store.get(opened["session_id"])
    session_id = session.session_id

    exported, is_error = tool_host.call("export_world", {"session_id": session_id})
    assert not is_error, exported
    assert exported["exported"] is True and exported["session_id"] == session_id
    assert exported["yaml_text"] == session.export()["normalized_yaml"]
    config, _ = load_config_from_string(exported["yaml_text"])
    assert config.scenario.seed == ORIGINAL_SEED
    assert [w["code"] for w in exported["warnings"]] == [w["code"] for w in session.export()["warnings"]]
    # An export is not a save and changes nothing.
    assert exported["dirty"] is False and session.revision == 0 and session.draft_id is None

    # An edited world exports what was edited.
    _apply(tool_host, session_id, _seed(7))
    exported, _ = tool_host.call("export_world", {"session_id": session_id})
    assert load_config_from_string(exported["yaml_text"])[0].scenario.seed == 7
    assert exported["dirty"] is True and exported["revision"] == 1

    # A batch that leaves a hard error can be applied, and cannot be exported.
    applied = _apply(tool_host, session_id, [{"op": "set_scenario", "args": {"start_date": "soon"}}])
    assert applied["valid"] is False and applied["exportable"] is False
    before = (session.yaml_text, session.revision, session.dirty)
    refused, is_error = tool_host.call("export_world", {"session_id": session_id})
    assert is_error
    assert refused["reason"] == "export_refused" and refused["exported"] is False
    assert refused["valid"] is False
    assert [e["code"] for e in refused["errors"]] == ["E_START_DATE_INVALID"]
    assert refused["error_count"] == 1 and refused["errors"][0]["message"]
    diagnostics, _ = tool_host.call("list_diagnostics", {"session_id": session_id})
    assert _codes_and_messages(refused["errors"]) == _codes_and_messages(diagnostics["errors"])
    assert "yaml_text" not in refused and "normalized_yaml" not in refused
    assert (session.yaml_text, session.revision, session.dirty) == before
    with pytest.raises(Exception):
        load_config_from_string(session.yaml_text)

    # Closing the error (here by undoing the batch) opens the gate again.
    undone, is_error = tool_host.call("undo_last", {"session_id": session_id, "revision": 2, "confirm": True})
    assert not is_error and undone["exportable"] is True
    exported, is_error = tool_host.call("export_world", {"session_id": session_id})
    assert not is_error and load_config_from_string(exported["yaml_text"])[0].scenario.seed == 7

    # A draft that is invalid from the start, and one that does not parse.
    blank, _ = tool_host.call("open_session", {"template": "blank_v3"})
    refused, is_error = tool_host.call("export_world", {"session_id": blank["session_id"]})
    assert is_error and refused["reason"] == "export_refused"
    assert {e["code"] for e in refused["errors"]} == set(blank["error_codes"])
    broken, _ = tool_host.call("open_session", {"yaml_text": "world: [unclosed"})
    refused, is_error = tool_host.call("export_world", {"session_id": broken["session_id"]})
    assert is_error and refused["reason"] == "export_refused" and refused["errors"]

    refused, is_error = tool_host.call("export_world", {"session_id": "sess_missing"})
    assert is_error and refused["reason"] == "session_not_found"
    refused, is_error = tool_host.call("export_world", {"session_id": session_id, "path": "/tmp/world.yaml"})
    assert is_error and refused["reason"] == "invalid_arguments"

    # No export wrote a file: not a draft, and not anywhere a path could name.
    assert not drafts_dir.exists() or not list(drafts_dir.iterdir())
    export_tool = McpServer(tool_host).host.find("export_world")
    assert list(export_tool.properties) == ["session_id"] and export_tool.read_only is True


def test_export_world_names_what_blocks_a_valid_draft_that_cannot_be_written(tool_host: ToolHost) -> None:
    """The gate of the session: a draft the loader accepts and the export
    cannot write is refused with the editor's own entries, as in the page."""
    opened, _ = tool_host.call("open_session", {"yaml_text": _huge_seed_world()})
    assert opened["valid"] is True and opened["exportable"] is False
    session = tool_host.store.get(opened["session_id"])
    refused, is_error = tool_host.call("export_world", {"session_id": session.session_id})
    assert is_error and refused["reason"] == "export_refused"
    assert refused["valid"] is True  # no hard error: it is the export that cannot be written
    assert [e["code"] for e in refused["errors"]] == [e["code"] for e in session.export_blockers]
    assert refused["errors"][0]["path"] == "scenario.seed"
    assert result_text(refused)  # the refusal is strict JSON


def test_preview_operations_returns_route_mismatches_and_companion_fixes_in_full(
        tool_host: ToolHost, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 101: `preview_operations` returns the `route_mismatches[]` and
    `companion_fixes[]` of spec 97. The tool passes on what the session's
    preview holds; the entries here stand in for the editor's findings."""
    mismatch = {
        "channel": {"vendor_id": "v_channel", "product_id": "p_channel"},
        "instrument": {"vendor_id": "v_issuer", "product_id": "p_card"},
        "message": "Spend-Clearing", "direction": "purchase",
        "arriving_ids": ["Buy-Forwarded"], "pipeline_profile_id": "profile_issuer",
        "posted_ids": ["Buy-Posted"], "consequence": "the purchase does not lower the balance",
        "text": "Spend-Clearing from p_channel reaches p_card as Buy-Forwarded; profile_issuer posts on Buy-Posted.",
    }
    fix = {
        "fix_id": "E_POP_SETTLEMENT_INVALID:profile_rail",
        "kind": "fix",
        "code": "E_POP_SETTLEMENT_INVALID",
        "text": "Make load_payer the debtor of the load demand of profile_rail.",
        "operations": [{"op": "set_demand_parties", "args": {
            "pipeline_profile_id": "profile_rail", "demand_id": "sd_load_pop_to_rail", "debtor_role": "load_payer"}}],
    }
    monkeypatch.setattr(routes_mod, "route_mismatches", lambda before, after: [dict(mismatch)])
    monkeypatch.setattr(companion_fixes_mod, "companion_fixes",
                        lambda before, after, validation, renames: [dict(fix)])

    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session = tool_host.store.get(opened["session_id"])
    preview, is_error = tool_host.call("preview_operations", {
        "session_id": session.session_id, "operations": _seed(7)})
    assert not is_error
    assert preview["route_mismatches"] == [mismatch]
    assert preview["companion_fixes"] == [fix]
    # They are what the page shows for the same preview.
    body = session.previews[preview["preview_id"]].body
    assert body["route_mismatches"] == [mismatch] and body["companion_fixes"] == [fix]
    # Editor findings, not diagnostics: the loader's answer is unchanged and
    # the preview can be applied.
    assert preview["valid"] is True and preview["validation"]["errors"] == []
    assert "tell the user" in preview["next"]
    assert "route_mismatches" in preview["next"] and "companion_fixes" in preview["next"]
    applied, is_error = tool_host.call("apply_preview", {
        "session_id": session.session_id, "preview_id": preview["preview_id"], "confirm": True})
    assert not is_error and applied["applied"] is True

    # Over the protocol they are in the text and in the structured content.
    server = McpServer(tool_host)
    result = _rpc(server, "tools/call", {"name": "preview_operations", "arguments": {
        "session_id": session.session_id, "operations": _seed(9)}})["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["route_mismatches"] == [mismatch]
    assert result["structuredContent"]["companion_fixes"] == [fix]

    # With no finding the lists are there and empty, and nothing is asked.
    monkeypatch.setattr(routes_mod, "route_mismatches", lambda before, after: [])
    monkeypatch.setattr(companion_fixes_mod, "companion_fixes", lambda before, after, validation, renames: [])
    plain, _ = tool_host.call("preview_operations", {"session_id": session.session_id, "operations": _seed(10)})
    assert plain["route_mismatches"] == [] and plain["companion_fixes"] == []
    assert "route_mismatches" not in plain["next"] and "companion_fixes" not in plain["next"]


def test_a_kit_refusal_that_asks_for_a_choice_reaches_the_host_with_its_candidates(
        tool_host: ToolHost, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 97 §Fitting kits to existing routes: several candidates fail the
    preview with `missing_argument`, naming the argument and listing them.
    The tool result carries the refusal whole, so the model can ask the user."""
    def refuse(doc: Any, operations: Any) -> Any:
        raise OperationError(
            "missing_argument", "the routes of the world deliver purchases under two ids; choose one",
            details={"missing": ["spend_intent_id"],
                     "candidates": {"spend_intent_id": ["Buy-One", "Buy-Two"]}})

    monkeypatch.setattr(registry, "run_batch", refuse)
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    refused, is_error = tool_host.call("preview_operations", {
        "session_id": opened["session_id"], "operations": [{"op": "kit_prepaid_issuer", "args": {}}]})
    assert is_error and refused["reason"] == "operation_refused"
    assert refused["refusal"]["reason"] == "missing_argument"
    assert refused["refusal"]["details"]["missing"] == ["spend_intent_id"]
    assert refused["refusal"]["details"]["candidates"] == {"spend_intent_id": ["Buy-One", "Buy-Two"]}
    assert tool_host.store.get(opened["session_id"]).previews == {}


def test_open_session_attaches_to_the_editor_ui_session(tool_host: ToolHost) -> None:
    """Spec 101 §Session: attach to the draft the editor UI of the same
    process has open; otherwise open an own session and say so."""
    own, is_error = tool_host.call("open_session", {})
    assert not is_error
    assert own["attached"] is False
    assert "This MCP process has its own sessions" in own["note"]
    assert "not attached to an editor UI" in own["note"]
    assert own["source"] == {"kind": "empty"} and own["origin"] == "mcp"
    assert tool_host.store.current_ui_session() is None

    ui_session = tool_host.store.open(template=TEMPLATE, origin="ui")
    attached, is_error = tool_host.call("open_session", {})
    assert not is_error
    assert attached["attached"] is True
    assert attached["session_id"] == ui_session.session_id
    assert len(tool_host.store.sessions()) == 2  # nothing new was opened

    # The host reads and previews the UI's draft; the preview waits in that session.
    summary, is_error = tool_host.call("get_world_summary", {"session_id": ui_session.session_id})
    assert not is_error and _find_key(summary, "seed") == ORIGINAL_SEED
    preview, _ = tool_host.call("preview_operations", {
        "session_id": ui_session.session_id, "operations": [{"op": "set_scenario", "args": {"seed": 7}}]})
    assert [p["origin"] for p in ui_session.state()["pending_previews"]] == ["mcp"]
    assert ui_session.doc["scenario"]["seed"] == ORIGINAL_SEED

    # A named source never attaches; the UI's draft stays the UI's draft.
    other, _ = tool_host.call("open_session", {"template": "blank_v3"})
    assert other["attached"] is False and other["session_id"] != ui_session.session_id
    assert tool_host.store.current_ui_session() is ui_session


def test_with_ui_the_hosts_session_is_shown_only_when_the_ui_has_no_draft(tool_host: ToolHost) -> None:
    tool_host.ui_url = "http://127.0.0.1:8090/"
    first, _ = tool_host.call("open_session", {"template": "blank_v3"})
    assert first["attached"] is False and first["shown_in_ui"] is True
    assert first["ui_url"] == "http://127.0.0.1:8090/"
    assert tool_host.store.current_ui_session().session_id == first["session_id"]
    second, _ = tool_host.call("open_session", {"template": TEMPLATE})
    assert second["shown_in_ui"] is False
    assert tool_host.store.current_ui_session().session_id == first["session_id"]


def test_list_operations_index_and_detail(tool_host: ToolHost) -> None:
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    full_catalog = tool_host.store.operations(session_id)
    all_names = [e["name"] for e in full_catalog["operations"] + full_catalog["kits"]]

    index, is_error = tool_host.call("list_operations", {"session_id": session_id})
    assert not is_error and index["detail"] == "index"
    assert [e["name"] for e in index["operations"] + index["kits"]] == all_names
    for entry in index["operations"] + index["kits"]:
        assert set(entry) == {"name", "group", "kit", "summary", "required", "optional", "required_companions"}
    assert index["helpers"]["suggested_ids"]
    # The entries of the draft are as large as the index: they come with the schemas.
    assert "references" not in index["helpers"] and "helpers.references" in index["note"]
    assert "references" in full_catalog["helpers"], "the service's own catalog must keep them"

    grouped, _ = tool_host.call("list_operations", {"session_id": session_id, "group": "document"})
    assert grouped["detail"] == "full"
    assert grouped["helpers"] == full_catalog["helpers"] and grouped["helpers"]["references"]["vendor"]
    assert grouped["operations"] and {e["group"] for e in grouped["operations"]} == {"document"}
    assert all("arguments" in e and "validation_codes" in e for e in grouped["operations"])

    full, _ = tool_host.call("list_operations", {"session_id": session_id, "detail": "full"})
    assert full["operations"] == full_catalog["operations"] and full["kits"] == full_catalog["kits"]

    refused, is_error = tool_host.call("list_operations", {"session_id": session_id, "names": ["write_yaml"]})
    assert is_error and refused["reason"] == "unknown_operation"
    refused, is_error = tool_host.call("list_operations", {"session_id": session_id, "group": "no_such_group"})
    assert is_error and refused["reason"] == "invalid_arguments"


def test_read_tools_return_the_session_and_structured_refusals(tool_host: ToolHost) -> None:
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    entity, is_error = tool_host.call("get_entity", {"session_id": session_id, "kind": "scenario", "id": "scenario"})
    assert not is_error and entity["session_id"] == session_id
    assert _find_key(entity, "seed") == ORIGINAL_SEED
    explained, is_error = tool_host.call("explain_diagnostic", {"session_id": session_id, "code": "E_WORLD_MISSING_POP"})
    assert not is_error and explained["session_id"] == session_id and explained["code"] == "E_WORLD_MISSING_POP"

    # An invalid draft stays open and its diagnostics are the loader's.
    blank, _ = tool_host.call("open_session", {"template": "blank_v3"})
    assert blank["valid"] is False and blank["exportable"] is False
    diagnostics, _ = tool_host.call("list_diagnostics", {"session_id": blank["session_id"]})
    codes = {e["code"] for e in diagnostics["errors"]}
    assert diagnostics["valid"] is False and codes and all(c.startswith("E_") for c in codes)
    assert set(blank["error_codes"]) == codes

    # A text that does not parse opens, and cannot be edited by operations.
    broken, _ = tool_host.call("open_session", {"yaml_text": "world: [unclosed"})
    assert broken["parses"] is False and broken["valid"] is False
    refused, is_error = tool_host.call("preview_operations", {
        "session_id": broken["session_id"], "operations": [{"op": "set_scenario", "args": {"seed": 1}}]})
    assert is_error and refused["reason"] == "document_unparsed"

    refused, is_error = tool_host.call("open_session", {"template": "no_such_template"})
    assert is_error and refused["reason"] == "invalid_arguments"
    refused, is_error = tool_host.call("open_session", {"template": TEMPLATE, "draft_id": "draft_x"})
    assert is_error and refused["reason"] == "ambiguous_source"
    refused, is_error = tool_host.call("preview_operations", {"session_id": session_id, "operations": "set_scenario"})
    assert is_error and refused["reason"] == "invalid_arguments"
    refused, is_error = tool_host.call("preview_operations", {"session_id": session_id, "operations": []})
    assert is_error and refused["reason"] == "operation_refused"


def test_save_and_reopen_an_invalid_draft_through_the_tools(tool_host: ToolHost, drafts_dir: Path) -> None:
    """ADR-0012 decision 20 through MCP: an invalid draft is saved and reopened
    with the same hard errors."""
    blank, _ = tool_host.call("open_session", {"template": "blank_v3"})
    saved, is_error = tool_host.call("save_draft", {"session_id": blank["session_id"], "label": "unfinished"})
    assert not is_error and saved["valid"] is False and saved["dirty"] is False
    assert Path(saved["path"]).parent == drafts_dir
    listed, _ = tool_host.call("list_drafts", {})
    assert listed["directory"] == str(drafts_dir)
    assert [(d["draft_id"], d["label"], d["valid"]) for d in listed["drafts"]] == [(saved["draft_id"], "unfinished", False)]
    reopened, _ = tool_host.call("open_session", {"draft_id": saved["draft_id"]})
    assert reopened["valid"] is False and reopened["error_codes"] == blank["error_codes"]
    assert reopened["draft_id"] == saved["draft_id"]


def test_resources_serve_the_brief_the_catalog_and_the_summary(tool_host: ToolHost) -> None:
    server = McpServer(tool_host)
    # No session open: the brief and the blank catalog.
    resources = _rpc(server, "resources/list")["result"]["resources"]
    assert [r["uri"] for r in resources] == ["payments-mogul://brief", "payments-mogul://operations"]
    brief = _rpc(server, "resources/read", {"uri": "payments-mogul://brief"})["result"]["contents"][0]
    assert brief["text"] == BRIEF_FILE.read_bytes().decode("utf-8")
    assert content.BRIEF_PATH == BRIEF_FILE
    blank = json.loads(_rpc(server, "resources/read", {"uri": "payments-mogul://operations"})["result"]["contents"][0]["text"])
    assert blank["session_id"] is None and blank["operations"]

    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    uris = [r["uri"] for r in _rpc(server, "resources/list")["result"]["resources"]]
    assert uris == ["payments-mogul://brief", "payments-mogul://operations",
                    f"payments-mogul://session/{session_id}/summary"]
    catalog = json.loads(_rpc(server, "resources/read", {"uri": "payments-mogul://operations"})["result"]["contents"][0]["text"])
    assert catalog["session_id"] == session_id
    summary = json.loads(_rpc(server, "resources/read", {
        "uri": f"payments-mogul://session/{session_id}/summary"})["result"]["contents"][0]["text"])
    tool_summary, _ = tool_host.call("get_world_summary", {"session_id": session_id})
    assert summary == json.loads(json.dumps(tool_summary, default=str))

    assert _rpc(server, "resources/read", {"uri": "payments-mogul://session/sess_missing/summary"})["error"]["code"] == RESOURCE_NOT_FOUND
    for uri in ("payments-mogul://session/" + session_id, "payments-mogul://yaml", "file:///etc/passwd"):
        assert _rpc(server, "resources/read", {"uri": uri})["error"]["code"] == RESOURCE_NOT_FOUND
    # Deferred by spec 101: no resource returns the full open YAML.
    assert not [u for u in uris if "yaml" in u or "document" in u]


#: Intent ids the specs name as the contract itself; every other intent id of
#: a shipped world is that world's own.
CONTRACT_INTENT_IDS = {
    "Spend", "Return", "Onboard", "Load", "Withdraw", "Load-Funding",
    "Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing",
}


def _world_ids() -> set[str]:
    """The authored ids of the shipped worlds: vendors, products, Pops,
    pipeline profiles, and the intent ids their profiles forward under."""
    ids: set[str] = set()
    for path in (DEFAULT_WORLD, REPO / "tests" / "fixtures" / "v3_pipeline_full.yaml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        world = document["world"]
        ids.update(p["pop_id"] for p in world["pops"])
        for vendor in world["vendor_agents"]:
            ids.add(vendor["vendor_id"])
            ids.update(p["product_id"] for p in vendor["products"])
        for profile in document["pipeline"]["pipeline_profiles"]:
            ids.add(profile["pipeline_profile_id"])
            for intent in profile.get("transaction_intents") or []:
                ids.add(intent["intent_id"])
                ids.update(_all_values(intent, "outgoing_intent_id"))
    ids -= CONTRACT_INTENT_IDS
    assert {"vendor_scheme", "prod_prepaid_alpha", "pop_main", "prepaid_card_pipeline",
            "Purchase-Clearing-Processor", "Refund-Presentment"} <= ids
    return ids


def _all_values(obj: Any, key: str) -> list[str]:
    """Every string under `key`, at any depth."""
    found: list[str] = []
    if isinstance(obj, dict):
        for name, value in obj.items():
            if name == key and isinstance(value, str):
                found.append(value)
            found.extend(_all_values(value, key))
    elif isinstance(obj, list):
        for value in obj:
            found.extend(_all_values(value, key))
    return found


def _names_no_world_id(texts: list[str]) -> None:
    for world_id in _world_ids():
        pattern = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(world_id)}(?![A-Za-z0-9_-])")
        for text in texts:
            assert not pattern.search(text), world_id


def test_prompts_follow_the_assistant_rules_and_carry_no_rate_or_world_id(tool_host: ToolHost) -> None:
    """Spec 97 §Assistant rules, spec 102 §How to work, spec 101: a prompt
    contains no confidential rate; nothing teaches a shipped world's ids."""
    server = McpServer(tool_host)
    prompts = _rpc(server, "prompts/list")["result"]["prompts"]
    assert [p["name"] for p in prompts] == PROMPTS
    by_name = {p["name"]: p for p in prompts}
    assert [(a["name"], a["required"]) for a in by_name["add_party"]["arguments"]][0] == ("kind", True)

    texts: dict[str, str] = {}
    for name, arguments in (
        ("design_world", {"goal": "a two-issuer card market"}),
        ("add_party", {"kind": "kit_custodian_bank", "session_id": "sess_abc"}),
        ("fee_from_document", {"party": "the processor"}),
    ):
        result = _rpc(server, "prompts/get", {"name": name, "arguments": arguments})["result"]
        assert result["description"]
        (message,) = result["messages"]
        assert message["role"] == "user" and message["content"]["type"] == "text"
        texts[name] = message["content"]["text"]

    for name, text in texts.items():
        assert "payments-mogul://brief" in text, name
        assert "get_world_summary" in text and "list_diagnostics" in text, name
        assert "preview_operations" in text and "apply_preview" in text, name
        assert "replacement YAML" in text, name
        assert re.search(r"only after the user confirmed", text), name
        for words in MONEY_FACT_WORDS:
            assert words in text, (name, words)
        assert "validation codes" in text, name
    assert "a two-issuer card market" in texts["design_world"]
    assert "kit_custodian_bank" in texts["add_party"] and "sess_abc" in texts["add_party"]
    fee = texts["fee_from_document"]
    assert "the processor" in fee
    assert "later delivery" in fee and "chapter 99" in fee
    assert "Confidential documents stay local" in fee
    assert "Interchange is outside" in fee
    # No rate: no percentage, no currency amount, no basis points.
    assert not re.search(r"\d\s*%|\bbps\b|\d+\.\d+|[$€£]\s*\d|\b(USD|EUR|GBP)\b", fee)

    # Nothing the server teaches names an id of a shipped world.
    taught = list(texts.values())
    taught.append(json.dumps(_rpc(server, "tools/list")["result"]))
    taught.append(json.dumps(prompts))
    taught.append(json.dumps(_rpc(server, "resources/list")["result"]))
    taught.append(_rpc(server, "initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]["instructions"])
    _names_no_world_id(taught)

    # add_party names the kits the catalog has, by name, when it knows them.
    kits = [e["name"] for e in tool_host.store.operations(None)["kits"]]
    unknown = _rpc(server, "prompts/get", {"name": "add_party", "arguments": {"kind": "zeppelin"}})["result"]
    for kit in kits:
        assert kit in unknown["messages"][0]["content"]["text"]
    assert _rpc(server, "prompts/get", {"name": "add_party", "arguments": {}})["error"]["code"] == INVALID_PARAMS
    assert _rpc(server, "prompts/get", {"name": "design_world", "arguments": {"rate": "1"}})["error"]["code"] == INVALID_PARAMS


def test_prompts_and_tool_descriptions_carry_the_workflow_of_the_brief(tool_host: ToolHost) -> None:
    """Spec 102 §How to work, steps 5-7, and §Parties; spec 97 §Assistant
    rules: route mismatches and companion fixes are told to the user,
    `undo_last` follows a confirmation, `export_world` works only without a
    hard error, the four-party card path settles at the scheme, and a kit's
    intent ids are left out unless the user named them or the kit asks."""
    server = McpServer(tool_host)
    texts = {
        name: _rpc(server, "prompts/get", {"name": name, "arguments": arguments})["result"]["messages"][0]["content"]["text"]
        for name, arguments in (("design_world", {}), ("add_party", {"kind": "issuer"}), ("fee_from_document", {}))
    }
    for name, text in texts.items():
        flat = " ".join(text.split())
        # Step 5: route mismatches and companion fixes.
        assert "route_mismatches" in flat and "companion_fixes" in flat, name
        assert re.search(r"Tell the user about every entry of route_mismatches and companion_fixes", flat), name
        assert "a purchase does not lower the balance, or a refund does not raise it" in flat, name
        assert "a valid world can still have one" in flat, name
        assert "Nothing applies a fix unasked" in flat, name
        assert "preview the same batch again with the fix's operations added" in flat, name
        # Step 6: undo after confirmation, for the revision that was read.
        assert "undo_last" in flat and "only after the user confirmed the undo" in flat, name
        assert "the revision the session reported last" in flat, name
        # Step 7: export only without a hard error.
        assert "export_world returns the normalized YAML only when the diagnostics have no hard error" in flat, name
        assert "Export happens in the World Builder UI" not in flat, name
        # Parties: settlement at the scheme, and intent ids read from the world.
        assert "settles purchases and refunds at the scheme" in flat, name
        assert "settlement container is a money fact the user must name" in flat, name
        assert re.search(r"Leave a kit's .*intent ids out of a proposal unless the user named them or "
                         r"the kit asked for a choice", flat), name
        assert "When a kit refusal lists candidates" in flat and "ask which one to use" in flat, name
        assert "instrument_roles names a selector only where the world gives several" in flat, name
        assert "declares the Onboard intent" in flat, name
        # A fix may leave a side unrepaired; arguments that name an entity come from the world.
        assert "Its text may name a contract side it does not repair" in flat, name
        assert "Take such a value from the world" in flat and "Do not invent one" in flat, name
        # Delete: the paths of a refusal, the last product of a vendor, a Pop.
        assert "the paths that can be used, and the reason for each path that cannot" in flat, name
        assert "For the last product of a vendor only cascade can be used, and it deletes the vendor too" in flat, name
        assert "delete_pop offers no rebind" in flat, name
        # Still no edit by YAML, and no rate.
        assert "replacement YAML" in flat, name
        assert not re.search(r"\d\s*%|\bbps\b|\d+\.\d+|[$€£]\s*\d|\b(USD|EUR|GBP)\b", flat), name
    add_party = " ".join(texts["add_party"].split())
    assert "Leave the kit's intent ids out unless I named them" in add_party
    assert "list them and ask me which one to use" in add_party
    assert "every route mismatch and every companion fix" in add_party
    design = " ".join(texts["design_world"].split())
    assert "offer to undo it" in design and "call export_world" in design
    listed = {p["name"]: p for p in _rpc(server, "prompts/list")["result"]["prompts"]}
    assert "four-party card path" in listed["add_party"]["description"]
    assert "route mismatches and companion fixes" in listed["design_world"]["description"]

    # The tools say the same to a host that shows only their descriptions.
    tools = {t["name"]: t for t in _rpc(server, "tools/list")["result"]["tools"]}
    preview = tools["preview_operations"]["description"]
    assert "route_mismatches" in preview and "companion_fixes" in preview and "Tell the user" in preview
    assert "no fix is applied unasked" in preview and "candidates" in preview
    undo = tools["undo_last"]["description"]
    for words in ("confirmation_required", "stale_revision", "nothing_to_undo", "names the operations undone"):
        assert words in undo, words
    assert "only after the user told you to undo" in undo
    export = tools["export_world"]["description"]
    for words in ("no hard error", "export_refused", "lists the errors", "writes no file"):
        assert words in export, words
    assert "undo_last" in tools["apply_preview"]["description"]
    instructions = _rpc(server, "initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]["instructions"]
    for words in ("route mismatch", "companion fix", "undo_last only after the user confirmed the undo",
                  "export_world", "no hard error", "Leave a kit's intent ids out"):
        assert words in instructions, words

    # The brief is chapter 102 as it is now, and every tool it names is served.
    brief = _rpc(server, "resources/read", {"uri": "payments-mogul://brief"})["result"]["contents"][0]["text"]
    assert brief == BRIEF_FILE.read_bytes().decode("utf-8")
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", brief)) & set(EDITOR_TOOLS)
    assert {"preview_operations", "apply_preview", "undo_last", "export_world"} <= named <= set(tools)

    _names_no_world_id([*texts.values(), json.dumps(list(tools.values())), instructions])


def test_world_builder_readme_names_the_launch_and_both_working_directory_forms() -> None:
    """Spec 101 §Host config shape: the README for World Builder names the
    checkout working directory and the installed module path."""
    readme = (REPO / "engine" / "world_builder" / "README.md").read_text(encoding="utf-8")
    assert "python -m engine.world_builder.mcp" in readme
    assert '"args": ["-m", "engine.world_builder.mcp"]' in readme
    assert "uvicorn engine.world_builder.service:app --port 8090" in readme
    assert "PAYMENTS_MOGUL_WB_DRAFTS_DIR" in readme and "~/.payments-mogul/world-builder/drafts/" in readme
    assert "--with-ui" in readme
    assert "working directory" in readme and "PYTHONPATH" in readme
    for tool in EDITOR_TOOLS:
        assert f"`{tool}`" in readme
    for name in PROMPTS + ["payments-mogul://brief", "payments-mogul://operations"]:
        assert name in readme


def test_world_builder_readme_describes_undo_export_and_the_preview_findings() -> None:
    """ADR-0012 decisions 24-30 as the README tells them to an author."""
    readme = (REPO / "engine" / "world_builder" / "README.md").read_text(encoding="utf-8")
    tool_rows = re.findall(r"^\| `([a-z_]+)` \|", readme, flags=re.MULTILINE)
    assert [name for name in tool_rows if name in EDITOR_TOOLS] == EDITOR_TOOLS
    assert "twelve editor tools" in readme and len(EDITOR_TOOLS) == 12
    # Undo and export over MCP.
    for words in ("`confirmation_required`", "`stale_revision`", "`nothing_to_undo`", "`undone.operations`",
                  "`export_refused`", "`yaml_text`", "writes no file", "there is no redo tool"):
        assert words in readme, words
    # What a preview reports.
    for words in ("`route_mismatches`", "`companion_fixes`", "`withheld_fixes`",
                  "`E_INVOICE_PARTY_PRODUCT_MISSING`",
                  "`E_POP_SETTLEMENT_INVALID`", "never applies a fix unasked",
                  "none blocks Confirm or Export"):
        assert words in readme, words
    # Kits, delete and forms. Several candidates refuse a money-moving id
    # (spec 97 §Fitting kits to existing routes), and since ADR-0012 decision
    # 33 an authorization id the destination does not settle is asked too.
    assert "the kit's suggestion is used and shown as a `default_applied` note" not in readme
    for words in ("several candidates for a purchase or refund id that moves money, the preview is "
                  "refused with `missing_argument`",
                  "the candidates are the destination's incoming intent ids that no channel yet delivers",
                  "the id is asked, not guessed",
                  "The kit's own suggestion is used only when the destination declares no incoming id",
                  "`instrument_roles`", "`ctx.instrument.<role>`", "`Onboard`",
                  "settles purchases and refunds at the scheme", "`scheme.settlement_opening_amount`",
                  "`cascade` also deletes the vendor", "does not offer `rebind`",
                  "generated from the operation catalog", "`fees[].filter`"):
        assert words in readme, words
    # What a companion fix does and where it offers none; the delete that answers in a batch.
    for words in ("A fix changes who is named on a contract. It opens no money.",
                  "No new role on an instrument for another product",
                  # A side kept off is said in `withheld_fixes`, with a fix beside it or without
                  # (ADR-0012 decision 38).
                  "Such a side gets no fix. The preview says so in `withheld_fixes`, with the reason "
                  "`would_add_product_to_settlement_chain`, whether or not a fix repairs other sides.",
                  "the debtor of `sd_load_pop_to_rail` becomes `load_payer`",
                  "the refusal is raised for the delete that leaves the vendor empty"):
        assert words in readme, words
    assert "No tool writes YAML" not in readme
    _names_no_world_id([readme])


# ------------------------------------- review findings: the stream stays JSON-RPC

#: A draft that is allowed to be invalid and holds non-finite numbers. No id
#: of a shipped world.
NON_FINITE_YAML = """\
scenario:
  id: prototype_vendor_pop_v1
  seed: 1
world:
  pops:
    - pop_id: pop_nf
      pop_label: "a pop"
      pop_count: .inf
      product_links:
        - vendor_id: vendor_nf
          product_id: product_nf
          daily_onboard: .nan
          floor: -.inf
"""


def _tool_line(request_id: int, name: str, arguments: dict[str, Any]) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})


def test_mcp_stdout_nan_infinity_not_json(host: RawHost) -> None:
    """Finding mcp-stdout-nan-infinity-not-json. A non-finite number in a
    draft, in an argument or as an id never puts a bare NaN / Infinity token
    on stdout, and NaN / Infinity on stdin is a parse error. `RawHost.read`
    parses every line as a strict JSON parser does."""
    host.initialize()
    opened, _ = host.call("open_session", {"yaml_text": NON_FINITE_YAML})
    assert opened["parses"] is True and opened["valid"] is False
    session_id = opened["session_id"]

    entity, result = host.call("get_entity", {"session_id": session_id, "kind": "pop", "id": "pop_nf"})
    assert result["isError"] is False
    assert entity["entity"]["pop_count"] == "Infinity"
    assert entity["entity"]["product_links"][0]["daily_onboard"] == "NaN"
    assert entity["entity"]["product_links"][0]["floor"] == "-Infinity"
    summary, _ = host.call("get_world_summary", {"session_id": session_id})
    assert _find_key(summary, "pop_count") == "Infinity"
    read = host.result("resources/read", {"uri": f"payments-mogul://session/{session_id}/summary"})
    assert _find_key(_strict_json(read["contents"][0]["text"]), "pop_count") == "Infinity"

    # A JSON number that overflows (valid JSON) as an argument: answered in JSON.
    huge = _tool_line(900, "preview_operations", {
        "session_id": session_id, "operations": [{"op": "set_scenario", "args": {"seed": "__HUGE__"}}]})
    host.send_raw(huge.replace('"__HUGE__"', "1e999"))
    response = host.read()
    assert response["id"] == 900 and "result" in response
    assert _strict_json(response["result"]["content"][0]["text"]) == response["result"]["structuredContent"]
    # ... and as the id: there is nothing finite to echo.
    host.send_raw('{"jsonrpc":"2.0","id":1e999,"method":"ping"}')
    response = host.read()
    assert response["id"] is None and response["error"]["code"] == INVALID_REQUEST
    # NaN / Infinity are not JSON.
    for line in ('{"jsonrpc":"2.0","id":NaN,"method":"ping"}',
                 '{"jsonrpc":"2.0","id":5,"method":"ping","params":{"x":Infinity}}',
                 '{"jsonrpc":"2.0","id":6,"method":"ping","params":{"x":-Infinity}}'):
        host.send_raw(line)
        response = host.read()
        assert response["id"] is None and response["error"]["code"] == PARSE_ERROR, response

    assert host.result("ping") == {}
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()
    for line in host.lines:
        assert b"NaN," not in line.replace(b'"NaN"', b"") and b":Infinity" not in line


def test_mcp_tool_results_and_messages_are_strict_json() -> None:
    """Finding mcp-stdout-nan-infinity-not-json, in-process: the JSON text of
    a tool result, its structured content and the message line never hold a
    token strict JSON does not have, whatever the body holds."""
    body = {
        "nan": float("nan"), "list": [float("inf"), -float("inf"), 1.5],
        float("inf"): "a non-finite key", ("a", 1): "a tuple key",
        "bytes": b"\xff\x00", "when": datetime.date(2026, 2, 1), "set": {3, 1, 2},
    }
    text = result_text(body)
    expected = {
        "nan": "NaN", "list": ["Infinity", "-Infinity", 1.5],
        "Infinity": "a non-finite key", "('a', 1)": "a tuple key",
        "bytes": "\\xff\x00", "when": "2026-02-01", "set": [1, 2, 3],
    }
    assert _strict_json(text) == expected
    result = tool_result(body, False)
    assert result["structuredContent"] == expected
    line = mcp_server._dump({"jsonrpc": "2.0", "id": 1, "result": {"raw": body}})
    assert "\n" not in line
    assert _strict_json(line)["result"]["raw"] == expected


def test_mcp_lone_surrogate_silent_exit(host: RawHost) -> None:
    """Finding mcp-lone-surrogate-silent-exit. Valid JSON can carry half a
    character (one UTF-16 surrogate escape without its pair). Each such
    request is answered with a JSON-RPC error and the server stays up."""
    host.initialize()
    opened, _ = host.call("open_session", {"template": "blank_v3"})

    host.send_raw('{"jsonrpc":"2.0","id":41,"method":"tools/call","params":{"name":"open_session",'
                  '"arguments":{"template":"blank_v3","label":"draft \\ud83d"}}}')
    response = host.read(timeout=30)
    assert response["id"] == 41 and response["error"]["code"] == INVALID_PARAMS, response
    host.send_raw('{"jsonrpc":"2.0","id":42,"method":"x\\ud800"}')
    response = host.read(timeout=30)
    assert response["id"] == 42 and response["error"]["code"] == INVALID_REQUEST, response
    host.send_raw('{"jsonrpc":"2.0","id":"\\udfff","method":"ping"}')
    response = host.read(timeout=30)
    assert response["id"] is None and response["error"]["code"] == INVALID_REQUEST, response
    # A notification is never answered, and a pair is a character like any other.
    host.send_raw('{"jsonrpc":"2.0","method":"x\\ud800","params":{"k":"\\udc00"}}')
    host.send_raw('{"jsonrpc":"2.0","id":43,"method":"x\\ud83d\\ude00"}')
    response = host.read(timeout=30)
    assert response["id"] == 43 and response["error"]["code"] == METHOD_NOT_FOUND
    assert response["error"]["message"].endswith("\U0001f600")

    # The connection and its session are still there.
    assert host.result("ping") == {}
    diagnostics, result = host.call("list_diagnostics", {"session_id": opened["session_id"]})
    assert result["isError"] is False and diagnostics["session_id"] == opened["session_id"]
    assert [s for s in host.call("list_drafts")[0]["drafts"]] == []
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()
    assert "Traceback" not in host.stderr_text()


def test_mcp_a_response_that_holds_a_lone_surrogate_is_escaped_not_dropped(tool_host: ToolHost) -> None:
    """Finding mcp-lone-surrogate-silent-exit, the output side: text that
    cannot be encoded as UTF-8 (a draft can hold it through a YAML escape) is
    written as its JSON escape. The response is never dropped and an encoding
    error is not taken for a closed pipe."""
    server = McpServer(tool_host)
    server._methods["ping"] = lambda params: {"label": "half \ud83d", "\udfff": [b"\xed\xa0\xbd"]}
    out = io.BytesIO()
    mcp_server.serve(server, io.BytesIO(
        b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"prompts/list"}\n'), out)
    first, second = out.getvalue().splitlines(keepends=True)
    assert b"\\ud83d" in first and b"\\udfff" in first
    assert _strict_json(first) == {
        "jsonrpc": "2.0", "id": 1, "result": {"label": "half \ud83d", "\udfff": ["\\xed\\xa0\\xbd"]}}
    assert _strict_json(second)["id"] == 2


def test_mcp_deep_nesting_recursionerror_crash(host: RawHost) -> None:
    """Finding mcp-deep-nesting-recursionerror-crash. JSON nested deeper than
    the parser goes is a parse error, deep JSON the parser accepts is answered
    like any request, and the process goes on."""
    host.initialize()
    opened, _ = host.call("open_session", {"template": "blank_v3"})
    deep = "[" * 10000 + "]" * 10000
    host.send_raw('{"jsonrpc":"2.0","id":1,"method":"ping","params":{"a":' + deep + "}}")
    response = host.read(timeout=30)
    assert response["id"] is None and response["error"]["code"] == PARSE_ERROR, response
    host.send_raw("[" * 100000)
    response = host.read(timeout=30)
    assert response["id"] is None and response["error"]["code"] == PARSE_ERROR, response

    # Depth the parser takes: ignored params, and arguments a tool walks.
    accepted = "[" * 3000 + "]" * 3000
    host.send_raw('{"jsonrpc":"2.0","id":51,"method":"ping","params":{"a":' + accepted + "}}")
    assert host.read(timeout=30) == {"jsonrpc": "2.0", "id": 51, "result": {}}
    host.send_raw(_tool_line(52, "preview_operations", {
        "session_id": opened["session_id"],
        "operations": [{"op": "set_scenario", "args": {"seed": "__DEEP__"}}]}).replace('"__DEEP__"', accepted))
    response = host.read(timeout=60)
    assert response["id"] == 52 and (("result" in response) != ("error" in response)), response
    if "result" in response:
        assert response["result"]["isError"] is True

    assert host.result("ping") == {}
    state, result = host.call("list_diagnostics", {"session_id": opened["session_id"]})
    assert result["isError"] is False and state["revision"] == 0
    assert host.close() == 0
    host.assert_stdout_is_only_mcp()


def test_mcp_no_line_ends_the_read_loop(tool_host: ToolHost, monkeypatch: pytest.MonkeyPatch) -> None:
    """Findings mcp-deep-nesting-recursionerror-crash and
    mcp-lone-surrogate-silent-exit, in-process: whatever parsing, dispatch or
    serialization raises, the line is answered with a JSON-RPC error and the
    next line is read. Only a closed stream ends the loop."""
    server = McpServer(tool_host)
    assert json.loads(server.handle_text("[" * 100000))["error"]["code"] == PARSE_ERROR
    assert json.loads(server.handle_text('{"jsonrpc":"2.0","id":NaN,"method":"ping"}'))["error"]["code"] == PARSE_ERROR

    def recurse(message: Any) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    with monkeypatch.context() as patch:
        patch.setattr(server, "handle_message", recurse)
        failed = json.loads(server.handle_text('{"jsonrpc":"2.0","id":"r1","method":"ping"}'))
        assert failed["id"] == "r1" and failed["error"]["code"] == INTERNAL_ERROR
        assert "RecursionError" in failed["error"]["message"]
        # A notification is never answered, and a batch has no single id.
        assert server.handle_text('{"jsonrpc":"2.0","method":"notifications/initialized"}') is None
        assert json.loads(server.handle_text('[{"jsonrpc":"2.0","id":1,"method":"ping"}]'))["id"] is None

    # A response the server cannot serialize is an error for that id, not a crash.
    endless: list[Any] = []
    endless.append(endless)
    server._methods["ping"] = lambda params: {"loop": endless}
    failed = json.loads(server.handle_text('{"jsonrpc":"2.0","id":7,"method":"ping"}'))
    assert failed["id"] == 7 and failed["error"]["code"] == INTERNAL_ERROR
    del server._methods["ping"]
    server._methods["ping"] = server._ping

    # Even `handle_text` failing leaves a JSON-RPC line and the loop running.
    calls = {"n": 0}
    real = server.handle_text

    def flaky(text: str) -> Optional[str]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("anything")
        return real(text)

    monkeypatch.setattr(server, "handle_text", flaky)
    out = io.BytesIO()
    mcp_server.serve(server, io.BytesIO(
        b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        b"\xff\xfe not utf-8\n"
        b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'), out)
    answers = [_strict_json(line) for line in out.getvalue().splitlines()]
    assert [a.get("id") for a in answers] == [None, None, 2]
    assert [a.get("error", {}).get("code") for a in answers] == [INTERNAL_ERROR, PARSE_ERROR, None]

    # A closed stream is the host going away: the loop returns.
    closed = io.BytesIO()
    closed.close()
    mcp_server.serve(server, io.BytesIO(b'{"jsonrpc":"2.0","id":3,"method":"ping"}\n'), closed)


# ------------------------------- review findings: --with-ui shutdown and the log


def _dirty_session_over_stdio(host: RawHost, seed: int) -> str:
    opened, _ = host.call("open_session", {"template": TEMPLATE})
    preview, _ = host.call("preview_operations", {
        "session_id": opened["session_id"], "operations": [{"op": "set_scenario", "args": {"seed": seed}}]})
    applied, _ = host.call("apply_preview", {
        "session_id": opened["session_id"], "preview_id": preview["preview_id"], "confirm": True})
    assert applied["dirty"] is True
    return opened["session_id"]


def _request_in_flight(port: int, session_id: str) -> list[socket.socket]:
    """Leave the editor UI with a request in flight: an assistant message
    whose provider accepts the connection and never answers. uvicorn waits
    for such a request when it is asked to stop. Returns the provider's
    sockets; they are held open until the caller closes them."""
    provider = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    provider.bind(("127.0.0.1", 0))
    provider.listen(5)
    base = f"http://127.0.0.1:{port}"
    _http("POST", f"{base}/session/{session_id}/assistant/connect", {
        "provider_kind": "openai_compatible", "api_key": "sk-never-answered", "model": "any-model",
        "base_url": f"http://127.0.0.1:{provider.getsockname()[1]}/v1"})

    def message() -> None:
        try:
            _http("POST", f"{base}/session/{session_id}/assistant/message", {"text": "hello"})
        except Exception:  # noqa: BLE001 - the server goes away under this request
            pass

    threading.Thread(target=message, daemon=True).start()
    deadline = time.monotonic() + 30
    provider.settimeout(1.0)
    while True:  # the UI is waiting on the provider once it has connected to it
        try:
            connection, _ = provider.accept()
        except socket.timeout:
            assert time.monotonic() < deadline, "the assistant never called its provider"
            continue
        connection.settimeout(10.0)
        assert connection.recv(1 << 16).startswith(b"POST ")
        return [connection, provider]


def _sigint_is_ignored() -> bool:
    # A child inherits an ignored SIGINT (a background job of a non-interactive shell).
    return signal.getsignal(signal.SIGINT) is signal.SIG_IGN


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("in_flight, way_out", [
    (True, "stdin_closed"),
    (True, "SIGTERM"),
    (False, "stdin_closed"),
    (False, "SIGINT"),
])
def test_mcp_with_ui_shutdown_drops_dirty_draft(tmp_path: Path, in_flight: bool, way_out: str) -> None:
    """Finding mcp-with-ui-shutdown-drops-dirty-draft. With `--with-ui` every
    dirty draft is written as an autosave draft on every way out, also when
    the editor UI cannot stop because a request is in flight, and it is
    written once (ADR-0012 decision 20)."""
    if way_out == "SIGINT" and _sigint_is_ignored():
        pytest.skip("SIGINT is ignored in this process and in the children it starts")
    port = _free_port()
    host = RawHost(tmp_path, "--with-ui", "--port", str(port))
    stuck: list[socket.socket] = []
    try:
        host.initialize()
        session_id = _dirty_session_over_stdio(host, seed=31)
        assert _http("GET", f"http://127.0.0.1:{port}/session/{session_id}")["dirty"] is True
        assert not host.drafts_dir.exists() or not list(host.drafts_dir.iterdir())
        if in_flight:
            stuck = _request_in_flight(port, session_id)
        started = time.monotonic()
        if way_out == "stdin_closed":
            code = host.close()
        else:
            host.proc.send_signal(getattr(signal, way_out))
            code = host.proc.wait(timeout=60)
        elapsed = time.monotonic() - started
        assert code == 0, host.stderr_text()
        # About 1.2 s when the UI cannot stop, 2.5 s at the most on a machine
        # with three busy processes a core. A wait of 5 s is a regression.
        assert elapsed < 5, elapsed

        drafts = sorted(host.drafts_dir.glob("*.draft.json"))
        assert len(drafts) == 1, [d.name for d in drafts]
        record = json.loads(drafts[0].read_text(encoding="utf-8"))
        assert record["autosave"] is True
        assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 31
        stderr = host.stderr_text()
        assert stderr.count("written as autosave draft") == 1, stderr
        # The case under test: the UI thread did not stop within its wait.
        assert ("still had a request in flight" in stderr) is in_flight, stderr
        assert "Traceback" not in stderr
    finally:
        for held in stuck:
            held.close()
        host.kill()
    host.assert_stdout_is_only_mcp()


_SIGNAL_BEFORE_THE_HOLD = """
import os, signal, sys
from engine.world_builder.mcp import __main__ as mcp_main
from engine.world_builder.mcp import server as mcp_server

def call(mcp, name, arguments):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return mcp.handle_message(message)["result"]["structuredContent"]

def serve(mcp, reader, writer):
    # A host that leaves a dirty draft and disconnects at once.
    opened = call(mcp, "open_session", {"template": "blank_v3"})
    preview = call(mcp, "preview_operations", {
        "session_id": opened["session_id"], "operations": [{"op": "set_scenario", "args": {"seed": 41}}]})
    applied = call(mcp, "apply_preview", {
        "session_id": opened["session_id"], "preview_id": preview["preview_id"], "confirm": True})
    assert applied["dirty"] is True

hold_signals = mcp_main._hold_signals
calls = []

def signal_arrives_first():
    # The signal of a host that closes stdin and terminates at once: it is
    # delivered when shutdown has begun and the signals are not held yet.
    calls.append(1)
    if len(calls) == 1:
        os.kill(os.getpid(), getattr(signal, sys.argv[1]))
    return hold_signals()

mcp_server.serve = serve
mcp_main._hold_signals = signal_arrives_first
raise SystemExit(mcp_main.main([]))
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("signal_name", ["SIGTERM", "SIGINT"])
def test_mcp_a_signal_that_arrives_as_shutdown_begins_does_not_skip_the_autosave(
        tmp_path: Path, signal_name: str) -> None:
    """A host that closes stdin and terminates at once. The signal can arrive
    after the read loop has ended and before shutdown holds the signals; the
    exit it raises there must not skip the autosave."""
    if signal_name == "SIGINT" and _sigint_is_ignored():
        pytest.skip("SIGINT is ignored in this process and in the children it starts")
    env = dict(os.environ)
    env[drafts_store.DRAFTS_DIR_ENV] = str(tmp_path / "drafts")
    done = subprocess.run([sys.executable, "-c", _SIGNAL_BEFORE_THE_HOLD, signal_name],
                          cwd=str(REPO), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    stderr = done.stderr.decode("utf-8", errors="replace")
    assert done.returncode == 0, stderr
    assert done.stdout == b""
    drafts = sorted((tmp_path / "drafts").glob("*.draft.json"))
    assert len(drafts) == 1, (stderr, [d.name for d in drafts])
    record = json.loads(drafts[0].read_text(encoding="utf-8"))
    assert record["autosave"] is True
    assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 41
    assert stderr.count("written as autosave draft") == 1, stderr
    assert "Traceback" not in stderr


_KEPT_FROM_EXITING = """
import os, runpy, signal, sys, threading, time
from engine.world_builder.mcp import server as mcp_server

entry, held = sys.argv[1], sys.argv[2]
sys.argv = sys.argv[:1]

def call(mcp, name, arguments):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    return mcp.handle_message(message)["result"]["structuredContent"]

def serve(mcp, reader, writer):
    # A host that leaves a dirty draft and disconnects, and a thread that is
    # not a daemon thread: the exit of the interpreter waits for it, as it
    # does for the thread of a slow name lookup of the assistant's provider.
    opened = call(mcp, "open_session", {"template": "blank_v3"})
    preview = call(mcp, "preview_operations", {
        "session_id": opened["session_id"], "operations": [{"op": "set_scenario", "args": {"seed": 43}}]})
    applied = call(mcp, "apply_preview", {
        "session_id": opened["session_id"], "preview_id": preview["preview_id"], "confirm": True})
    assert applied["dirty"] is True
    threading.Thread(target=time.sleep, args=(90,)).start()
    if held != "none":
        # The signal arrives while the drafts are being written.
        store = mcp.host.store
        autosave = store.autosave_dirty

        def autosave_under_a_signal():
            os.kill(os.getpid(), getattr(signal, held))
            time.sleep(0.2)
            return autosave()

        store.autosave_dirty = autosave_under_a_signal

mcp_server.serve = serve
if entry == "module":  # python -m engine.world_builder.mcp
    runpy.run_module("engine.world_builder.mcp", run_name="__main__")
else:  # a wrapper that calls main() itself
    from engine.world_builder.mcp import __main__ as mcp_main
    raise SystemExit(mcp_main.main([]))
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("entry", ["module", "main"])
@pytest.mark.parametrize("signal_name", ["SIGTERM", "SIGINT"])
@pytest.mark.parametrize("arrives", ["after_shutdown", "while_held"])
def test_mcp_a_signal_ends_a_process_that_a_thread_keeps_from_exiting(
        tmp_path: Path, entry: str, signal_name: str, arrives: str) -> None:
    """SIGTERM and SIGINT are held only while the autosave drafts are being
    written. Afterwards the exit of the interpreter can wait for a thread
    that is not a daemon thread, and a signal then ends the process at once:
    one that arrives after the shutdown, and one that arrived while the
    signals were held. The draft is on disk either way, once."""
    if signal_name == "SIGINT" and _sigint_is_ignored():
        pytest.skip("SIGINT is ignored in this process and in the children it starts")
    env = dict(os.environ)
    env[drafts_store.DRAFTS_DIR_ENV] = str(tmp_path / "drafts")
    stderr_path = tmp_path / "stderr.log"
    held = signal_name if arrives == "while_held" else "none"
    with open(stderr_path, "wb") as stderr_file:
        proc = subprocess.Popen([sys.executable, "-c", _KEPT_FROM_EXITING, entry, held],
                                cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=stderr_file)
        try:
            def stderr() -> str:
                return stderr_path.read_text(encoding="utf-8", errors="replace")

            if arrives == "while_held":
                # Nothing is sent from here: the held signal ends the process
                # when the drafts are written.
                try:
                    code = proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    raise AssertionError(f"the held {signal_name} did not end the process\n{stderr()}") from None
                assert "written as autosave draft" in stderr(), stderr()
            else:
                deadline = time.monotonic() + 60
                while "written as autosave draft" not in stderr():
                    assert proc.poll() is None and time.monotonic() < deadline, stderr()
                    time.sleep(0.02)
                time.sleep(0.5)  # the shutdown is over; the thread keeps the process
                assert proc.poll() is None, stderr()
                started = time.monotonic()
                proc.send_signal(getattr(signal, signal_name))
                try:
                    code = proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    raise AssertionError(f"{signal_name} did not end the process\n{stderr()}") from None
                assert time.monotonic() - started < 5
            assert proc.stdout is not None and proc.stdout.read() == b""
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    if entry == "module" or arrives == "while_held":
        assert code == 0, stderr()
        assert "Traceback" not in stderr(), stderr()
    else:
        # After main() has returned to a wrapper the handlers are the ones
        # of before the call: the default ones here.
        assert code in (0, -signal.SIGTERM), stderr()
    drafts = sorted((tmp_path / "drafts").glob("*.draft.json"))
    assert len(drafts) == 1, (stderr(), [d.name for d in drafts])
    record = json.loads(drafts[0].read_text(encoding="utf-8"))
    assert record["autosave"] is True
    assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 43
    assert stderr().count("written as autosave draft") == 1, stderr()


_SLOW_INTERPRETER_EXIT = """
import os, runpy, sys, time

class Slow:
    # Deleted when the interpreter clears the modules on its way out: by
    # then it runs no Python signal handler any more.
    def __del__(self, write=os.write, sleep=time.sleep):
        write(2, b"INTERPRETER EXIT\\n")
        sleep(1.5)

keep = Slow()
sys.argv = sys.argv[:1]
runpy.run_module("engine.world_builder.mcp", run_name="__main__")  # python -m
"""


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("signal_name", ["SIGTERM", "SIGINT"])
def test_mcp_a_signal_during_the_exit_of_the_interpreter_leaves_the_exit_status(
        tmp_path: Path, signal_name: str) -> None:
    """A host that closes stdin and terminates a moment later. The server
    has shut down cleanly and the interpreter is on its way out: the signal
    does not turn the exit status 0 into the status of the signal."""
    if signal_name == "SIGINT" and _sigint_is_ignored():
        pytest.skip("SIGINT is ignored in this process and in the children it starts")
    env = dict(os.environ)
    env[drafts_store.DRAFTS_DIR_ENV] = str(tmp_path / "drafts")
    stderr_path = tmp_path / "stderr.log"
    with open(stderr_path, "wb") as stderr_file:
        proc = subprocess.Popen([sys.executable, "-c", _SLOW_INTERPRETER_EXIT],
                                cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=stderr_file)
        try:
            deadline = time.monotonic() + 60
            while b"INTERPRETER EXIT" not in stderr_path.read_bytes():
                assert proc.poll() is None and time.monotonic() < deadline, stderr_path.read_bytes()
                time.sleep(0.02)
            proc.send_signal(getattr(signal, signal_name))
            code = proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
    assert code == 0, stderr
    assert "Traceback" not in stderr, stderr


_HANDLERS_AROUND_MAIN = """
import signal, sys
from engine.world_builder.mcp import __main__ as mcp_main

def mine(signum, frame):
    pass

if sys.argv[1] == "handler":
    signal.signal(signal.SIGINT, mine)
elif sys.argv[1] == "ignored":
    signal.signal(signal.SIGINT, signal.SIG_IGN)
before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
code = mcp_main.main([])
after = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
assert code == 0, code
assert before[0] is signal.SIG_DFL, before
assert after == before, (before, after)
sys.stderr.write("HANDLERS AS BEFORE\\n")
"""


@pytest.mark.parametrize("sigint", ["handler", "ignored"])
def test_mcp_main_returns_with_the_signal_handlers_it_found(tmp_path: Path, sigint: str) -> None:
    """A caller of `main()` in its own process gets its SIGTERM and SIGINT
    handlers back when `main()` returns: none is left ignored or replaced,
    and an ignored one stays ignored."""
    env = dict(os.environ)
    env[drafts_store.DRAFTS_DIR_ENV] = str(tmp_path / "drafts")
    done = subprocess.run([sys.executable, "-c", _HANDLERS_AROUND_MAIN, sigint],
                          cwd=str(REPO), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    stderr = done.stderr.decode("utf-8", errors="replace")
    assert done.returncode == 0, stderr
    assert done.stdout == b""
    assert "HANDLERS AS BEFORE" in stderr, stderr


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_mcp_a_held_signal_is_delivered_when_the_hold_is_released() -> None:
    """`_hold_signals`: a signal that arrives while held is not acted on and
    is not lost. It is delivered, once, to the handlers the release puts
    back; under an enclosing hold it stays noted until that one releases."""
    assert threading.current_thread() is threading.main_thread()
    got: list[int] = []
    mine = lambda signum, frame: got.append(signum)  # noqa: E731
    found = (signal.signal(signal.SIGTERM, mine), signal.signal(signal.SIGINT, mine))
    try:
        outer = mcp_main._hold_signals()
        inner = mcp_main._hold_signals()
        os.kill(os.getpid(), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.2)
        assert got == []
        inner()
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.2)
        assert got == []
        outer()
        assert sorted(got) == sorted([signal.SIGTERM, signal.SIGINT])
        assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == (mine, mine)

        # An ignored signal stays ignored while held and afterwards.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        del got[:]
        release = mcp_main._hold_signals()
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.2)
        release()
        assert got == [] and signal.getsignal(signal.SIGINT) is signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) is mine
    finally:
        signal.signal(signal.SIGTERM, found[0])
        signal.signal(signal.SIGINT, found[1])


def _apply_seeds(port: int, session_id: str, sent: list[int], acknowledged: list[int],
                 stop: threading.Event) -> None:
    """A browser that keeps changing the draft: preview and apply
    `set_scenario` with a rising seed over one keep-alive connection, until
    the editor UI stops answering. `sent` holds every seed whose apply was
    sent, `acknowledged` every seed whose apply was answered with 200."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)

    def post(path: str, body: dict[str, Any]) -> tuple[int, Any]:
        connection.request("POST", path, body=json.dumps(body).encode("utf-8"),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))

    seed = 100
    try:
        while not stop.is_set():
            seed += 1
            status, preview = post(f"/session/{session_id}/preview", {
                "operations": [{"op": "set_scenario", "args": {"seed": seed}}]})
            if status != 200:
                return
            sent.append(seed)
            status, applied = post(f"/session/{session_id}/apply", {"preview_id": preview["preview_id"]})
            if status != 200 or applied.get("revision") is None:
                return
            acknowledged.append(seed)
    except (OSError, http.client.HTTPException, ValueError):
        return  # the UI went away under the request: nothing was acknowledged
    finally:
        connection.close()


@pytest.mark.parametrize("in_flight", [False, True])
def test_mcp_with_ui_shutdown_keeps_every_acknowledged_change(tmp_path: Path, in_flight: bool) -> None:
    """The `--with-ui` shutdown race. The browser applies changes while the
    host disconnects. After the process has exited, the one autosave draft
    of the session holds every change the UI acknowledged with 200: the UI
    answers no apply after the draft is written. With a request in flight
    that never answers, the process still exits and says so."""
    for round_no, delay in enumerate((0.6, 0.45, 0.75)):
        round_dir = tmp_path / f"round{round_no}"
        round_dir.mkdir()
        port = _free_port()
        host = RawHost(round_dir, "--with-ui", "--port", str(port))
        stuck: list[socket.socket] = []
        stop = threading.Event()
        try:
            host.initialize()
            base = f"http://127.0.0.1:{port}"
            session_id = _http("POST", f"{base}/session/open", {"template": "blank_v3"})["session_id"]
            if in_flight:
                stuck = _request_in_flight(port, session_id)
            sent: list[int] = []
            acknowledged: list[int] = []
            browser = threading.Thread(
                target=_apply_seeds, args=(port, session_id, sent, acknowledged, stop), daemon=True)
            browser.start()
            deadline = time.monotonic() + 60
            while len(acknowledged) < 3:  # the browser is at work
                assert browser.is_alive() and time.monotonic() < deadline, (sent, acknowledged)
                time.sleep(0.01)
            time.sleep(delay)

            started = time.monotonic()
            code = host.close()
            elapsed = time.monotonic() - started
            browser.join(timeout=30)
            assert not browser.is_alive(), "the editor UI still answers after the process exited"
            stderr = host.stderr_text()
            assert code == 0, stderr
            assert elapsed < 5, elapsed  # see test_mcp_with_ui_shutdown_drops_dirty_draft

            drafts = sorted(host.drafts_dir.glob("*.draft.json"))
            assert len(drafts) == 1, [d.name for d in drafts]
            record = json.loads(drafts[0].read_text(encoding="utf-8"))
            assert record["autosave"] is True
            saved_seed = yaml.safe_load(record["yaml_text"])["scenario"]["seed"]
            # Every acknowledged apply is in the draft. An apply that was sent
            # and never answered may be in it or not.
            assert acknowledged[-1] <= saved_seed <= sent[-1], (
                f"round {round_no}: the last acknowledged apply set seed {acknowledged[-1]}, "
                f"the autosave draft holds seed {saved_seed}")
            assert stderr.count("written as autosave draft") == 1, stderr
            assert ("still had a request in flight" in stderr) is in_flight, stderr
            assert "Traceback" not in stderr
        finally:
            stop.set()
            for held in stuck:
                held.close()
            host.kill()
        host.assert_stdout_is_only_mcp()


def test_with_ui_a_last_job_is_the_last_thing_the_ui_thread_does(drafts_dir: Path) -> None:
    """`EditorUiThread.run(..., last=True)`: the job runs on the UI thread,
    once, and the UI answers no request after it, so nothing is acknowledged
    that the job did not see."""
    ui = EditorUiThread(_free_port())
    try:
        assert ui.start() is True
        assert _http("GET", f"{ui.url}health")
        ran: list[str] = []
        assert ui.run(lambda: ran.append(threading.current_thread().name) or "saved",
                      patience=30.0, last=True) == "saved"
        assert ran == ["world-builder-ui"]
        assert ui._thread is not None and ui._thread.is_alive()

        # A request sent now is never answered.
        answered: list[Any] = []

        def ask() -> None:
            try:
                answered.append(_http("GET", f"{ui.url}health"))
            except Exception as exc:  # noqa: BLE001 - the UI goes away under this request
                answered.append(exc)

        late = threading.Thread(target=ask, daemon=True)
        late.start()
        late.join(timeout=1.5)
        assert late.is_alive() and answered == []
        # A later job does not wait for the UI thread: it runs here.
        assert ui.run(lambda: threading.current_thread().name) == threading.current_thread().name
        assert ui.stop(timeout=0.3) is False
    finally:
        ui._parked.set()  # the test process goes on: let the thread end
        ui.stop()
    assert ui._thread is not None and not ui._thread.is_alive()

    # A last job the busy UI thread did not take within the patience is
    # withdrawn: it runs on the calling thread, once. When the UI thread is
    # free again it still answers nothing more.
    ui = EditorUiThread(_free_port())
    try:
        assert ui.start() is True
        release = threading.Event()
        assert ui._loop is not None
        ui._loop.call_soon_threadsafe(lambda: release.wait(20))
        ran = []
        assert ui.run(lambda: ran.append(threading.current_thread().name) or "saved",
                      patience=0.3, last=True) == "saved"
        assert ran == [threading.current_thread().name]
        release.set()
        answered = []
        late = threading.Thread(target=ask, daemon=True)
        late.start()
        late.join(timeout=1.5)
        assert late.is_alive() and answered == []
        assert ran == [threading.current_thread().name]
        assert ui._retired is True
    finally:
        ui._parked.set()
        ui.stop()
    assert ui._thread is not None and not ui._thread.is_alive()


def _dirty_session_in_process(server: McpServer, seed: int) -> str:
    opened = _rpc(server, "tools/call", {"name": "open_session", "arguments": {"template": "blank_v3"}})
    session_id = opened["result"]["structuredContent"]["session_id"]
    preview = _rpc(server, "tools/call", {"name": "preview_operations", "arguments": {
        "session_id": session_id, "operations": [{"op": "set_scenario", "args": {"seed": seed}}]}})
    applied = _rpc(server, "tools/call", {"name": "apply_preview", "arguments": {
        "session_id": session_id, "preview_id": preview["result"]["structuredContent"]["preview_id"],
        "confirm": True}})
    assert applied["result"]["structuredContent"]["dirty"] is True
    return session_id


def test_mcp_shutdown_autosaves_once_on_the_ui_thread_or_here(drafts_dir: Path) -> None:
    """Finding mcp-with-ui-shutdown-drops-dirty-draft and the shutdown race,
    in-process. `_shutdown` first stops the editor UI and then writes the
    autosave drafts, once: on the calling thread when the UI thread has
    ended; as the last thing the UI thread does when it has not."""
    main_thread = threading.current_thread().name
    ui = EditorUiThread(_free_port())
    try:
        assert ui.start() is True
        # The UI thread takes a job within the patience: it runs there.
        assert ui.run(lambda: threading.current_thread().name, patience=30.0) == "world-builder-ui"
        # A job it has started is waited for, however long the patience.
        assert ui.run(lambda: time.sleep(0.6) or threading.current_thread().name,
                      patience=0.2) == "world-builder-ui"

        # The UI thread is busy for longer than the patience: the job is
        # withdrawn and runs here, and it does not run again afterwards.
        ran: list[str] = []
        release = threading.Event()
        assert ui._loop is not None
        ui._loop.call_soon_threadsafe(lambda: release.wait(20))
        assert ui.run(lambda: ran.append(threading.current_thread().name) or "done", patience=0.3) == "done"
        release.set()
        assert ui.run(lambda: "after", patience=30.0) == "after"
        assert ran == [main_thread]

        # `_shutdown` with the UI serving and nothing in flight: the UI is
        # stopped first, and the one autosave draft per dirty session is
        # written when its thread has ended.
        store = SessionStore()
        tool_host = ToolHost(store)
        tool_host.run_serialized = ui.run
        _dirty_session_in_process(McpServer(tool_host), seed=77)

        calls: list[tuple[str, bool]] = []
        autosave = store.autosave_dirty

        def recorded() -> list[dict[str, Any]]:
            assert ui._thread is not None
            calls.append((threading.current_thread().name, ui._thread.is_alive()))
            return autosave()

        store.autosave_dirty = recorded  # type: ignore[method-assign]
        handlers = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
        mcp_main._shutdown(tool_host, ui)
        assert calls == [(main_thread, False)]
        assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == handlers
        assert ui._thread is not None and not ui._thread.is_alive()
        (draft_file,) = list(drafts_dir.glob("*.draft.json"))
        record = json.loads(draft_file.read_text(encoding="utf-8"))
        assert record["autosave"] is True
        assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 77
        draft_file.unlink()
    finally:
        ui.stop()

    # `_shutdown` with a UI that does not stop within its wait (a request in
    # flight): the one autosave is the last thing the UI thread does.
    ui = EditorUiThread(_free_port())
    try:
        assert ui.start() is True
        store = SessionStore()
        tool_host = ToolHost(store)
        tool_host.run_serialized = ui.run
        _dirty_session_in_process(McpServer(tool_host), seed=78)

        events: list[str] = []
        autosave = store.autosave_dirty
        store.autosave_dirty = lambda: events.append(  # type: ignore[method-assign]
            f"autosave on {threading.current_thread().name}") or autosave()
        real_stop = ui.stop
        ui.stop = lambda timeout=5.0: events.append("stop") or False  # type: ignore[method-assign]
        handlers = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
        started = time.monotonic()
        try:
            mcp_main._shutdown(tool_host, ui)
        finally:
            ui.stop = real_stop  # type: ignore[method-assign]
        assert time.monotonic() - started < 10
        assert events == ["stop", "autosave on world-builder-ui"]
        assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == handlers
        assert ui._retired is True and ui._thread is not None and ui._thread.is_alive()
        (draft_file,) = list(drafts_dir.glob("*.draft.json"))
        record = json.loads(draft_file.read_text(encoding="utf-8"))
        assert record["autosave"] is True
        assert yaml.safe_load(record["yaml_text"])["scenario"]["seed"] == 78
    finally:
        ui._parked.set()  # the test process goes on: let the thread end
        ui.stop()


class _EchoAuthorization(http.server.BaseHTTPRequestHandler):
    """A provider stand-in that sends the Authorization header back in a
    response header."""

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        self.send_response(401)
        self.send_header("X-Echo-Auth", self.headers.get("Authorization", ""))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


@pytest.mark.parametrize("level", ["debug", "info", "warning", "error"])
def test_mcp_log_level_caps_the_http_client_loggers(level: str) -> None:
    """Finding debug-log-prints-reflected-response-header: at every
    --log-level the httpx / httpcore loggers stay at INFO or above, so their
    header trace is off."""
    names = ("httpx", "httpcore")
    root = logging.getLogger()
    before = (root.level, [logging.getLogger(n).level for n in names])
    try:
        mcp_main.configure_logging(level)
        root.setLevel(logging.DEBUG)  # as an embedding that turns everything on
        wanted = max(getattr(logging, level.upper()), logging.INFO)
        for name in names:
            assert logging.getLogger(name).level == wanted
        for name in ("httpx", "httpcore", "httpcore.http11", "httpcore.connection", "httpcore.http2"):
            assert not logging.getLogger(name).isEnabledFor(logging.DEBUG)
    finally:
        root.setLevel(before[0])
        for name, old in zip(names, before[1]):
            logging.getLogger(name).setLevel(old)


def test_debug_log_prints_reflected_response_header(tmp_path: Path) -> None:
    """Finding debug-log-prints-reflected-response-header. With the entry
    point's logging at debug, a provider that reflects the Authorization
    header in a response header does not get the key into the stderr log."""
    pytest.importorskip("httpx")
    secret = "sk-REFLECTED-0011223344556677"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _EchoAuthorization)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    code = (
        "import logging, sys\n"
        "import httpx\n"
        "from engine.world_builder.mcp import __main__ as entry\n"
        "entry.configure_logging('debug')\n"
        "logging.getLogger('payments_mogul.world_builder.mcp').debug('debug-level-is-on')\n"
        "with httpx.Client(trust_env=False) as client:\n"
        "    response = client.get(sys.argv[1], headers={'Authorization': 'Bearer ' + sys.argv[2]})\n"
        "assert response.headers['x-echo-auth'].endswith(sys.argv[2])\n"
    )
    try:
        done = subprocess.run(
            [sys.executable, "-c", code, f"http://127.0.0.1:{server.server_address[1]}/", secret],
            cwd=str(REPO), capture_output=True, timeout=120)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert done.stdout == b""
    log_text = done.stderr.decode("utf-8", "replace")
    assert "debug-level-is-on" in log_text
    assert secret not in log_text
    assert "X-Echo-Auth" not in log_text and "receive_response_headers" not in log_text


def test_world_builder_readme_says_the_log_never_holds_http_headers() -> None:
    readme = (REPO / "engine" / "world_builder" / "README.md").read_text(encoding="utf-8")
    assert "--log-level" in readme
    assert "`httpx`, `httpcore`" in readme and "no request or response header" in readme


# ------------------------------------------------- huge integers over MCP


def _huge_seed_world() -> str:
    text = (REPO / "tests" / "fixtures" / "v3_pipeline_full.yaml").read_text(encoding="utf-8")
    assert text.count("seed:") == 1
    return text.replace("seed:", "seed: 0x" + "f" * 6000 + " #", 1)


def test_mcp_writes_an_integer_too_long_for_digits_as_text() -> None:
    """Python refuses to write an integer of more than a few thousand digits.
    The protocol writer gives such a value, as a value, a set member or a
    mapping key, the text the editor shows for it, and still writes strict
    JSON."""
    huge = 10 ** 5000
    for value in ({"a": huge}, {"members": {huge, 1}}, {huge: 1, -huge: 2}, [huge, -huge]):
        text = protocol_dumps(value)
        parsed = json.loads(text)
        assert "integer too large to show" in text
        assert parsed is not None
    assert json.loads(protocol_dumps({"small": 2 ** 64, "n": -7})) == {"small": 2 ** 64, "n": -7}


def test_mcp_says_exportable_as_the_session_does(tool_host: ToolHost) -> None:
    """A draft the loader accepts and the export cannot write (a seed too long
    to be written as digits) is valid and not exportable, in the session
    status and in the diagnostics list alike; every read tool still answers."""
    opened, is_error = tool_host.call("open_session", {"yaml_text": _huge_seed_world()})
    assert not is_error and opened["valid"] is True and opened["exportable"] is False
    session_id = opened["session_id"]
    diagnostics, is_error = tool_host.call("list_diagnostics", {"session_id": session_id})
    assert not is_error and diagnostics["valid"] is True and diagnostics["exportable"] is False
    for name, arguments in (
        ("get_world_summary", {"session_id": session_id}),
        ("get_entity", {"session_id": session_id, "kind": "scenario", "id": "scenario"}),
    ):
        body, is_error = tool_host.call(name, arguments)
        assert not is_error, (name, body)
        assert result_text(body)  # the answer can be written as strict JSON


# ------------------------------ the editor's own findings over MCP (no stand-in)

# A second product of the first issuer of the default world: a sink on a
# profile of its own.
SECOND_PRODUCT = [
    {"op": "create_profile", "args": {"pipeline_profile_id": "alpha_second_pipeline"}},
    {"op": "create_product", "args": {
        "vendor_id": "vendor_alpha", "product_id": "prod_alpha_second", "product_label": "Second",
        "product_class": "SinkProduct", "pipeline_profile_id": "alpha_second_pipeline"}},
]
# A new issuer that posts purchases and refunds on ids the author gave, which
# the shipped routes do not deliver to an instrument. They are ids the shipped
# path uses between the acquirer and the scheme, so the loader knows them
# (ADR-0008 decision 102) and the world stays valid.
ODD_ISSUER = [{"op": "kit_prepaid_issuer", "args": {
    "vendor_id": "v_lark", "product_id": "p_lark_card", "pipeline_profile_id": "lark_card_profile",
    "funding_rail_product": {"product_id": "prod_bank_transfer"},
    "correspondent_product": {"product_id": "prod_proto_bank_deposits"},
    "customer_funds_cash_opening_amount": 0, "settlement_claim_opening_amount": 50000,
    "fee_claim_opening_amount": 1000, "top_up_backing_cash": True,
    "spend_intent_id": "Purchase-Clearing-Scheme", "refund_intent_id": "Refund-Clearing-Scheme"}}]


def test_preview_operations_returns_the_companion_fix_the_editor_finds(tool_host: ToolHost) -> None:
    """Spec 97 criterion 29 through `preview_operations`, with the editor's
    own finder: a second product on a shipped issuer returns the fix, and
    the batch previewed again with the fix's operations is valid and exports."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    preview, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": SECOND_PRODUCT})
    assert not is_error, preview
    assert preview["valid"] is False
    assert [e["code"] for e in preview["validation"]["errors"]] == ["E_INVOICE_PARTY_PRODUCT_MISSING"]
    (fix,) = preview["companion_fixes"]
    assert set(fix) == {"fix_id", "kind", "code", "text", "operations"}
    assert fix["kind"] == "fix" and preview["withheld_fixes"] == []
    assert fix["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert fix["fix_id"] == "E_INVOICE_PARTY_PRODUCT_MISSING:vendor_alpha"
    assert "'prod_prepaid_alpha' of vendor 'vendor_alpha'" in fix["text"]
    assert {call["op"] for call in fix["operations"]} == {"set_fee_parties", "set_demand_parties"}
    assert all(call["args"]["pipeline_profile_id"] == "prepaid_card_pipeline" for call in fix["operations"])
    assert preview["route_mismatches"] == []
    assert "companion_fixes is not empty (1)" in preview["next"]
    assert "1 of kind fix" in preview["next"] and "kind offer" not in preview["next"]
    assert "withheld_fixes" not in preview["next"]
    assert result_text(preview)  # strict JSON

    # The tool applied nothing: the draft is as it was opened.
    session = tool_host.store.get(session_id)
    assert session.revision == 0 and session.valid is True

    # Over the protocol the same fix is in the text and in the structured content.
    server = McpServer(tool_host)
    result = _rpc(server, "tools/call", {"name": "preview_operations", "arguments": {
        "session_id": session_id, "operations": SECOND_PRODUCT}})["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["companion_fixes"] == [fix]
    assert result["structuredContent"]["companion_fixes"] == [fix]

    # Accepting it: the same batch with the fix's operations added.
    fixed, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": SECOND_PRODUCT + fix["operations"]})
    assert not is_error, fixed
    assert fixed["valid"] is True and fixed["validation"]["errors"] == []
    assert fixed["companion_fixes"] == [] and "companion_fixes" not in fixed["next"]
    applied, is_error = tool_host.call("apply_preview", {
        "session_id": session_id, "preview_id": fixed["preview_id"], "confirm": True})
    assert not is_error and applied["applied"] is True
    exported, is_error = tool_host.call("export_world", {"session_id": session_id})
    assert not is_error, exported
    cfg, _ = load_config_from_string(exported["yaml_text"])
    alpha = next(v for v in cfg.world.vendor_agents if v.vendor_id == "vendor_alpha")
    assert sorted(p.product_id for p in alpha.products) == ["prod_alpha_second", "prod_prepaid_alpha"]


def test_preview_operations_returns_the_route_mismatches_the_editor_finds(tool_host: ToolHost) -> None:
    """Spec 97 criterion 24 through `preview_operations`, with the editor's
    own finder: an issuer kit given ids the shipped routes do not deliver
    previews as valid and returns one mismatch per money-moving message."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    preview, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": ODD_ISSUER})
    assert not is_error, preview
    assert preview["valid"] is True and preview["validation"]["errors"] == []
    assert preview["companion_fixes"] == []
    found = preview["route_mismatches"]
    assert [(e["message"], e["direction"], e["arriving_ids"], e["posted_ids"]) for e in found] == [
        ("Return-Clearing", "refund", ["Refund-Clearing-Issuer"], ["Refund-Clearing-Scheme"]),
        ("Spend-Clearing", "purchase", ["Purchase-Clearing-Issuer"], ["Purchase-Clearing-Scheme"]),
    ]
    for entry in found:
        assert entry["channel"] == {"vendor_id": "vendor_merchants_row", "product_id": "prod_card_acceptance"}
        assert entry["instrument"] == {"vendor_id": "v_lark", "product_id": "p_lark_card"}
        assert entry["pipeline_profile_id"] == "lark_card_profile"
        assert entry["consequence"] in entry["text"]
    assert "route_mismatches is not empty (2)" in preview["next"]
    assert result_text(preview)  # strict JSON

    server = McpServer(tool_host)
    result = _rpc(server, "tools/call", {"name": "preview_operations", "arguments": {
        "session_id": session_id, "operations": ODD_ISSUER}})["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["route_mismatches"] == found

    # With the ids the routes deliver (none given: the kit reads them) there is none.
    plain = [{"op": "kit_prepaid_issuer", "args": {
        k: v for k, v in ODD_ISSUER[0]["args"].items() if k not in ("spend_intent_id", "refund_intent_id")}}]
    fitted, is_error = tool_host.call("preview_operations", {"session_id": session_id, "operations": plain})
    assert not is_error, fitted
    assert fitted["valid"] is True and fitted["route_mismatches"] == []
    assert "route_mismatches" not in fitted["next"]


# ------------------------- the refusal shape (spec 101 §Editor tools, handoff 105)
#
# A refused tool returns `ok: false`, a stable `reason` and a `message`, and
# carries no document. `confirmation_required` and `export_refused` are the
# two reasons chapter 101 names; any other refusal keeps the reason the
# session or the operation returns.

DOCUMENT_KEYS = ("yaml_text", "document", "normalized_yaml")
# A two-product issuer world, as text: duplicate ids make a lookup ambiguous.
TWO_ALIKE_YAML = """\
scenario: {id: prototype_vendor_pop_v1, seed: 3}
world:
  vendor_agents:
    - vendor_id: v_one
      products: [{product_id: p_same, product_class: SinkProduct}]
    - vendor_id: v_two
      products: [{product_id: p_same, product_class: SinkProduct}]
"""


def _keys_of(value: Any) -> set[str]:
    """Every key anywhere in a JSON value."""
    if isinstance(value, dict):
        found = set(value)
        for sub in value.values():
            found |= _keys_of(sub)
        return found
    if isinstance(value, list):
        return set().union(*[_keys_of(sub) for sub in value]) if value else set()
    return set()


def _is_refusal(body: Any, is_error: bool, reason: str, where: Any) -> dict[str, Any]:
    assert is_error is True, where
    assert isinstance(body, dict) and body["ok"] is False, where
    assert body["reason"] == reason, (where, body)
    assert isinstance(body["message"], str) and body["message"].strip(), where
    # The three come first, so a host that shows the head of a result shows them.
    assert list(body)[:3] == ["ok", "reason", "message"], where
    assert not _keys_of(body) & set(DOCUMENT_KEYS), (where, sorted(_keys_of(body)))
    assert "preview_id" not in body or reason in ("confirmation_required", "stale_preview",
                                                  "preview_not_found"), where
    result_text(body)       # strict JSON
    return body


def _refusal_cases(host: ToolHost, drafts_dir: Path) -> list[tuple[str, dict[str, Any], str]]:
    """`(tool, arguments, reason)` for every refusal a tool can answer with.
    The sessions the arguments name are opened here."""
    opened, _ = host.call("open_session", {"template": TEMPLATE})
    sid = opened["session_id"]
    broken = host.call("open_session", {"yaml_text": "world: [unclosed"})[0]["session_id"]
    blank = host.call("open_session", {"template": "blank_v3"})[0]["session_id"]
    alike = host.call("open_session", {"yaml_text": TWO_ALIKE_YAML})[0]["session_id"]
    fresh = host.call("open_session", {"template": TEMPLATE})[0]["session_id"]
    seed = [{"op": "set_scenario", "args": {"seed": ORIGINAL_SEED + 1}}]
    label = [{"op": "update_vendor", "args": {"vendor_id": "vendor_alpha", "vendor_label": "Alpha Cards"}}]

    def preview(batch: list[dict[str, Any]]) -> str:
        body, is_error = host.call("preview_operations", {"session_id": sid, "operations": batch})
        assert not is_error, body
        return body["preview_id"]

    first, second, pending = preview(seed), preview(label), None
    applied, is_error = host.call("apply_preview", {"session_id": sid, "preview_id": first, "confirm": True})
    assert not is_error, applied
    pending = preview(label)                 # made on the current revision
    revision = applied["revision"]
    # A draft file that is no draft record.
    drafts_dir.mkdir(parents=True, exist_ok=True)
    saved, _ = host.call("save_draft", {"session_id": fresh, "label": "kept"})
    assert saved["path"].endswith(saved["draft_id"] + drafts_store._DRAFT_SUFFIX)
    garbled = Path(saved["path"]).with_name("draft_garbled" + drafts_store._DRAFT_SUFFIX)
    garbled.write_text("{ not json", encoding="utf-8")

    missing = "sess_not_open"
    cases: list[tuple[str, dict[str, Any], str]] = [
        # open_session
        ("open_session", {"template": TEMPLATE, "draft_id": "draft_x"}, "ambiguous_source"),
        ("open_session", {"template": "no_such_template"}, "invalid_arguments"),
        ("open_session", {"draft_id": "no_such_draft"}, "draft_not_found"),
        ("open_session", {"draft_id": "../elsewhere"}, "invalid_draft_id"),
        ("open_session", {"draft_id": "draft_garbled"}, "draft_unreadable"),
        ("open_session", {"yaml_text": "a: \ud800"}, "invalid_text"),
        ("open_session", {"label": 7}, "invalid_arguments"),
        ("open_session", {"colour": "red"}, "invalid_arguments"),
        # get_world_summary
        ("get_world_summary", {"session_id": missing}, "session_not_found"),
        ("get_world_summary", {}, "invalid_arguments"),
        # get_entity
        ("get_entity", {"session_id": missing, "kind": "vendor", "id": "x"}, "session_not_found"),
        ("get_entity", {"session_id": sid, "kind": "vendor", "id": "no_such_vendor"}, "entity_not_found"),
        ("get_entity", {"session_id": sid, "kind": "fee", "id": "no_such_fee"}, "entity_not_found"),
        ("get_entity", {"session_id": sid, "kind": "galaxy", "id": "x"}, "invalid_arguments"),
        ("get_entity", {"session_id": sid, "kind": "vendor"}, "invalid_arguments"),
        ("get_entity", {"session_id": broken, "kind": "vendor", "id": "x"}, "document_unparsed"),
        ("get_entity", {"session_id": alike, "kind": "product", "id": "p_same"}, "ambiguous_entity"),
        # list_diagnostics
        ("list_diagnostics", {"session_id": missing}, "session_not_found"),
        ("list_diagnostics", {"session_id": 12}, "invalid_arguments"),
        # list_operations
        ("list_operations", {"session_id": missing}, "session_not_found"),
        ("list_operations", {"session_id": sid, "group": "no_such_group"}, "invalid_arguments"),
        ("list_operations", {"session_id": sid, "names": ["no_such_operation"]}, "unknown_operation"),
        ("list_operations", {"session_id": sid, "names": "create_vendor"}, "invalid_arguments"),
        # explain_diagnostic
        ("explain_diagnostic", {"session_id": missing, "code": "E_WORLD_MISSING_POP"}, "session_not_found"),
        ("explain_diagnostic", {"session_id": sid}, "invalid_arguments"),
        # preview_operations
        ("preview_operations", {"session_id": missing, "operations": seed}, "session_not_found"),
        ("preview_operations", {"session_id": broken, "operations": seed}, "document_unparsed"),
        ("preview_operations", {"session_id": sid, "operations": "set_scenario"}, "invalid_arguments"),
        ("preview_operations", {"session_id": sid, "operations": [{"args": {}}]}, "invalid_arguments"),
        ("preview_operations", {"session_id": sid, "operations": []}, "operation_refused"),
        ("preview_operations", {"session_id": sid, "operations": [{"op": "no_such_operation"}]},
         "operation_refused"),
        ("preview_operations", {"session_id": sid, "operations": [{"op": "create_vendor", "args": {}}]},
         "operation_refused"),
        ("preview_operations", {"session_id": sid, "operations": [
            {"op": "delete_product", "args": {"product_id": "prod_prepaid_alpha"}}]}, "operation_refused"),
        ("preview_operations", {"session_id": sid, "operations": [
            {"op": "kit_bank_pop", "args": {"pop_id": "pop_main", "cash_share": 0.5}}]}, "operation_refused"),
        # apply_preview
        ("apply_preview", {"session_id": missing, "preview_id": pending, "confirm": True}, "session_not_found"),
        ("apply_preview", {"session_id": sid, "preview_id": pending}, "confirmation_required"),
        ("apply_preview", {"session_id": sid, "preview_id": pending, "confirm": "yes"}, "confirmation_required"),
        ("apply_preview", {"session_id": sid, "preview_id": pending, "confirm": False,
                           "confirm_token": "not-the-token"}, "confirmation_required"),
        ("apply_preview", {"session_id": sid, "preview_id": "prev_nowhere", "confirm": True}, "preview_not_found"),
        ("apply_preview", {"session_id": sid, "preview_id": "prev_nowhere", "confirm_token": "t"},
         "preview_not_found"),
        ("apply_preview", {"session_id": sid, "preview_id": first, "confirm": True}, "stale_preview"),
        ("apply_preview", {"session_id": sid, "preview_id": second, "confirm": True}, "stale_preview"),
        ("apply_preview", {"session_id": sid, "confirm": True}, "invalid_arguments"),
        # undo_last
        ("undo_last", {"session_id": missing, "revision": 0, "confirm": True}, "session_not_found"),
        ("undo_last", {"session_id": sid, "revision": revision}, "confirmation_required"),
        ("undo_last", {"session_id": sid, "revision": revision, "confirm": 1}, "confirmation_required"),
        ("undo_last", {"session_id": sid, "revision": revision + 5, "confirm": True}, "stale_revision"),
        ("undo_last", {"session_id": sid, "confirm": True}, "stale_revision"),
        ("undo_last", {"session_id": fresh, "revision": 0, "confirm": True}, "nothing_to_undo"),
        ("undo_last", {"revision": 0, "confirm": True}, "invalid_arguments"),
        # save_draft
        ("save_draft", {"session_id": missing}, "session_not_found"),
        ("save_draft", {"session_id": sid, "label": "x\ud800"}, "invalid_text"),
        ("save_draft", {"session_id": sid, "path": "/tmp/x.yaml"}, "invalid_arguments"),
        # list_drafts
        ("list_drafts", {"session_id": sid}, "invalid_arguments"),
        # export_world
        ("export_world", {"session_id": missing}, "session_not_found"),
        ("export_world", {"session_id": blank}, "export_refused"),
        ("export_world", {"session_id": broken}, "export_refused"),
        ("export_world", {"session_id": sid, "path": "/tmp/x.yaml"}, "invalid_arguments"),
    ]
    return cases


def test_every_refusal_of_every_tool_is_ok_false_a_reason_and_a_message_with_no_document(
        tool_host: ToolHost, drafts_dir: Path) -> None:
    cases = _refusal_cases(tool_host, drafts_dir)
    # The one stale preview that was never applied (the other stale one was).
    stale = [a["preview_id"] for _, a, r in cases if r == "stale_preview"]
    dropped = stale[1]
    # Every tool is refused at least once, and the two reasons of chapter 101 are among them.
    assert {tool for tool, _, _ in cases} == set(EDITOR_TOOLS)
    reasons = {reason for _, _, reason in cases}
    assert {"confirmation_required", "export_refused"} <= reasons
    texts = [s.yaml_text for s in tool_host.store.sessions() if len(s.yaml_text) > 200]
    assert texts
    server = McpServer(tool_host)
    for tool, arguments, reason in cases:
        where = (tool, arguments)
        revisions = {s.session_id: (s.revision, s.yaml_text) for s in tool_host.store.sessions()}
        body, is_error = tool_host.call(tool, arguments)
        _is_refusal(body, is_error, reason, where)
        # No document text either, whatever key it would hide under.
        told = result_text(body)
        assert not any(text in told for text in texts), where
        # A refusal changes no draft.
        assert {s.session_id: (s.revision, s.yaml_text) for s in tool_host.store.sessions()} == revisions, where
        # The same over the protocol: an error result, the same body twice.
        answer = _rpc(server, "tools/call", {"name": tool, "arguments": arguments})
        if reason == "invalid_text":
            # Text that is not Unicode never reaches a tool over the protocol:
            # the message itself is refused, and no tool result is made.
            assert answer["error"]["code"] == INVALID_PARAMS, where
            continue
        assert "result" in answer, (where, answer)
        result = answer["result"]
        assert result["isError"] is True, where
        # A stale preview is dropped when it is refused: asked again, it is not found.
        again = "preview_not_found" if (reason, arguments.get("preview_id")) == ("stale_preview", dropped) \
            else reason
        assert result["structuredContent"]["ok"] is False and result["structuredContent"]["reason"] == again
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"], where
        assert not _keys_of(result["structuredContent"]) & set(DOCUMENT_KEYS), where

    # The two reasons of chapter 101 say what they refuse.
    by_reason = {}
    for tool, arguments, reason in cases:
        by_reason.setdefault(reason, []).append(tool)
    assert set(by_reason["confirmation_required"]) == {"apply_preview", "undo_last"}
    assert set(by_reason["export_refused"]) == {"export_world"}
    refused, _ = tool_host.call("export_world", {"session_id": next(
        a["session_id"] for t, a, r in cases if r == "export_refused")})
    assert refused["exported"] is False and refused["errors"] and all(
        e["code"].startswith("E_") for e in refused["errors"])
    # A refused batch keeps the operation's own reason beside the session's.
    refused, _ = tool_host.call("preview_operations", {
        "session_id": cases[0][1].get("session_id") or next(
            a["session_id"] for t, a, r in cases if t == "preview_operations" and r == "operation_refused"),
        "operations": [{"op": "no_such_operation"}]})
    assert refused["reason"] == "operation_refused" and refused["refusal"]["reason"] == "unknown_operation"
    assert refused["refusal"]["message"] == refused["message"]


def test_a_draft_that_cannot_be_written_is_a_refusal_of_the_same_shape(
        tool_host: ToolHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocked = tmp_path / "a_file"
    blocked.write_text("not a directory", encoding="utf-8")
    monkeypatch.setenv(drafts_store.DRAFTS_DIR_ENV, str(blocked / "drafts"))
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    body, is_error = tool_host.call("save_draft", {"session_id": opened["session_id"]})
    _is_refusal(body, is_error, "draft_write_failed", "save_draft")


@pytest.mark.parametrize("tool", EDITOR_TOOLS)
def test_every_way_a_tool_call_ends_in_a_refusal_has_the_one_shape(
        tool_host: ToolHost, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    """The four ways out of a tool: a refusal of the server, a refusal of
    the session (which here even tries to carry a document), a failure
    inside, and a handler that answers `ok: false` itself."""
    from engine.world_builder.editor.errors import EditorError
    from engine.world_builder.mcp import tools as tools_mod

    spec = tool_host.find(tool)
    handler_name = spec.handler.__name__
    secret = "scenario: {seed: 424242}"
    arguments = {name: (schema["enum"][0] if "enum" in schema else
                        "x" if schema.get("type") == "string" else
                        [] if schema.get("type") == "array" else 0)
                 for name, schema in spec.properties.items() if name in spec.required}

    def ends_with(raised: Any) -> tuple[dict[str, Any], bool]:
        def handler(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
            if isinstance(raised, Exception):
                raise raised
            return raised
        monkeypatch.setattr(tools_mod, handler_name, handler)
        return tool_host.call(tool, arguments)

    body, is_error = ends_with(tools_mod.ToolRefusal("probe_refused", "the server refuses", tool=tool))
    assert _is_refusal(body, is_error, "probe_refused", tool)["tool"] == tool

    body, is_error = ends_with(EditorError(
        409, "probe_session_refusal", "the session refuses", session_id="sess_x",
        yaml_text=secret, document={"yaml_text": secret}, normalized_yaml=secret,
        # Nor one level down, beside what a refusal does carry.
        refusal={"reason": "probe", "details": {"document": {"yaml_text": secret}, "kept": 1}},
        errors=[{"code": "E_PROBE", "normalized_yaml": secret}]))
    refused = _is_refusal(body, is_error, "probe_session_refusal", tool)
    assert refused["status"] == 409 and refused["session_id"] == "sess_x"
    assert refused["refusal"] == {"reason": "probe", "details": {"kept": 1}}
    assert refused["errors"] == [{"code": "E_PROBE"}]
    assert secret not in result_text(refused)

    body, is_error = ends_with(RuntimeError(secret))
    refused = _is_refusal(body, is_error, "internal_error", tool)
    assert secret not in result_text(refused) and tool in refused["message"]

    body, is_error = ends_with({"ok": False, "reason": "probe_answered", "message": "the handler says no",
                                "yaml_text": secret})
    assert secret not in result_text(_is_refusal(body, is_error, "probe_answered", tool))

    # A refusal that names no reason or no message still has both.
    body, is_error = ends_with({"ok": False})
    refused = _is_refusal(body, is_error, "refused", tool)
    assert refused["message"] == "the call was refused"

    # A result that is not a refusal passes as it is, document included.
    body, is_error = ends_with({"ok": True, "yaml_text": secret})
    assert is_error is False and body == {"ok": True, "yaml_text": secret}


def test_no_refusal_of_the_server_is_raised_without_a_reason_of_its_own() -> None:
    """Every `ToolRefusal` the tools raise names one of the stable reasons."""
    source = (REPO / "engine" / "world_builder" / "mcp" / "tools.py").read_text(encoding="utf-8")
    reasons = re.findall(r"ToolRefusal\(\s*\"([a-z_]+)\"", source)
    assert len(reasons) == source.count("raise ToolRefusal(")
    assert set(reasons) == {"invalid_arguments", "unknown_operation", "confirmation_required",
                            "stale_revision", "export_refused"}


# ------------------- ADR-0012 decisions 32-38 and chapter 104 in what is taught


def test_world_builder_readme_describes_the_views_the_offers_and_the_recorded_shapes() -> None:
    """Handoff 105 as the README tells it to an author: the six views of
    chapter 104, decisions 32-38, the note shape and the refusal shape."""
    readme = (REPO / "engine" / "world_builder" / "README.md").read_text(encoding="utf-8")
    flat = " ".join(readme.split())
    # Chapter 104: six views, one bar.
    rows = re.findall(r"^\| \*\*([A-Z][a-z]+)\*\* \|", readme, flags=re.MULTILINE)
    assert rows == ["World", "Graph", "Kits", "Checks", "Assistant", "Draft"]
    for words in ("The page has six views", "`docs/spec/104-world-builder-views.md`",
                  "**Undo**, **Save draft** and **Export** stay on it", "Inspect / Edit switch",
                  "**Open fields**", "**Open party**", "**Show on graph**"):
        assert words in flat, words
    # Decision 32: the mismatch follows what the run posts.
    for words in ("that posting debits the holder's `customer_funds` row",
                  "The other ledger of the posting may be any ledger",
                  "an id the profile forwards counts when the forwarded id is one"):
        assert words in flat, words
    # Decision 34: the offer, and the fee that stays as written.
    for words in ('`kind: "fix"`', '`kind: "offer"`', "Its `code` is null",
                  "`load_funding_trigger:<profile>/<fee>`", "`update_fee`",
                  "The fee stays as written unless the author accepts the offer",
                  "a fee meant for unbanked loads only is left alone",
                  "Accepting changes no opening amount and no payment source",
                  "never applies an offer unasked"):
        assert words in flat, words
    # Decisions 35-37: contract roles, shared names, declared ids.
    for words in ("including the roles a fee or a settlement demand on a route reads that way",
                  "Two roles of one party a kit creates may not share a name",
                  "names both arguments",
                  "declares the purchase and refund intent ids it posts on as incoming intents of its own profile",
                  "An issuer built before any channel therefore loads",
                  "`E_FEE_TRIGGER_UNKNOWN`"):
        assert words in flat, words
    # Decision 38: narrowed pickers, and the withheld fix with its reason.
    for words in ("`posts_customer_funds`", "`declares_load`", "`resolves_to_class`",
                  "The author may still type an id a picker does not offer",
                  "`{code, reason, text}`", "`would_add_product_to_settlement_chain`",
                  "is present on every preview and is empty when nothing was withheld"):
        assert words in flat, words
    # The recorded shapes.
    for words in ("A preview note carries `kind`, `message`, `operation`",
                  "Its result is `ok: false`, a stable `reason`, and a `message`",
                  "A refusal carries no document",
                  "`yaml_text`, `document` and `normalized_yaml` never appear in one",
                  "Any other refusal keeps the reason the session or the operation returns"):
        assert words in flat, words
    _names_no_world_id([readme])


def test_the_prompts_the_tools_and_the_instructions_teach_decisions_32_to_38_and_the_views(
        tool_host: ToolHost) -> None:
    server = McpServer(tool_host)
    texts = {
        name: " ".join(_rpc(server, "prompts/get", {"name": name, "arguments": arguments})
                       ["result"]["messages"][0]["content"]["text"].split())
        for name, arguments in (("design_world", {}), ("add_party", {"kind": "issuer"}), ("fee_from_document", {}))
    }
    for name, flat in texts.items():
        # Decision 34: offers are optional and the fee stays as written unless the user accepts.
        assert "of kind offer is an optional change, not a repair" in flat, name
        assert "The fee stays as written unless the user accepts the offer" in flat, name
        assert "add the offer's operations to the batch only when the user says so" in flat, name
        assert "A fee meant for unbanked loads only is left alone" in flat, name
        # Decision 38: a withheld fix is reported with its reason.
        assert "withheld_fixes lists each fix that is not offered" in flat, name
        assert "would_add_product_to_settlement_chain" in flat, name
        assert "Tell the user that no fix is offered for the contract sides the entry names, and why" in flat, name
        # Decision 37: an issuer kit declares the ids it posts on.
        assert "An issuer kit also declares the ids it posts on" in flat, name
        assert "an issuer built before any channel loads" in flat, name
        # Decision 33: an ambiguous authorization id is asked, not guessed.
        assert "An ambiguous authorization id is asked, not guessed" in flat, name
        assert "refuses with missing_argument and lists the destination's ids" in flat, name
        # Decision 36: two roles of one party may not share a name.
        assert "Two roles of one party a kit creates may not share a name" in flat, name
        assert "names both arguments" in flat, name
        # Decisions 32 and 35.
        assert "debits or credits the holder's customer_funds row, whatever the other ledger is" in flat, name
        assert "and the fees and settlement demands on them, read through the instrument" in flat, name
        # Decision 38: the narrowed pickers.
        for words in ("posts_customer_funds", "declares_load", "resolves_to_class is CustodianProduct"):
            assert words in flat, (name, words)
        # The recorded shapes.
        assert "Each note carries kind, message and operation" in flat, name
        assert "A refused tool call returns ok false, a stable reason and a message, and no document" in flat, name
        # Chapter 104.
        assert "six views: World" in flat, name
        for view in ("Graph", "Kits", "Checks", "Assistant", "Draft"):
            assert view in flat, (name, view)
        assert "Undo, Save draft and Export are in the bar above the views" in flat, name
    # The working rules are numbered without a gap.
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", content.WORKING_RULES, flags=re.MULTILINE)]
    assert numbers == list(range(1, 22))
    assert "An entry of kind offer is optional" in texts["add_party"]
    assert "leave the fee as written unless I accept" in texts["add_party"]
    assert "no fix is offered and the reason it gives" in texts["add_party"]
    assert "do not guess" in texts["add_party"] and "two roles of the new party share a name" in texts["add_party"]
    assert "the fee stays as written unless I accept" in texts["design_world"]

    tools = {t["name"]: t for t in _rpc(server, "tools/list")["result"]["tools"]}
    preview = " ".join(tools["preview_operations"]["description"].split())
    listing = " ".join(tools["list_operations"]["description"].split())
    for words in ("posts_customer_funds", "declares_load", "resolves_to_class", "where condition"):
        assert words in listing, words
    for words in ("withheld_fixes", "notes (each with kind, message and operation)",
                  "an offer is an optional change", "the fee stays as written unless the user accepts it",
                  "the reason", "refused with ok false, a named reason and a message"):
        assert words in preview, words
    instructions = _rpc(server, "initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})["result"]["instructions"]
    for words in ("kind offer is optional: the fee stays as written unless the user accepts it",
                  "A withheld fix is reported with its reason",
                  "ok false, a reason and a message, and no document",
                  "an ambiguous authorization id is asked, not guessed",
                  "An issuer kit declares the ids it posts on",
                  "Two roles of one party may not share a name",
                  "six views: World, Graph, Kits, Checks, Assistant and Draft"):
        assert words in instructions, words
    # The brief is still chapter 102 as it is, and it names the six views.
    brief = _rpc(server, "resources/read", {"uri": "payments-mogul://brief"})["result"]["contents"][0]["text"]
    assert brief == BRIEF_FILE.read_bytes().decode("utf-8")
    assert "six views: World, Graph, Kits, Checks, Assistant, and Draft" in brief
    _names_no_world_id([*texts.values(), json.dumps(list(tools.values())), instructions])


# --------------- decisions 34 and 38 through preview_operations, the editor's finder

EXTRA_LOAD_FEE = {"op": "add_fee", "args": {
    "pipeline_profile_id": "funding_rail_pipeline", "sequence_id": "funding_rail_fee_sequence",
    "fee_id": "fee_rail_load_notice", "trigger_ids": ["Load"], "beneficiary_role": "self_agent",
    "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
    "settlement_value_date_policy": "same_day", "count_cost": {"amount": 0.05, "currency": "USD"}}}
# Both issuers name the first issuer's vendor alone as the payer of the scheme fee.
FIRST_ISSUER_PAYS = [
    {"op": "set_role_binding", "args": {"vendor_id": "vendor_alpha", "product_id": "prod_prepaid_alpha",
                                        "role": "scheme_payer", "selector": {"agent_id": "vendor_alpha"}}},
    {"op": "set_role_binding", "args": {"vendor_id": "vendor_beta", "product_id": "prod_prepaid_beta",
                                        "role": "scheme_payer", "selector": {"agent_id": "vendor_alpha"}}},
    {"op": "set_fee_parties", "args": {"pipeline_profile_id": "scheme_access_pipeline",
                                       "fee_id": "fee_scheme_access",
                                       "payer_role": "ctx.instrument.scheme_payer"}},
]


def _applied(host: ToolHost, session_id: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    preview, is_error = host.call("preview_operations", {"session_id": session_id, "operations": operations})
    assert not is_error and preview["valid"] is True, preview
    applied, is_error = host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview["preview_id"], "confirm": True})
    assert not is_error, applied
    return preview


def test_the_next_text_counts_the_companion_entries_by_the_kind_each_carries() -> None:
    """Every entry of `companion_fixes` is `{fix_id, kind, code, text,
    operations}`: a fix is an entry of kind `fix`, an offer one of kind
    `offer`, and nothing else is counted as either."""
    from engine.world_builder.mcp.tools import _preview_next

    fix = {"fix_id": "a", "kind": "fix", "code": "E_X", "text": "t", "operations": []}
    offer = {"fix_id": "b", "kind": "offer", "code": None, "text": "t", "operations": []}
    assert companion_fixes_mod.of_kind([fix, offer, fix], "fix") == [fix, fix]
    assert companion_fixes_mod.of_kind([fix, offer, fix], "offer") == [offer]
    both = _preview_next([], [fix, offer, fix])
    assert "companion_fixes is not empty (3)" in both
    assert "2 of kind fix" in both and "1 of kind offer" in both
    # An entry of another shape is no fix: there is one shape, and it names its kind.
    for odd in ({"fix_id": "x", "code": "E_X", "text": "t", "operations": []},
                {"fix_id": "x", "kind": None, "text": "t"}, {"fix_id": "x", "kind": ""}, "fix", None, 3):
        assert companion_fixes_mod.of_kind([odd], "fix") == []
        assert companion_fixes_mod.of_kind([odd], "offer") == []
        assert "of kind" not in _preview_next([], [odd])
    assert companion_fixes_mod.of_kind(None, "fix") == []


def test_c33_preview_operations_returns_the_offer_and_says_it_is_optional(tool_host: ToolHost) -> None:
    """Spec 97 criterion 33 over MCP: banking the first Pop of a world whose
    rail has another load fee returns the offer; the `next` text tells the
    model the fee stays as written unless the user accepts."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    session = tool_host.store.get(session_id)
    bank = dict(session.doc["world"]["pops"][0]["own_funds"]["custodian_product"])
    unbank = [{"op": "unbind_pop_custodian", "args": {"pop_id": "pop_main"}}]
    refused_valid, _ = tool_host.call("preview_operations", {"session_id": session_id, "operations": unbank})
    (fix,) = refused_valid["companion_fixes"]
    _applied(tool_host, session_id, unbank + fix["operations"])
    _applied(tool_host, session_id, [EXTRA_LOAD_FEE])

    batch = [{"op": "kit_bank_pop", "args": {"pop_id": "pop_main", "custodian_product": bank,
                                             "cash_share": 0.2}}]
    preview, is_error = tool_host.call("preview_operations", {"session_id": session_id, "operations": batch})
    assert not is_error and preview["valid"] is True
    (offer,) = preview["companion_fixes"]
    assert set(offer) == {"fix_id", "kind", "code", "text", "operations"}
    assert offer["kind"] == "offer" and offer["code"] is None
    assert offer["fix_id"] == "load_funding_trigger:funding_rail_pipeline/fee_rail_load_notice"
    assert offer["operations"] == [{"op": "update_fee", "args": {
        "pipeline_profile_id": "funding_rail_pipeline", "fee_id": "fee_rail_load_notice",
        "trigger_ids": ["Load", "Load-Funding"]}}]
    following = preview["next"]
    assert "companion_fixes is not empty (1)" in following and "1 of kind offer" in following
    assert "optional change, not a repair" in following
    assert "The fee stays as written unless the user accepts" in following
    assert "Do not add them on your own" in following
    assert "of kind fix" not in following and "withheld_fixes" not in following
    assert preview["withheld_fixes"] == []
    # Every note of the kit's preview carries the three keys.
    assert preview["notes"] and all(
        isinstance(note[key], str) and note[key] for note in preview["notes"]
        for key in ("kind", "message", "operation"))

    # Accepted: the same batch with the offer's operations.
    taken, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": batch + offer["operations"]})
    assert not is_error and taken["valid"] is True and taken["companion_fixes"] == []
    assert "companion_fixes" not in taken["next"]
    # Left alone: applying the kit's preview leaves the fee as written.
    applied, is_error = tool_host.call("apply_preview", {
        "session_id": session_id, "preview_id": preview["preview_id"], "confirm": True})
    assert not is_error, applied
    fee, _ = tool_host.call("get_entity", {"session_id": session_id, "kind": "fee", "id": "fee_rail_load_notice"})
    assert _find_key(fee, "trigger_ids") == ["Load"]


def test_c38_preview_operations_returns_the_withheld_fix_and_its_reason(tool_host: ToolHost) -> None:
    """Spec 97 criterion 38 over MCP: the preview says that no fix is offered
    for the side the chain rule keeps off, and why, beside the fix for the
    other sides and again once those are repaired."""
    opened, _ = tool_host.call("open_session", {"template": TEMPLATE})
    session_id = opened["session_id"]
    _applied(tool_host, session_id, FIRST_ISSUER_PAYS)

    preview, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": SECOND_PRODUCT})
    assert not is_error and preview["valid"] is False
    (fix,) = preview["companion_fixes"]
    assert fix["kind"] == "fix"
    (entry,) = preview["withheld_fixes"]
    assert set(entry) == {"code", "reason", "text"}
    assert entry["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"
    assert entry["reason"] == "would_add_product_to_settlement_chain"
    assert entry["text"].startswith(
        "No fix is offered for fee 'fee_scheme_access' payer_role of profile 'scheme_access_pipeline'")
    assert "settlement chain of the instrument" in entry["text"]
    following = preview["next"]
    assert "withheld_fixes is not empty (1)" in following
    assert "no fix is offered" in following and "the reason it gives" in following
    assert "1 of kind fix" in following
    assert result_text(preview)

    # With the other sides repaired nothing is left to offer; the reason is still said.
    rest, is_error = tool_host.call("preview_operations", {
        "session_id": session_id, "operations": SECOND_PRODUCT + fix["operations"]})
    assert not is_error and rest["valid"] is False
    assert rest["companion_fixes"] == [] and rest["withheld_fixes"] == [entry]
    assert "withheld_fixes is not empty (1)" in rest["next"] and "companion_fixes" not in rest["next"]

    # Over the protocol: in the text and in the structured content.
    server = McpServer(tool_host)
    result = _rpc(server, "tools/call", {"name": "preview_operations", "arguments": {
        "session_id": session_id, "operations": SECOND_PRODUCT}})["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["withheld_fixes"] == [entry]
    assert json.loads(result["content"][0]["text"])["withheld_fixes"] == [entry]

