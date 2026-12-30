"""The World Builder MCP server: JSON-RPC 2.0 dispatch and the stdio transport
(spec 101 §Required protocol).

Transport: one JSON-RPC message per line on stdin and stdout, UTF-8, no
embedded newline (the MCP stdio transport). Stdout carries only MCP messages;
everything else goes to stderr. `claim_stdout` keeps the real stdout for the
protocol and points `sys.stdout` (and file descriptor 1) at stderr, so a stray
`print` anywhere in the process cannot corrupt the stream.

`McpServer.handle_message` is the whole protocol and has no I/O, so it is
tested in-process; `serve` is the read loop around it.

`--with-ui` also serves the World Builder HTTP app from a background thread of
this process (`EditorUiThread`), on 127.0.0.1 only. Both use the same session
store, so the user can watch and confirm in the browser while a host drives.
Every MCP request then runs on the UI's event-loop thread, so a tool call and
a browser request never touch a session at the same moment. Without the
option the process binds no port.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import io
import json
import logging
import os
import socket
import sys
import threading
import time
from typing import Any, BinaryIO, Callable, Optional

from engine.world_builder.mcp import SERVER_NAME, SERVER_TITLE, SERVER_VERSION, content
from engine.world_builder.mcp.protocol import (
    INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, JSONRPC_VERSION, METHOD_NOT_FOUND,
    PARSE_ERROR, RpcError, negotiate_version,
)
from engine.world_builder.mcp.tools import ToolHost, result_text

log = logging.getLogger("payments_mogul.world_builder.mcp")

INSTRUCTIONS = (
    "Payments Mogul World Builder edits a simulation world config through named operations. "
    "Read the resource payments-mogul://brief first. Then: open_session, get_world_summary and "
    "list_diagnostics, list_operations, preview_operations. A preview changes nothing. Call "
    "apply_preview only after the user confirmed that preview. Never send a replacement YAML "
    "document as the edit, and never declare a world valid yourself: cite the validation codes "
    "the tools return. When an amount is opened or paid, ask the user for any missing money fact "
    "(profile and field, holder, opening amount, payment source, runtime resolution)."
)


class McpServer:
    """One MCP connection."""

    def __init__(self, host: Optional[ToolHost] = None) -> None:
        self.host = host if host is not None else ToolHost()
        self.protocol_version: Optional[str] = None
        self.client_info: Optional[dict[str, Any]] = None
        self.initialized = False
        self._methods: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "initialize": self._initialize,
            "ping": self._ping,
            "tools/list": self._tools_list,
            "tools/call": self._tools_call,
            "resources/list": self._resources_list,
            "resources/templates/list": self._resource_templates_list,
            "resources/read": self._resources_read,
            "prompts/list": self._prompts_list,
            "prompts/get": self._prompts_get,
        }

    # ------------------------------------------------------------- transport

    def handle_text(self, text: str) -> Optional[str]:
        """One line in, one line out (or None when nothing is owed)."""
        try:
            message = json.loads(text)
        except ValueError:
            return _dump(_error(None, RpcError(PARSE_ERROR, "Parse error: the line is not JSON")))
        response = self.handle_message(message)
        return None if response is None else _dump(response)

    def handle_message(self, message: Any) -> Any:
        """A request gives a response, a notification gives None, a batch
        gives the list of its responses (None when it held only notifications)."""
        if isinstance(message, list):
            if not message:
                return _error(None, RpcError(INVALID_REQUEST, "Invalid Request: an empty batch"))
            responses = [r for r in (self._handle_one(m) for m in message) if r is not None]
            return responses or None
        return self._handle_one(message)

    def _handle_one(self, message: Any) -> Optional[dict[str, Any]]:
        if not isinstance(message, dict):
            return _error(None, RpcError(INVALID_REQUEST, "Invalid Request: a message is a JSON object"))
        has_id = "id" in message
        request_id = message.get("id")
        id_ok = isinstance(request_id, (str, int, float)) and not isinstance(request_id, bool)
        method = message.get("method")
        if method is None and ("result" in message or "error" in message):
            # A response. This server sends no request, so none is expected.
            return None
        if message.get("jsonrpc") != JSONRPC_VERSION or not isinstance(method, str):
            return _error(request_id if id_ok else None,
                          RpcError(INVALID_REQUEST, "Invalid Request: expected jsonrpc '2.0' and a method"))
        if has_id and not id_ok:
            return _error(None, RpcError(INVALID_REQUEST, "Invalid Request: id is a string or a number"))
        if not has_id:
            self._notification(method, message.get("params"))
            return None
        try:
            params = message.get("params")
            if params is None:
                params = {}
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, f"Invalid params: {method} takes an object")
            handler = self._methods.get(method)
            if handler is None:
                raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")
            result = self.host.run_serialized(lambda: handler(params))
        except RpcError as exc:
            return _error(request_id, exc)
        except Exception as exc:  # noqa: BLE001 - the stream must stay a JSON-RPC stream
            log.exception("request %s failed", method)
            return _error(request_id, RpcError(
                INTERNAL_ERROR, f"Internal error in {method} ({type(exc).__name__}); the server log has the details"))
        return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}

    def _notification(self, method: str, params: Any) -> None:
        """A notification is never answered, known or not."""
        if method == "notifications/initialized":
            self.initialized = True
        elif method == "notifications/cancelled":
            # Requests run one at a time and are answered before the next line
            # is read, so there is nothing left to cancel.
            pass
        else:
            log.debug("notification %s ignored", method)

    # ------------------------------------------------------------- lifecycle

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if not isinstance(requested, str):
            raise RpcError(INVALID_PARAMS, "Invalid params: initialize requires 'protocolVersion' (a string)")
        self.protocol_version = negotiate_version(requested)
        client_info = params.get("clientInfo")
        self.client_info = client_info if isinstance(client_info, dict) else None
        log.info("initialize from %s, protocol %s", self.client_info, self.protocol_version)
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        }

    def _ping(self, params: dict[str, Any]) -> dict[str, Any]:
        return {}

    @staticmethod
    def _no_cursor(method: str, params: dict[str, Any]) -> None:
        # Every list fits in one page; this server never issues a cursor.
        if params.get("cursor") is not None:
            raise RpcError(INVALID_PARAMS, f"Invalid params: {method} has one page and issued no cursor")

    # ----------------------------------------------------------------- tools

    def _tools_list(self, params: dict[str, Any]) -> dict[str, Any]:
        self._no_cursor("tools/list", params)
        return {"tools": self.host.list_tools()}

    def _tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise RpcError(INVALID_PARAMS, "Invalid params: tools/call requires 'name' (a string)")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "Invalid params: tools/call 'arguments' is an object")
        if self.host.find(name) is None:
            raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}",
                           {"tools": [spec.name for spec in self.host.specs()]})
        body, is_error = self.host.call(name, arguments)
        return tool_result(body, is_error)

    # ------------------------------------------------------------- resources

    def _resources_list(self, params: dict[str, Any]) -> dict[str, Any]:
        self._no_cursor("resources/list", params)
        return {"resources": content.list_resources(self.host)}

    def _resource_templates_list(self, params: dict[str, Any]) -> dict[str, Any]:
        self._no_cursor("resources/templates/list", params)
        return {"resourceTemplates": content.list_resource_templates()}

    def _resources_read(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"contents": [content.read_resource(self.host, params.get("uri"))]}

    # --------------------------------------------------------------- prompts

    def _prompts_list(self, params: dict[str, Any]) -> dict[str, Any]:
        self._no_cursor("prompts/list", params)
        return {"prompts": content.list_prompts()}

    def _prompts_get(self, params: dict[str, Any]) -> dict[str, Any]:
        return content.get_prompt(params.get("name"), params.get("arguments"))


def tool_result(body: dict[str, Any], is_error: bool) -> dict[str, Any]:
    """A tool result: JSON text in `content[0]`, and the same object as
    `structuredContent`."""
    text = result_text(body)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": json.loads(text),
        "isError": bool(is_error),
    }


def _error(request_id: Any, exc: RpcError) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": exc.to_error()}


def _dump(message: Any) -> str:
    # json.dumps escapes every line break inside a string, so the message is one line.
    return json.dumps(message, default=str, ensure_ascii=False, separators=(",", ":"))


# ------------------------------------------------------------------- stdio


def claim_stdout() -> BinaryIO:
    """Keep the real stdout for protocol writes and point everything else at
    stderr. Returns the binary stream MCP messages are written to."""
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    try:
        stdout_fd = sys.stdout.fileno()
        protocol_fd = os.dup(stdout_fd)
        # File descriptor 1 now is stderr: a C extension or a child process
        # that writes to it does not reach the host either.
        os.dup2(sys.stderr.fileno(), stdout_fd)
        protocol_out: BinaryIO = os.fdopen(protocol_fd, "wb")
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        protocol_out = sys.stdout.buffer
    sys.stdout = sys.stderr
    return protocol_out


def serve(server: McpServer, reader: BinaryIO, writer: BinaryIO) -> None:
    """Read messages until stdin closes. One response line per request."""
    while True:
        raw = reader.readline()
        if not raw:
            return
        line = raw.strip()
        if not line:
            continue
        try:
            text = line.decode("utf-8-sig")
        except UnicodeDecodeError:
            out: Optional[str] = _dump(_error(None, RpcError(PARSE_ERROR, "Parse error: the line is not UTF-8")))
        else:
            out = server.handle_text(text)
        if out is None:
            continue
        try:
            writer.write(out.encode("utf-8") + b"\n")
            writer.flush()
        except (BrokenPipeError, ValueError):
            # The host went away.
            return


# ------------------------------------------------------------ editor UI thread

UI_HOST = "127.0.0.1"
DEFAULT_UI_PORT = 8090


class EditorUiThread:
    """The World Builder HTTP app (`engine.world_builder.service:app`) served
    from a background thread of this process, on 127.0.0.1 only."""

    def __init__(self, port: int = DEFAULT_UI_PORT) -> None:
        self.port = port
        self.url = f"http://{UI_HOST}:{port}/"
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.started = False

    def start(self, timeout: float = 15.0) -> bool:
        """True once the app accepts connections. A port that cannot be bound
        is reported on stderr and the MCP server goes on without the UI."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                if os.name != "nt":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind((UI_HOST, self.port))
        except OSError as exc:
            print(f"World Builder MCP: the editor UI was not started: {UI_HOST}:{self.port} "
                  f"cannot be bound ({exc})", file=sys.stderr, flush=True)
            return False

        import uvicorn
        from uvicorn.config import LOGGING_CONFIG

        from engine.world_builder.service import app

        log_config = copy.deepcopy(LOGGING_CONFIG)
        for handler in log_config.get("handlers", {}).values():
            if "stream" in handler:
                handler["stream"] = "ext://sys.stderr"
        # World Builder serves no websocket route.
        config = uvicorn.Config(app, host=UI_HOST, port=self.port, log_config=log_config,
                                log_level="warning", access_log=False, ws="none")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._run, name="world-builder-ui", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self._thread.is_alive():
            if getattr(self._server, "started", False):
                self.started = True
                print(f"World Builder MCP: editor UI at {self.url}", file=sys.stderr, flush=True)
                return True
            time.sleep(0.05)
        print("World Builder MCP: the editor UI did not start", file=sys.stderr, flush=True)
        return False

    def _run(self) -> None:
        # The loop is made here, not by uvicorn, so `run` can reach it.
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._server.serve())
        except SystemExit:
            # uvicorn exits this way when it cannot bind; the thread just ends.
            pass
        except Exception:  # noqa: BLE001
            log.exception("the editor UI stopped")
        finally:
            loop.close()

    def run(self, fn: Callable[[], Any]) -> Any:
        """Run `fn` on the UI's event-loop thread and return its result. The
        REST routes run there too, one at a time, so an MCP request and a
        browser request never change a session concurrently. When the UI is
        not serving, `fn` runs on the calling thread."""
        loop, thread = self._loop, self._thread
        if not self.started or loop is None or thread is None or not thread.is_alive():
            return fn()
        future: "concurrent.futures.Future[Any]" = concurrent.futures.Future()

        def job() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                future.set_result(fn())
            except BaseException as exc:  # noqa: BLE001 - handed to the caller
                future.set_exception(exc)

        try:
            loop.call_soon_threadsafe(job)
        except RuntimeError:  # the loop closed between the check and the call
            return fn()
        while True:
            try:
                return future.result(timeout=1.0)
            except concurrent.futures.TimeoutError:
                # The UI stopped before the job ran: run it here.
                if not thread.is_alive() and future.cancel():
                    return fn()

    def stop(self, timeout: float = 5.0) -> None:
        """Ask the app to shut down. Its shutdown writes every dirty draft as
        an autosave draft (service lifespan)."""
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout)
