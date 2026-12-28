"""FastAPI server: REST control plane + SSE realtime stream.

Also serves the built web client (ADR-0009, spec 51 §Web client serving):
`GET /` returns the Vite build's `index.html`, or a page that names the build
command when the build is absent; built assets are served under `/ui/`. The
browser calls the API on the same origin, so no CORS middleware is added.
"""

from __future__ import annotations

import asyncio
import json
import logging
import logging.config
import mimetypes
import os
import signal
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import ControlCommand, SimulationEngine
from engine.simulation.history import DEFAULT_LIMIT as HISTORY_DEFAULT_LIMIT
from engine.simulation.history import MAX_LIMIT as HISTORY_MAX_LIMIT

# Patch uvicorn loggers to include timestamps
logging.config.dictConfig({
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "timestamped": {
            "format": "%(asctime)s.%(msecs)03d  %(levelname)s  %(message)s",
            "datefmt": "%H:%M:%S",
        },
    },
    "handlers": {
        "default": {
            "class": "logging.StreamHandler",
            "formatter": "timestamped",
            "stream": "ext://sys.stderr",
        },
    },
    "loggers": {
        "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.access": {"handlers": ["default"], "level": "INFO", "propagate": False},
    },
})

# v3_runtime pipeline config (ADR-0002): prepaid -> scheme + processor sinks
# with cross-profile fee accrual, deferred invoice settlement, ledger postings,
# and value-container transfers. Switch to:
#   - "prototype_v2_foundations_example.yaml" for v2 spec-only smoke run, or
#   - "prototype_v0.yaml" for legacy scalar-amount scenario.
CONFIG_PATH = Path(__file__).parent.parent.parent / "configs" / "prototype_v3_runtime_example.yaml"

# Vite build of `frontend/` (base `/ui/`, spec 51 §Web client serving). It is
# git-ignored, so it may be absent. Read at request time, never cached: a build
# made while the server runs is served without a restart.
WEB_UI_DIR = Path(__file__).parent.parent.parent / "frontend" / "dist"

# Global engine instance (set on startup)
_engine: SimulationEngine | None = None
_config_warnings: list[str] = []


# ------------------------------------------------------------------ lifespan

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _engine
    cfg, warns = load_config(CONFIG_PATH)
    _config_warnings.extend(str(w) for w in warns)
    _engine = SimulationEngine(cfg, config_path=CONFIG_PATH)
    await _engine.start_next_day_loop()
    _engine.state_from_idle()  # mark as PAUSED, ready to run
    yield
    # Shutdown: emit server_shutdown SSE so clients can reconnect gracefully
    try:
        await _engine.shutdown(reason="manual_shutdown",
                               grace_period_ms=1000,
                               reconnect_after_ms=2000,
                               will_restart=False)
    except Exception:
        pass


app = FastAPI(title="Payments Mogul Engine", lifespan=lifespan)


def get_engine() -> SimulationEngine:
    if _engine is None:
        raise HTTPException(503, "Engine not initialized")
    return _engine


# ------------------------------------------------------------------ request models

class CommandRequest(BaseModel):
    command_id: Optional[str] = None
    # OpenOnboarding | CloseOnboarding | OpenTransacting | CloseTransacting
    # | DisableTx | EnableTx (ADR-0007, with counterparty_id).
    command_type: str
    vendor_id: str
    product_id: str
    counterparty_id: Optional[str] = None


class SpeedRequest(BaseModel):
    # Positive scalar; UI buttons send {1, 2, 3} but any positive scalar is
    # accepted (spec 51 §Speed / 52 §Set speed). Engine clamps to [0.01, 100].
    multiplier: float


class OperatorActionRequest(BaseModel):
    # Spec 33 §Operator action binding + spec 52 §Message and action ack:
    # actions target entity IDs, never message IDs.
    entity_type: str       # "invoice" | "settlement_demand"
    entity_id: str


# ------------------------------------------------------------------ control routes

@app.get("/health")
async def health():
    engine = get_engine()
    return {
        "status": "ok",
        "tick_id": engine.tick_id,
        "engine_state": engine.state.value,
        "run_mode": engine.run_mode,
    }


@app.get("/snapshot")
async def snapshot():
    return get_engine().build_snapshot()


# ------------------------------------------------------------------ event history (ADR-0006 Stage 2)

def _history_int(raw: str | None, reason: str, *, minimum: int = 0,
                 maximum: int | None = None) -> int | None:
    """Parse one optional integer query parameter; a value that is not an
    integer or is out of bounds is rejected with `reason` (spec 51 §Event
    history query)."""
    if raw is None or raw == "":
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, {"rejection_reason": reason})
    if value < minimum or (maximum is not None and value > maximum):
        raise HTTPException(400, {"rejection_reason": reason})
    return value


@app.get("/history/events")
async def history_events(request: Request):
    """Recorded stream events of the current world generation (spec 51 §Event
    history query, spec 52 §History store). Read-only: never queued for a tick."""
    engine = get_engine()
    params = request.query_params
    from_tick = _history_int(params.get("from_tick"), "invalid_tick_range")
    to_tick = _history_int(params.get("to_tick"), "invalid_tick_range")
    if from_tick is not None and to_tick is not None and to_tick < from_tick:
        raise HTTPException(400, {"rejection_reason": "invalid_tick_range"})
    after_seq = _history_int(params.get("after_seq"), "invalid_cursor")
    limit = _history_int(params.get("limit"), "invalid_limit",
                         minimum=1, maximum=HISTORY_MAX_LIMIT)
    event_names = params.getlist("event") or None
    product_id = params.get("product_id")
    page = engine.history.query(
        from_tick=from_tick,
        to_tick=to_tick,
        events=event_names,
        product_id=product_id,
        after_seq=after_seq,
        limit=limit if limit is not None else HISTORY_DEFAULT_LIMIT,
    )
    return {
        "world_generation": engine.world_generation,
        "retained_from_tick": page.retained_from_tick,
        "retained_to_tick": page.retained_to_tick,
        "events": page.events,
        "next_after_seq": page.next_after_seq,
    }


@app.post("/control/pause")
async def pause():
    engine = get_engine()
    result = await engine.pause()
    return {"ok": result.get("accepted", True), **result}


@app.post("/control/resume")
async def resume():
    engine = get_engine()
    result = await engine.resume()
    return {"ok": result.get("accepted", True), **result}


@app.post("/control/next_day")
async def next_day():
    engine = get_engine()
    result = await engine.next_day()
    return {"ok": result.get("accepted", True), "tick_id": engine.tick_id, **result}


@app.post("/actions/pay_now")
async def action_pay_now(req: OperatorActionRequest):
    """Operator action: schedule immediate payment of a payable entity (spec 33)."""
    engine = get_engine()
    result = await engine.submit_operator_action("pay_now", req.entity_type, req.entity_id)
    return {"ok": result.get("accepted", False), **result}


@app.post("/actions/hold")
async def action_hold(req: OperatorActionRequest):
    """Operator action: place a hold on a payable entity so autopay skips it."""
    engine = get_engine()
    result = await engine.submit_operator_action("hold", req.entity_type, req.entity_id)
    return {"ok": result.get("accepted", False), **result}


@app.post("/actions/release_hold")
async def action_release_hold(req: OperatorActionRequest):
    """Operator action: release a prior hold so autopay can proceed."""
    engine = get_engine()
    result = await engine.submit_operator_action("release_hold", req.entity_type, req.entity_id)
    return {"ok": result.get("accepted", False), **result}


@app.post("/control/speed")
async def set_speed(req: SpeedRequest):
    """Set the wall-clock speed multiplier (spec 51 §Speed / 52 §Set speed).

    Positive scalar; UI typically sends {1, 2, 3}. Only affects wall-clock
    pacing between ticks; simulation math is unchanged.
    """
    engine = get_engine()
    result = await engine.set_speed(req.multiplier)
    return {"ok": result.get("accepted", False), **result}


@app.post("/control/reload_config")
async def reload_config():
    """Re-read scenario YAML, validate, and replace world if valid (51-api-contract)."""
    engine = get_engine()
    result = await engine.reload_config()
    # Refresh cached warnings on successful reload
    if result.get("reloaded"):
        try:
            _, warns = load_config(CONFIG_PATH)
            _config_warnings.clear()
            _config_warnings.extend(str(w) for w in warns)
        except ConfigValidationError:
            pass
    return {"ok": result.get("accepted", False), **result}


@app.post("/command")
async def submit_command(req: CommandRequest):
    engine = get_engine()
    cmd = ControlCommand(
        command_id=req.command_id or str(uuid.uuid4()),
        command_type=req.command_type,
        vendor_id=req.vendor_id,
        product_id=req.product_id,
        counterparty_id=req.counterparty_id,
    )
    valid_types = {"OpenOnboarding", "CloseOnboarding", "OpenTransacting", "CloseTransacting",
                   "DisableTx", "EnableTx"}
    if cmd.command_type not in valid_types:
        raise HTTPException(400, f"Unknown command_type: {cmd.command_type}")
    ack = await engine.submit_command(cmd)
    return {
        "command_id": ack.command_id,
        "accepted": ack.accepted,
        "target_tick": ack.target_tick,
        "processed_in_tick": ack.processed_in_tick,
        "rejection_reason": ack.rejection_reason,
        "command_scope": ack.command_scope,
    }


@app.get("/config/warnings")
async def config_warnings():
    return {"warnings": _config_warnings}


async def _orchestrate_process_exit(post_response_delay_ms: int = 500,
                                     uvicorn_grace_seconds: float = 2.0) -> None:
    """Bring the worker process down after the HTTP response has flushed.

    1. Wait `post_response_delay_ms` so the in-flight 200 reaches the caller.
    2. Try `signal.raise_signal(SIGINT)` — uvicorn's own SIGINT handler then
       runs graceful shutdown. This is the clean path on Linux/macOS.
    3. If after `uvicorn_grace_seconds` the loop is still alive (Windows under
       `--reload` doesn't always honor SIGINT in the worker), force-exit via
       `os._exit(0)`. By this point clients have already received the
       `server_shutdown` SSE event during engine.shutdown()'s grace period.
    """
    await asyncio.sleep(post_response_delay_ms / 1000)
    try:
        signal.raise_signal(signal.SIGINT)
    except (AttributeError, ValueError, OSError):
        pass
    await asyncio.sleep(uvicorn_grace_seconds)
    os._exit(0)


@app.post("/control/shutdown")
async def control_shutdown():
    """Graceful shutdown (51-api-contract §Server shutdown command, 52 §Shutdown).

    Emits `server_shutdown` to all SSE subscribers, returns a clean HTTP
    response, then signals the process to exit.

    Use this instead of Ctrl+C when you want clients to receive the shutdown
    signal — Ctrl+C in `--reload` mode force-kills the worker before lifespan
    shutdown runs, so the emit never reaches SSE subscribers.
    """
    engine = get_engine()
    grace_ms = 500
    reconnect_ms = 2000
    await engine.shutdown(
        reason="manual_shutdown",
        grace_period_ms=grace_ms,
        reconnect_after_ms=reconnect_ms,
        will_restart=False,
    )
    asyncio.create_task(_orchestrate_process_exit(post_response_delay_ms=grace_ms))
    return {
        "accepted": True,
        "ok": True,
        "run_mode": engine.run_mode,
        "grace_period_ms": grace_ms,
        "reconnect_after_ms": reconnect_ms,
        "will_restart": False,
        "command_scope": "world",
    }


# ------------------------------------------------------------------ SSE stream

@app.get("/events")
async def events(request: Request):
    engine = get_engine()
    queue = engine.subscribe()

    async def generator() -> AsyncGenerator[str, None]:
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    envelope = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(envelope)}\n\n"
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            engine.unsubscribe(queue)

    return StreamingResponse(generator(), media_type="text/event-stream")


# ------------------------------------------------------------------ web client (ADR-0009)
# Spec 51 §Web client serving. Read-only file serving beside the API: it reads
# no engine state, so it cannot change simulation outcomes. The routes stay out
# of the OpenAPI schema because they are not part of the API contract.

# Media types of the files a Vite build emits. The platform table is not
# trusted for these: on Windows it is read from the registry, where `.js` is
# often `text/plain`, and a browser refuses a module script of that type.
# Any other suffix is guessed from the platform table.
_WEB_UI_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}

# Shown in place of the UI while the build is absent (ADR-0009 decision 9).
# Self-contained: no script and no external asset. Colors and type are the
# web tokens of spec 62, written out because the stylesheet is in the build.
_WEB_UI_NOT_BUILT_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Payments Mogul: web client not built</title>
<style>
body { background: #0f1419; color: #d7dee6; margin: 16px; line-height: 1.5;
       font-family: "JetBrains Mono", ui-monospace, monospace; }
h1 { font-size: 1rem; }
pre { background: #1a222c; border: 1px solid #3d4a57; padding: 8px 12px; }
</style>
</head>
<body>
<h1>Payments Mogul: the web client is not built</h1>
<p>The simulation server and its API are running. The browser UI has not been built yet.</p>
<p>Build it once, in <code>frontend/</code>, then reload this page:</p>
<pre>cd frontend
npm install
npm run build</pre>
<p>The server does not need a restart.</p>
</body>
</html>
"""


def _is_plain_relative(asset_path: str) -> bool:
    """True when the request path, joined to the build root, cannot replace
    it. Lexical, so it is decided before any filesystem call: on Windows a
    UNC or drive path replaces the root in the join, and resolving it opens
    that path (for a UNC path, a network connection). `..` is not refused
    here; the containment check in `_web_ui_asset` answers it."""
    return (bool(asset_path) and not asset_path.startswith("/")
            and not any(ch in asset_path for ch in "\\:\x00"))


def _read_web_ui_file(path: Path) -> Optional[bytes]:
    """The bytes of one build file, or None when it is not a readable regular
    file. The file is read here and not opened after the handler has
    returned: `npm run build` empties the directory first, and a file that is
    removed between an existence check and a later open would end in HTTP 500.
    Build files are small, so one is read whole."""
    try:
        if not path.is_file():
            return None
        return path.read_bytes()
    except (OSError, ValueError):
        return None


def _web_ui_file_response(path: Path, body: bytes) -> Response:
    suffix = path.suffix.lower()
    media_type = (_WEB_UI_MEDIA_TYPES.get(suffix) or mimetypes.guess_type(path.name)[0]
                  or "application/octet-stream")
    # A page names hashed assets, so it must be revalidated on every load or
    # a rebuild would keep serving the old bundle. `/ui/index.html` is the
    # same file as `GET /`.
    headers = {"Cache-Control": "no-cache"} if suffix == ".html" else None
    return Response(body, media_type=media_type, headers=headers)


def _web_ui_index() -> Response:
    index_path = WEB_UI_DIR / "index.html"
    body = _read_web_ui_file(index_path)
    if body is None:
        return HTMLResponse(_WEB_UI_NOT_BUILT_PAGE, headers={"Cache-Control": "no-cache"})
    return _web_ui_file_response(index_path, body)


def _web_ui_asset(asset_path: str) -> Response:
    body = None
    if _is_plain_relative(asset_path):
        try:
            root = WEB_UI_DIR.resolve()
            target = (root / asset_path).resolve()
            if target.is_relative_to(root):
                body = _read_web_ui_file(target)
        except (OSError, ValueError):
            # A path the filesystem cannot name.
            body = None
    if body is None:
        raise HTTPException(404, "Not found")
    return _web_ui_file_response(target, body)


# Both handlers read the disk in a worker thread, off the event loop the
# simulation runs on.

@app.get("/", include_in_schema=False)
@app.get("/ui", include_in_schema=False)
@app.get("/ui/", include_in_schema=False)
async def web_ui_index():
    """The play URL (ADR-0009 decision 9): the built UI, or the page that
    names the build command."""
    return await asyncio.to_thread(_web_ui_index)


@app.get("/ui/{asset_path:path}", include_in_schema=False)
async def web_ui_asset(asset_path: str):
    """One file of the build. A path that is not plainly relative, or that
    resolves outside the build directory (`..` segments, a symlink), is
    answered like a missing file."""
    return await asyncio.to_thread(_web_ui_asset, asset_path)
