"""World Builder MCP server (spec 101 acceptance criteria 1-8; spec 97
criteria 10 and 20; ADR-0012 decisions 10, 12, 23).

Three ways in:

- raw newline-delimited JSON-RPC over the stdio of a spawned
  `python -m engine.world_builder.mcp` (criteria 1, 2, 3, 5, 6, 7, 8);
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
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.mcp import SERVER_NAME, content
from engine.world_builder.mcp.protocol import (
    INVALID_PARAMS, INVALID_REQUEST, LATEST_PROTOCOL_VERSION, METHOD_NOT_FOUND, PARSE_ERROR,
    PROTOCOL_VERSIONS, RESOURCE_NOT_FOUND,
)
from engine.world_builder.mcp.server import EditorUiThread, McpServer
from engine.world_builder.mcp.tools import ToolHost

REPO = Path(__file__).resolve().parents[1]
BRIEF_FILE = REPO / "docs" / "spec" / "102-world-builder-learning-path.md"
DEFAULT_WORLD = REPO / "configs" / "prototype_v3_runtime_example.yaml"
TEMPLATE = "prototype_v3_runtime_example"

EDITOR_TOOLS = [
    "open_session", "get_world_summary", "get_entity", "list_diagnostics", "list_operations",
    "explain_diagnostic", "preview_operations", "apply_preview", "save_draft", "list_drafts",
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
        return json.loads(line)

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
            parsed = json.loads(line.decode("utf-8"))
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
                         "explain_diagnostic", "preview_operations", "list_drafts"}
    # No tool writes YAML or bypasses the preview.
    assert not [n for n in by_name if "yaml" in n or "write" in n or "export" in n]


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
                            "money_facts", "notes", "removed", "rebound", "graph_diff"}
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

    grouped, _ = tool_host.call("list_operations", {"session_id": session_id, "group": "document"})
    assert grouped["detail"] == "full"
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


def _world_ids() -> set[str]:
    world = _default_world()["world"]
    ids = {p["pop_id"] for p in world["pops"]}
    for vendor in world["vendor_agents"]:
        ids.add(vendor["vendor_id"])
        ids.update(p["product_id"] for p in vendor["products"])
    return ids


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
    for world_id in _world_ids():
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(world_id)}(?![A-Za-z0-9_])")
        for text in taught:
            assert not pattern.search(text), world_id

    # add_party names the kits the catalog has, by name, when it knows them.
    kits = [e["name"] for e in tool_host.store.operations(None)["kits"]]
    unknown = _rpc(server, "prompts/get", {"name": "add_party", "arguments": {"kind": "zeppelin"}})["result"]
    for kit in kits:
        assert kit in unknown["messages"][0]["content"]["text"]
    assert _rpc(server, "prompts/get", {"name": "add_party", "arguments": {}})["error"]["code"] == INVALID_PARAMS
    assert _rpc(server, "prompts/get", {"name": "design_world", "arguments": {"rate": "1"}})["error"]["code"] == INVALID_PARAMS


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
