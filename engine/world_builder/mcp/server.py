"""The World Builder MCP server: JSON-RPC 2.0 dispatch and the stdio transport
(spec 101 §Required protocol).

Transport: one JSON-RPC message per line on stdin and stdout, UTF-8, no
embedded newline (the MCP stdio transport). Stdout carries only MCP messages;
everything else goes to stderr. `claim_stdout` keeps the real stdout for the
protocol and points `sys.stdout` (and file descriptor 1) at stderr, so a stray
`print` anywhere in the process cannot corrupt the stream.

Every line written is strict JSON, whatever a draft or an argument holds
(`protocol.dumps`, `protocol.encode_line`): a non-finite number is written as
a string and an unpaired surrogate as its escape. Every line read is answered
with a JSON-RPC message or, for a notification, with nothing: no line ends the
process (`McpServer.handle_text`, `_answer`).

`McpServer.handle_message` is the whole protocol and has no I/O, so it is
tested in-process; `serve` is the read loop around it.

`--with-ui` also serves the World Builder HTTP app from a background thread of
this process (`EditorUiThread`), on 127.0.0.1 only. Both use the same session
store, so the user can watch and confirm in the browser while a host drives.
Every MCP request then runs on the UI's event-loop thread, so a tool call and
a browser request never touch a session at the same moment. Without the
option the process binds no port. The app's own shutdown hook is not run in
this process: the MCP entry point writes the autosave drafts itself, once, on
every way out, and only after the UI has answered its last request
(`__main__._shutdown`, `EditorUiThread.stop`, `EditorUiThread.run` with
`last`).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import io
import json
import logging
import math
import os
import socket
import sys
import threading
import time
from typing import Any, BinaryIO, Callable, Optional

from engine.world_builder.mcp import SERVER_NAME, SERVER_TITLE, SERVER_VERSION, content
from engine.world_builder.mcp.protocol import (
    INTERNAL_ERROR, INVALID_PARAMS, INVALID_REQUEST, JSONRPC_VERSION, METHOD_NOT_FOUND,
    PARSE_ERROR, RpcError, all_well_formed, dumps, encode_line, negotiate_version,
    refuse_constant, well_formed,
)
from engine.world_builder.mcp.tools import ToolHost, result_text

log = logging.getLogger("payments_mogul.world_builder.mcp")

INSTRUCTIONS = (
    "Payments Mogul World Builder edits a simulation world config through named operations. "
    "Read the resource payments-mogul://brief first. Then: open_session, get_world_summary and "
    "list_diagnostics, list_operations, preview_operations. A preview changes nothing. Tell the "
    "user about every route mismatch and companion fix a preview reports. A companion fix of kind "
    "offer is optional: the fee stays as written unless the user accepts it. A withheld fix is "
    "reported with its reason. Call apply_preview only "
    "after the user confirmed that preview, and undo_last only after the user confirmed the undo. "
    "A refused tool call returns ok false, a reason and a message, and no document. "
    "Never send a replacement YAML document as the edit, and never declare a world valid "
    "yourself: cite the validation codes the tools return. export_world returns the YAML only "
    "when the diagnostics have no hard error. When an amount is opened or paid, ask the user for "
    "any missing money fact (profile and field, holder, opening amount, payment source, runtime "
    "resolution). Leave a kit's intent ids out unless the user named them or the kit asks for a "
    "choice; an ambiguous authorization id is asked, not guessed. An issuer kit declares the ids "
    "it posts on. Two roles of one party may not share a name. The page has six views: World, "
    "Graph, Kits, Checks, Assistant and Draft."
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
        """One line in, one line out (or None when nothing is owed). Whatever
        the line holds, what comes back is a JSON-RPC message: nothing raised
        by parsing, dispatch or serialization leaves this method."""
        try:
            # NaN and Infinity are not JSON; `json` would take them.
            message = json.loads(text, parse_constant=refuse_constant)
        except RecursionError:
            return _dump(_error(None, RpcError(PARSE_ERROR, "Parse error: the JSON is nested too deeply")))
        except Exception:  # noqa: BLE001 - ValueError, and whatever else a hostile line raises
            return _dump(_error(None, RpcError(PARSE_ERROR, "Parse error: the line is not JSON")))
        try:
            response = self.handle_message(message)
            return None if response is None else _dump(response)
        except Exception as exc:  # noqa: BLE001 - the stream must stay a JSON-RPC stream
            log.exception("a message could not be answered")
            if isinstance(message, dict) and "id" not in message:
                return None  # a notification is never answered
            request_id = message.get("id") if isinstance(message, dict) else None
            return _dump(_error(request_id if _id_ok(request_id) else None, RpcError(
                INTERNAL_ERROR, f"Internal error ({type(exc).__name__}); the server log has the details")))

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
        id_ok = _id_ok(request_id)
        method = message.get("method")
        if method is None and ("result" in message or "error" in message):
            # A response. This server sends no request, so none is expected.
            return None
        if message.get("jsonrpc") != JSONRPC_VERSION or not isinstance(method, str):
            return _error(request_id if id_ok else None,
                          RpcError(INVALID_REQUEST, "Invalid Request: expected jsonrpc '2.0' and a method"))
        if has_id and not id_ok:
            return _error(None, RpcError(
                INVALID_REQUEST, "Invalid Request: id is a string of well-formed text or a finite number"))
        if not has_id:
            self._notification(method, message.get("params"))
            return None
        try:
            # Valid JSON can carry half a character (the escape of one UTF-16
            # surrogate without its pair). It cannot be written as UTF-8, to
            # this stream or to a draft file, so it is refused at the door.
            if not well_formed(method):
                raise RpcError(INVALID_REQUEST, "Invalid Request: the method holds an unpaired UTF-16 surrogate")
            params = message.get("params")
            if params is None:
                params = {}
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, f"Invalid params: {method} takes an object")
            if not all_well_formed(params):
                raise RpcError(
                    INVALID_PARAMS,
                    f"Invalid params: a string in the params of {method} holds an unpaired UTF-16 "
                    "surrogate (a character cut in half); send well-formed Unicode text")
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


def _id_ok(request_id: Any) -> bool:
    """A JSON-RPC id this server can echo: a string of well-formed text or a
    finite number (a JSON number such as 1e999 parses to infinity)."""
    if isinstance(request_id, bool):
        return False
    if isinstance(request_id, str):
        return well_formed(request_id)
    if isinstance(request_id, float):
        return math.isfinite(request_id)
    return isinstance(request_id, int)


def _dump(message: Any) -> str:
    # One line of strict JSON: every line break inside a string is escaped and
    # a non-finite number is written as a string.
    return dumps(message, compact=True)


#: Written when a line could not be answered in any other way. Plain ASCII,
#: built from nothing the line held.
_LAST_RESORT = encode_line(json.dumps({
    "jsonrpc": JSONRPC_VERSION, "id": None,
    "error": {"code": INTERNAL_ERROR,
              "message": "Internal error: this line could not be answered; the server log has the details"},
}, separators=(",", ":")))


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


def _answer(server: McpServer, line: bytes) -> Optional[bytes]:
    """The stdout line that answers one stdin line, or None when nothing is
    owed. It never raises: a line that cannot be answered in any other way
    gets `_LAST_RESORT`, so no line ends the process or goes unanswered."""
    try:
        try:
            text = line.decode("utf-8-sig")
        except UnicodeDecodeError:
            out: Optional[str] = _dump(_error(None, RpcError(PARSE_ERROR, "Parse error: the line is not UTF-8")))
        else:
            out = server.handle_text(text)
        return None if out is None else encode_line(out)
    except Exception:  # noqa: BLE001 - the stream must stay a JSON-RPC stream
        log.exception("a line could not be answered")
        return _LAST_RESORT


def serve(server: McpServer, reader: BinaryIO, writer: BinaryIO) -> None:
    """Read messages until stdin closes. One response line per request."""
    while True:
        raw = reader.readline()
        if not raw:
            return
        line = raw.strip()
        if not line:
            continue
        out = _answer(server, line)
        if out is None:
            continue
        try:
            writer.write(out)
            writer.flush()
        except (OSError, ValueError):
            # The host went away: a broken pipe, or the stream is closed
            # (`write` on a closed file raises ValueError). The line is
            # already encoded, so nothing else raises here.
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
        # After a `last` job (see `run`) the UI thread waits on `_parked`,
        # which this process never sets, so it answers no request after that
        # job; `_retired` says that it has taken such a job.
        self._parked = threading.Event()
        self._retired = False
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
        # World Builder serves no websocket route. `lifespan="off"`: the app's
        # shutdown hook writes the autosave drafts, and it only runs once
        # uvicorn has no request in flight, which the process does not wait
        # for. The MCP entry point writes them instead, once: after this
        # thread has stopped, or as the last thing this thread does when a
        # request in flight keeps it from stopping (`__main__._shutdown`).
        # With the hook also running every dirty draft would be written twice.
        config = uvicorn.Config(app, host=UI_HOST, port=self.port, log_config=log_config,
                                log_level="warning", access_log=False, ws="none", lifespan="off")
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

    def run(self, fn: Callable[[], Any], patience: Optional[float] = None, *, last: bool = False) -> Any:
        """Run `fn` on the UI's event-loop thread and return its result. The
        REST routes run there too, one at a time, so an MCP request and a
        browser request never change a session concurrently. When the UI is
        not serving, `fn` runs on the calling thread.

        `patience` bounds the wait for the UI thread to take the job, in
        seconds: when it has not started `fn` by then, the job is withdrawn
        and `fn` runs on the calling thread. Either way `fn` runs exactly
        once. Shutdown uses it, so a busy UI thread cannot hold the autosave.

        With `last`, `fn` is the last thing the UI thread does: once `fn` has
        run there the thread never goes back to its event loop, so the UI
        answers no request after `fn`. Whatever a browser was told before is
        then already in the sessions `fn` saw. Shutdown uses it for the
        autosave when the UI could not be stopped first (a request in
        flight). A `last` job that was withdrawn ends the UI thread's work
        all the same when its turn comes: only what kept the thread busy is
        still answered. The thread is a daemon thread and ends with the
        process; a later `run` runs `fn` on the calling thread."""
        loop, thread = self._loop, self._thread
        if not self.started or loop is None or thread is None or not thread.is_alive() or self._retired:
            return fn()
        future: "concurrent.futures.Future[Any]" = concurrent.futures.Future()

        def job() -> None:
            if last:
                self._retired = True
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(fn())
                except BaseException as exc:  # noqa: BLE001 - handed to the caller
                    future.set_exception(exc)
            # else withdrawn: `fn` ran on the calling thread.
            if last:
                self._parked.wait()

        try:
            loop.call_soon_threadsafe(job)
        except RuntimeError:  # the loop closed between the check and the call
            return fn()
        deadline = None if patience is None else time.monotonic() + max(0.0, patience)
        while True:
            wait = 1.0 if deadline is None else min(1.0, max(0.0, deadline - time.monotonic()))
            try:
                return future.result(timeout=wait)
            except concurrent.futures.TimeoutError:
                # The UI stopped (or took its last job) before the job ran,
                # or the patience ran out: run it here. `cancel` fails once
                # the job has started, and then its result is waited for,
                # however long it takes.
                gave_up = deadline is not None and time.monotonic() >= deadline
                if gave_up or not thread.is_alive() or self._retired:
                    if future.cancel():
                        return fn()
                    deadline = None

    def stop(self, timeout: float = 5.0) -> bool:
        """Ask the app to shut down and wait up to `timeout` seconds for it.
        True when the UI thread ended: it then accepts no connection and has
        answered its last request. uvicorn stops accepting at once and waits
        for a request in flight, so the thread can outlive the wait and still
        answer that request (False); it is a daemon thread and ends with the
        process. Stopping writes no draft: see `__main__._shutdown`."""
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()
