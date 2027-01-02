"""In-app design assistant with a session-only user key (spec 97 §Design
assistant, ADR-0012 decisions 11, 12 and 17).

CONTRACT:

    router: fastapi.APIRouter with
        GET  /session/{session_id}/assistant              status with `key_scrubbed`, never the key
        POST /session/{session_id}/assistant/connect      {provider_kind, base_url, api_key, model}
        POST /session/{session_id}/assistant/message      {text}
        POST /session/{session_id}/assistant/disconnect   drops the key

    The connection object is stored on `EditorSession.assistant`; it exposes
    `status() -> dict` (no key) and `disconnect()`.

What the model is given (decision 12): the assistant rules of spec 97, the
learning-path brief of chapter 102, the structured world summary, the current
diagnostics and a compact operation catalog. It is not given the YAML. It may
ask for one entity in full (`get_entity`), for the full argument schema of
named operations (`describe_operations`), and it proposes a batch with
`preview_operations`, which is `EditorSession.preview` with origin
`assistant`. It has no apply tool: confirming a preview is the user's action
in World Builder, through the ordinary `POST /session/{id}/apply`. It has no
undo tool and no export tool either (ADR-0012 decision 30 gives those to the
MCP server only): the user undoes and exports in World Builder.

What the model reads of a preview carries the preview's route mismatches,
companion fixes (fixes and offers) and withheld fixes in full, and each note
with its `kind`, `message` and `operation`, so it can tell the user (spec 97
§Assistant rules, §Companion fixes; ADR-0012 decisions 34 and 38).

The key: held by the adapter in process memory only. It is not in a response
body, a log record, an exception message, `repr()`, the world document, an
export or a saved draft. Disconnect, closing the session, or ending the
process drops it, and stops a model call that is still in flight. What the
endpoint sends back (reply text, tool-call names and arguments, error text)
is scrubbed of the key by the adapter before this module reads it, so an
endpoint that repeats the key cannot put it into a reply, a preview or the
document. A key shorter than the adapter's `MIN_SCRUB_KEY_LENGTH` is a
placeholder for an endpoint that needs none and is not scrubbed; the status
field `key_scrubbed` says which case holds. The request bodies of this module are read by hand, not through a
Pydantic model, so a malformed request is never echoed back with the key in
it.

No telemetry: the only outbound request is the chat-completions call to the
base URL the user configured.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from engine.world_builder.assistant_adapter import PROVIDER_KIND, OpenAICompatibleAdapter
from engine.world_builder.editor import registry
from engine.world_builder.editor import summary as summary_mod
from engine.world_builder.editor.companion_fixes import KIND_FIX, KIND_OFFER, of_kind
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.editor.session import EditorSession, store

logger = logging.getLogger("engine.world_builder.assistant")

router = APIRouter()

SUPPORTED_PROVIDER_KINDS: tuple[str, ...] = (PROVIDER_KIND,)

#: Model calls one user message may take (each tool round is one call).
MAX_ROUNDS = 6
#: Tool calls of one model answer that are executed; the rest are refused.
MAX_TOOL_CALLS_PER_ROUND = 8
#: Bounds of the conversation kept on the connection (whole turns are dropped).
MAX_HISTORY_MESSAGES = 40
MAX_HISTORY_CHARS = 120_000
#: Longest user message accepted.
MAX_USER_TEXT = 20_000
#: Operations `describe_operations` answers in one call.
MAX_DESCRIBED_OPERATIONS = 20
#: Diagnostics and diff rows given to the model before the rest is counted.
MAX_LISTED_DIAGNOSTICS = 60
MAX_LISTED_DIFF_ROWS = 80

BRIEF_PATH = Path(__file__).resolve().parents[2] / "docs" / "spec" / "102-world-builder-learning-path.md"

ROUND_LIMIT_NOTE = (
    f"I stopped after {MAX_ROUNDS} steps without finishing. The previews I made so far are "
    "listed; ask me to continue or narrow the request."
)

# The assistant rules of spec 97 §Assistant rules and §What not to do, and
# ADR-0012 decision 12, as the model reads them.
ASSISTANT_RULES = """\
You are the design assistant of Payments Mogul World Builder. You help the author create and \
change a world config through the editor's named operations.

Rules you always follow:

1. You change the world only by calling the tool preview_operations with operations of the \
catalog below. Never return a replacement YAML document, or a YAML fragment, as the edit. \
Text you write is never applied to the world.
2. A proposal is a preview. You cannot apply it and you have no tool that applies it. The user \
reviews the preview in World Builder and confirms it there. Say what the preview changes and \
that it waits for their confirmation.
3. Before you propose an operation or a kit that opens or moves money, make sure the user has \
given every money fact: the profile and field, the holder, the opening amount, the payment \
source, and how runtime resolves it. If one is missing, ask for it and wait. Do not guess an \
amount, and do not pick a container because its name looks right.
4. Validation is the loader's. Cite the validation codes the preview returned (E_* errors and \
W_* warnings). Never state on your own that a world is valid or will load; report what the \
preview's validation said. A draft may be invalid; an export may not.
5. Ids you suggest for a vendor, product, Pop, profile, fee or demand are ordinary authored \
ids of this document. Use the ids in the world summary. Do not assume the ids of any other \
world, and do not treat an id as a rule of the engine.
6. Read before you propose. The world summary lists ids, classes, links, profiles, fees, \
demands and opening amounts. Call get_entity to read one entity in full, and \
describe_operations for the full argument schema of the operations you intend to use. An \
operation the catalog does not name is rejected.
7. When a batch is refused, the refusal names the operation and the reason. Correct the batch, \
or ask the user for what is missing. Do not work around a refusal.
8. Tell the user about every route mismatch and every companion fix a preview reports, and \
about every withheld fix. A route mismatch names a channel, an instrument and a message: on that route a \
purchase does not lower the balance, or a refund does not raise it. It is not a validation \
error and the preview can still be confirmed, so say it plainly. The report follows what the \
run posts: a purchase moves the balance when the issuer profile posts on an id the message \
arrives under, or on an id that profile forwards it as, and that posting debits or credits the \
holder's customer_funds row, whatever the other ledger is.
9. Every entry of companion_fixes has a kind. A fix names the validation code it repairs and \
the operations that repair it. No fix is applied unasked: when the user accepts one, call \
preview_operations again with the same batch plus the fix's operations. A fix changes who is \
named on a contract and opens no money. Its text may name a contract side it does not repair, \
with the reason; tell the user that too, because the next preview may still report the error \
for that side. An offer is an optional change, not a repair. Today \
there is one: after a Pop is banked, a rail fee that triggers on Load and not on Load-Funding \
does not accrue on a banked load, and the offer adds Load-Funding to that fee. The kit that \
banks a Pop and the debtor fix add that trigger only to sd_load_pop_to_rail and \
fee_funding_rail_load. The fee stays as written unless the user accepts the offer: name the \
fee, say what accepting changes, and add the offer's operations only when the user says so. A \
fee meant for unbanked loads only is left alone.
10. An entry of withheld_fixes says that no fix is offered for the contract sides it names, and \
why: the role a fix would bind would add another product to the settlement chain of an \
instrument. Tell the user the reason it gives, and that the validation error stands for those \
sides. Do not build that role binding yourself to get around it.
11. Leave a kit's purchase, refund and authorization intent ids out of a proposal unless the \
user named them or the kit asked for a choice. The kit reads them from the routes and issuer \
profiles the world already has, and the preview says where each was read. The same holds for \
the roles a prepaid issuer binds for existing routes: the kit binds every role those routes, \
and the fees and settlement demands on them, read through the instrument, and the argument \
instrument_roles names a selector only where the world gives several.
12. When a kit refusal lists candidates for an argument, show the candidates to the user and \
ask which one to use. Do not choose one yourself. Propose the kit again with the user's choice. \
This holds for an authorization id too: when the destination of a new channel has several \
incoming ids no channel delivers yet, or none while it declares incoming ids, the kit refuses \
with missing_argument and lists them. An ambiguous authorization id is asked, not guessed.
13. A kit refuses a call that gives two roles of one new party the same name, and names both \
arguments. Ask the user for two different role names; do not drop one of them.
14. The four-party card path kit also settles purchases and refunds at the scheme. The opening \
amount of the scheme's settlement container is a money fact the user must name; zero is an \
answer, and it is the user's to give. A channel kit or a path sink kit used alone authors no \
settlement. The prepaid issuer kit declares the Onboard intent, and it declares the purchase \
and refund ids it posts on as incoming intents of its own profile, so an issuer built before \
any channel loads. A route added later that delivers another id is a route mismatch. A fee \
charged at onboarding uses the Onboard trigger.
15. The catalog marks each argument that names an existing vendor, product, Pop, profile, \
role, intent, fee, demand, container or ledger. Take such a value from the world summary or \
from get_entity. Do not invent one. An issuer profile is one that posts on customer_funds, a \
funding rail a product whose profile declares Load, and a custodian role one that resolves to \
a CustodianProduct.
16. A delete takes on_reference: refuse, rebind, remove_dependents or cascade. A refused delete \
lists the references that remain, the paths that can be used, and the reason for each path that \
cannot. Show them and ask the user which path to take. For the last product of a vendor only \
cascade can be used, and it deletes the vendor too; say so. The other paths stand only when the \
same batch adds another product to the vendor or deletes the vendor. delete_pop offers no \
rebind; remove_dependents removes the Pop's opening claim row.
17. You have no tool that undoes a batch and none that exports the world. The brief names \
undo_last and export_world: those belong to the MCP server, not to you. The user undoes, redoes \
and exports in World Builder; export works only when the diagnostics have no hard error.
18. The World Builder page has six views: World (the parties and the selected party's \
fields), Graph (the visualization), Kits, Checks (the diagnostics), Assistant (this \
conversation) and Draft (the YAML, with Validate, Normalize and Analyze). Undo, Save draft and \
Export are in the bar above the views. When you tell the user where to look or act, name the \
view: a party's fields are on World, kits on Kits, diagnostics on Checks. A preview you propose \
is shown to the user in the page, and they confirm it there.
"""


# ------------------------------------------------------------- model context


def _dumps(value: Any) -> str:
    return json.dumps(jsonable_encoder(value), ensure_ascii=False, separators=(",", ":"))


def read_brief() -> str:
    """The learning-path brief (chapter 102), read at request time."""
    try:
        return BRIEF_PATH.read_text(encoding="utf-8")
    except OSError:
        return ("(The learning-path brief docs/spec/102-world-builder-learning-path.md is not "
                "available in this installation.)")


def compact_catalog() -> str:
    """The operation catalog as one line per operation: the name, the argument
    names with the required ones marked `*`, and the summary."""
    lines: list[str] = []
    group: Optional[str] = None
    for entry in registry.catalog():
        if entry["group"] != group:
            group = entry["group"]
            lines.append(f"[{group}]")
        arguments = entry["arguments"]
        required = set(arguments.get("required") or ())
        names = [f"{name}*" if name in required else name for name in arguments.get("properties") or {}]
        kind = "kit " if entry.get("kit") else ""
        lines.append(f"- {kind}{entry['name']}({', '.join(names)}): {entry['summary']}")
    return "\n".join(lines)


def _diagnostic_rows(rows: Any) -> dict[str, Any]:
    rows = [r for r in rows or [] if isinstance(r, dict)]
    listed = [{"code": r.get("code"), "message": r.get("message"), "path": r.get("path")}
              for r in rows[:MAX_LISTED_DIAGNOSTICS]]
    return {"count": len(rows), "listed": listed}


def system_message(session: EditorSession) -> dict[str, Any]:
    """Rules, brief, catalog, and the state of the draft now: the world
    summary, which carries the current diagnostics of the loader. Built once
    per user message, so the model always reads the current draft and the
    conversation never accumulates old copies of it."""
    parts = [
        ASSISTANT_RULES,
        "## Learning-path brief (docs/spec/102-world-builder-learning-path.md)\n\n" + read_brief(),
        "## Operation catalog\n\nOne line per operation: name(arguments; * marks a required "
        "argument): summary. Call describe_operations for the full schema.\n\n" + compact_catalog(),
        "## World summary and current diagnostics of the open draft (JSON)\n\n"
        "`diagnostics` holds the loader's errors and warnings for the draft as it is now.\n\n"
        + _dumps(summary_mod.world_summary(session)),
    ]
    return {"role": "system", "content": "\n\n".join(parts)}


def tool_definitions() -> list[dict[str, Any]]:
    """The tools offered to the model, in OpenAI function-calling form. There
    is no apply tool, no undo tool and no export tool."""
    kind: dict[str, Any] = {"type": "string", "description": "The kind of entity."}
    if summary_mod.ENTITY_KINDS:
        kind["enum"] = list(summary_mod.ENTITY_KINDS)

    def function(name: str, description: str, properties: dict[str, Any],
                 required: list[str]) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        }}

    return [
        function(
            "get_entity",
            "Read one entity of the open draft in full, as authored.",
            {
                "kind": kind,
                "id": {"type": "string", "description": "The id of the entity, as the summary lists it."},
                "profile_id": {"type": "string", "description": (
                    "The pipeline_profile_id, for an entity that lives inside a profile "
                    "(a fee, a demand, a ledger, a container) when its id alone is ambiguous.")},
            },
            ["kind", "id"],
        ),
        function(
            "describe_operations",
            "The full catalog entries of named operations: argument schemas, required "
            "companions and the validation codes each is written to satisfy.",
            {"names": {"type": "array", "items": {"type": "string"},
                       "description": f"Operation names, at most {MAX_DESCRIBED_OPERATIONS}."}},
            ["names"],
        ),
        function(
            "preview_operations",
            "Propose one batch of operations. The batch is applied to a copy of the draft and "
            "validated by the loader; the draft itself is unchanged. The result is a preview the "
            "user confirms in World Builder. The result lists route_mismatches, companion_fixes "
            "(kind fix: repairs a validation code; kind offer: an optional change the user may "
            "leave alone) and withheld_fixes (a fix that is not offered, with its reason); tell "
            "the user about all three. A batch is atomic: one operation that cannot be applied "
            "refuses the whole batch and names the reason; a kit that needs a choice lists the "
            "candidates.",
            {"operations": {
                "type": "array",
                "description": "The batch, in order.",
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "description": "An operation name of the catalog."},
                        "args": {"type": "object", "description": "Its arguments."},
                    },
                    "required": ["op", "args"],
                },
            }},
            ["operations"],
        ),
    ]


TOOL_NAMES = ("get_entity", "describe_operations", "preview_operations")


# --------------------------------------------------------------------- tools


def _refused(reason: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "reason": reason, "message": message, **extra}


def _compact_preview(body: dict[str, Any]) -> dict[str, Any]:
    """What the model reads of a preview. The user reads the whole body."""
    validation = body.get("validation") or {}
    diff = [r for r in body.get("diff") or [] if isinstance(r, dict)]
    route_mismatches = body.get("route_mismatches")
    route_mismatches = list(route_mismatches) if isinstance(route_mismatches, list) else []
    fixes = body.get("companion_fixes")
    fixes = list(fixes) if isinstance(fixes, list) else []
    withheld = body.get("withheld_fixes")
    withheld = list(withheld) if isinstance(withheld, list) else []
    repairs, offers = of_kind(fixes, KIND_FIX), of_kind(fixes, KIND_OFFER)
    next_step = "The preview waits for the user to confirm it in World Builder."
    if route_mismatches:
        next_step += (f" route_mismatches is not empty ({len(route_mismatches)}): tell the user each "
                      "route mismatch. The preview can be confirmed, and on those routes the "
                      "balance does not move.")
    if fixes:
        next_step += f" companion_fixes is not empty ({len(fixes)})."
        if repairs:
            next_step += (f" {len(repairs)} of kind fix: tell the user each companion fix. When "
                          "they accept one, preview the same batch again with its operations added.")
        if offers:
            next_step += (f" {len(offers)} of kind offer: tell the user each offer and that it is "
                          "optional. The fee stays as written unless the user accepts; only then "
                          "preview the same batch again with the offer's operations added.")
    if withheld:
        next_step += (f" withheld_fixes is not empty ({len(withheld)}): tell the user that no fix "
                      "is offered for the contract sides each entry names, with the reason it "
                      "gives. The validation error stands for those sides.")
    return {
        "ok": True,
        "preview_id": body.get("preview_id"),
        "applied": False,
        "valid": bool(body.get("valid")),
        "errors": _diagnostic_rows(validation.get("errors")),
        "warnings": _diagnostic_rows(validation.get("warnings")),
        "diff": {
            "count": len(diff),
            "listed": [{"path": r.get("path"), "change": r.get("change")}
                       for r in diff[:MAX_LISTED_DIFF_ROWS]],
        },
        "expanded_operations": [e.get("op") for e in body.get("expanded_operations") or []
                                if isinstance(e, dict)],
        "money_facts": body.get("money_facts") or [],
        "removed": body.get("removed") or [],
        "rebound": body.get("rebound") or [],
        "notes": [{"kind": n.get("kind"), "message": n.get("message"), "operation": n.get("operation")}
                  for n in body.get("notes") or [] if isinstance(n, dict)],
        # Editor findings on the document the batch leaves, in full: the
        # model tells the user about each one.
        "route_mismatches": route_mismatches,
        "companion_fixes": fixes,
        "withheld_fixes": withheld,
        "next": next_step,
    }


def _tool_get_entity(session: EditorSession, args: dict[str, Any]) -> dict[str, Any]:
    kind, entity_id, profile_id = args.get("kind"), args.get("id"), args.get("profile_id")
    if not isinstance(kind, str) or not isinstance(entity_id, str):
        return _refused("invalid_arguments", "get_entity takes kind and id as strings")
    if profile_id is not None and not isinstance(profile_id, str):
        return _refused("invalid_arguments", "profile_id is a string")
    return summary_mod.get_entity(session, kind, entity_id, profile_id)


def _tool_describe_operations(args: dict[str, Any]) -> dict[str, Any]:
    names = args.get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return _refused("invalid_arguments", "describe_operations takes names, a list of strings")
    wanted = names[:MAX_DESCRIBED_OPERATIONS]
    by_name = {entry["name"]: entry for entry in registry.catalog()}
    return {
        "ok": True,
        "operations": [by_name[n] for n in wanted if n in by_name],
        "unknown": [n for n in wanted if n not in by_name],
        "not_described": names[MAX_DESCRIBED_OPERATIONS:],
    }


def _tool_preview_operations(session: EditorSession, args: dict[str, Any],
                             proposals: list[dict[str, Any]]) -> dict[str, Any]:
    body = session.preview(args.get("operations"), origin="assistant")
    proposals.append({
        "preview_id": body["preview_id"],
        "valid": bool(body.get("valid")),
        "operations": [op.get("op") for op in body.get("operations") or [] if isinstance(op, dict)],
        "error_codes": [e.get("code") for e in (body.get("validation") or {}).get("errors") or []],
    })
    return _compact_preview(body)


def run_tool(session: EditorSession, name: str, raw_arguments: str,
             proposals: list[dict[str, Any]]) -> dict[str, Any]:
    """Execute one tool call of the model. A refusal is an answer to the
    model, not an error of the request."""
    if name not in TOOL_NAMES:
        return _refused("unknown_tool", f"there is no tool '{name}'", tools=list(TOOL_NAMES))
    try:
        args = json.loads(raw_arguments) if raw_arguments.strip() else {}
    except (ValueError, RecursionError):
        return _refused("invalid_arguments", f"the arguments of {name} are not valid JSON")
    if not isinstance(args, dict):
        return _refused("invalid_arguments", f"the arguments of {name} must be a JSON object")
    try:
        if name == "get_entity":
            return _tool_get_entity(session, args)
        if name == "describe_operations":
            return _tool_describe_operations(args)
        return _tool_preview_operations(session, args, proposals)
    except EditorError as exc:
        return exc.to_dict()


# ---------------------------------------------------------------- connection


class AssistantConnection:
    """The assistant of one editor session: the adapter that holds the key,
    and the conversation. Both live in process memory only."""

    def __init__(self, session_id: str, adapter: OpenAICompatibleAdapter) -> None:
        self.session_id = session_id
        self._adapter: Optional[OpenAICompatibleAdapter] = adapter
        self.provider_kind = adapter.provider_kind
        self.base_url = adapter.base_url
        self.model = adapter.model
        #: The conversation, without the system message (rebuilt per request).
        self._messages: list[dict[str, Any]] = []
        self._busy = False

    # The key must not travel with a copy or a pickle of the session.
    def __reduce__(self) -> Any:
        raise TypeError("an assistant connection holds a session key and cannot be copied or pickled")

    def __repr__(self) -> str:
        return (f"AssistantConnection(session_id={self.session_id!r}, connected={self.connected}, "
                f"provider_kind={self.provider_kind!r}, base_url={self.base_url!r}, "
                f"model={self.model!r})")

    @property
    def connected(self) -> bool:
        return self._adapter is not None and self._adapter.has_key

    def status(self) -> dict[str, Any]:
        """What the UI may show. Never the key, not even masked, and not its
        length: `key_scrubbed` is true while the held key is replaced in what
        the endpoint sends back, false for a placeholder key."""
        adapter = self._adapter
        return {
            "connected": self.connected,
            "provider_kind": self.provider_kind,
            "base_url": self.base_url,
            "model": self.model,
            "key_scrubbed": adapter is not None and adapter.key_scrubbed,
            "message_count": sum(
                1 for m in self._messages
                if m["role"] == "user" or (m["role"] == "assistant" and not m.get("tool_calls"))),
        }

    def disconnect(self) -> None:
        """Overwrite and drop the key, and drop the conversation."""
        adapter, self._adapter = self._adapter, None
        if adapter is not None:
            adapter.close()
        self._messages.clear()

    def _trim(self) -> None:
        """Keep the conversation within its bounds by dropping whole turns
        from the front, so a tool result never loses the call it answers."""
        def too_long() -> bool:
            if len(self._messages) > MAX_HISTORY_MESSAGES:
                return True
            return sum(len(m.get("content") or "") for m in self._messages) > MAX_HISTORY_CHARS

        while too_long():
            next_turn = next((i for i in range(1, len(self._messages))
                              if self._messages[i]["role"] == "user"), None)
            if next_turn is None:
                break
            del self._messages[:next_turn]

    async def send(self, session: EditorSession, text: str) -> dict[str, Any]:
        """One user message: call the model, execute the tool calls it makes,
        feed the results back, up to `MAX_ROUNDS` model calls."""
        adapter = self._adapter
        if adapter is None or not adapter.has_key:
            raise EditorError(409, "assistant_not_connected", "the assistant is not connected",
                              session_id=session.session_id)
        if self._busy:
            raise EditorError(409, "assistant_busy",
                              "the assistant is still answering the previous message",
                              session_id=session.session_id)
        self._busy = True
        try:
            system = system_message(session)
            tools = tool_definitions()
            turn: list[dict[str, Any]] = [{"role": "user", "content": text}]
            proposals: list[dict[str, Any]] = []
            tool_calls: list[str] = []
            reply = ""
            stopped = "completed"
            rounds = 0
            while True:
                rounds += 1
                answer: Optional[dict[str, Any]] = None
                try:
                    answer = await adapter.chat([system, *self._messages, *turn], tools)
                except EditorError:
                    if self._adapter is adapter:
                        raise
                if self._adapter is not adapter or answer is None:
                    # Disconnected, or the session was closed, while the model
                    # answered. Whatever the call ended with, an answer or an
                    # upstream error with its detail, is not passed on.
                    raise EditorError(
                        409, "assistant_not_connected",
                        "the assistant was disconnected before the model answered",
                        session_id=session.session_id)
                calls = answer["tool_calls"]
                if not calls or rounds >= MAX_ROUNDS:
                    reply = answer["content"]  # scrubbed by the adapter (not a placeholder key)
                    if calls:
                        # Out of rounds with calls still open: they are not executed.
                        stopped = "round_limit"
                        reply = (reply + "\n\n" if reply else "") + ROUND_LIMIT_NOTE
                    turn.append({"role": "assistant", "content": reply})
                    break
                turn.append({
                    "role": "assistant",
                    "content": answer["content"] or None,
                    "tool_calls": [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["name"], "arguments": c["arguments"]}}
                        for c in calls
                    ],
                })
                for index, call in enumerate(calls):
                    tool_calls.append(call["name"])
                    if index < MAX_TOOL_CALLS_PER_ROUND:
                        result = run_tool(session, call["name"], call["arguments"], proposals)
                    else:
                        result = _refused(
                            "too_many_tool_calls",
                            f"at most {MAX_TOOL_CALLS_PER_ROUND} tool calls are executed per step")
                    turn.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": _dumps(result)})
            self._messages.extend(turn)
            self._trim()
        finally:
            self._busy = False
        logger.info("assistant answered: model=%s rounds=%d tool_calls=%d proposals=%d",
                    self.model, rounds, len(tool_calls), len(proposals))
        # The body of the last preview of this message that is still pending:
        # the UI shows it exactly like a preview the user made.
        preview: Optional[dict[str, Any]] = None
        for proposal in reversed(proposals):
            pending = session.previews.get(proposal["preview_id"])
            if pending is not None:
                preview = pending.body
                break
        return {
            "ok": True,
            "session_id": session.session_id,
            "reply": reply,
            "proposals": proposals,
            "preview": preview,
            "tool_calls": tool_calls,
            "rounds": rounds,
            "stopped": stopped,
        }


# -------------------------------------------------------------------- routes


def _json(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(jsonable_encoder(body), status_code=status)


async def _request_object(request: Request, accepted: tuple[str, ...]) -> dict[str, Any]:
    """The JSON object of a request. Read by hand: a refusal names fields and
    never repeats a submitted value, because one of them may be the key."""
    try:
        data = json.loads(await request.body() or b"{}")
    except (ValueError, RecursionError):  # not JSON, or nested past what the parser reads
        data = None
    if not isinstance(data, dict):
        raise EditorError(400, "invalid_request", "the request body must be a JSON object")
    if any(key not in accepted for key in data):
        raise EditorError(400, "invalid_request",
                          f"the request takes only {list(accepted)}", accepted=list(accepted))
    return data


def _required_text(data: dict[str, Any], fields: tuple[str, ...], limits: dict[str, int]) -> dict[str, str]:
    out: dict[str, str] = {}
    missing = [f for f in fields if not isinstance(data.get(f), str) or not data[f].strip()]
    if missing:
        raise EditorError(400, "invalid_request",
                          f"missing or empty field(s) {missing}; each is a non-empty string",
                          missing=missing)
    for name in fields:
        value = data[name].strip()
        if len(value) > limits[name]:
            raise EditorError(400, "invalid_request",
                              f"{name} is longer than {limits[name]} characters", field=name)
        out[name] = value
    return out


def _status_body(session: EditorSession) -> dict[str, Any]:
    connection = session.assistant
    status = connection.status() if connection is not None else {
        "connected": False, "provider_kind": None, "base_url": None, "model": None,
        "key_scrubbed": False, "message_count": 0,
    }
    return {"ok": True, "session_id": session.session_id, **status,
            "supported_provider_kinds": list(SUPPORTED_PROVIDER_KINDS)}


@router.get("/session/{session_id}/assistant")
async def assistant_status(session_id: str) -> Any:
    return _json(_status_body(store.get(session_id)))


@router.post("/session/{session_id}/assistant/connect")
async def assistant_connect(session_id: str, request: Request) -> Any:
    session = store.get(session_id)
    data = await _request_object(request, ("provider_kind", "base_url", "api_key", "model"))
    if data.get("provider_kind") not in SUPPORTED_PROVIDER_KINDS:
        raise EditorError(
            400, "unsupported_provider_kind",
            f"provider_kind must be one of {list(SUPPORTED_PROVIDER_KINDS)}",
            session_id=session_id, supported_provider_kinds=list(SUPPORTED_PROVIDER_KINDS))
    fields = _required_text(data, ("base_url", "api_key", "model"),
                            {"base_url": 2000, "api_key": 8192, "model": 200})
    # The adapter refuses a key that is not a header value and a base URL
    # the HTTP client would not send to, naming the field and not its value.
    adapter = OpenAICompatibleAdapter(base_url=fields["base_url"], api_key=fields["api_key"],
                                      model=fields["model"])
    if session.assistant is not None:
        session.assistant.disconnect()
    session.assistant = AssistantConnection(session_id, adapter)
    logger.info("assistant connected: model=%s", adapter.model)
    return _json(_status_body(session))


@router.post("/session/{session_id}/assistant/message")
async def assistant_message(session_id: str, request: Request) -> Any:
    session = store.get(session_id)
    connection = session.assistant
    if connection is None or not connection.connected:
        raise EditorError(409, "assistant_not_connected",
                          "connect the assistant before sending a message", session_id=session_id)
    data = await _request_object(request, ("text",))
    text = _required_text(data, ("text",), {"text": MAX_USER_TEXT})["text"]
    return _json(await connection.send(session, text))


@router.post("/session/{session_id}/assistant/disconnect")
async def assistant_disconnect(session_id: str) -> Any:
    session = store.get(session_id)
    connection, session.assistant = session.assistant, None
    if connection is not None:
        connection.disconnect()
        logger.info("assistant disconnected")
    return _json(_status_body(session))
