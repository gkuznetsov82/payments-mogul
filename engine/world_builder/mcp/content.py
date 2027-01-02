"""Resources and prompts of the World Builder MCP server (spec 101 §Resources
and prompts, spec 102, ADR-0012 decision 23).

Another AI tool learns Payments Mogul from these, not from the repository:

- `payments-mogul://brief`                       the text of chapter 102
- `payments-mogul://operations`                  the operation catalog
- `payments-mogul://session/{session_id}/summary` what `get_world_summary` returns

and from three workflow prompts: `design_world`, `add_party`,
`fee_from_document`. Nothing here carries a rate, a world's ids or a file
from a vault.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError
from engine.world_builder.mcp.protocol import INTERNAL_ERROR, INVALID_PARAMS, RESOURCE_NOT_FOUND, RpcError
from engine.world_builder.mcp.tools import ToolHost, result_text, summary_body

URI_SCHEME = "payments-mogul"
BRIEF_URI = "payments-mogul://brief"
OPERATIONS_URI = "payments-mogul://operations"
SESSION_SUMMARY_TEMPLATE = "payments-mogul://session/{session_id}/summary"
_SESSION_SUMMARY_RE = re.compile(r"^payments-mogul://session/([^/?#]+)/summary$")

#: Chapter 102 in the checkout this module runs from. Read at request time, so
#: the resource is the file as it is now.
BRIEF_PATH = Path(__file__).resolve().parents[3] / "docs" / "spec" / "102-world-builder-learning-path.md"


def session_summary_uri(session_id: str) -> str:
    return SESSION_SUMMARY_TEMPLATE.replace("{session_id}", session_id)


# ------------------------------------------------------------------ resources


def list_resources(host: ToolHost) -> list[dict[str, Any]]:
    resources: list[dict[str, Any]] = [
        {
            "uri": BRIEF_URI,
            "name": "brief",
            "title": "Payments Mogul World Builder brief",
            "description": (
                "What Payments Mogul World Builder is and how to work with it: sessions, previews, "
                "confirmation, parties, money facts, fees. Read it before the first tool call."),
            "mimeType": "text/markdown",
        },
        {
            "uri": OPERATIONS_URI,
            "name": "operations",
            "title": "Operation catalog",
            "description": (
                "Every named operation and kit with its argument schema, required companions and "
                "validation codes: of the open session, or the blank catalog when none is open."),
            "mimeType": "application/json",
        },
    ]
    for session in host.open_sessions():
        resources.append({
            "uri": session_summary_uri(session.session_id),
            "name": f"session-summary-{session.session_id}",
            "title": f"World summary of session {session.session_id} ({session.label})",
            "description": "The same summary get_world_summary returns for this session.",
            "mimeType": "application/json",
        })
    return resources


def list_resource_templates() -> list[dict[str, Any]]:
    return [{
        "uriTemplate": SESSION_SUMMARY_TEMPLATE,
        "name": "session-summary",
        "title": "World summary of a session",
        "description": "The same summary get_world_summary returns, for the session with this id.",
        "mimeType": "application/json",
    }]


def read_brief() -> str:
    """The exact text of chapter 102."""
    try:
        return BRIEF_PATH.read_bytes().decode("utf-8")
    except OSError:
        raise RpcError(
            RESOURCE_NOT_FOUND,
            "the brief is docs/spec/102-world-builder-learning-path.md of the Payments Mogul "
            "checkout, and this installation does not have that file",
            {"uri": BRIEF_URI})


def read_resource(host: ToolHost, uri: Any) -> dict[str, Any]:
    """One `contents` entry for `resources/read`."""
    if not isinstance(uri, str) or not uri:
        raise RpcError(INVALID_PARAMS, "resources/read requires 'uri' (a string)")
    if uri == BRIEF_URI:
        return {"uri": uri, "mimeType": "text/markdown", "text": read_brief()}
    if uri == OPERATIONS_URI:
        session_id = host.catalog_session_id()
        return {"uri": uri, "mimeType": "application/json",
                "text": result_text(host.store.operations(session_id))}
    match = _SESSION_SUMMARY_RE.match(uri)
    if match:
        try:
            body = summary_body(host.session(match.group(1)))
        except EditorError as exc:
            code = RESOURCE_NOT_FOUND if exc.status == 404 else INTERNAL_ERROR
            raise RpcError(code, exc.message, {"uri": uri, **exc.to_dict()})
        return {"uri": uri, "mimeType": "application/json", "text": result_text(body)}
    raise RpcError(RESOURCE_NOT_FOUND, f"Resource not found: {uri}", {"uri": uri})


# -------------------------------------------------------------------- prompts

# Spec 97 §Assistant rules and spec 102 §How to work, as instructions to the
# model of whatever host reads the prompt.
WORKING_RULES = """\
How to work with World Builder (chapters 97, 101, 102 and 104):

1. Read the resource payments-mogul://brief first, if you have not read it in this conversation.
2. Open a session with open_session, or call it with no source to attach to the draft the editor UI has open. Then read get_world_summary and list_diagnostics. Use get_entity for one entity in full. Do not ask for the whole YAML.
3. Read list_operations for the operation catalog. A change is a list of named operations sent to preview_operations. Do not write or return a replacement YAML document as the edit.
4. A preview changes nothing. Show the user what it would change: the diff, what it removes or rebinds, the money facts it names, its notes, and the validation codes it returns. Each note carries kind, message and operation. Cite those codes. Do not declare a world valid yourself; only the loader's report says so. A draft may stay invalid while a multi-step change is in progress. An export may not.
5. Tell the user about every entry of route_mismatches and companion_fixes in the preview before you ask for confirmation. A route mismatch names a channel, an instrument and a message: on that route a purchase does not lower the balance, or a refund does not raise it. It is not a validation error, so a valid world can still have one. The report follows what the run posts: a purchase moves the balance when the issuer profile posts on an id the message arrives under, or on an id that profile forwards it as, and that posting debits or credits the holder's customer_funds row, whatever the other ledger is. Every entry of companion_fixes has a kind. A companion fix of kind fix names the validation code it repairs and the operations that repair it. Nothing applies a fix unasked: if the user accepts it, preview the same batch again with the fix's operations added. A fix changes who is named on a contract and opens no money. Its text may name a contract side it does not repair, with the reason; tell the user that too, because the next preview may still report the error for that side.
6. An entry of companion_fixes of kind offer is an optional change, not a repair, and it has no validation code. After a Pop is banked, a rail fee that triggers on Load and not on Load-Funding does not accrue on a banked load. The kit that banks a Pop and the debtor fix add that trigger only to sd_load_pop_to_rail and fee_funding_rail_load. The preview names each other such fee and offers to add Load-Funding to it. The fee stays as written unless the user accepts the offer: name the fee, say what accepting changes, and add the offer's operations to the batch only when the user says so. A fee meant for unbanked loads only is left alone. Accepting changes no opening amount and no payment source.
7. withheld_fixes lists each fix that is not offered, with the validation code, a stable reason and a text. The reason would_add_product_to_settlement_chain means that the role the fix would bind would add another product to the settlement chain of an instrument. Tell the user that no fix is offered for the contract sides the entry names, and why; the validation error stands for those sides. Do not build that role binding yourself to get around it.
8. Ask the user to confirm. Call apply_preview only after the user confirmed that preview: with confirm true, or with the confirm_token the editor UI issued for it. An apply without confirmation is refused.
9. undo_last reverses the last applied batch. Tell the user which batch that is and call it only after the user confirmed the undo, with confirm true and the revision the session reported last. If it is refused as stale, the draft changed since you read it: say so and ask again. Redo is in the editor UI.
10. A refused tool call returns ok false, a stable reason and a message, and no document. confirmation_required refuses an apply or an undo that was not confirmed; export_refused refuses an export the loader would reject and lists the blocking errors. Any other refusal carries the reason the session or the operation gave. Read the reason and the message, tell the user, and do not work around a refusal.
11. Before you propose a party or an operation that opens or pays money, the user must have named every money fact: the profile and field, the holder, the opening amount, the payment source, and the runtime resolution. Ask for each one that is missing. Do not pick a container because its name looks right, and do not make up an amount.
12. Leave a kit's purchase, refund and authorization intent ids out of a proposal unless the user named them or the kit asked for a choice: the kit reads them from the routes and issuer profiles the world already has, and the preview says where each was read. The same holds for the roles a prepaid issuer binds for existing routes: the kit binds every role those routes, and the fees and settlement demands on them, read through the instrument, and the argument instrument_roles names a selector only where the world gives several. When a kit refusal lists candidates for an argument, show them to the user and ask which one to use; do not choose for them. An ambiguous authorization id is asked, not guessed: when existing routes give no single authorization id and the destination has several incoming ids no channel delivers yet, or none while it declares incoming ids, the kit refuses with missing_argument and lists the destination's ids.
13. Two roles of one party a kit creates may not share a name. A kit call that gives two role arguments of one new party the same name is refused and names both arguments. Ask the user for two different names; do not drop one binding.
14. The four-party card path kit also settles purchases and refunds at the scheme. The opening amount of the scheme's settlement container is a money fact the user must name; zero is an answer, and it is the user's to give. A channel kit or a path sink kit used alone authors no settlement.
15. The prepaid issuer kit declares the Onboard intent. A fee charged at onboarding uses the Onboard trigger. An issuer kit also declares the ids it posts on: its purchase and refund intent ids are incoming intents of its own profile with no onward route, so an issuer built before any channel loads. A route added later that delivers a different id is a route mismatch; tell the user.
16. The catalog marks each argument that names an existing vendor, product, Pop, profile, role, intent, fee, demand, container or ledger. Take such a value from the world: list_operations called with group or names lists the entries of the open session under helpers.references. Do not invent one. Where the mark has a where condition, take an entry that meets it: an issuer profile has posts_customer_funds true, a funding rail is a product with declares_load true, and a custodian_role is a role whose resolves_to_class is CustodianProduct.
17. A delete takes on_reference: refuse, rebind, remove_dependents or cascade. A refused delete lists the references that remain, the paths that can be used, and the reason for each path that cannot. Show them and ask the user which path to take. For the last product of a vendor only cascade can be used, and it deletes the vendor too; say so before the user confirms. The other paths stand only when the same batch adds another product to the vendor or deletes the vendor. delete_pop offers no rebind; remove_dependents removes the Pop's opening claim row.
18. An id you suggest is an ordinary authored id the user may change. No vendor, product or Pop id is a rule of the world.
19. Offer save_draft when the work will continue later. export_world returns the normalized YAML only when the diagnostics have no hard error; when it is refused, tell the user the errors it lists. It writes no file.
20. World Builder calls no other MCP server. If another server in this host has numbers the user wants to use, read them there and pass them as ordinary operation arguments.
21. The World Builder page has six views: World (the home: the parties and the selected party's fields), Graph (the visualization), Kits, Checks (the diagnostics), Assistant and Draft (the YAML, with Validate, Normalize and Analyze). Undo, Save draft and Export are in the bar above the views. When the page shares your session and you tell the user where to look or confirm, name the view.
"""

MONEY_FACTS = (
    "the profile and field",
    "the holder",
    "the opening amount",
    "the payment source",
    "the runtime resolution",
)

FEE_DOCUMENT_TOOLS = (
    "ingest_local_document", "list_catalogues", "search_catalogue", "get_catalogue_entry",
    "link_billing_extract", "propose_fee_template", "preview_fee_template_import",
)


def list_prompts() -> list[dict[str, Any]]:
    return [
        {
            "name": "design_world",
            "title": "Design a world",
            "description": (
                "Start from the brief, read the summary and diagnostics, propose operations with "
                "preview_operations, report route mismatches and companion fixes (with the offers "
                "the user may leave alone and the fixes that are withheld), and wait for the user "
                "to confirm."),
            "arguments": [
                {"name": "goal", "description": "What the user wants the world to be, in their words.", "required": False},
                {"name": "session_id", "description": "An open session to work on. Omit to open or attach to one.", "required": False},
            ],
        },
        {
            "name": "add_party",
            "title": "Add one party",
            "description": (
                "Create one kit party (a custodian bank, a prepaid issuer, a funding rail, a path "
                "sink, a channel, a four-party card path, a banked Pop, a link) and name any "
                "missing money facts first."),
            "arguments": [
                {"name": "kind", "description": "The kit or party kind: a kit name from list_operations, or a plain word such as issuer, bank, rail, channel or Pop.", "required": True},
                {"name": "session_id", "description": "An open session to work on. Omit to open or attach to one.", "required": False},
            ],
        },
        {
            "name": "fee_from_document",
            "title": "Fee schedule from a document",
            "description": (
                "Turn a processor contract, a billing sample or a scheme pricing manual into the fee "
                "schedule of one agent with the local fee-document workflow of chapter 99. "
                "Confidential documents stay local."),
            "arguments": [
                {"name": "party", "description": "The agent whose fee schedule the document describes, as the user names it.", "required": False},
                {"name": "session_id", "description": "An open session to work on. Omit to open or attach to one.", "required": False},
            ],
        },
    ]


def _user_message(text: str) -> dict[str, Any]:
    return {"role": "user", "content": {"type": "text", "text": text}}


def _session_line(session_id: Optional[str]) -> str:
    if session_id:
        return f"Work on the open session `{session_id}`."
    return ("Call open_session: with no source it attaches to the draft the editor UI has open, "
            "or opens an empty session and says so. Ask the user which template, draft or file to "
            "start from when that is not clear.")


def _kits() -> list[dict[str, Any]]:
    return [e for e in registry.catalog() if e.get("kit")]


def _matching_kits(kind: str) -> list[dict[str, Any]]:
    """Kits the catalog names for a kit name or a plain party word."""
    wanted = re.sub(r"[^a-z0-9]+", "_", kind.strip().lower()).strip("_")
    if not wanted:
        return []
    kits = _kits()
    exact = [k for k in kits if k.get("name") in (wanted, f"kit_{wanted}")]
    if exact:
        return exact
    return [k for k in kits if wanted in str(k.get("name", ""))]


def _design_world(args: dict[str, str]) -> dict[str, Any]:
    goal = (args.get("goal") or "").strip()
    lines = [
        "Help me design a Payments Mogul world in World Builder.",
        f"What I want: {goal}" if goal else "Ask me what I want the world to be before you propose anything.",
        "",
        _session_line(args.get("session_id")),
        "",
        WORKING_RULES,
        "Work in small confirmed batches: one party or one change at a time. After each applied batch, "
        "read list_diagnostics again and tell me which hard errors remain and which operation closes each. "
        "When a preview carries an offer, ask me; the fee stays as written unless I accept. When it carries a "
        "withheld fix, tell me the reason. "
        "If a batch I confirmed turns out wrong, offer to undo it. When the diagnostics have no hard error "
        "left and I ask for the file, call export_world and give me the YAML.",
    ]
    return {
        "description": "Design a world: brief, summary, previewed operations, route mismatches and "
                       "companion fixes, user confirmation, undo and export.",
        "messages": [_user_message("\n".join(lines))],
    }


def _add_party(args: dict[str, str]) -> dict[str, Any]:
    kind = (args.get("kind") or "").strip()
    if not kind:
        raise RpcError(INVALID_PARAMS, "prompt add_party requires the argument 'kind'")
    lines = [
        f"Add one party to my Payments Mogul world: {kind}.",
        "",
        _session_line(args.get("session_id")),
        "",
    ]
    matches = _matching_kits(kind)
    kits = _kits()
    if matches:
        lines.append("The operation catalog has this kit for it:" if len(matches) == 1
                     else "The operation catalog has these kits for it; ask me which one I mean:")
        for kit in matches:
            required = (kit.get("arguments") or {}).get("required") or []
            lines.append(f"- `{kit.get('name')}`: {kit.get('summary')}")
            if required:
                lines.append(f"  Required arguments: {', '.join(required)}.")
        lines.append("Read its full argument schema with list_operations (names) before you propose it.")
    elif kits:
        lines.append("No kit of the catalog is named like that. The kits are: "
                     + ", ".join(f"`{k.get('name')}`" for k in kits)
                     + ". Ask me which one I mean, or use primitive operations from list_operations.")
    else:
        lines.append("Read list_operations to find the kit or the primitive operations for this party.")
    lines += [
        "",
        "A kit is one batch of primitive operations; the preview shows the expanded batch and I confirm it as a whole. "
        "Kit defaults are suggestions, not constants.",
        "",
        "Leave the kit's intent ids out unless I named them: the kit reads them from the world. If the preview is "
        "refused because the world gives several candidates, list them and ask me which one to use. That holds "
        "for an authorization id too: ask me, do not guess. If the kit refuses because two roles of the new "
        "party share a name, tell me both arguments and ask for two names.",
        "",
        "Before you preview a party that opens or pays money, check that I have named, for every amount it writes: "
        + "; ".join(MONEY_FACTS) + ". Ask me for each missing fact. If the preview is refused for a missing money "
        "fact or a missing companion, tell me which one it names and ask for it; do not fill it in yourself.",
        "",
        "When the preview succeeds, tell me every route mismatch and every companion fix it reports before you ask "
        "me to confirm. An entry of kind offer is optional: name the fee it would change and leave the fee as "
        "written unless I accept. If the preview lists a withheld fix, tell me that no fix is offered and the "
        "reason it gives.",
        "",
        WORKING_RULES,
    ]
    return {
        "description": f"Add one party ({kind}) with a kit and name any missing money facts.",
        "messages": [_user_message("\n".join(lines))],
    }


def _fee_from_document(args: dict[str, str]) -> dict[str, Any]:
    party = (args.get("party") or "").strip()
    lines = [
        "Help me turn a fee document into the fee schedule of "
        + (f"this agent of my Payments Mogul world: {party}." if party else "one agent of my Payments Mogul world. Ask me which agent."),
        "",
        "The workflow is chapter 99: a local parser reads the document into a structured catalogue, I select "
        "rows, the rows become a fee template, and the template is imported through the ordinary preview. "
        "Its tools (" + ", ".join(FEE_DOCUMENT_TOOLS) + ") arrive with a later delivery. If this server does "
        "not list them in tools/list, say so and do not pretend to have parsed anything.",
        "",
        "Confidential documents stay local. Do not ask me to paste a contract, a billing sample or a scheme "
        "manual into this conversation or into the repository, and do not read such a file yourself. You see "
        "the structured rows I select, not the raw document, unless I opt in for this session.",
        "",
        "Until those tools are served, the only way to enter a fee is by hand: I name each line I choose to "
        "share, and you propose it as an ordinary fee with the catalog's fee operations (add_fee, "
        "set_fee_price) on a trigger the profile already handles, using count_cost, amount_percentage, or "
        "both. Take every number from me. Do not supply a rate from memory. A prepaid issuer built by its "
        "kit declares the Onboard intent, and a fee charged at onboarding uses the Onboard trigger. A line that needs a tier, a "
        "periodic trigger or a filter cannot run in the current contract: say that it is parked and why. "
        "Interchange is outside this World Builder delivery.",
        "",
        _session_line(args.get("session_id")),
        "",
        WORKING_RULES,
    ]
    return {
        "description": "Fee schedule from a local document (chapter 99); confidential documents stay local.",
        "messages": [_user_message("\n".join(lines))],
    }


_PROMPTS = {
    "design_world": _design_world,
    "add_party": _add_party,
    "fee_from_document": _fee_from_document,
}


def get_prompt(name: Any, arguments: Any) -> dict[str, Any]:
    if not isinstance(name, str) or name not in _PROMPTS:
        raise RpcError(INVALID_PARAMS, f"Unknown prompt: {name!r}; the prompts are {sorted(_PROMPTS)}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise RpcError(INVALID_PARAMS, "prompt 'arguments' is an object of strings")
    declared = {a["name"] for p in list_prompts() if p["name"] == name for a in p["arguments"]}
    unknown = sorted(k for k in arguments if k not in declared)
    if unknown:
        raise RpcError(INVALID_PARAMS, f"prompt {name} does not take {unknown}; its arguments are {sorted(declared)}")
    return _PROMPTS[name]({k: str(v) for k, v in arguments.items() if v is not None})
