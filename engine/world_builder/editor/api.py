"""REST routes of the World Builder editor (spec 97 §Session API).

The viewer endpoints of spec 74 (`/validate`, `/normalize`, `/analyze`) stay
in `engine.world_builder.service`. These routes are a thin layer over
`session.store`: every rule lives there, so the MCP server and the in-app
assistant, which call the store directly, behave the same.

Refusals are structured: `{ok: false, reason, message, ...}` with a status of
404 (unknown session, preview or draft), 409 (stale preview, export of a
draft with hard errors, unsaved changes on close, nothing to undo) or 422 (a
batch that cannot be applied; `refusal` names the operation and the reason).

Every body goes through `json_safe`, so a draft that holds a value JSON cannot
carry (a YAML `.nan` or `.inf`, a `!!binary` value, a date key, a very deep
nesting, an integer too long to be written as text) is still answered: the
value is shown as text in `parsed`, in the analysis and in the diff, while
`yaml_text` stays the true text of the draft. A request body whose shape a
route does not take is answered `422 {ok: false, reason: "invalid_request"}`
with the errors FastAPI found, shown the same way. A failure nothing here
foresaw is answered `500 {ok: false, reason: "internal_error"}`, never as a
bare text body.
"""

from __future__ import annotations

import base64
import datetime
import math
from typing import Any, Optional

from fastapi import APIRouter, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import inspect as inspect_mod
from engine.world_builder.editor import summary as summary_mod
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.editor.session import store
from engine.world_builder.editor.templates import TEMPLATE_NAMES

router = APIRouter()


class OpenRequest(BaseModel):
    yaml_text: Optional[str] = None
    template: Optional[str] = None
    draft_id: Optional[str] = None
    label: Optional[str] = None


class PreviewRequest(BaseModel):
    operations: list[dict[str, Any]]


class ApplyRequest(BaseModel):
    preview_id: str


class SaveRequest(BaseModel):
    label: Optional[str] = None
    include_history: bool = True


class CloseRequest(BaseModel):
    on_dirty: Optional[str] = None
    label: Optional[str] = None


class ConfirmTokenRequest(BaseModel):
    preview_id: str


#: Nesting below this depth is shown as a note instead of its content, so a
#: document far deeper than any world is still answered.
MAX_JSON_DEPTH = 100
_TOO_DEEP = f"<nested more than {MAX_JSON_DEPTH} levels deep; see the YAML text>"


def _float_text(value: float) -> str:
    """A non-finite float, written the way YAML writes it."""
    if math.isnan(value):
        return ".nan"
    return ".inf" if value > 0 else "-.inf"


def _int_safe(value: int) -> Any:
    """An integer, or a short text for one too long to be written as digits.

    Python refuses to convert an integer of more than a few thousand digits to
    text (4300 unless the interpreter is told otherwise), so JSON could not
    carry it. A YAML document can hold one all the same: a long `0x...`
    scalar. Such a value is shown by its sign, its size and its first and
    last hex digits (`inspect.int_text`).
    """
    if value.bit_length() <= 2000:  # under 640 digits, the lowest limit there is
        return value
    try:
        str(value)
    except ValueError:
        return inspect_mod.int_text(value)
    return value


def _sort_text(value: Any) -> str:
    """What the members of a set are ordered by: their `repr`, or that of
    their shown form when Python cannot write the member itself."""
    try:
        return repr(value)
    except ValueError:  # an integer too long to be written as digits
        return repr(json_safe(value))


def _key_text(key: Any) -> str:
    """A mapping key as JSON carries it: text."""
    if key is None:
        return "null"
    if isinstance(key, bool):
        return "true" if key else "false"
    if isinstance(key, float) and not math.isfinite(key):
        return _float_text(key)
    safe = json_safe(key)
    return safe if isinstance(safe, str) else str(safe)


def json_safe(value: Any, _depth: int = 0) -> Any:
    """`value` as something JSON can carry, for display.

    YAML holds more than JSON does. A non-finite float becomes `".nan"`,
    `".inf"` or `"-.inf"`; bytes become `"!!binary <base64>"`; a date becomes
    its ISO text; a set becomes a list; a string that is not Unicode text has
    its lone surrogates escaped; an integer too long to be written as digits
    becomes a text that gives its sign, its size and its first and last hex
    digits; a non-string key becomes text, and a key whose text another key
    of the mapping already has is numbered (`1`, `1 (2)`), so no entry is
    lost. Everything else is unchanged. It never raises on a value a parsed YAML document or a
    session body can hold.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return _int_safe(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else _float_text(value)
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return value.encode("utf-8", "backslashreplace").decode("utf-8")
        return value
    if isinstance(value, (bytes, bytearray)):
        return "!!binary " + base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if _depth >= MAX_JSON_DEPTH:
        return _TOO_DEEP
    if isinstance(value, dict):
        shown: dict[str, Any] = {}
        for k, v in value.items():
            text = k if isinstance(k, str) and k.isascii() else _key_text(k)
            name, count = text, 1
            while name in shown:  # two keys that read the same stay two entries
                count += 1
                name = f"{text} ({count})"
            shown[name] = json_safe(v, _depth + 1)
        return shown
    if isinstance(value, (list, tuple)):
        return [json_safe(v, _depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return [json_safe(v, _depth + 1) for v in sorted(value, key=_sort_text)]
    try:  # a dataclass, a model, an enum: FastAPI's own encoding, then checked again
        encoded = jsonable_encoder(value)
    except Exception:  # noqa: BLE001
        return repr(value)
    if type(encoded) is type(value):
        return repr(value)
    return json_safe(encoded, _depth + 1)


def _json(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(json_safe(body), status_code=status)


@router.post("/session/open")
async def open_session(req: Optional[OpenRequest] = None) -> Any:
    req = req or OpenRequest()
    before = store.current_ui_session()
    session = store.open(
        yaml_text=req.yaml_text, template=req.template, draft_id=req.draft_id,
        label=req.label, origin="ui")
    try:
        return _json(session.state())
    except Exception:
        # The caller never learns the session id, so no half-opened session
        # stays behind as the current draft of the UI: the draft that was
        # current before this call is current again.
        store.withdraw(session.session_id, ui_session_before=before)
        raise


@router.get("/session/current")
async def current_session() -> Any:
    """The draft the editor UI of this process has open, if any."""
    session = store.current_ui_session()
    if session is None:
        return _json({"ok": True, "session_id": None})
    return _json(session.state())


@router.get("/session/{session_id}")
async def get_session(session_id: str) -> Any:
    return _json(store.get(session_id).state())


@router.post("/session/{session_id}/preview")
async def preview(session_id: str, req: PreviewRequest) -> Any:
    session = store.get(session_id)
    body = session.preview(req.operations, origin="ui")
    try:
        return _json(body)
    except Exception:
        # A preview the caller never received must not stay pending: it could
        # be listed and applied without anyone having seen it.
        session.previews.pop(body["preview_id"], None)
        raise


@router.get("/session/{session_id}/preview/{preview_id}")
async def get_preview(session_id: str, preview_id: str) -> Any:
    """A pending preview, for example one the assistant or an MCP host proposed."""
    return _json(store.get(session_id).get_preview(preview_id).body)


@router.post("/session/{session_id}/apply")
async def apply(session_id: str, req: ApplyRequest) -> Any:
    return _json(store.get(session_id).apply(req.preview_id))


@router.post("/session/{session_id}/confirm-token")
async def confirm_token(session_id: str, req: ConfirmTokenRequest) -> Any:
    """The user's confirmation of one preview, issued by the editor UI, which
    an MCP host passes to `apply_preview` in place of `confirm: true`."""
    token = store.get(session_id).issue_confirm_token(req.preview_id)
    return _json({"ok": True, "session_id": session_id, "preview_id": req.preview_id,
                  "confirm_token": token})


@router.post("/session/{session_id}/undo")
async def undo(session_id: str) -> Any:
    return _json(store.get(session_id).undo_last())


@router.post("/session/{session_id}/redo")
async def redo(session_id: str) -> Any:
    return _json(store.get(session_id).redo_last())


@router.get("/session/{session_id}/operations")
async def operations(session_id: str) -> Any:
    return _json(store.operations(session_id))


@router.get("/operations")
async def blank_operations() -> Any:
    """The catalog when no session is open."""
    return _json(store.operations(None))


@router.post("/session/{session_id}/save")
async def save(session_id: str, req: Optional[SaveRequest] = None) -> Any:
    req = req or SaveRequest()
    return _json(store.get(session_id).save(label=req.label, include_history=req.include_history))


@router.get("/drafts")
async def drafts() -> Any:
    return _json({"ok": True, "drafts": drafts_store.list_drafts(),
                  "directory": str(drafts_store.drafts_dir())})


@router.get("/templates")
async def templates() -> Any:
    return _json({"ok": True, "templates": list(TEMPLATE_NAMES)})


@router.post("/session/{session_id}/export")
async def export(session_id: str) -> Any:
    return _json(store.get(session_id).export())


@router.post("/session/{session_id}/close")
async def close(session_id: str, req: Optional[CloseRequest] = None) -> Any:
    req = req or CloseRequest()
    return _json(store.close(session_id, on_dirty=req.on_dirty, label=req.label))


@router.get("/session/{session_id}/summary")
async def summary(session_id: str) -> Any:
    return _json(summary_mod.world_summary(store.get(session_id)))


@router.get("/session/{session_id}/entity")
async def entity(session_id: str, kind: str, id: str, profile_id: Optional[str] = None) -> Any:
    return _json(summary_mod.get_entity(store.get(session_id), kind, id, profile_id))


@router.get("/session/{session_id}/inspect")
async def inspect(
    session_id: str,
    node_id: Optional[str] = None,
    edge_source: Optional[str] = None,
    edge_target: Optional[str] = None,
    edge_kind: Optional[str] = None,
) -> Any:
    """The labeled fields of a selected node (`node_id`) or of a selected edge
    (`edge_source`, `edge_target` and `edge_kind` together)."""
    session = store.get(session_id)
    edge = (edge_source, edge_target, edge_kind)
    if node_id is not None and all(part is None for part in edge):
        return _json(inspect_mod.inspect_node(session, node_id))
    if node_id is None and all(part is not None for part in edge):
        return _json(inspect_mod.inspect_edge(session, edge_source, edge_target, edge_kind))
    raise EditorError(
        400, "invalid_request",
        "give node_id, or edge_source, edge_target and edge_kind together",
        session_id=session_id)


@router.get("/session/{session_id}/diagnostic/{code}")
async def explain(session_id: str, code: str) -> Any:
    return _json(summary_mod.explain_diagnostic(store.get(session_id), code))


def _invalid_request_message(errors: Any) -> str:
    """What is wrong with a request, in one line: where and why, per error."""
    parts: list[str] = []
    for error in errors if isinstance(errors, list) else []:
        if not isinstance(error, dict):
            continue
        loc = error.get("loc")
        where = ".".join(str(part) for part in loc) if isinstance(loc, list) else ""
        why = str(error.get("msg") or error.get("type") or "not accepted")
        parts.append(f"{where}: {why}" if where else why)
    listed = "; ".join(parts[:5]) + (f"; and {len(parts) - 5} more" if len(parts) > 5 else "")
    return "the request is not one this route takes" + (f" ({listed})" if listed else "")


def install(app: FastAPI) -> None:
    """Add the editor routes and the structured refusal handlers to `app`."""

    @app.exception_handler(EditorError)
    async def _editor_error(_: Request, exc: EditorError) -> JSONResponse:  # noqa: ANN202
        return _json(exc.to_dict(), exc.status)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:  # noqa: ANN202
        """A body, a query or a path value whose shape the route does not
        take. FastAPI's own answer repeats the input it refused, and cannot be
        written when that input is a NaN or an integer of thousands of digits;
        this one always can."""
        errors = json_safe(exc.errors())
        return _json({"ok": False, "reason": "invalid_request",
                      "message": _invalid_request_message(errors), "errors": errors}, 422)

    @app.exception_handler(Exception)
    async def _internal_error(_: Request, exc: Exception) -> JSONResponse:  # noqa: ANN202
        """A failure no route foresaw: a structured envelope (spec 74 §UX
        failure behavior). The server logs the exception itself."""
        return JSONResponse(
            {"ok": False, "reason": "internal_error",
             "message": f"World Builder failed on this request ({type(exc).__name__}); "
                        "the server log has the details"},
            status_code=500)

    app.include_router(router)
