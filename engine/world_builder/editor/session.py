"""Editor sessions (spec 97 §Document model, §Session API).

One draft per session: the current YAML text, the parsed object when the text
parses, the latest validation report and the latest analysis graph. An
operation batch is applied to a copy (`preview`); `apply` makes a previewed
batch the document; `undo` / `redo` walk the applied batches; `save` writes a
local draft, valid or not; `export` is refused while a hard error remains.

Validation is the loader's, through `validate_yaml_string`: the same path as
`POST /validate`. Nothing here decides that a world is valid.

`exportable` is the editor's own flag: what `export` would answer, decided
once each time the document is set (`_export_check`). A draft the loader
accepts and the normalizer cannot write (it holds an integer too long to be
written as digits, say) is valid and not exportable; `export_blockers` and the
`errors` of the refusal name the value.

`SessionStore` is the one façade the REST routes, the MCP server and the
in-app assistant call, so all three see the same sessions and the same rules.
"""

from __future__ import annotations

import copy
import logging
import secrets
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import yaml

from engine.world_builder.analyze import AnalysisReport, analyze_yaml_string
from engine.world_builder.editor import catalog_refs
from engine.world_builder.editor import companion_fixes
from engine.world_builder.editor import diagnostic_targets
from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import registry
from engine.world_builder.editor import routes
from engine.world_builder.editor.diff import diff_documents, diff_graphs
from engine.world_builder.editor.document import dump_yaml, parse_yaml
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.templates import TEMPLATE_NAMES, template_yaml
from engine.world_builder.normalize import normalize_yaml_string
from engine.world_builder.validation import Diagnostic, ValidationReport, validate_yaml_string

logger = logging.getLogger(__name__)

#: Previews a session keeps before the oldest is dropped.
MAX_PENDING_PREVIEWS = 16
#: Applied batches a session can undo.
MAX_UNDO_DEPTH = 200

EMPTY_DOCUMENT_TEXT = "{}\n"


_UNPARSED = object()


def _evaluate(yaml_text: str, doc: Any = _UNPARSED) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validation and analysis of a draft text, as plain dicts.

    It always answers (spec 97 §Document model: a draft that fails hard
    validation stays open, and the graph shows the parseable structure). The
    validation is the loader's. When the viewer's analysis cannot read a
    structurally wrong document, the analysis is an empty graph that carries
    the validation diagnostics and says so in `analysis_error`.

    `doc` is the parsed draft when the caller already holds it. The
    diagnostics that name a location by index get their graph and form
    targets from it (`diagnostic_targets.enrich`).
    """
    validation = _validation(yaml_text)
    try:
        analysis = analyze_yaml_string(yaml_text).to_dict()
    except Exception as exc:  # noqa: BLE001
        analysis = AnalysisReport(valid=bool(validation.get("valid"))).to_dict()
        analysis["errors"] = copy.deepcopy(validation.get("errors") or [])
        analysis["warnings"] = copy.deepcopy(validation.get("warnings") or [])
        if _yaml_refusal(yaml_text) is None:
            _log_failure("analysis", exc)
            analysis["analysis_error"] = (
                f"The graph could not be built for this document ({type(exc).__name__}: {exc}). "
                "Its structure is not one the analysis can read; the validation diagnostics "
                "say what is wrong. The draft is open and its text can be corrected."
            )
    if doc is _UNPARSED:
        doc = _parse(yaml_text)
    diagnostic_targets.enrich(validation, analysis, doc)
    return validation, analysis


def _validation(yaml_text: str) -> dict[str, Any]:
    """The loader's validation of a draft text, as a plain dict. It always
    answers: a text the loader cannot even be asked about is reported as a
    hard error, never raised."""
    try:
        return validate_yaml_string(yaml_text).to_dict()
    except Exception as exc:  # noqa: BLE001 - the draft opens whatever happens here
        refusal = _yaml_refusal(yaml_text)
        if refusal is None:
            _log_failure("validation", exc)
        # A text the YAML constructor refuses is a text that does not parse.
        # Anything else has no stable code of its own (as a schema error
        # without one, in `validate_yaml_string`).
        return ValidationReport(valid=False, errors=[Diagnostic(
            code="E_YAML_PARSE" if refusal is not None else "E_CONFIG_INVALID",
            message=refusal if refusal is not None else (
                f"The document could not be validated ({type(exc).__name__}: {exc})."),
        )]).to_dict()


def _yaml_refusal(yaml_text: str) -> Optional[str]:
    """Why the YAML constructor refuses the text with something other than a
    `yaml.YAMLError` (an integer too long to convert, say), else None."""
    try:
        parse_yaml(yaml_text)
    except yaml.YAMLError:
        return None
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"
    return None


def _log_failure(what: str, exc: Exception) -> None:
    logger.warning("%s failed on a draft (%s: %s); the draft stays open", what,
                   type(exc).__name__, exc)
    logger.debug("%s failure", what, exc_info=exc)


def _parse(yaml_text: str) -> Optional[dict[str, Any]]:
    """The parsed draft, or None when the text has no parsed mapping."""
    try:
        parsed = parse_yaml(yaml_text)
    except Exception:  # noqa: BLE001 - yaml.YAMLError, or the constructor's own ValueError
        return None
    return parsed if isinstance(parsed, dict) else None


def _require_text(name: str, value: Optional[str]) -> None:
    """A label or a document text must be Unicode text: a lone surrogate
    cannot be written to a draft file or returned in a response."""
    if value is None:
        return
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        around = value[max(0, exc.start - 20):exc.start + 20]
        raise EditorError(
            400, "invalid_text",
            f"{name} is not valid Unicode text: it holds a lone surrogate at character "
            f"{exc.start} ({around!a})")


#: Codes of the editor's own export diagnostics. They are no validation
#: codes: the loader accepts the draft, and it is the export that cannot be
#: written.
EXPORT_VALUE_UNWRITABLE = "EXPORT_VALUE_UNWRITABLE"
EXPORT_NOT_NORMALIZED = "EXPORT_NOT_NORMALIZED"
#: Unwritable values named in one refusal.
MAX_EXPORT_BLOCKERS = 20


@dataclass
class ExportCheck:
    """What `export` answers for one draft text: the normalized YAML, or why
    there is none. `errors` is the list the refusal carries."""
    normalized_yaml: Optional[str] = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def exportable(self) -> bool:
        return self.normalized_yaml is not None


def _unwritable(value: Any) -> bool:
    """Whether the value is an integer YAML cannot write back: Python refuses
    to turn it into digits."""
    if isinstance(value, bool) or not isinstance(value, int) or value.bit_length() <= 2000:
        return False
    try:
        str(value)
    except ValueError:
        return True
    return False


def _unwritable_values(doc: Any) -> list[dict[str, Any]]:
    """One diagnostic per value of the draft that cannot be written as YAML,
    with its location as an index path (`world.pops.0.pop_count`)."""
    found: list[dict[str, Any]] = []

    def note(path: str, value: int, what: str) -> None:
        found.append(Diagnostic(
            code=EXPORT_VALUE_UNWRITABLE,
            message=(f"{path or 'the document'} {what} an integer of {value.bit_length()} bits, too long "
                     "to be written as YAML digits; replace it with a number that can be written, and "
                     "the draft can be exported"),
            path=path or None).to_dict())

    def token(key: Any) -> str:
        try:
            return str(key)
        except ValueError:      # a key that holds such an integer itself
            return "?"

    pending: list[tuple[str, Any]] = [("", doc)]
    while pending and len(found) < MAX_EXPORT_BLOCKERS:
        path, node = pending.pop()
        children: list[tuple[str, Any]] = []
        if isinstance(node, dict):
            for key, child in node.items():
                if _unwritable(key):
                    note(path, key, "has as a mapping key")
                    continue
                children.append((f"{path}.{token(key)}" if path else token(key), child))
        elif isinstance(node, (list, tuple)):
            children = [(f"{path}.{index}" if path else str(index), child) for index, child in enumerate(node)]
        elif isinstance(node, (set, frozenset)):
            for member in node:
                if _unwritable(member):
                    note(path, member, "has as a set member")
        elif _unwritable(node):
            note(path, node, "holds")
        pending.extend(reversed(children))       # document order
    return found


def _export_check(yaml_text: str, validation: dict[str, Any], doc: Any = _UNPARSED,
                  analysis: Optional[dict[str, Any]] = None) -> ExportCheck:
    """Whether the draft text can be exported, and the normalized YAML when it
    can. `export` and the `exportable` flag of the session both read this, so
    one never says what the other denies.

    A text with a hard error is refused with the loader's errors. A text the
    loader accepts and the normalizer cannot write is refused with the
    editor's own entries, which name each value that cannot be written. They
    are no validation errors: the draft stays valid.
    """
    if not validation.get("valid"):
        return ExportCheck(
            message="the draft has hard errors; it can be edited and saved, and it cannot be "
                    "exported until the loader accepts it",
            errors=list(validation.get("errors") or []))
    try:
        report = normalize_yaml_string(yaml_text)
    except Exception as exc:  # noqa: BLE001 - a value the loader accepts and YAML cannot write
        _log_failure("normalization", exc)
        if doc is _UNPARSED:
            doc = _parse(yaml_text)
        try:
            blockers = _unwritable_values(doc)
        except Exception as scan_exc:  # noqa: BLE001 - the refusal is answered whatever the draft holds
            _log_failure("the search for what cannot be written", scan_exc)
            blockers = []
        if not blockers:
            blockers = [Diagnostic(
                code=EXPORT_NOT_NORMALIZED,
                message=f"The loader accepts the draft and its normalized YAML could not be written "
                        f"({type(exc).__name__}: {exc}).").to_dict()]
        diagnostic_targets.enrich({"errors": blockers}, analysis, doc)
        return ExportCheck(
            message=f"the document could not be normalized ({type(exc).__name__}: {exc})",
            errors=blockers)
    if not report.valid or report.normalized_yaml is None or report.revalidates is False:
        errors = [d.to_dict() for d in report.errors] or [Diagnostic(
            code=EXPORT_NOT_NORMALIZED,
            message="The loader accepts the draft and does not accept its normalized YAML.").to_dict()]
        return ExportCheck(message="the normalized document does not load", errors=errors)
    return ExportCheck(normalized_yaml=report.normalized_yaml,
                       warnings=[d.to_dict() for d in report.warnings])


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
    #: The text last saved as a draft, or opened. The draft is dirty while
    #: its text differs from it. An export is not a save and leaves it alone.
    saved_text: Optional[str] = None
    draft_id: Optional[str] = None
    undo: list[dict[str, Any]] = field(default_factory=list)
    redo: list[dict[str, Any]] = field(default_factory=list)
    previews: dict[str, Preview] = field(default_factory=dict)
    #: The in-app assistant connection of this session, when one is open.
    #: Owned by `engine.world_builder.assistant`; it holds the user's key in
    #: process memory only and is dropped with the session.
    assistant: Any = None
    #: What an export of the current text answers. Decided when the document
    #: is set, not when the state is read.
    export_check: Optional[ExportCheck] = None
    _applied_previews: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.export_check is None:
            self.export_check = _export_check(self.yaml_text, self.validation, self.doc, self.analysis)

    # ------------------------------------------------------------------ state

    @property
    def dirty(self) -> bool:
        """Changes that are not saved as a draft. A saved draft is not an
        export and an export is not a save (spec 97 §Document model): after an
        export the draft stays dirty until it is saved or discarded."""
        return self.saved_text != self.yaml_text

    @property
    def valid(self) -> bool:
        return bool(self.validation.get("valid"))

    @property
    def exportable(self) -> bool:
        """Whether `export` would answer with a document. Never true for a
        draft with a hard error; false as well for a valid draft whose
        normalized YAML cannot be written."""
        return self.export_check is not None and self.export_check.exportable

    @property
    def export_blockers(self) -> list[dict[str, Any]]:
        """What stops the export of a draft the loader accepts: the editor's
        own entries, each naming a value that cannot be written. Empty for a
        draft that exports, and for one with hard errors (those are in
        `validation`)."""
        check = self.export_check
        if check is None or check.exportable or not self.valid:
            return []
        return check.errors

    def _set_document(self, yaml_text: str, doc: Optional[dict[str, Any]],
                      validation: Optional[dict[str, Any]] = None,
                      analysis: Optional[dict[str, Any]] = None) -> None:
        self.yaml_text = yaml_text
        self.doc = doc
        if validation is None or analysis is None:
            validation, analysis = _evaluate(yaml_text, doc)
        self.validation = validation
        self.analysis = analysis
        self.export_check = _export_check(yaml_text, validation, doc, analysis)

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
            "exportable": self.exportable,
            "export_blockers": self.export_blockers,
            "undo_depth": len(self.undo),
            "redo_depth": len(self.redo),
            "undo_label": self.undo[-1].get("label") if self.undo else None,
            "redo_label": self.redo[-1].get("label") if self.redo else None,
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
            try:
                text = dump_yaml(ctx.doc)
            except (ValueError, yaml.YAMLError) as exc:
                # A value the draft already held and YAML cannot write back
                # (an integer too long to be written as digits, say).
                raise EditorError(
                    409, "document_unwritable",
                    "the draft holds a value that cannot be written back as YAML "
                    f"({type(exc).__name__}: {exc}), so no operation can be applied to it; "
                    "open the corrected text as a new session",
                    session_id=self.session_id)
            diff = diff_documents(self.doc, ctx.doc)
        except OperationError as exc:
            raise EditorError(
                422, "operation_refused", exc.message,
                session_id=self.session_id, refusal=exc.to_dict())
        except RecursionError:
            raise EditorError(
                409, "document_too_deep",
                "the draft is nested too deeply for an operation to be applied to it; "
                "open the corrected text as a new session",
                session_id=self.session_id)
        validation, analysis = _evaluate(text, ctx.doc)
        route_mismatches = _editor_finding(routes.route_mismatches, self.doc, ctx.doc)
        fixes = _editor_finding(_companion_fixes, self.doc, ctx, validation)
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
            # Editor findings on the document the whole batch leaves (spec 97
            # §Mismatch report, §Companion fixes). Neither is a validation
            # code, changes `valid`, or blocks confirm or export.
            "route_mismatches": route_mismatches,
            "companion_fixes": fixes,
            "document": {"yaml_text": text, "parses": True, "parsed": ctx.doc},
            "valid": bool(validation.get("valid")),
            "validation": validation,
            "analysis": analysis,
            "diff": diff,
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
        entry = self.undo[-1]
        previous = self.yaml_text
        # Restored before the stacks move, so a failure leaves both as they were.
        self._restore(entry["yaml_text"])
        self.undo.pop()
        self.redo.append({"yaml_text": previous, "label": entry.get("label"),
                          "operations": entry.get("operations", [])})
        return self.state()

    def redo_last(self) -> dict[str, Any]:
        if not self.redo:
            raise EditorError(409, "nothing_to_redo", "there is no undone batch to redo",
                              session_id=self.session_id)
        entry = self.redo[-1]
        previous = self.yaml_text
        self._restore(entry["yaml_text"])
        self.redo.pop()
        self.undo.append({"yaml_text": previous, "label": entry.get("label"),
                          "operations": entry.get("operations", [])})
        return self.state()

    def _restore(self, yaml_text: str) -> None:
        doc = _parse(yaml_text)
        validation, analysis = _evaluate(yaml_text, doc)
        self._set_document(yaml_text, doc, validation, analysis)
        self.revision += 1

    # ------------------------------------------------------------ save/export

    def save(self, *, label: Optional[str] = None, include_history: bool = True,
             autosave: bool = False) -> dict[str, Any]:
        """Write the current draft, valid or not, to the local drafts directory.

        A write that fails is `EditorError(500, "draft_write_failed")` naming
        the directory, and changes nothing: the session keeps its label, its
        draft id and its dirty flag."""
        _require_text("label", label)
        entry = drafts_store.write_draft(
            draft_id=None if autosave else self.draft_id,
            label=label or self.label,
            yaml_text=self.yaml_text,
            valid=self.valid,
            error_codes=[e.get("code") for e in self.validation.get("errors", [])],
            undo=copy.deepcopy(self.undo) if include_history else None,
            redo=copy.deepcopy(self.redo) if include_history else None,
            autosave=autosave,
        )
        if not autosave:
            # Committed only now that the file is written. An autosave draft
            # is a copy: it renames nothing and the session stays dirty.
            if label:
                self.label = label
            self.draft_id = entry["draft_id"]
            self.saved_text = self.yaml_text
        return {"ok": True, "session_id": self.session_id, "dirty": self.dirty, **entry}

    def export(self) -> dict[str, Any]:
        """Normalized YAML, refused while validation has any hard error. The
        dirty flag is unchanged: closing still asks, shutdown still autosaves."""
        # Asked again, not read from the session: the loader decides at the
        # moment of the export. A text it cannot be asked about is refused
        # like any other text with a hard error.
        validation = _validation(self.yaml_text)
        check = _export_check(self.yaml_text, validation, self.doc, self.analysis)
        if not check.exportable:
            raise EditorError(409, "export_refused", check.message,
                              session_id=self.session_id, errors=check.errors)
        return {
            "ok": True,
            "session_id": self.session_id,
            "exported": True,
            "normalized_yaml": check.normalized_yaml,
            "warnings": check.warnings,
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
        _require_text("yaml_text", yaml_text)
        _require_text("label", label)
        undo: list[dict[str, Any]] = []
        redo: list[dict[str, Any]] = []
        if draft_id is not None:
            record = drafts_store.read_draft(draft_id)
            text = record["yaml_text"]
            source = {"kind": "draft", "draft_id": draft_id}
            label = label or record.get("label") or draft_id
            undo, redo = record["undo"], record["redo"]
            dropped = record["dropped_history"]
            if dropped["undo"] or dropped["redo"]:
                # The file held history entries that cannot be restored.
                source["dropped_history"] = dict(dropped)
                source["note"] = (
                    "malformed history of the saved draft was dropped "
                    f"(undo entries: {dropped['undo']}, redo entries: {dropped['redo']}); "
                    "the document itself is as saved")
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
        doc = _parse(text)
        validation, analysis = _evaluate(text, doc)
        session = EditorSession(
            session_id="sess_" + uuid.uuid4().hex[:12],
            yaml_text=text, doc=doc, validation=validation, analysis=analysis,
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

    def withdraw(self, session_id: str, *,
                 ui_session_before: Optional[EditorSession] = None) -> None:
        """Take back a session whose opening was never answered.

        The session is dropped, whatever its state. `ui_session_before` is the
        session that was the current draft of the editor UI before that open:
        when it is still open it is the current draft again, so a failed open
        does not leave the UI without the draft it had.
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                self._drop(session)
            if (self.ui_session_id is None and ui_session_before is not None
                    and self._sessions.get(ui_session_before.session_id) is ui_session_before):
                self.ui_session_id = ui_session_before.session_id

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
        decision 20). Reopen lists it. A draft that cannot be written does
        not keep the others from being written."""
        saved: list[dict[str, Any]] = []
        for session in self.sessions():
            if not session.dirty:
                continue
            try:
                saved.append(session.save(label=f"{session.label} (autosave)", autosave=True))
            except Exception:  # noqa: BLE001 - shutdown: write every draft that can be written
                logger.error("autosave of the draft of session %s failed", session.session_id,
                             exc_info=True)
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
                "references": catalog_refs.reference_index(doc),
                "templates": list(TEMPLATE_NAMES),
                "on_reference": ["refuse", "rebind", "remove_dependents", "cascade"],
            },
        }


def _editor_finding(finder: Any, *args: Any) -> list[dict[str, Any]]:
    """An editor finding of a preview. A draft may hold anything, so a finder
    that fails on it reports nothing and the preview stands."""
    try:
        found = finder(*args)
    except Exception as exc:  # noqa: BLE001 - a finding never fails a preview
        logger.warning("%s failed on a draft (%s: %s); the preview reports none",
                    getattr(finder, "__name__", "finder"), type(exc).__name__, exc)
        return []
    return found if isinstance(found, list) else []


def _companion_fixes(before: Any, ctx: registry.OpContext,
                     validation: dict[str, Any]) -> list[dict[str, Any]]:
    """The companion fixes of the document a batch leaves (spec 97
    §Companion fixes). A batch that renamed something hands its rename record
    to the finder, which then knows a vendor or a product of `before` by the
    id it has now."""
    renames = _batch_renames(ctx)
    if renames is None:
        return companion_fixes.companion_fixes(before, ctx.doc, validation)
    return companion_fixes.companion_fixes(before, ctx.doc, validation, renames)


def _batch_renames(ctx: registry.OpContext) -> Optional[registry.FinalIds]:
    """The ids a batch renamed, as the resolver from an id of the session
    document to the id at the end of the batch; None when the batch applied
    no rename operation."""
    applied = ctx.applied()
    if not any(_is_rename(entry.get("op")) for entry, _ in applied):
        return None
    # The first operation ran before any rename was recorded, so its resolver
    # follows every rename of the batch.
    return applied[0][1]


def _is_rename(name: Any) -> bool:
    spec = registry.get_spec(name) if isinstance(name, str) else None
    return spec is not None and spec.group == "rename"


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
