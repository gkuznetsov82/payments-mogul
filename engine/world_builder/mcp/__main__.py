"""`python -m engine.world_builder.mcp` (spec 101 §Required protocol).

    python -m engine.world_builder.mcp                      MCP over stdio; binds no port
    python -m engine.world_builder.mcp --with-ui            also serve the editor UI on 127.0.0.1:8090
    python -m engine.world_builder.mcp --with-ui --port N   ... on 127.0.0.1:N

Stdout carries only MCP messages. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from typing import Any, Callable, Optional, Sequence

#: Loggers of the HTTP client the in-app assistant calls its provider with.
#: Below INFO they trace every request and response, headers included, and a
#: provider can send the Authorization header back in a response header. The
#: assistant key is never written to a log (spec 97 §In-app assistant,
#: ADR-0012 decision 11), so these stay at INFO or above at every --log-level.
HTTP_CLIENT_LOGGERS = ("httpx", "httpcore")


def _parse(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m engine.world_builder.mcp",
        description="Payments Mogul World Builder MCP server (stdio).")
    parser.add_argument(
        "--with-ui", action="store_true",
        help="also serve the World Builder editor UI from this process, on 127.0.0.1, so the "
             "user can watch and confirm in the browser while the host drives")
    parser.add_argument(
        "--port", type=int, default=None,
        help="port of the editor UI with --with-ui (default 8090)")
    parser.add_argument(
        "--log-level", default="warning", choices=("debug", "info", "warning", "error"),
        help="level of the log written to stderr (default warning)")
    args = parser.parse_args(argv)
    if args.port is not None and not args.with_ui:
        parser.error("--port is the port of the editor UI; give it with --with-ui")
    return args


def configure_logging(level_name: str) -> None:
    """The stderr log at `level_name`, with the HTTP client loggers capped at
    INFO so that no request or response header is ever logged."""
    level = getattr(logging, level_name.upper())
    logging.basicConfig(
        stream=sys.stderr, level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in HTTP_CLIENT_LOGGERS:
        logging.getLogger(name).setLevel(max(level, logging.INFO))


def main(argv: Optional[Sequence[str]] = None) -> int:
    # First of all: keep the real stdout for the protocol and point every
    # other writer at stderr, before anything else can print.
    from engine.world_builder.mcp.server import claim_stdout

    protocol_out = claim_stdout()
    args = _parse(argv)
    configure_logging(args.log_level)

    from engine.world_builder.mcp.server import DEFAULT_UI_PORT, EditorUiThread, McpServer, serve
    from engine.world_builder.mcp.tools import ToolHost

    host = ToolHost()
    ui: Optional[EditorUiThread] = None

    def _terminate(signum: int, frame: object) -> None:
        raise SystemExit(0)

    try:
        signal.signal(signal.SIGTERM, _terminate)
    except (ValueError, OSError, AttributeError):
        pass

    # Every way out goes through `_shutdown`: stdin closed, SIGTERM, SIGINT.
    try:
        if args.with_ui:
            ui = EditorUiThread(args.port if args.port is not None else DEFAULT_UI_PORT)
            if ui.start():
                host.ui_url = ui.url
                host.run_serialized = ui.run
        serve(McpServer(host), sys.stdin.buffer, protocol_out)
    except KeyboardInterrupt:
        pass
    finally:
        _shutdown(host, ui)
    return 0


#: Seconds the shutdown autosave waits for a busy editor UI thread before it
#: runs on the main thread instead.
AUTOSAVE_PATIENCE_S = 1.0


def _hold_signals() -> Callable[[], None]:
    """Ignore SIGTERM and SIGINT until the returned function is called, so a
    second signal (a host that closes stdin and then terminates) cannot
    interrupt the autosave. Outside the main thread nothing is changed."""
    held: dict[Any, Any] = {}
    for name in ("SIGTERM", "SIGINT"):
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        try:
            held[signum] = signal.signal(signum, signal.SIG_IGN)
        except (ValueError, OSError):
            continue

    def release() -> None:
        for signum, previous in held.items():
            if previous is None:  # not installed from Python: leave it ignored
                continue
            try:
                signal.signal(signum, previous)
            except (ValueError, OSError):
                pass

    return release


def _shutdown(host: "ToolHost", ui: "Optional[EditorUiThread]") -> None:  # noqa: F821
    """The process is closing and nothing can ask the author, so every dirty
    draft is written as an autosave draft instead of being discarded (ADR-0012
    decision 20).

    This is the only place of the MCP process that writes them (the editor UI
    thread runs the app without its shutdown hook), so a draft is written
    once. It is done first, before the UI is asked to stop: uvicorn waits for
    a request in flight, and the process does not wait for uvicorn. While the
    UI serves, the autosave runs on its thread like any MCP request, between
    two browser requests; when that thread does not take it within
    `AUTOSAVE_PATIENCE_S`, it runs here."""
    log = logging.getLogger("payments_mogul.world_builder.mcp")
    release = _hold_signals()
    try:
        try:
            if ui is not None and ui.started:
                saved = ui.run(host.store.autosave_dirty, patience=AUTOSAVE_PATIENCE_S)
            else:
                saved = host.store.autosave_dirty()
            for entry in saved:
                log.warning("unsaved draft of session %s written as autosave draft %s",
                            entry.get("session_id"), entry.get("path"))
        except Exception:  # noqa: BLE001 - shutdown must not raise
            log.exception("autosave on shutdown failed")
    finally:
        release()
    if ui is not None and ui.started:
        try:
            if not ui.stop():
                log.warning("the editor UI still had a request in flight when the process closed")
        except KeyboardInterrupt:
            pass  # a second Ctrl-C while waiting for the UI: the drafts are written, just leave
        except Exception:  # noqa: BLE001 - shutdown must not raise
            log.exception("stopping the editor UI failed")


if __name__ == "__main__":
    raise SystemExit(main())
