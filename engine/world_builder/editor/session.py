"""Editor sessions (spec 97 §Document model, §Session API).

One draft per session: the current YAML text, the parsed object when the text
parses, the latest validation report and the latest analysis graph. An
operation batch is applied to a copy (`preview`); `apply` makes a previewed
batch the document; `undo` / `redo` walk the applied batches; `save` writes a
local draft, valid or not; `export` is refused while a hard error remains.

Validation is the loader's, through `validate_yaml_string`: the same path as
`POST /validate`. Nothing here decides that a world is valid.

`SessionStore` is the one façade the REST routes, the MCP server and the
in-app assistant call, so all three see the same sessions and the same rules.
"""

from __future__ import annotations

import copy
import secrets
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import yaml

from engine.world_builder.analyze import analyze_yaml_string
from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import registry
from engine.world_builder.editor.diff import diff_documents, diff_graphs
from engine.world_builder.editor.document import dump_yaml, parse_yaml
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.templates import TEMPLATE_NAMES, template_yaml
from engine.world_builder.normalize import normalize_yaml_string
from engine.world_builder.validation import validate_yaml_string

#: Previews a session keeps before the oldest is dropped.
MAX_PENDING_PREVIEWS = 16
#: Applied batches a session can undo.
MAX_UNDO_DEPTH = 200

EMPTY_DOCUMENT_TEXT = "{}\n"


def _evaluate(yaml_text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validation and analysis of a draft text, as plain dicts."""
    return validate_yaml_string(yaml_text).to_dict(), analyze_yaml_string(yaml_text).to_dict()


def _parse(yaml_text: str) -> Optional[dict[str, Any]]:
    try:
        parsed = parse_yaml(yaml_text)
    except yaml.YAMLError:
        return None
    return parsed if isinstance(parsed, dict) else None


@dataclass
class Preview:
    preview_id: str
    base_revision: int
    origin: str
    operations: list[dict[str, Any]]
    doc: dict[str, Any]
    yaml_text: str
    validation: dict[str, Any]
    analysis: dict[str, Any]
    body: dict[str, Any]
    confirm_token: Optional[str] = None

    def listing(self) -> dict[str, Any]:
        return {
            "preview_id": self.preview_id,
            "origin": self.origin,
            "base_revision": self.base_revision,
            "operations": [op.get("op") for op in self.operations],
            "valid": bool(self.validation.get("valid")),
        }


@dataclass
class EditorSession:
    session_id: str
    yaml_text: str
    doc: Optional[dict[str, Any]]
    validation: dict[str, Any]
    analysis: dict[str, Any]
    label: str = "untitled"
    origin: str = "api"
    source: dict[str, Any] = field(default_factory=dict)
    revision: int = 0
    #: The text last saved as a draft, exported, or opened. The draft is
    #: dirty while its text differs from it.
    saved_text: Optional[str] = None
    draft_id: Optional[str] = None
    undo: list[dict[str, Any]] = field(default_factory=list)
    redo: list[dict[str, Any]] = field(default_factory=list)
    previews: dict[str, Preview] = field(default_factory=dict)
    #: The in-app assistant connection of this session, when one is open.
    #: Owned by `engine.world_builder.assistant`; it holds the user's key in
    #: process memory only and is dropped with the session.
    assistant: Any = None
    _applied_previews: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ state

    @property
    def dirty(self) -> bool:
        """Changes that are neither saved as a draft nor exported."""
        return self.saved_text != self.yaml_text

    @property
    def valid(self) -> bool:
        return bool(self.validation.get("valid"))

    def _set_document(self, yaml_text: str, doc: Optional[dict[str, Any]],
                      validation: Optional[dict[str, Any]] = None,
                      analysis: Optional[dict[str, Any]] = None) -> None:
        self.yaml_text = yaml_text
        self.doc = doc
        if validation is None or analysis is None:
            validation, analysis = _evaluate(yaml_text)
        self.validation = validation
        self.analysis = analysis

    def state(self) -> dict[str, Any]:
        """`GET /session/{id}`: document, validation, analysis, undo depth, dirty flag."""
        assistant = self.assistant.status() if self.assistant is not None else {"connected": False}
        return {
            "ok": True,
            "session_id": self.session_id,
            "label": self.label,
            "origin": self.origin,
            "source": dict(self.source),
            "draft_id": self.draft_id,
            "revision": self.revision,
            "dirty": self.dirty,
            "valid": self.valid,
            "exportable": self.valid,
            "undo_depth": len(self.undo),
            "redo_depth": len(self.redo),
            "undo_label": self.undo[-1]["label"] if self.undo else None,
            "redo_label": self.redo[-1]["label"] if self.redo else None,
            "document": {
                "yaml_text": self.yaml_text,
                "parses": self.doc is not None,
                "parsed": self.doc,
            },
            "validation": self.validation,
            "analysis": self.analysis,
            "pending_previews": [p.listing() for p in self.previews.values()],
            "assistant": assistant,
        }

    # ---------------------------------------------------------------- preview

    def preview(self, operations: Any, *, origin: str = "api") -> dict[str, Any]:
        """Apply a batch to a copy. The session document is unchanged."""
        if self.doc is None:
            raise EditorError(
                409, "document_unparsed",
                "the draft text does not parse as a YAML mapping, so no operation can be "
                "applied to it; open the corrected text as a new session",
                session_id=self.session_id)
        try:
            ctx = registry.run_batch(self.doc, operations)
        except OperationError as exc:
            raise EditorError(
                422, "operation_refused", exc.message,
                session_id=self.session_id, refusal=exc.to_dict())
        text = dump_yaml(ctx.doc)
        validation, analysis = _evaluate(text)
        preview_id = "prev_" + uuid.uuid4().hex[:12]
        body = {
            "ok": True,
            "session_id": self.session_id,
            "preview_id": preview_id,
            "base_revision": self.revision,
            "origin": origin,
            "operations": copy.deepcopy(operations),
            "expanded_operations": ctx.expanded,
            "money_facts": ctx.money_facts,
            "notes": ctx.notes,
            "removed": ctx.removed,
            "rebound": ctx.rebound,
            "document": {"yaml_text": text, "parses": True, "parsed": ctx.doc},
            "valid": bool(validation.get("valid")),
            "validation": validation,
            "analysis": analysis,
            "diff": diff_documents(self.doc, ctx.doc),
            "graph_diff": diff_graphs(self.analysis, analysis),
        }
        self.previews[preview_id] = Preview(
            preview_id=preview_id, base_revision=self.revision, origin=origin,
            operations=copy.deepcopy(operations), doc=ctx.doc, yaml_text=text,
            validation=validation, analysis=analysis, body=body)
        while len(self.previews) > MAX_PENDING_PREVIEWS:
            self.previews.pop(next(iter(self.previews)))
        return body

    def get_preview(self, preview_id: str) -> Preview:
        preview = self.previews.get(preview_id)
        if preview is None:
            if preview_id in self._applied_previews:
                raise EditorError(
                    409, "stale_preview",
                    f"preview '{preview_id}' was already applied; preview again",
                    session_id=self.session_id)
            raise EditorError(
                404, "preview_not_found",
                f"no pending preview '{preview_id}' in this session",
                session_id=self.session_id)
        return preview

    def issue_confirm_token(self, preview_id: str) -> str:
        """The editor UI's confirmation of one preview, for a caller that may
        not apply on its own word (spec 101: accepted in place of `confirm: true`)."""
        preview = self.get_preview(preview_id)
        if preview.base_revision != self.revision:
            raise EditorError(409, "stale_preview", "the preview is stale", session_id=self.session_id)
        preview.confirm_token = secrets.token_urlsafe(16)
        return preview.confirm_token

    # ------------------------------------------------------------------ apply

    def apply(self, preview_id: str) -> dict[str, Any]:
        """Make a previewed batch the document. Rejects a stale preview."""
        preview = self.get_preview(preview_id)
        if preview.base_revision != self.revision:
            self.previews.pop(preview_id, None)
            raise EditorError(
                409, "stale_preview",
                f"preview '{preview_id}' was made on revision {preview.base_revision}; the "
                f"draft is now at revision {self.revision}. Preview again.",
                session_id=self.session_id)
        label = ", ".join(str(op.get("op")) for op in preview.operations[:3])
        if len(preview.operations) > 3:
            label += f" (+{len(preview.operations) - 3} more)"
        self.undo.append({
            "yaml_text": self.yaml_text, "label": label,
            "operations": copy.deepcopy(preview.operations),
        })
        del self.undo[:-MAX_UNDO_DEPTH]
        self.redo.clear()
        self._set_document(preview.yaml_text, preview.doc, preview.validation, preview.analysis)
        self.revision += 1
        # Every other pending preview is now stale; it stays listed until it is
        # applied (and refused as stale) or pushed out by newer previews.
        self.previews.pop(preview_id, None)
        self._applied_previews.append(preview_id)
        del self._applied_previews[:-64]
        state = self.state()
        state["applied_preview_id"] = preview_id
        state["applied_operations"] = copy.deepcopy(preview.operations)
        return state

    def undo_last(self) -> dict[str, Any]:
        if not self.undo:
            raise EditorError(409, "nothing_to_undo", "there is no applied batch to undo",
                              session_id=self.session_id)
        entry = self.undo.pop()
        self.redo.append({"yaml_text": self.yaml_text, "label": entry["label"],
                          "operations": entry.get("operations", [])})
        self._restore(entry["yaml_text"])
        return self.state()

    def redo_last(self) -> dict[str, Any]:
        if not self.redo:
            raise EditorError(409, "nothing_to_redo", "there is no undone batch to redo",
                              session_id=self.session_id)
        entry = self.redo.pop()
        self.undo.append({"yaml_text": self.yaml_text, "label": entry["label"],
                          "operations": entry.get("operations", [])})
        self._restore(entry["yaml_text"])
        return self.state()

    def _restore(self, yaml_text: str) -> None:
        self._set_document(yaml_text, _parse(yaml_text))
        self.revision += 1

    # ------------------------------------------------------------ save/export

    def save(self, *, label: Optional[str] = None, include_history: bool = True,
             autosave: bool = False) -> dict[str, Any]:
        """Write the current draft, valid or not, to the local drafts directory."""
        if label:
            self.label = label
        entry = drafts_store.write_draft(
            draft_id=None if autosave else self.draft_id,
            label=self.label,
            yaml_text=self.yaml_text,
            valid=self.valid,
            error_codes=[e.get("code") for e in self.validation.get("errors", [])],
            undo=copy.deepcopy(self.undo) if include_history else None,
            redo=copy.deepcopy(self.redo) if include_history else None,
            autosave=autosave,
        )
        if not autosave:
            self.draft_id = entry["draft_id"]
            self.saved_text = self.yaml_text
        return {"ok": True, "session_id": self.session_id, "dirty": self.dirty, **entry}

    def export(self) -> dict[str, Any]:
        """Normalized YAML, refused while validation has any hard error."""
        validation = validate_yaml_string(self.yaml_text).to_dict()
        if not validation.get("valid"):
            raise EditorError(
                409, "export_refused",
                "the draft has hard errors; it can be edited and saved, and it cannot be "
                "exported until the loader accepts it",
                session_id=self.session_id, errors=validation.get("errors", []))
        report = normalize_yaml_string(self.yaml_text)
        if not report.valid or report.normalized_yaml is None or report.revalidates is False:
            raise EditorError(
                409, "export_refused", "the normalized document does not load",
                session_id=self.session_id, errors=[d.to_dict() for d in report.errors])
        self.saved_text = self.yaml_text
        return {
            "ok": True,
            "session_id": self.session_id,
            "exported": True,
            "normalized_yaml": report.normalized_yaml,
            "warnings": [d.to_dict() for d in report.warnings],
            "dirty": self.dirty,
        }


class SessionStore:
    """Every open session of this process."""

    def __init__(self) -> None:
        self._sessions: dict[str, EditorSession] = {}
        self._lock = threading.RLock()
        #: The session the editor UI opened last; an MCP server started from
        #: the same process attaches to it (spec 101 §Session).
        self.ui_session_id: Optional[str] = None

    # ------------------------------------------------------------------- open

    def open(
        self,
        *,
        yaml_text: Optional[str] = None,
        template: Optional[str] = None,
        draft_id: Optional[str] = None,
        label: Optional[str] = None,
        origin: str = "api",
    ) -> EditorSession:
        """Open a draft from YAML text, a named template, a saved draft, or empty."""
        given = [k for k, v in (("yaml_text", yaml_text), ("template", template),
                                ("draft_id", draft_id)) if v is not None]
        if len(given) > 1:
            raise EditorError(400, "ambiguous_source",
                              f"give one of yaml_text, template, draft_id; got {given}")
        undo: list[dict[str, Any]] = []
        redo: list[dict[str, Any]] = []
        if draft_id is not None:
            record = drafts_store.read_draft(draft_id)
            text = record["yaml_text"]
            source = {"kind": "draft", "draft_id": draft_id}
            label = label or record.get("label") or draft_id
            undo = [e for e in record.get("undo") or [] if isinstance(e, dict) and "yaml_text" in e]
            redo = [e for e in record.get("redo") or [] if isinstance(e, dict) and "yaml_text" in e]
        elif template is not None:
            text = template_yaml(template)
            source = {"kind": "template", "template": template}
            label = label or template
        elif yaml_text is not None:
            text = yaml_text
            source = {"kind": "yaml"}
        else:
            text = EMPTY_DOCUMENT_TEXT
            source = {"kind": "empty"}
        validation, analysis = _evaluate(text)
        session = EditorSession(
            session_id="sess_" + uuid.uuid4().hex[:12],
            yaml_text=text, doc=_parse(text), validation=validation, analysis=analysis,
            label=label or "untitled", origin=origin, source=source,
            saved_text=text,
            draft_id=draft_id,
            undo=undo, redo=redo,
        )
        with self._lock:
            self._sessions[session.session_id] = session
            if origin == "ui":
                self.ui_session_id = session.session_id
        return session

    def get(self, session_id: str) -> EditorSession:
        with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise EditorError(404, "session_not_found", f"no open session '{session_id}'",
                              session_id=session_id)
        return session

    def current_ui_session(self) -> Optional[EditorSession]:
        with self._lock:
            if self.ui_session_id is None:
                return None
            return self._sessions.get(self.ui_session_id)

    def sessions(self) -> list[EditorSession]:
        with self._lock:
            return list(self._sessions.values())

    # ------------------------------------------------------------------ close

    def close(self, session_id: str, *, on_dirty: Optional[str] = None,
              label: Optional[str] = None) -> dict[str, Any]:
        """Close a session. A dirty session asks: save, discard, or cancel."""
        session = self.get(session_id)
        if session.dirty:
            if on_dirty in (None, "ask"):
                raise EditorError(
                    409, "unsaved_changes",
                    "the draft has unsaved changes: save it, discard it, or cancel",
                    session_id=session_id, dirty=True, choices=["save", "discard", "cancel"])
            if on_dirty == "cancel":
                return {"ok": True, "session_id": session_id, "closed": False, "dirty": True}
            if on_dirty == "save":
                saved = session.save(label=label)
                self._drop(session)
                return {"ok": True, "session_id": session_id, "closed": True, "saved": saved}
            if on_dirty != "discard":
                raise EditorError(400, "invalid_choice",
                                  "on_dirty is one of save, discard, cancel",
                                  choices=["save", "discard", "cancel"])
        self._drop(session)
        return {"ok": True, "session_id": session_id, "closed": True, "saved": None}

    def _drop(self, session: EditorSession) -> None:
        # Dropping the session drops the assistant connection and its key.
        if session.assistant is not None:
            try:
                session.assistant.disconnect()
            finally:
                session.assistant = None
        with self._lock:
            self._sessions.pop(session.session_id, None)
            if self.ui_session_id == session.session_id:
                self.ui_session_id = None

    def autosave_dirty(self) -> list[dict[str, Any]]:
        """Process shutdown: nothing can ask the author, so every dirty draft
        is written as an autosave draft instead of being discarded (ADR-0012
        decision 20). Reopen lists it."""
        saved: list[dict[str, Any]] = []
        for session in self.sessions():
            if session.dirty:
                saved.append(session.save(label=f"{session.label} (autosave)", autosave=True))
        return saved

    # ---------------------------------------------------------------- catalog

    def operations(self, session_id: Optional[str] = None) -> dict[str, Any]:
        """The operation catalog, with helpers (suggested unused ids). A
        suggestion is never applied until a preview names it."""
        doc: dict[str, Any] = {}
        if session_id is not None:
            doc = self.get(session_id).doc or {}
        entries = registry.catalog()
        return {
            "ok": True,
            "session_id": session_id,
            "operations": [e for e in entries if not e["kit"]],
            "kits": [e for e in entries if e["kit"]],
            "groups": list(registry.GROUPS),
            "helpers": {
                "suggested_ids": suggested_ids(doc),
                "templates": list(TEMPLATE_NAMES),
                "on_reference": ["refuse", "rebind", "remove_dependents", "cascade"],
            },
        }


def suggested_ids(doc: dict[str, Any]) -> dict[str, str]:
    """One unused id per entity kind, by plain numbering."""
    from engine.world_builder.editor import document as d

    def first_free(prefix: str, taken: set[str]) -> str:
        n = 1
        while f"{prefix}_{n}" in taken:
            n += 1
        return f"{prefix}_{n}"

    vendor_ids = {str(v.get("vendor_id")) for v in d.vendors(doc) if isinstance(v, dict)}
    product_ids = {str(p.get("product_id")) for _, p in d.iter_products(doc)}
    pop_ids = {str(p.get("pop_id")) for p in d.pops(doc) if isinstance(p, dict)}
    profile_ids = {str(p.get("pipeline_profile_id")) for p in d.profiles(doc) if isinstance(p, dict)}
    return {
        "vendor_id": first_free("vendor", vendor_ids),
        "product_id": first_free("prod", product_ids),
        "pop_id": first_free("pop", pop_ids),
        "pipeline_profile_id": first_free("profile", profile_ids),
    }


#: The process-wide store. The REST service, the MCP server and the assistant
#: all use this one, so a draft opened in the UI is the draft they see.
store = SessionStore()
