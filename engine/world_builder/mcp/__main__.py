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
from typing import Optional, Sequence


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


def main(argv: Optional[Sequence[str]] = None) -> int:
    # First of all: keep the real stdout for the protocol and point every
    # other writer at stderr, before anything else can print.
    from engine.world_builder.mcp.server import claim_stdout

    protocol_out = claim_stdout()
    args = _parse(argv)
    logging.basicConfig(
        stream=sys.stderr, level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from engine.world_builder.mcp.server import DEFAULT_UI_PORT, EditorUiThread, McpServer, serve
    from engine.world_builder.mcp.tools import ToolHost

    host = ToolHost()
    ui: Optional[EditorUiThread] = None
    if args.with_ui:
        ui = EditorUiThread(args.port if args.port is not None else DEFAULT_UI_PORT)
        if ui.start():
            host.ui_url = ui.url
            host.run_serialized = ui.run

    def _terminate(signum: int, frame: object) -> None:
        raise SystemExit(0)

    try:
        signal.signal(signal.SIGTERM, _terminate)
    except (ValueError, OSError, AttributeError):
        pass

    try:
        serve(McpServer(host), sys.stdin.buffer, protocol_out)
    except KeyboardInterrupt:
        pass
    finally:
        _shutdown(host, ui)
    return 0


def _shutdown(host: "ToolHost", ui: "Optional[EditorUiThread]") -> None:  # noqa: F821
    """The host closed the connection and nothing can ask the author, so a
    dirty draft is written as an autosave draft instead of being discarded
    (ADR-0012 decision 20). The editor UI's own shutdown does it when the UI
    is served; otherwise it is done here."""
    log = logging.getLogger("payments_mogul.world_builder.mcp")
    try:
        if ui is not None and ui.started:
            ui.stop()
        else:
            for saved in host.store.autosave_dirty():
                log.warning("unsaved draft of session %s written as autosave draft %s",
                            saved.get("session_id"), saved.get("path"))
    except Exception:  # noqa: BLE001 - shutdown must not raise
        log.exception("autosave on shutdown failed")


if __name__ == "__main__":
    raise SystemExit(main())
