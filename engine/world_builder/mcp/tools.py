"""The editor tools of the World Builder MCP server (spec 101 §Editor tools,
spec 97 §Design assistant).

Every tool goes through the process-wide session store and the summary
module, the same code the REST routes and the in-app assistant call. No tool
takes YAML as an edit: a change is `preview_operations`, then `apply_preview`
after the user confirmed (ADR-0012 decisions 6 and 10). `undo_last` reverses
the last applied batch after the user confirmed, and `export_world` returns
the normalized YAML under the export gate of the session (decision 30). No
tool writes a world file.

A tool result is one JSON object. `ToolHost.call` returns it with a flag that
says whether it is a refusal; the server wraps it as MCP content. A refusal
is `ok: false` with a stable `reason` and a `message`, and it never carries a
document (spec 101 §Editor tools): `refusal_body` gives every refusal of
every tool that shape. `confirmation_required` refuses an apply or an undo
that was not confirmed, `export_refused` an export the loader would reject;
any other refusal keeps the reason the session or the operation returns.

A preview carries `route_mismatches`, `companion_fixes` (fixes, and offers
the user may leave alone) and `withheld_fixes` (fixes that are not offered,
each with its reason), and every note carries `kind`, `message` and
`operation` (spec 97 §Companion fixes, ADR-0012 decisions 34 and 38).

The fee-document tools of spec 101 belong to handoff 100 and are not here.
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from engine.world_builder.editor import drafts as drafts_store
from engine.world_builder.editor import registry
from engine.world_builder.editor import summary as summary_mod
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.editor.session import EditorSession, SessionStore, store as process_store
from engine.world_builder.editor.templates import TEMPLATE_NAMES
from engine.world_builder.mcp.protocol import dumps

log = logging.getLogger("payments_mogul.world_builder.mcp")

#: `origin` of the sessions and previews this server creates.
ORIGIN = "mcp"

NOT_ATTACHED_NOTE = (
    "This MCP process has its own sessions; it is not attached to an editor UI. "
    "A draft open in a separately started World Builder "
    "is another session: use save_draft here and Reopen draft there (or open_session with "
    "draft_id here) to move a draft between the two."
)
ATTACHED_NOTE = (
    "Attached to the draft the editor UI of this World Builder process has open. A preview "
    "you create is listed in that UI; the user confirms it there, or tells you to apply it."
)


class ToolRefusal(Exception):
    """A tool call this server refuses before the store is asked."""

    def __init__(self, reason: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.extra = extra

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "reason": self.reason, "message": self.message, **self.extra}


#: The keys a document travels under. A refusal never has one.
DOCUMENT_KEYS = ("yaml_text", "document", "normalized_yaml")
#: `reason` of a refusal that arrived without one.
REFUSED = "refused"


def _without_documents(value: Any) -> Any:
    """A copy of a refusal's value with no key a document travels under, at
    any depth."""
    if isinstance(value, dict):
        return {key: _without_documents(sub) for key, sub in value.items() if key not in DOCUMENT_KEYS}
    if isinstance(value, (list, tuple)):
        return [_without_documents(sub) for sub in value]
    return value


def refusal_body(body: Any) -> dict[str, Any]:
    """A refusal as every tool returns it (spec 101): `ok: false`, a stable
    `reason` and a `message` first, then what the refusal says beside them.
    No document: a key a document travels under is dropped, at any depth."""
    given = body if isinstance(body, dict) else {}
    reason = given.get("reason")
    message = given.get("message")
    out: dict[str, Any] = {
        "ok": False,
        "reason": reason if isinstance(reason, str) and reason else REFUSED,
        "message": message if isinstance(message, str) and message else "the call was refused",
    }
    out.update((key, _without_documents(value)) for key, value in given.items()
               if key not in ("ok", "reason", "message") and key not in DOCUMENT_KEYS)
    return out


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    handler: Callable[["ToolHost", dict[str, Any]], dict[str, Any]]
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    #: Arguments the handler judges, not the schema check (`confirm`: left
    #: out, or anything but the boolean true, is "not confirmed"; the
    #: `revision` of an undo: anything but the current one is stale).
    handler_typed: tuple[str, ...] = ()

    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
            "additionalProperties": False,
        }

    def listing(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema(),
            # Standard MCP tool annotations (no host-specific field).
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                "openWorldHint": False,
            },
        }


# ------------------------------------------------------------ argument checks

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "object": (dict,),
    "array": (list,),
}


def _type_problem(schema: dict[str, Any], value: Any) -> Optional[str]:
    declared = schema.get("type")
    if declared is not None:
        accepted = _JSON_TYPES.get(declared, ())
        if not isinstance(value, accepted) or (isinstance(value, bool) and declared != "boolean"):
            return f"must be of type {declared}"
    if "enum" in schema and value not in schema["enum"]:
        return f"must be one of {schema['enum']}"
    if declared == "array" and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problem = _type_problem(schema["items"], item)
            if problem:
                return f"item {i} {problem}"
    if declared == "object":
        for key in schema.get("required", ()):
            if key not in value:
                return f"is missing '{key}'"
    return None


def check_arguments(spec: ToolSpec, arguments: dict[str, Any]) -> None:
    """Refuse an unknown, missing or mistyped argument, naming it."""
    unknown = sorted(k for k in arguments if k not in spec.properties)
    if unknown:
        raise ToolRefusal(
            "invalid_arguments",
            f"{spec.name} does not take {unknown}; its arguments are {sorted(spec.properties)}",
            tool=spec.name, unknown=unknown, arguments=sorted(spec.properties))
    missing = [k for k in spec.required
               if arguments.get(k) is None and k not in spec.handler_typed]
    if missing:
        raise ToolRefusal(
            "invalid_arguments", f"{spec.name} requires {missing}",
            tool=spec.name, missing=missing)
    for key, value in arguments.items():
        if value is None or key in spec.handler_typed:
            continue
        problem = _type_problem(spec.properties[key], value)
        if problem:
            raise ToolRefusal(
                "invalid_arguments", f"{spec.name}: '{key}' {problem}",
                tool=spec.name, argument=key)


# ------------------------------------------------------------- result shaping


def _compact(entry: Any) -> Any:
    """A diagnostic without its empty fields."""
    if isinstance(entry, dict):
        return {k: v for k, v in entry.items() if v is not None}
    return entry


def diagnostics_of(validation: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The loader's report of a draft: hard errors and warnings, as the loader
    gave them. Nothing here decides validity."""
    validation = validation or {}
    errors = [_compact(e) for e in validation.get("errors") or []]
    warnings = [_compact(w) for w in validation.get("warnings") or []]
    return {
        "valid": bool(validation.get("valid")),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def session_brief(session: EditorSession) -> dict[str, Any]:
    """The state of a session without its document or its graph."""
    errors = session.validation.get("errors") or []
    warnings = session.validation.get("warnings") or []
    return {
        "ok": True,
        "session_id": session.session_id,
        "label": session.label,
        "origin": session.origin,
        "source": dict(session.source),
        "draft_id": session.draft_id,
        "revision": session.revision,
        "parses": session.doc is not None,
        "dirty": session.dirty,
        "valid": session.valid,
        "exportable": session.exportable,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "error_codes": sorted({str(e.get("code")) for e in errors if isinstance(e, dict)}),
        "undo_depth": len(session.undo),
        "redo_depth": len(session.redo),
        # What undo_last would reverse now, by the names of its operations.
        "undo_label": session.undo[-1].get("label") if session.undo else None,
        "pending_previews": [p.listing() for p in session.previews.values()],
    }


def summary_body(session: EditorSession) -> dict[str, Any]:
    """What `get_world_summary` returns, and what the session summary
    resource serves."""
    body = summary_mod.world_summary(session)
    if not isinstance(body, dict):
        body = {"summary": body}
    return {"session_id": session.session_id, **body}


def _index_entry(entry: dict[str, Any]) -> dict[str, Any]:
    arguments = entry.get("arguments") or {}
    return {
        "name": entry.get("name"),
        "group": entry.get("group"),
        "kit": bool(entry.get("kit")),
        "summary": entry.get("summary"),
        "required": list(arguments.get("required") or []),
        "optional": sorted(
            k for k in (arguments.get("properties") or {})
            if k not in (arguments.get("required") or [])),
        "required_companions": list(entry.get("required_companions") or []),
    }


# --------------------------------------------------------------------- host


class ToolHost:
    """The tools, bound to a session store.

    `ui_url` is set when this process also serves the World Builder UI
    (`--with-ui`); `run_serialized` then runs a request on the UI's thread, so
    the host and the browser never change a session at the same moment.
    `current_session_id` is the session this connection opened or attached to
    last; the operation catalog resource reads it.
    """

    def __init__(self, store: Optional[SessionStore] = None) -> None:
        self.store = store if store is not None else process_store
        self.ui_url: Optional[str] = None
        self.run_serialized: Callable[[Callable[[], Any]], Any] = lambda fn: fn()
        self.current_session_id: Optional[str] = None

    # -- listing -----------------------------------------------------------

    def specs(self) -> list[ToolSpec]:
        return list(_build_specs())

    def list_tools(self) -> list[dict[str, Any]]:
        return [spec.listing() for spec in self.specs()]

    def find(self, name: str) -> Optional[ToolSpec]:
        for spec in self.specs():
            if spec.name == name:
                return spec
        return None

    # -- calling -----------------------------------------------------------

    def call(self, name: str, arguments: Optional[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
        """Run one tool. Returns `(body, is_error)`; never raises for a refusal."""
        spec = self.find(name)
        if spec is None:
            raise KeyError(name)
        arguments = dict(arguments or {})
        try:
            check_arguments(spec, arguments)
            body = spec.handler(self, arguments)
        except ToolRefusal as exc:
            return refusal_body(exc.to_dict()), True
        except EditorError as exc:
            return refusal_body({**exc.to_dict(), "status": exc.status}), True
        except Exception as exc:  # noqa: BLE001 - a tool error is a structured message
            # The trace goes to the log (stderr); the result names the failure
            # and carries no document, file or trace.
            log.exception("tool %s failed", name)
            return refusal_body({
                "reason": "internal_error",
                "message": f"{name} failed inside World Builder ({type(exc).__name__}); "
                           "the server log has the details",
            }), True
        if not isinstance(body, dict):
            body = {"result": body}
        if body.get("ok") is False:
            # A handler that answers with a refusal of its own: the same shape.
            return refusal_body(body), True
        return body, False

    # -- sessions ----------------------------------------------------------

    def session(self, session_id: str) -> EditorSession:
        return self.store.get(session_id)

    def open_sessions(self) -> list[EditorSession]:
        return self.store.sessions()

    def catalog_session_id(self) -> Optional[str]:
        """The session whose catalog `payments-mogul://operations` shows: the
        one this connection opened or attached to last, else the draft the
        editor UI has open, else none (the blank catalog)."""
        open_ids = {s.session_id for s in self.store.sessions()}
        if self.current_session_id in open_ids:
            return self.current_session_id
        ui = self.store.current_ui_session()
        return ui.session_id if ui is not None else None

    def _show_in_ui(self, session: EditorSession) -> bool:
        """When this process serves the editor UI and that UI has no draft
        open, the session the host opened becomes the draft the UI shows, so
        the user can watch and confirm there. A draft the user already has
        open in the UI is never replaced."""
        if self.ui_url is None:
            return False
        current = self.store.current_ui_session()
        if current is None:
            self.store.ui_session_id = session.session_id
            return True
        return current.session_id == session.session_id


# ------------------------------------------------------------------ handlers


def _open_session(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    source = {k: args[k] for k in ("yaml_text", "template", "draft_id") if args.get(k) is not None}
    if not source:
        ui_session = host.store.current_ui_session()
        if ui_session is not None:
            host.current_session_id = ui_session.session_id
            body = session_brief(ui_session)
            body.update(attached=True, note=ATTACHED_NOTE)
            if host.ui_url:
                body["ui_url"] = host.ui_url
            return body
    session = host.store.open(label=args.get("label"), origin=ORIGIN, **source)
    host.current_session_id = session.session_id
    body = session_brief(session)
    body["attached"] = False
    if host.ui_url is None:
        body["note"] = NOT_ATTACHED_NOTE
    else:
        body["ui_url"] = host.ui_url
        if host._show_in_ui(session):
            body["shown_in_ui"] = True
            body["note"] = (
                f"This process serves the editor UI at {host.ui_url}. No draft was open "
                "there, so this session is now the draft that UI shows; the user can watch "
                "and confirm previews there.")
        else:
            body["shown_in_ui"] = False
            body["note"] = (
                f"This process serves the editor UI at {host.ui_url}, which has another "
                "draft open. This is a separate session; call open_session with no source "
                "to attach to the draft the UI shows.")
    if not source:
        body["note"] += " The session is empty: open a template, a draft or YAML, or build it with operations."
    return body


def _get_world_summary(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    return summary_body(host.session(args["session_id"]))


def _get_entity(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    body = summary_mod.get_entity(session, args["kind"], args["id"], args.get("profile_id"))
    if not isinstance(body, dict):
        body = {"entity": body}
    return {"session_id": session.session_id, **body}


def _list_diagnostics(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    body = {
        "session_id": session.session_id,
        "revision": session.revision,
        "parses": session.doc is not None,
        **diagnostics_of(session.validation),
    }
    body["exportable"] = session.exportable
    return body


def _list_operations(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session_id = args["session_id"]
    catalog = host.store.operations(session_id)
    group = args.get("group")
    names = args.get("names")
    groups = list(catalog.get("groups") or [])
    if group is not None and group not in groups:
        raise ToolRefusal("invalid_arguments", f"'{group}' is not an operation group; the groups are {groups}",
                          tool="list_operations", argument="group", groups=groups)
    entries = list(catalog.get("operations") or []) + list(catalog.get("kits") or [])
    known = {e.get("name") for e in entries}
    if names is not None:
        unknown = [n for n in names if n not in known]
        if unknown:
            raise ToolRefusal("unknown_operation", f"the catalog does not name {unknown}",
                              tool="list_operations", unknown=unknown)
    # The whole catalog with every argument schema is larger than a host
    # usually lets one tool result be, so the unfiltered listing is the index
    # and a filtered one carries the schemas.
    detail = args.get("detail") or ("full" if (group is not None or names is not None) else "index")

    def keep(entry: dict[str, Any]) -> bool:
        if group is not None and entry.get("group") != group:
            return False
        return names is None or entry.get("name") in names

    def shape(entry: dict[str, Any]) -> dict[str, Any]:
        return entry if detail == "full" else _index_entry(entry)

    body = {
        "session_id": session_id,
        "detail": detail,
        "groups": groups,
        "operations": [shape(e) for e in catalog.get("operations") or [] if keep(e)],
        "kits": [shape(e) for e in catalog.get("kits") or [] if keep(e)],
        "helpers": dict(catalog.get("helpers") or {}),
        "batch_shape": {"operations": [{"op": "<operation name>", "args": {"<argument>": "<value>"}}]},
    }
    if detail == "index":
        # The entries of the draft an argument may name are as large as the
        # index itself; they come with the schemas that say where they go.
        body["helpers"].pop("references", None)
        body["note"] = (
            "This is the index: names, summaries and argument names. Call list_operations with "
            "group or names (or detail 'full') for the argument schemas, required companions and "
            "validation codes, and for helpers.references, the entries of the open session an "
            "argument may name; the resource payments-mogul://operations is the whole catalog.")
    return body


def _explain_diagnostic(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    body = summary_mod.explain_diagnostic(session, args["code"])
    if not isinstance(body, dict):
        body = {"explanation": body}
    return {"session_id": session.session_id, **body}


def _preview_operations(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    preview = session.preview(args["operations"], origin=ORIGIN)
    validation = diagnostics_of(preview.get("validation"))
    route_mismatches = _findings(preview.get("route_mismatches"))
    fixes = _findings(preview.get("companion_fixes"))
    withheld = _findings(preview.get("withheld_fixes"))
    # Compact on purpose: the proposed document and the analysis graph stay in
    # the session (the editor UI shows them); a model reads the difference.
    return {
        "ok": True,
        "session_id": session.session_id,
        "preview_id": preview["preview_id"],
        "base_revision": preview["base_revision"],
        "applied": False,
        "valid": bool(preview.get("valid")),
        "validation": validation,
        "diff": preview.get("diff"),
        "expanded_operations": preview.get("expanded_operations"),
        "money_facts": preview.get("money_facts"),
        "notes": preview.get("notes"),
        "removed": preview.get("removed"),
        "rebound": preview.get("rebound"),
        "graph_diff": preview.get("graph_diff"),
        # Editor findings on the document the batch leaves, in full. None is
        # a validation code or blocks the apply. companion_fixes holds the
        # fixes (kind "fix") and the optional changes (kind "offer");
        # withheld_fixes the fixes that are not offered, with the reason.
        "route_mismatches": route_mismatches,
        "companion_fixes": fixes,
        "withheld_fixes": withheld,
        "next": _preview_next(route_mismatches, fixes, withheld),
    }


def _findings(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _of_kind(fixes: list[Any], kind: str) -> list[Any]:
    """The entries of `companion_fixes` of one kind. An entry that names no
    kind repairs a code, as every entry did before there were offers."""
    return [f for f in fixes if (f.get("kind") if isinstance(f, dict) else None) == kind
            or (kind == "fix" and not (isinstance(f, dict) and f.get("kind")))]


def _preview_next(route_mismatches: list[Any], fixes: list[Any], withheld: list[Any] = ()) -> str:
    """What the model does with a preview, naming the findings it must pass on."""
    text = (
        "Nothing has changed yet. Show the user this preview and ask them to confirm. Call "
        "apply_preview with confirm true only after the user confirmed this preview, or with "
        "the confirm_token the editor UI issued for it.")
    if route_mismatches:
        text += (
            f" route_mismatches is not empty ({len(route_mismatches)}): tell the user each entry "
            "before you ask. On such a route a purchase does not lower the balance, or a refund "
            "does not raise it. A mismatch is not a validation error and does not block the apply.")
    repairs, offers = _of_kind(fixes, "fix"), _of_kind(fixes, "offer")
    if fixes:
        text += f" companion_fixes is not empty ({len(fixes)})."
        if repairs:
            text += (
                f" {len(repairs)} of kind fix: tell the user what each entry repairs. Nothing "
                "applies a fix unasked: to accept one, preview the same batch again with the "
                "fix's operations added.")
        if offers:
            text += (
                f" {len(offers)} of kind offer: each is an optional change, not a repair. Tell the "
                "user what it would change and ask whether they want it. The fee stays as written "
                "unless the user accepts: only then preview the same batch again with the offer's "
                "operations added. Do not add them on your own.")
    if withheld:
        text += (
            f" withheld_fixes is not empty ({len(withheld)}): tell the user that no fix is offered "
            "for the contract sides each entry names, and the reason it gives. The validation "
            "error stands for those sides until the user changes the contract another way.")
    return text


def _apply_preview(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    preview_id = args["preview_id"]
    token = args.get("confirm_token")
    # Only the boolean true confirms. A string, a number or false does not.
    confirmed = args.get("confirm") is True
    if not confirmed and isinstance(token, str) and token:
        preview = session.get_preview(preview_id)  # an unknown or applied preview is the store's refusal
        issued = preview.confirm_token
        confirmed = bool(issued) and hmac.compare_digest(issued.encode("utf-8"), token.encode("utf-8"))
        if not confirmed:
            raise ToolRefusal(
                "confirmation_required",
                "confirm_token is not the token the editor UI issued for this preview. Ask the user "
                "to confirm the preview in the editor UI, or to tell you to apply it; nothing was applied.",
                session_id=session.session_id, preview_id=preview_id, applied=False)
    if not confirmed:
        raise ToolRefusal(
            "confirmation_required",
            "apply_preview is refused without confirmation. Show the user what the preview changes "
            "and ask them to confirm; then call apply_preview with confirm set to the boolean true, "
            "or with the confirm_token the editor UI issued for this preview. Nothing was applied.",
            session_id=session.session_id, preview_id=preview_id, applied=False)
    state = session.apply(preview_id)
    body = session_brief(session)
    body.update(
        applied=True,
        applied_preview_id=preview_id,
        applied_operations=state.get("applied_operations"),
        validation=diagnostics_of(session.validation),
        undo_label=state.get("undo_label"),
        note="Applied to the draft. undo_last reverses it after the user confirms (pass the revision "
             "of this result); the user can also undo it in the editor UI. A draft is not an export: "
             "save_draft keeps it, and export_world needs a draft with no hard error.",
    )
    return body


def _batch_of(entry: dict[str, Any]) -> dict[str, Any]:
    """An applied batch as a result names it: its label and its calls."""
    operations = entry.get("operations")
    return {"label": entry.get("label"),
            "operations": list(operations) if isinstance(operations, list) else []}


def _undo_last(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    last = _batch_of(session.undo[-1]) if session.undo else None
    # Only the boolean true confirms. A string, a number or false does not.
    if args.get("confirm") is not True:
        raise ToolRefusal(
            "confirmation_required",
            "undo_last is refused without confirmation. Tell the user which batch would be undone "
            "(last_applied) and ask them to confirm; then call undo_last with confirm set to the "
            "boolean true and the revision of the session. Nothing was undone.",
            session_id=session.session_id, undone=None,
            revision=session.revision, last_applied=last)
    given = args.get("revision")
    # The revision the caller last read must be the one the draft is at now:
    # an undo it already made, or a change made in the page, moved it.
    if isinstance(given, bool) or not isinstance(given, int) or given != session.revision:
        raise ToolRefusal(
            "stale_revision",
            "undo_last is refused: revision is not the revision the draft is at now "
            f"({session.revision}). The draft changed since you read it (a batch was applied or "
            "undone, here or in the editor UI), or no revision was given. Nothing was undone. Tell "
            "the user what the last applied batch is now (last_applied) and ask again before you "
            "call undo_last with the current revision.",
            session_id=session.session_id, undone=None,
            revision=session.revision, last_applied=last)
    session.undo_last()     # an empty stack is the session's refusal
    body = session_brief(session)
    body.update(
        undone=last,
        validation=diagnostics_of(session.validation),
        note="The draft is the document before that batch. Every preview made before this undo "
             "is stale; preview again. The user can redo the batch in the editor UI.",
    )
    return body


def _export_world(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    try:
        exported = session.export()
    except EditorError as exc:
        if exc.reason != "export_refused":
            raise
        errors = [_compact(e) for e in exc.extra.get("errors") or []]
        raise ToolRefusal(
            "export_refused",
            f"export_world is refused: {exc.message}. errors lists what blocks it; nothing was "
            "returned or written.",
            session_id=session.session_id, status=exc.status, exported=False,
            valid=session.valid, error_count=len(errors), errors=errors)
    return {
        "ok": True,
        "session_id": session.session_id,
        "revision": session.revision,
        "exported": True,
        "yaml_text": exported["normalized_yaml"],
        "warnings": [_compact(w) for w in exported.get("warnings") or []],
        "dirty": session.dirty,
        "note": "This is the normalized YAML the loader accepts. No file was written, here or in "
                "the drafts directory; the draft is unchanged and an export is not a save.",
    }


def _save_draft(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    session = host.session(args["session_id"])
    body = session.save(label=args.get("label"))
    body.setdefault("session_id", session.session_id)
    body["note"] = "A saved draft is not an export. It can be invalid; reopen it with open_session draft_id."
    return body


def _list_drafts(host: ToolHost, args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "drafts": drafts_store.list_drafts(), "directory": str(drafts_store.drafts_dir())}


# --------------------------------------------------------------------- specs

_SESSION_ID = {"type": "string", "description": "The session id open_session returned."}


def _build_specs() -> tuple[ToolSpec, ...]:
    """The tool table. Built on request so the entity kinds, the operation
    groups and the template names are the ones the editor has now."""
    kind: dict[str, Any] = {
        "type": "string",
        "description": "The kind of entity to read. get_world_summary lists the entities of each kind.",
    }
    entity_kinds = list(getattr(summary_mod, "ENTITY_KINDS", ()) or ())
    if entity_kinds:
        kind["enum"] = entity_kinds
        kind["description"] = "The kind of entity to read."
    return (
        ToolSpec(
            name="open_session",
            title="Open a World Builder session",
            description=(
                "Open a draft world and return its session_id. Give at most one source: yaml_text "
                "(a world config as YAML), template (a named template), or draft_id (a saved local "
                "draft, valid or not; see list_drafts). With no source it attaches to the draft the "
                "editor UI of this same World Builder process has open; when there is none it opens "
                "an empty session of its own and says so in the result. Opening never changes a "
                "file. Read the resource payments-mogul://brief before the first call."),
            handler=_open_session,
            properties={
                "yaml_text": {"type": "string", "description": "A world config as YAML text. It may be invalid; diagnostics say why."},
                "template": {"type": "string", "enum": list(TEMPLATE_NAMES),
                             "description": "A named template: blank_v3 is an empty v3_runtime skeleton; the others are shipped example worlds."},
                "draft_id": {"type": "string", "description": "The id of a saved local draft, from list_drafts."},
                "label": {"type": "string", "description": "A label for the session, used when the draft is saved."},
            },
            read_only=False, idempotent=False,
        ),
        ToolSpec(
            name="get_world_summary",
            title="Read the world summary",
            description=(
                "The structured summary of the session's world: ids, classes, links, profiles, fees, "
                "settlement demands, opening amounts and diagnostics. Read this instead of the YAML. "
                "It changes nothing."),
            handler=_get_world_summary,
            properties={"session_id": _SESSION_ID},
            required=("session_id",),
        ),
        ToolSpec(
            name="get_entity",
            title="Read one entity in full",
            description=(
                "One entity of the session's world in full, as authored: a vendor, a product, a Pop, "
                "a pipeline profile, a fee, a settlement demand and so on. For an entity that lives "
                "inside a pipeline profile (a fee, a demand, a ledger, a container, an intent), "
                "profile_id narrows the lookup to that profile. It changes nothing."),
            handler=_get_entity,
            properties={
                "session_id": _SESSION_ID,
                "kind": kind,
                "id": {"type": "string", "description": "The entity's id, as the summary lists it."},
                "profile_id": {"type": "string", "description": "The pipeline_profile_id that holds the entity, when the id alone is not unique."},
            },
            required=("session_id", "kind", "id"),
        ),
        ToolSpec(
            name="list_diagnostics",
            title="List validation diagnostics",
            description=(
                "The simulation loader's report of the session's current draft: hard errors (E_*) "
                "and warnings (W_*), each with its stable code and message. A draft with a hard "
                "error can be edited and saved and cannot be exported. Cite these codes; do not "
                "judge validity yourself. It changes nothing."),
            handler=_list_diagnostics,
            properties={"session_id": _SESSION_ID},
            required=("session_id",),
        ),
        ToolSpec(
            name="list_operations",
            title="List the operation catalog",
            description=(
                "The catalog of named operations and kits a batch may use, with suggested unused "
                "ids. With only session_id it returns the index (name, group, summary, argument "
                "names). Give group or names to get the argument schemas, the required companions "
                "and the validation codes each operation is written to satisfy, with "
                "helpers.references: the vendors, products, Pops, profiles, roles, intents, fees, "
                "demands, containers and ledgers of the open session that an argument may name. "
                "Where an argument's x-ref has a where condition, take an entry that meets it: a "
                "profile entry says posts_customer_funds, a product entry declares_load, a role "
                "entry resolves_to_class. "
                "An operation the catalog does not name is refused. It changes nothing."),
            handler=_list_operations,
            properties={
                "session_id": _SESSION_ID,
                "group": {"type": "string", "enum": list(registry.GROUPS),
                          "description": "Only the operations of this group, with their argument schemas."},
                "names": {"type": "array", "items": {"type": "string"},
                          "description": "Only these operations or kits, with their argument schemas."},
                "detail": {"type": "string", "enum": ["index", "full"],
                           "description": "index: names, summaries and argument names. full: argument schemas, companions and codes. Default: index for the whole catalog, full when group or names is given."},
            },
            required=("session_id",),
        ),
        ToolSpec(
            name="explain_diagnostic",
            title="Explain a validation code",
            description=(
                "What one validation code (E_* or W_*) means, where the session's draft raises it, "
                "and which operations are written to satisfy it. It changes nothing."),
            handler=_explain_diagnostic,
            properties={
                "session_id": _SESSION_ID,
                "code": {"type": "string", "description": "A validation code, for example one list_diagnostics returned."},
            },
            required=("session_id", "code"),
        ),
        ToolSpec(
            name="preview_operations",
            title="Preview a batch of operations",
            description=(
                "Apply a batch of named operations to a copy of the draft and return the preview: "
                "preview_id, the loader's validation of the result, the field-level diff, the "
                "expanded primitive operations of any kit, the money facts the batch names, what a "
                "delete removes or rebinds, the graph difference, notes (each with kind, message "
                "and operation), route_mismatches, companion_fixes and withheld_fixes. A route "
                "mismatch is a route on which a purchase would not lower the balance or a refund "
                "would not raise it. An entry of companion_fixes has a kind: a fix is a list of "
                "operations that repairs a named validation code when added to the same batch; an "
                "offer is an optional change (today: adding the Load-Funding trigger to another "
                "load fee of a rail once a Pop is banked), and the fee stays as written unless the "
                "user accepts it. An entry of withheld_fixes names a validation code whose fix is "
                "not offered for some contract sides, and the reason. Tell the user about all "
                "three; none blocks the apply, no fix is applied unasked, and an offer is added "
                "only when the user accepts it. The session "
                "document is NOT changed. The batch is atomic: if one operation cannot be applied "
                "the preview is refused with ok false, a named reason and a message; a kit that "
                "needs a choice lists the candidates, and the user chooses. A preview that still "
                "has hard errors is allowed (a draft may be invalid). This is the only way to "
                "propose a change; do not send YAML."),
            handler=_preview_operations,
            properties={
                "session_id": _SESSION_ID,
                "operations": {
                    "type": "array",
                    "description": "The batch, applied in order.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "op": {"type": "string", "description": "An operation or kit name from list_operations."},
                            "args": {"type": "object", "description": "That operation's arguments, by name."},
                        },
                        "required": ["op"],
                    },
                },
            },
            required=("session_id", "operations"),
        ),
        ToolSpec(
            name="apply_preview",
            title="Apply a confirmed preview",
            description=(
                "Make a previewed batch the session's draft. Refused unless the user confirmed: pass "
                "confirm as the boolean true only after the user has seen this preview and told you "
                "to apply it, or pass the confirm_token the editor UI issued for this preview. Any "
                "other value of confirm is refused with reason confirmation_required; then ask the "
                "user. A stale preview (the draft changed since) is refused; preview again. The "
                "applied batch can be undone with undo_last or in the editor UI. It writes no file."),
            handler=_apply_preview,
            properties={
                "session_id": _SESSION_ID,
                "preview_id": {"type": "string", "description": "The preview_id preview_operations returned."},
                "confirm": {"type": "boolean", "description": "true only after the user confirmed this preview."},
                "confirm_token": {"type": "string", "description": "The confirmation token the editor UI issued for this preview; accepted in place of confirm true."},
            },
            required=("session_id", "preview_id"),
            read_only=False, destructive=True, idempotent=False,
            handler_typed=("confirm",),
        ),
        ToolSpec(
            name="undo_last",
            title="Undo the last applied batch",
            description=(
                "Reverse the last applied batch of the session, as Undo in the editor UI does: the "
                "draft becomes the document before that batch. Refused unless the user confirmed and "
                "the draft has not changed since you read it: pass confirm as the boolean true only "
                "after the user told you to undo, and revision as the revision the session reported "
                "last (open_session, apply_preview, list_diagnostics and this tool return it). Any "
                "other confirm is refused with reason confirmation_required; a revision that is not "
                "the current one with stale_revision, so a repeated call or a change made in the "
                "editor UI cannot undo the wrong batch; nothing_to_undo when no batch was applied. "
                "The result names the operations undone. It writes no file."),
            handler=_undo_last,
            properties={
                "session_id": _SESSION_ID,
                "revision": {"type": "integer", "description": "The session's current revision, as the last result reported it."},
                "confirm": {"type": "boolean", "description": "true only after the user confirmed the undo."},
            },
            required=("session_id", "revision", "confirm"),
            read_only=False, destructive=True, idempotent=False,
            handler_typed=("confirm", "revision"),
        ),
        ToolSpec(
            name="save_draft",
            title="Save the draft locally",
            description=(
                "Write the session's current draft, valid or not, to the local drafts directory and "
                "return its draft_id and path. A saved draft is not an export; reopen it with "
                "open_session draft_id."),
            handler=_save_draft,
            properties={
                "session_id": _SESSION_ID,
                "label": {"type": "string", "description": "A label for the saved draft."},
            },
            required=("session_id",),
            read_only=False,
        ),
        ToolSpec(
            name="list_drafts",
            title="List saved drafts",
            description="The saved local drafts: id, label, saved-at and valid flag. It changes nothing.",
            handler=_list_drafts,
        ),
        ToolSpec(
            name="export_world",
            title="Export the world as YAML",
            description=(
                "The normalized YAML of the session's draft, in the result as yaml_text, under the "
                "same gate as Export in the editor UI: it is returned only when the loader's report "
                "has no hard error. A refusal has reason export_refused and lists the errors that "
                "block it; close them with operations and call again. The tool writes no file and "
                "changes nothing; give the text to the user or write it where they ask."),
            handler=_export_world,
            properties={"session_id": _SESSION_ID},
            required=("session_id",),
        ),
    )


def result_text(body: dict[str, Any]) -> str:
    """A tool result as strict JSON text (spec 101 §Session: a tool result is
    JSON). The parsed YAML can hold dates, and `.nan` / `.inf`, which JSON has
    no number for: `protocol.dumps` writes those as strings."""
    return dumps(body)
