"""REST routes of the World Builder editor (spec 97 §Session API).

The viewer endpoints of spec 74 (`/validate`, `/normalize`, `/analyze`) stay
in `engine.world_builder.service`. These routes are a thin layer over
`session.store`: every rule lives there, so the MCP server and the in-app
assistant, which call the store directly, behave the same.

Refusals are structured: `{ok: false, reason, message, ...}` with a status of
404 (unknown session, preview or draft), 409 (stale preview, export of a
draft with hard errors, unsaved changes on close, nothing to undo) or 422 (a
batch that cannot be applied; `refusal` names the operation and the reason).
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, FastAPI, Request
from fastapi.encoders import jsonable_encoder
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


def _json(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(jsonable_encoder(body), status_code=status)


@router.post("/session/open")
async def open_session(req: Optional[OpenRequest] = None) -> Any:
    req = req or OpenRequest()
    session = store.open(
        yaml_text=req.yaml_text, template=req.template, draft_id=req.draft_id,
        label=req.label, origin="ui")
    return _json(session.state())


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
    return _json(store.get(session_id).preview(req.operations, origin="ui"))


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


def install(app: FastAPI) -> None:
    """Add the editor routes and the structured refusal handler to `app`."""

    @app.exception_handler(EditorError)
    async def _editor_error(_: Request, exc: EditorError) -> JSONResponse:  # noqa: ANN202
        return _json(exc.to_dict(), exc.status)

    app.include_router(router)
