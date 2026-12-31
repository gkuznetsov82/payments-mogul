"""World Builder MCP review fixes: spec 101 acceptance criteria 9 and 10
(`undo_last`, `export_world`; ADR-0012 decision 30; handoff 98 §Review fixes).

Written from the text of spec 101 (§Tools, criteria 9-10). The criteria are
held against a real `python -m engine.world_builder.mcp` process over stdio
with newline-delimited JSON-RPC, the way an MCP host does; one test drives the
same process with the MCP Python SDK client. The process runs in an empty
working directory with its own home, temporary and drafts directories, so a
file it writes is seen.

One test binds the tools to the service's own session store in this process,
which is what `--with-ui` does, to show that a change made in the page makes
the host's revision stale. The last tests hold the limit of decision 30 on the
in-app assistant: it is offered neither tool.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Iterator, Optional

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.world_builder import assistant_adapter
from engine.world_builder.editor.session import store
from engine.world_builder.mcp.tools import ToolHost
from engine.world_builder.service import app

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WORLD = REPO / "configs" / "prototype_v3_runtime_example.yaml"
DEFAULT = "prototype_v3_runtime_example"
BLANK = "blank_v3"
DRAFTS_DIR_ENV = "PAYMENTS_MOGUL_WB_DRAFTS_DIR"
PREPAID = "RetailPayment-Card-Prepaid"
TIMEOUT_S = 60.0


# ------------------------------------------------------------- the stdio host


def server_env(root: Path) -> dict[str, str]:
    """An environment in which everything the process could write lands under `root`."""
    env = dict(os.environ)
    for name in ("home", "tmp", "drafts", "cwd"):
        (root / name).mkdir(parents=True, exist_ok=True)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HOME"] = env["USERPROFILE"] = str(root / "home")
    env["TMPDIR"] = env["TEMP"] = env["TMP"] = str(root / "tmp")
    env[DRAFTS_DIR_ENV] = str(root / "drafts")
    return env


class Host:
    """A host that speaks newline-delimited JSON-RPC 2.0 to the spawned server."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "server"
        env = server_env(self.root)
        self.stderr_path = tmp_path / "mcp-stderr.log"
        self._stderr = open(self.stderr_path, "wb")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "engine.world_builder.mcp"], cwd=str(self.root / "cwd"), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._stderr)
        self._lines: "queue.Queue[Optional[bytes]]" = queue.Queue()
        self._next_id = 0
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _send(self, message: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def request(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """One request; the response with its id. Stdout carries only MCP messages."""
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)
        while True:
            try:
                line = self._lines.get(timeout=TIMEOUT_S)
            except queue.Empty:
                raise AssertionError(f"no answer to {method} in {TIMEOUT_S}s; stderr: {self.stderr_text()[-2000:]}")
            assert line is not None, f"the server closed stdout; stderr: {self.stderr_text()[-2000:]}"
            answer = json.loads(line.decode("utf-8"))
            assert isinstance(answer, dict) and answer.get("jsonrpc") == "2.0", f"not an MCP message: {line[:200]!r}"
            if answer.get("id") == self._next_id:
                return answer

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def start(self) -> "Host":
        answer = self.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "review-host", "version": "1"}})
        assert "tools" in answer["result"]["capabilities"], answer
        self.notify("notifications/initialized")
        return self

    def tools(self) -> dict[str, dict[str, Any]]:
        return {tool["name"]: tool for tool in self.request("tools/list")["result"]["tools"]}

    def call(self, name: str, **arguments: Any) -> "ToolAnswer":
        return ToolAnswer(name, self.request("tools/call", {"name": name, "arguments": arguments}))

    def ok(self, name: str, **arguments: Any) -> dict[str, Any]:
        answer = self.call(name, **arguments)
        assert not answer.refused, f"{name} was refused: {answer.raw}"
        return answer.body

    def files(self) -> dict[str, tuple[int, int]]:
        """Every file under the process's working, home, temporary and drafts directories."""
        return {str(path.relative_to(self.root)): (path.stat().st_size, path.stat().st_mtime_ns)
                for path in sorted(self.root.rglob("*")) if path.is_file()}

    def stderr_text(self) -> str:
        self._stderr.flush()
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=15)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=15)
        finally:
            self._stderr.close()


class ToolAnswer:
    """The answer to one `tools/call`: a tool result, or a JSON-RPC error."""

    def __init__(self, name: str, raw: dict[str, Any]) -> None:
        self.name, self.raw = name, raw
        self.rpc_error: Optional[dict[str, Any]] = raw.get("error")
        self.body: dict[str, Any] = {}
        self.is_error = False
        if self.rpc_error is None:
            result = raw["result"]
            self.is_error = result.get("isError") is True
            texts = [part["text"] for part in result["content"] if part["type"] == "text"]
            assert len(texts) == 1, f"{name}: a tool result is one JSON text: {result}"
            self.body = json.loads(texts[0])  # a tool result is JSON
            assert isinstance(self.body, dict)
            if "structuredContent" in result:
                assert result["structuredContent"] == self.body

    @property
    def refused(self) -> bool:
        return self.rpc_error is not None or self.is_error

    def assert_refused(self) -> str:
        """The call was refused with a structured message; its reason."""
        assert self.refused, f"{self.name} was not refused: {self.body}"
        if self.rpc_error is not None:
            assert isinstance(self.rpc_error.get("message"), str) and self.rpc_error["message"]
            return f"rpc:{self.rpc_error.get('code')}"
        assert self.body.get("ok") is not True
        assert isinstance(self.body.get("reason"), str) and self.body["reason"], self.body
        assert isinstance(self.body.get("message"), str) and self.body["message"], self.body
        return self.body["reason"]


@pytest.fixture()
def host(tmp_path: Path) -> Iterator[Host]:
    running = Host(tmp_path)
    try:
        yield running.start()
    finally:
        running.close()


# ------------------------------------------------------------------- helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def default_world() -> dict[str, Any]:
    return yaml.safe_load(DEFAULT_WORLD.read_text(encoding="utf-8"))


def apply_batch(host: Host, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    previewed = host.ok("preview_operations", session_id=session_id, operations=list(operations))
    applied = host.ok("apply_preview", session_id=session_id, preview_id=previewed["preview_id"], confirm=True)
    assert isinstance(applied["revision"], int), "an applied batch reports the session's revision"
    return applied


def exported(host: Host, session_id: str) -> str:
    body = host.ok("export_world", session_id=session_id)
    assert isinstance(body["yaml_text"], str) and body["yaml_text"].strip()
    return body["yaml_text"]


def op_calls(value: Any) -> list[dict[str, Any]]:
    """Every {"op", "args"} object anywhere in a result."""
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if isinstance(value.get("op"), str) and "args" in value:
            found.append({"op": value["op"], "args": value["args"]})
        for inner in value.values():
            found += op_calls(inner)
    elif isinstance(value, list):
        for inner in value:
            found += op_calls(inner)
    return found


def all_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield str(key)
            yield from all_strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from all_strings(inner)


def two_batches(host: Host) -> dict[str, Any]:
    """Open the default world and apply two batches; the documents at each point."""
    world = default_world()
    first_vendor = world["world"]["vendor_agents"][0]["vendor_id"]
    seed = world["scenario"]["seed"]
    opened = host.ok("open_session", template=DEFAULT)
    session_id = opened["session_id"]
    assert opened["revision"] == 0 if "revision" in opened else True
    text_0 = exported(host, session_id)
    batch_1 = [op("set_scenario", seed=seed + 1)]
    after_1 = apply_batch(host, session_id, *batch_1)
    text_1 = exported(host, session_id)
    batch_2 = [op("update_vendor", vendor_id=first_vendor, vendor_label="Renamed by the review host"),
               op("set_control_defaults", accepting_onboard=False)]
    after_2 = apply_batch(host, session_id, *batch_2)
    text_2 = exported(host, session_id)
    assert len({text_0, text_1, text_2}) == 3, "each batch changed the document"
    assert after_2["revision"] != after_1["revision"]
    return {"session_id": session_id, "texts": [text_0, text_1, text_2], "batches": [batch_1, batch_2],
            "revisions": [opened.get("revision", 0), after_1["revision"], after_2["revision"]]}


# ================================================================ criterion 9


def test_mcp_c09_tools_list_declares_undo_last_with_its_three_required_arguments(host: Host) -> None:
    tools = host.tools()
    assert "undo_last" in tools
    tool = tools["undo_last"]
    assert isinstance(tool["description"], str) and tool["description"].strip()
    schema = tool["inputSchema"]
    assert schema["type"] == "object"
    assert set(schema["properties"]) == {"session_id", "revision", "confirm"}
    assert set(schema["required"]) == {"session_id", "revision", "confirm"}
    assert schema["properties"]["confirm"]["type"] == "boolean"
    # Deferred: redo over MCP.
    assert not [name for name in tools if "redo" in name]


def test_mcp_c09_undo_last_without_confirm_is_refused(host: Host) -> None:
    world = two_batches(host)
    session_id, current = world["session_id"], world["revisions"][2]
    reasons = set()
    for arguments in ({"revision": current},                      # no confirm at all
                      {"revision": current, "confirm": False},
                      {"revision": current, "confirm": "true"},   # not the boolean
                      {"revision": current, "confirm": 1},
                      {"revision": current, "confirm": None}):
        answer = host.call("undo_last", session_id=session_id, **arguments)
        reasons.add(answer.assert_refused())
        assert exported(host, session_id) == world["texts"][2], f"refused, and yet undone: {arguments}"
    assert all("confirm" in reason or reason.startswith("rpc:") for reason in reasons), reasons
    # The refusal changed nothing: the confirmed call still undoes that batch.
    undone = host.ok("undo_last", session_id=session_id, revision=current, confirm=True)
    assert undone["revision"] != current
    assert exported(host, session_id) == world["texts"][1]


def test_mcp_c09_undo_last_with_a_stale_revision_is_refused(host: Host) -> None:
    world = two_batches(host)
    session_id, (at_open, after_1, current) = world["session_id"], world["revisions"]
    reasons = set()
    for stale in (at_open, after_1, current + 1, -1):
        answer = host.call("undo_last", session_id=session_id, revision=stale, confirm=True)
        reasons.add(answer.assert_refused())
        assert exported(host, session_id) == world["texts"][2], f"revision {stale} is not current, and yet undone"
    # No revision is not the current revision.
    host.call("undo_last", session_id=session_id, confirm=True).assert_refused()
    assert exported(host, session_id) == world["texts"][2]
    assert len(reasons) == 1 and "confirm" not in next(iter(reasons)), (
        f"a stale revision is refused for its own reason, not for a missing confirmation: {reasons}")

    # A repeated call cannot undo the wrong batch.
    host.ok("undo_last", session_id=session_id, revision=current, confirm=True)
    assert exported(host, session_id) == world["texts"][1]
    repeated = host.call("undo_last", session_id=session_id, revision=current, confirm=True)
    assert repeated.assert_refused() in reasons
    assert exported(host, session_id) == world["texts"][1], "the repeated call undid a second batch"


def test_mcp_c09_undo_last_restores_the_document_before_the_last_batch_and_names_what_it_undid(host: Host) -> None:
    world = two_batches(host)
    session_id, current = world["session_id"], world["revisions"][2]
    batch_1, batch_2 = world["batches"]

    undone = host.ok("undo_last", session_id=session_id, revision=current, confirm=True)
    assert undone["session_id"] == session_id
    # The document before the last batch: the first batch stays applied.
    assert exported(host, session_id) == world["texts"][1]
    summary = host.ok("get_world_summary", session_id=session_id)
    assert summary["scenario"]["seed"] == batch_1[0]["args"]["seed"]
    assert "Renamed by the review host" not in set(all_strings(summary))
    # The result names the operations undone: those of the last batch and no other.
    named = op_calls(undone)
    for call in batch_2:
        assert call in named, f"the result does not name {call['op']}: {undone}"
    assert batch_1[0] not in named
    # It reports the revision the next call needs, and that revision works.
    next_revision = undone["revision"]
    assert isinstance(next_revision, int) and next_revision != current

    undone_again = host.ok("undo_last", session_id=session_id, revision=next_revision, confirm=True)
    assert exported(host, session_id) == world["texts"][0]
    assert batch_1[0] in op_calls(undone_again) and batch_2[0] not in op_calls(undone_again)
    exported_world = yaml.safe_load(exported(host, session_id))
    assert exported_world["scenario"]["seed"] == default_world()["scenario"]["seed"]

    # Nothing is left to undo: refused, and the document stays.
    nothing = host.call("undo_last", session_id=session_id, revision=undone_again["revision"], confirm=True)
    nothing.assert_refused()
    assert exported(host, session_id) == world["texts"][0]


def test_mcp_c09_undo_last_reverses_a_batch_applied_on_an_invalid_draft(host: Host) -> None:
    """An undo is not gated on validity: a draft may be invalid."""
    opened = host.ok("open_session", template=BLANK)
    session_id = opened["session_id"]
    before = host.ok("list_diagnostics", session_id=session_id)
    assert before["errors"], "the blank skeleton has hard errors"
    applied = apply_batch(host, session_id, op("set_mal", mal_label="Everyone else"))
    assert host.ok("get_world_summary", session_id=session_id)["mal"]["mal_label"] == "Everyone else"
    undone = host.ok("undo_last", session_id=session_id, revision=applied["revision"], confirm=True)
    assert op("set_mal", mal_label="Everyone else") in op_calls(undone)
    assert host.ok("get_world_summary", session_id=session_id)["mal"]["mal_label"] != "Everyone else"
    after = host.ok("list_diagnostics", session_id=session_id)
    assert [e["code"] for e in after["errors"]] == [e["code"] for e in before["errors"]]


# =============================================================== criterion 10


def test_mcp_c10_tools_list_declares_export_world_with_the_session_alone(host: Host) -> None:
    tool = host.tools()["export_world"]
    assert isinstance(tool["description"], str) and tool["description"].strip()
    schema = tool["inputSchema"]
    assert set(schema["properties"]) == {"session_id"} and schema["required"] == ["session_id"]
    # No argument names a place to write to.
    assert not {"path", "file", "filename", "directory"} & set(schema["properties"])


def test_mcp_c10_export_world_is_refused_on_a_draft_with_a_hard_error_and_lists_the_blocking_errors(
        host: Host) -> None:
    session_id = host.ok("open_session", template=BLANK)["session_id"]
    diagnostics = host.ok("list_diagnostics", session_id=session_id)
    blocking = [e["code"] for e in diagnostics["errors"]]
    assert blocking, "the blank skeleton does not load"

    files_before = host.files()
    answer = host.call("export_world", session_id=session_id)
    answer.assert_refused()
    listed = [e["code"] for e in answer.body["errors"]]
    assert listed == blocking
    for error in answer.body["errors"]:
        assert isinstance(error["message"], str) and error["message"].strip()
    # Nothing exportable is returned with the refusal, and nothing is written.
    assert not [text for text in all_strings(answer.body) if "config_version:" in text]
    assert "yaml_text" not in answer.body or not answer.body["yaml_text"]
    assert host.files() == files_before

    # A draft that does not parse is a draft with a hard error.
    broken = host.ok("open_session", yaml_text="world: [unclosed,\n")["session_id"]
    answer = host.call("export_world", session_id=broken)
    answer.assert_refused()
    assert answer.body["errors"] and [e["code"] for e in answer.body["errors"]] == [
        e["code"] for e in host.ok("list_diagnostics", session_id=broken)["errors"]]
    # The tool takes no place to write to.
    host.call("export_world", session_id=session_id, path=str(host.root / "cwd" / "world.yaml")).assert_refused()
    assert host.files() == files_before


def test_mcp_c10_export_world_follows_the_gate_as_errors_open_and_close(host: Host) -> None:
    """The gate is the loader's answer on the draft as it stands: an applied
    batch that leaves a hard error closes it, the repair opens it again."""
    world = default_world()
    issuer = next(v for v in world["world"]["vendor_agents"]
                  if len(v["products"]) == 1 and v["products"][0].get("balance_container_ref"))
    session_id = host.ok("open_session", template=DEFAULT)["session_id"]
    load_config_from_string(exported(host, session_id))

    # A second product on an issuer leaves E_INVOICE_PARTY_PRODUCT_MISSING; a draft may be invalid.
    second = op("create_product", vendor_id=issuer["vendor_id"], product_id="rv_second_card",
                product_label="Second card", product_class=PREPAID)
    previewed = host.ok("preview_operations", session_id=session_id, operations=[second])
    assert previewed["valid"] is False
    # preview_operations returns the companion_fixes and route_mismatches of spec 97.
    assert previewed["route_mismatches"] == []
    (fix,) = previewed["companion_fixes"]
    assert fix["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING" and fix["operations"]
    host.ok("apply_preview", session_id=session_id, preview_id=previewed["preview_id"], confirm=True)

    refused = host.call("export_world", session_id=session_id)
    refused.assert_refused()
    assert {e["code"] for e in refused.body["errors"]} == {"E_INVOICE_PARTY_PRODUCT_MISSING"}
    assert [e["code"] for e in refused.body["errors"]] == [
        e["code"] for e in host.ok("list_diagnostics", session_id=session_id)["errors"]]

    # The author closes the error with the fix; the export is returned and loads.
    apply_batch(host, session_id, *fix["operations"])
    text = exported(host, session_id)
    cfg, _ = load_config_from_string(text)
    products = {p.product_id for v in cfg.world.vendor_agents if v.vendor_id == issuer["vendor_id"] for p in v.products}
    assert products == {issuer["products"][0]["product_id"], "rv_second_card"}


def test_mcp_c10_export_world_returns_yaml_the_loader_loads_and_writes_no_file(host: Host) -> None:
    world = default_world()
    seed = world["scenario"]["seed"] + 7
    session_id = host.ok("open_session", template=DEFAULT)["session_id"]
    apply_batch(host, session_id, op("set_scenario", seed=seed))

    files_before = host.files()
    body = host.ok("export_world", session_id=session_id)
    assert body["session_id"] == session_id
    text = body["yaml_text"]
    # The real loader loads it, and it is the session's draft: the edit is in it.
    cfg, _ = load_config_from_string(text)
    assert cfg.scenario.seed == seed
    document = yaml.safe_load(text)
    assert sorted(v["vendor_id"] for v in document["world"]["vendor_agents"]) == sorted(
        v["vendor_id"] for v in world["world"]["vendor_agents"])
    assert sorted(p["pop_id"] for p in document["world"]["pops"]) == sorted(p["pop_id"] for p in world["world"]["pops"])
    # It is the export of the gate, not a second serializer: a second call returns the same text.
    assert host.ok("export_world", session_id=session_id)["yaml_text"] == text
    # The tool writes no file: not in the working directory, the home, the temporary
    # directory or the drafts directory of the process.
    assert host.files() == files_before, set(host.files()) ^ set(files_before)
    assert not (host.root / "drafts").exists() or not list((host.root / "drafts").rglob("*.y*ml"))
    assert host.ok("list_drafts")["drafts"] == []
    # It changes nothing: the batch can still be undone from the same revision.
    summary = host.ok("get_world_summary", session_id=session_id)
    assert summary["scenario"]["seed"] == seed and summary["dirty"] is True


async def test_mcp_c09_c10_hold_for_a_host_built_on_the_mcp_sdk_client(tmp_path: Path) -> None:
    """The same server process behind the MCP Python SDK client."""
    mcp = pytest.importorskip("mcp")
    from mcp.client.stdio import stdio_client

    root = tmp_path / "server"
    parameters = mcp.StdioServerParameters(command=sys.executable, args=["-m", "engine.world_builder.mcp"],
                                           env=server_env(root), cwd=str(root / "cwd"))

    def body_of(result: Any) -> tuple[dict[str, Any], bool]:
        is_error = getattr(result, "is_error", None)
        if is_error is None:
            is_error = getattr(result, "isError", False)
        return json.loads(result.content[0].text), bool(is_error)

    with open(tmp_path / "sdk-stderr.log", "w", encoding="utf-8") as errlog:
        async with stdio_client(parameters, errlog=errlog) as (read, write):
            async with mcp.ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert {"undo_last", "export_world"} <= names

                opened, _ = body_of(await session.call_tool("open_session", {"template": DEFAULT}))
                session_id = opened["session_id"]
                original, _ = body_of(await session.call_tool("export_world", {"session_id": session_id}))
                seed = yaml.safe_load(original["yaml_text"])["scenario"]["seed"]
                previewed, _ = body_of(await session.call_tool("preview_operations", {
                    "session_id": session_id, "operations": [op("set_scenario", seed=seed + 3)]}))
                applied, is_error = body_of(await session.call_tool("apply_preview", {
                    "session_id": session_id, "preview_id": previewed["preview_id"], "confirm": True}))
                assert not is_error

                _, is_error = body_of(await session.call_tool("undo_last", {
                    "session_id": session_id, "revision": applied["revision"], "confirm": False}))
                assert is_error
                _, is_error = body_of(await session.call_tool("undo_last", {
                    "session_id": session_id, "revision": applied["revision"] + 1, "confirm": True}))
                assert is_error
                changed, _ = body_of(await session.call_tool("export_world", {"session_id": session_id}))
                assert yaml.safe_load(changed["yaml_text"])["scenario"]["seed"] == seed + 3

                undone, is_error = body_of(await session.call_tool("undo_last", {
                    "session_id": session_id, "revision": applied["revision"], "confirm": True}))
                assert not is_error and op("set_scenario", seed=seed + 3) in op_calls(undone)
                restored, is_error = body_of(await session.call_tool("export_world", {"session_id": session_id}))
                assert not is_error and restored["yaml_text"] == original["yaml_text"]
                load_config_from_string(restored["yaml_text"])

                blank, _ = body_of(await session.call_tool("open_session", {"template": BLANK}))
                refused, is_error = body_of(await session.call_tool("export_world", {"session_id": blank["session_id"]}))
                assert is_error and refused["errors"]


# ============================================== the page and the host on one draft


def test_mcp_c09_a_change_made_in_the_page_makes_the_hosts_revision_stale(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Spec 101: `revision` must be the session's current revision "so a
    repeated call or a change made in the page cannot undo the wrong batch"."""
    monkeypatch.setenv(DRAFTS_DIR_ENV, str(tmp_path / "drafts"))
    page = TestClient(app)
    tools = ToolHost(store)  # the tools on the store the page's routes use
    session_id = page.post("/session/open", json={"template": DEFAULT}).json()["session_id"]
    try:
        seed = default_world()["scenario"]["seed"]

        def tool(name: str, **arguments: Any) -> tuple[dict[str, Any], bool]:
            return tools.call(name, {"session_id": session_id, **arguments})

        # The host applies a batch and learns the revision.
        previewed, _ = tool("preview_operations", operations=[op("set_scenario", seed=seed + 1)])
        applied, is_error = tool("apply_preview", preview_id=previewed["preview_id"], confirm=True)
        assert not is_error
        host_revision = applied["revision"]

        # The user applies another batch in the page.
        page_batch = [op("set_mal", mal_label="Changed in the page")]
        in_page = page.post(f"/session/{session_id}/preview", json={"operations": page_batch}).json()
        after_page = page.post(f"/session/{session_id}/apply", json={"preview_id": in_page["preview_id"]}).json()
        assert after_page["revision"] != host_revision
        text = after_page["document"]["yaml_text"]

        # The host's confirmed undo names a revision that is no longer current: refused, nothing undone.
        refused, is_error = tool("undo_last", revision=host_revision, confirm=True)
        assert is_error and refused["ok"] is False and "confirm" not in refused["reason"]
        assert page.get(f"/session/{session_id}").json()["document"]["yaml_text"] == text

        # With the current revision it undoes the last batch, which is the page's, and says so.
        undone, is_error = tool("undo_last", revision=after_page["revision"], confirm=True)
        assert not is_error
        assert page_batch[0] in op_calls(undone) and op("set_scenario", seed=seed + 1) not in op_calls(undone)
        now = page.get(f"/session/{session_id}").json()
        assert now["document"]["parsed"]["scenario"]["seed"] == seed + 1
        assert (now["document"]["parsed"]["world"].get("mal") or {}).get("mal_label") != "Changed in the page"
        # The page can redo what the host undid: it is the same undo as the page's own.
        assert now["redo_depth"] == 1 and now["undo_depth"] == 1
    finally:
        store.close(session_id, on_dirty="discard")


# ================================================= the in-app assistant (decision 30)


class FakeProvider:
    """An OpenAI-compatible endpoint: it records each request and answers
    from a script."""

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.answers = list(answers)
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        message = self.answers.pop(0) if self.answers else {"role": "assistant", "content": "Done."}
        return httpx.Response(200, json={"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]})


@pytest.fixture()
def assistant_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, str, FakeProvider]]:
    monkeypatch.setenv(DRAFTS_DIR_ENV, str(tmp_path / "drafts"))
    provider = FakeProvider()
    monkeypatch.setattr(assistant_adapter, "transport_factory", lambda: httpx.MockTransport(provider))
    client = TestClient(app)
    opened = client.post("/session/open", json={"template": DEFAULT})
    assert opened.status_code == 200, opened.text
    session_id = opened.json()["session_id"]
    connected = client.post(f"/session/{session_id}/assistant/connect", json={
        "provider_kind": "openai_compatible", "base_url": "https://provider.invalid/v1",
        "api_key": "review-key-not-a-secret", "model": "review-model"})
    assert connected.status_code == 200, connected.text
    try:
        yield client, session_id, provider
    finally:
        store.close(session_id, on_dirty="discard")


def offered_tool_names(request: dict[str, Any]) -> set[str]:
    return {tool["function"]["name"] for tool in request.get("tools") or []}


def test_mcp_c10_the_in_app_assistant_is_offered_neither_undo_last_nor_export_world(
        assistant_session: tuple[TestClient, str, FakeProvider]) -> None:
    client, session_id, provider = assistant_session
    answer = client.post(f"/session/{session_id}/assistant/message", json={"text": "Undo my last change and export."})
    assert answer.status_code == 200, answer.text
    assert provider.requests, "the assistant called the configured endpoint"
    for request in provider.requests:
        names = offered_tool_names(request)
        assert names, "the assistant offers its tools to the model"
        assert "undo_last" not in names and "export_world" not in names, names
        # Nor the same thing under another name: it proposes, it does not commit or export.
        assert not [n for n in names if any(word in n for word in ("undo", "redo", "export", "apply", "save"))], names


def test_mcp_c10_an_assistant_that_calls_either_tool_anyway_changes_and_exports_nothing(
        assistant_session: tuple[TestClient, str, FakeProvider]) -> None:
    client, session_id, provider = assistant_session
    seed = default_world()["scenario"]["seed"]
    # One applied batch, so there is something an undo could reverse.
    previewed = client.post(f"/session/{session_id}/preview",
                            json={"operations": [op("set_scenario", seed=seed + 11)]}).json()
    applied = client.post(f"/session/{session_id}/apply", json={"preview_id": previewed["preview_id"]}).json()
    before = client.get(f"/session/{session_id}").json()
    assert before["document"]["parsed"]["scenario"]["seed"] == seed + 11 and before["undo_depth"] == 1

    provider.answers = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_undo", "type": "function", "function": {
                "name": "undo_last",
                "arguments": json.dumps({"session_id": session_id, "revision": applied["revision"], "confirm": True})}},
            {"id": "call_export", "type": "function", "function": {
                "name": "export_world", "arguments": json.dumps({"session_id": session_id})}},
        ]},
        {"role": "assistant", "content": "I cannot do either from here."},
    ]
    answer = client.post(f"/session/{session_id}/assistant/message", json={"text": "Undo and export."})
    assert answer.status_code == 200, answer.text

    # Each call was answered with a refusal, not with an undo or a document.
    assert len(provider.requests) == 2
    tool_messages = [m for m in provider.requests[1]["messages"] if m.get("role") == "tool"]
    assert {m["tool_call_id"] for m in tool_messages} == {"call_undo", "call_export"}
    for message in tool_messages:
        result = json.loads(message["content"])
        assert result.get("ok") is False and result.get("reason"), result
        assert "config_version" not in message["content"]
    after = client.get(f"/session/{session_id}").json()
    assert after["document"]["yaml_text"] == before["document"]["yaml_text"]
    assert after["revision"] == before["revision"] and after["undo_depth"] == 1
    assert "config_version" not in json.dumps(answer.json().get("reply"))
