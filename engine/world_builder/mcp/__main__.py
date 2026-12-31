"""`python -m engine.world_builder.mcp` (spec 101 §Required protocol).

    python -m engine.world_builder.mcp                      MCP over stdio; binds no port
    python -m engine.world_builder.mcp --with-ui            also serve the editor UI on 127.0.0.1:8090
    python -m engine.world_builder.mcp --with-ui --port N   ... on 127.0.0.1:N

Stdout carries only MCP messages. Logs go to stderr.
"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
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


def main(argv: Optional[Sequence[str]] = None, *, leaving: bool = False) -> int:
    """Serve MCP over stdio until the host goes away, then write the autosave
    drafts. SIGTERM and SIGINT are held only while the drafts are written;
    one that arrived meanwhile ends the process when they are on disk. When
    this returns, both have the handlers they had before the call. `leaving`
    says the process ends as soon as this returns (`python -m`): they then
    end it at once instead, because the exit of the interpreter can wait for
    a thread and nothing is left to save."""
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

    before = {signum: signal.getsignal(signum) for signum in _SIGNALS}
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
        # A signal can arrive right here, after the read loop has ended (a
        # host that closes stdin and terminates at once). What it raises must
        # not skip the shutdown, so the signals are held before it starts,
        # however many arrive meanwhile.
        while True:
            try:
                _hold_signals()
                break
            except (SystemExit, KeyboardInterrupt):
                continue
        _shutdown(host, ui)
        # The drafts are on disk and nothing is left to save. From here a
        # signal ends the process at once, and so does one that arrived
        # while they were held. An ignored signal stays ignored.
        final = {signum: _exit_at_once for signum in _SIGNALS
                 if signal.getsignal(signum) is not signal.SIG_IGN}
        if leaving:
            atexit.register(_ignore_signals, tuple(final))
        _release_signals(final)
        if not leaving:
            _release_signals(before)
    return 0


#: Seconds shutdown waits for the editor UI to stop: to close its port and
#: answer the requests it has. A UI with nothing in flight stops in a few
#: tenths of a second. The wait is short because nothing is on disk until it
#: is over, and a host that closed stdin terminates and then kills a server
#: that stays (the MCP SDK hosts wait two seconds for each).
UI_STOP_GRACE_S = 1.0

#: Seconds the shutdown autosave then waits for an editor UI thread that has
#: not stopped to take it, before it runs on the main thread instead.
AUTOSAVE_PATIENCE_S = 1.0


#: The signals that end the process.
_SIGNALS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGINT") if hasattr(signal, name))

#: Signals that arrived while they were held (`_hold_signals`), oldest first.
_held_signals: list[int] = []


def _note_signal(signum: int, frame: object) -> None:
    _held_signals.append(signum)


def _hold_signals() -> Callable[[], None]:
    """Hold SIGTERM and SIGINT until the returned function is called, so a
    second signal (a host that closes stdin and then terminates) cannot
    interrupt the autosave. A signal that arrives meanwhile is noted, and
    the returned function delivers it to the handler it puts back. A signal
    that is ignored stays ignored. Outside the main thread nothing is
    changed."""
    previous: dict[int, Any] = {}
    for signum in _SIGNALS:
        try:
            if signal.getsignal(signum) is signal.SIG_IGN:
                continue
            previous[signum] = signal.signal(signum, _note_signal)
        except (ValueError, OSError):
            continue
    return lambda: _release_signals(previous)


def _release_signals(handlers: dict[int, Any]) -> None:
    """Install `handlers` (signal number to handler) and deliver to them the
    signals noted while held, once each. A signal whose handler is the note
    of an enclosing hold stays noted."""
    for signum, handler in handlers.items():
        try:
            # None: the handler was not installed from Python and cannot be
            # put back; the default one ends the process.
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)
        except (ValueError, OSError):
            pass
    for signum, handler in handlers.items():
        if handler is _note_signal or signum not in _held_signals:
            continue
        while signum in _held_signals:
            _held_signals.remove(signum)
        signal.raise_signal(signum)


def _exit_at_once(signum: Optional[int] = None, frame: object = None) -> None:
    """End the process now, without the exit of the interpreter, which waits
    for every thread that is not a daemon thread (a name lookup of the
    assistant's provider runs in one). Only for the time after `_shutdown`:
    the drafts are on disk and nothing is left to save."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001 - the process ends whatever the stream does
            pass
    os._exit(0)


def _ignore_signals(signums: Sequence[int]) -> None:
    """Registered with `atexit` by a process that is leaving: the threads the
    interpreter waits for have ended, so nothing holds the exit any more. The
    interpreter gives a signal with a Python handler its default action for
    the rest of its exit, which would end a process that has shut down
    cleanly with the status of the signal."""
    for signum in signums:
        try:
            signal.signal(signum, signal.SIG_IGN)
        except (ValueError, OSError):
            pass


def _shutdown(host: "ToolHost", ui: "Optional[EditorUiThread]") -> None:  # noqa: F821
    """The process is closing and nothing can ask the author, so every dirty
    draft is written as an autosave draft instead of being discarded (ADR-0012
    decision 20).

    This is the only place of the MCP process that writes them (the editor UI
    thread runs the app without its shutdown hook), so a draft is written
    once. It is written after the editor UI has answered its last request, so
    it holds every change a browser was told was applied:

    - the UI is asked to stop first; it closes its port and answers what it
      has. Once its thread has ended, the drafts are written here;
    - a request in flight keeps uvicorn from stopping, and the process does
      not wait for it beyond `UI_STOP_GRACE_S`. The autosave then runs on the
      UI thread, between two requests like any MCP request, as the last thing
      that thread does: it answers nothing afterwards. When that thread does
      not take it within `AUTOSAVE_PATIENCE_S`, it runs here.

    SIGTERM and SIGINT are held meanwhile (a host that closes stdin and then
    terminates), for about two seconds at the longest: one that arrives is
    noted and takes effect when the drafts are written. `main` holds them
    before it calls this function, so that none arrives in between."""
    log = logging.getLogger("payments_mogul.world_builder.mcp")
    release = _hold_signals()
    try:
        serving = ui if ui is not None and ui.started else None
        stopped = serving is None
        if serving is not None:
            try:
                stopped = serving.stop(timeout=UI_STOP_GRACE_S)
            except Exception:  # noqa: BLE001 - shutdown must not raise
                log.exception("stopping the editor UI failed")
        try:
            if serving is None or stopped:
                saved = host.store.autosave_dirty()
            else:
                saved = serving.run(host.store.autosave_dirty, patience=AUTOSAVE_PATIENCE_S, last=True)
            for entry in saved:
                log.warning("unsaved draft of session %s written as autosave draft %s",
                            entry.get("session_id"), entry.get("path"))
        except Exception:  # noqa: BLE001 - shutdown must not raise
            log.exception("autosave on shutdown failed")
        if not stopped:
            log.warning("the editor UI still had a request in flight when the process closed")
    finally:
        release()


if __name__ == "__main__":
    raise SystemExit(main(leaving=True))
