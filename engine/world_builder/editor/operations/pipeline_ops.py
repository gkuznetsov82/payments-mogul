"""Pipeline profile operations (spec 97 §Pipeline profiles).

`create_pipeline`, `create_profile`, `clone_profile`, and for one profile the
add / update / delete of its rule lists: intents and destinations, ledgers and
posting rules, containers and asset transfers, fee sequences and fees,
settlement-demand sequences and demands, payment policies, ledger maps, and
the non-payment steps of one fee or one demand.

Every operation but the first three takes `pipeline_profile_id`. A rule that
has an id of its own is addressed by it (`intent_id`, `ledger_ref`,
`container_ref`, `sequence_id`, `fee_id`, `settlement_demand_id`). A rule
that has none is addressed by its natural key:

- a destination: `intent_id` plus `destination_role` and `outgoing_intent_id`,
  or plus `index` (zero-based in that intent's `destinations`);
- a posting rule or an asset transfer: `trigger_id` (plus `occurrence` when
  several rules of the profile share the trigger), or `index` (zero-based in
  the list);
- a payment policy: `applies_to_category`;
- a ledger map: `ledger_ref`;
- a non-payment step: the contract (`fee_id` or `settlement_demand_id`) plus
  `index` (zero-based in its `non_payment_sequence`).

The operations refuse what chapter 97 says an operation refuses: a missing
id, a taken id, a reserved outgoing intent id, a synchronous destination that
is not `same_day`, a `plus_x` policy without its offset, a side that is not
exactly one of a container and a claim, a contract without an amount driver,
and a non-payment step the step contract forbids. Whether a role is bound, a
ref is declared or a trigger exists is the loader's to report after the batch:
a draft may be invalid.

This family writes rules, not opening amounts, so it names no money fact.
Renames, the deletes that follow §Delete (profile, intent, ledger, container,
sequences, fee, demand) and the pricing `set_*` operations live in their own
families.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable, Optional

from pydantic import ValidationError

from engine.config.models import (
    NON_PAYMENT_EVENT_TYPES,
    NON_PAYMENT_RECURRENCE_ANCHORS,
    RESERVED_INTENT_IDS,
    NonPaymentStepConfig,
)
# The token sets of chapter 40 are read from the schema, so the catalog and
# the loader cannot name different sets.
from engine.config.models import (
    _CURRENCY_MODES as CURRENCY_MODES,
    _INVOICE_CATEGORIES as INVOICE_CATEGORIES,
    _ROUTING_COMPLETION_MODES as ROUTING_COMPLETION_MODES,
    _VALUE_DATE_POLICIES as VALUE_DATE_POLICIES,
)
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    BOOLEAN, INTEGER, NUMBER, OBJECT, ON_REFERENCE, STRING, OpContext,
    array_of, described, enum, operation,
)

_GROUP = "pipeline"
_SCHEMA_VERSION = "v3_runtime"
_SYNCHRONOUS = "synchronous"
_SAME_DAY = "same_day"
_PLUS_X = "plus_x"

#: The rule lists of a profile, in chapter 40 order.
_RULE_LISTS = (
    "transaction_intents",
    "ledger_construction",
    "posting_rules",
    "value_container_construction",
    "asset_transfer_rules",
    "fee_sequences",
    "settlement_demand_sequences",
    "settlement_payment_policies",
    "ledger_value_container_map",
)

_CODE = re.compile(r"\bE_[A-Z0-9_]+\b")


# ------------------------------------------------------------------ refusals


def _refuse(reason: str, message: str, *, codes: Iterable[str] = (), **details: Any) -> OperationError:
    codes = list(codes)
    if codes:
        details["codes"] = codes
    return OperationError(reason, message, details=details)


def _taken(kind: str, entity_id: Any, *codes: str, **details: Any) -> OperationError:
    err = d.in_use(kind, entity_id)
    err.details.update(details)
    if codes:
        err.details["codes"] = list(codes)
    return err


def _require_id(op: str, name: str, value: Any) -> None:
    """A new entity takes a stable id: not an empty or whitespace-only string."""
    d.require_id(value, f"{op}: {name}", argument=name)


def _only_known(op: str, given: dict[str, Any], known: Iterable[str], where: str) -> None:
    """Refuse a key the nested object does not have, so a misnamed field is
    told instead of written (the registry checks only top-level names)."""
    known = list(known)
    unknown = sorted(k for k in given if k not in known)
    if unknown:
        raise _refuse(
            "unknown_argument", f"{op}: {where} has unknown key(s) {unknown}; it takes {known}",
            unknown=unknown, accepted=known, argument=where)


def _require_offset(
    op: str, policy: Any, offset: Any, policy_field: str, offset_field: str,
    code: str = "E_VALUE_DATE_OFFSET_REQUIRED",
) -> None:
    """Chapter 40 §Value-date offset rules: a `plus_x` policy needs its offset."""
    if isinstance(policy, str) and _PLUS_X in policy and offset is None:
        raise _refuse(
            "missing_required_field",
            f"{op}: {policy_field} '{policy}' needs {offset_field}",
            codes=(code,), missing=[offset_field])


# ------------------------------------------------------------------- lookups


def _profile(ctx: OpContext, args: dict[str, Any]) -> dict[str, Any]:
    d.require_pipeline(ctx.doc)
    return d.require_profile(ctx.doc, args["pipeline_profile_id"])


def _pid(profile: dict[str, Any]) -> Any:
    return profile.get("pipeline_profile_id")


def _path(profile: dict[str, Any], tail: str) -> str:
    """A path in the form the preview diff uses."""
    return f"pipeline.pipeline_profiles[{_pid(profile)}].{tail}"


def _rows(profile: dict[str, Any], key: str) -> list[Any]:
    return d.profile_list(profile, key, create=True)


def _find_row(rows: list[Any], key: str, value: Any) -> Optional[dict[str, Any]]:
    return next((r for r in rows if isinstance(r, dict) and r.get(key) == value), None)


def _require_row(profile: dict[str, Any], list_key: str, key: str, value: Any, kind: str) -> dict[str, Any]:
    row = _find_row(d.profile_list(profile, list_key), key, value)
    if row is None:
        raise d.not_found(kind, value, pipeline_profile_id=_pid(profile))
    return row


def _require_unused_row(profile: dict[str, Any], list_key: str, key: str, value: Any, kind: str) -> None:
    if _find_row(d.profile_list(profile, list_key), key, value) is not None:
        raise _taken(kind, value, pipeline_profile_id=_pid(profile))


def _locate_by_trigger(
    op: str, rows: list[Any], args: dict[str, Any], kind: str, profile: dict[str, Any],
) -> int:
    """The position of a rule that has no id: `trigger_id` (plus `occurrence`
    among the rules of that trigger), or `index` in the list."""
    index, trigger, occurrence = args.get("index"), args.get("trigger_id"), args.get("occurrence")
    if (index is None) == (trigger is None):
        raise _refuse(
            "invalid_argument", f"{op}: address the {kind} by exactly one of trigger_id or index",
            argument="trigger_id")
    if index is not None:
        if occurrence is not None:
            raise _refuse(
                "invalid_argument", f"{op}: occurrence goes with trigger_id, not with index",
                argument="occurrence")
        if not 0 <= index < len(rows) or not isinstance(rows[index], dict):
            raise d.not_found(kind, f"index {index}", pipeline_profile_id=_pid(profile), count=len(rows))
        return index
    matches = [i for i, r in enumerate(rows) if isinstance(r, dict) and r.get("trigger_id") == trigger]
    if not matches:
        raise d.not_found(kind, trigger, pipeline_profile_id=_pid(profile))
    if occurrence is None:
        if len(matches) > 1:
            raise _refuse(
                "invalid_argument",
                f"{op}: {len(matches)} {kind}s of profile '{_pid(profile)}' have trigger_id "
                f"'{trigger}'; give occurrence (0..{len(matches) - 1}) or index (one of {matches})",
                argument="occurrence", indexes=matches)
        return matches[0]
    if not 0 <= occurrence < len(matches):
        raise d.not_found(
            kind, f"{trigger} occurrence {occurrence}", pipeline_profile_id=_pid(profile),
            indexes=matches)
    return matches[occurrence]


def _update(
    op: str, target: dict[str, Any], args: dict[str, Any], fields: Iterable[str], *,
    renamed: Iterable[tuple[str, str]] = (), other: Iterable[str] = (),
) -> set[str]:
    """Write the fields an update names, remove the ones `clear` names, and
    return the field names touched. `renamed` maps an argument name to the
    field it writes (`new_trigger_id` writes `trigger_id`). `other` names the
    arguments the caller writes itself; one of them given is also a change."""
    fields = list(fields)
    renamed = list(renamed)
    other = list(other)
    values = {f: args[f] for f in fields if args.get(f) is not None}
    for arg, field_name in renamed:
        if args.get(arg) is not None:
            values[field_name] = args[arg]
    clear = list(args.get("clear") or [])
    if not values and not clear and not any(args.get(name) is not None for name in other):
        accepted = [arg for arg, _ in renamed] + other + fields + ["clear"]
        raise _refuse("nothing_to_change", f"{op}: give at least one of {accepted}", accepted=accepted)
    both = sorted(set(values) & set(clear))
    if both:
        raise _refuse(
            "invalid_argument", f"{op}: {both} cannot be both set and cleared", argument="clear")
    d.set_fields(target, values, list(values))
    for name in clear:
        target.pop(name, None)
    return set(values) | set(clear)


def _not_set_and_cleared(op: str, args: dict[str, Any], name: str) -> None:
    if args.get(name) is not None and name in (args.get("clear") or []):
        raise _refuse(
            "invalid_argument", f"{op}: ['{name}'] cannot be both set and cleared", argument="clear")


def _reorder(row: dict[str, Any], order: Iterable[str]) -> None:
    """Put the keys of `order` first, in that order; other keys keep theirs."""
    order = [k for k in order if k in row]
    items = [(k, row[k]) for k in order] + [(k, v) for k, v in row.items() if k not in order]
    row.clear()
    row.update(items)


def _ordered(values: dict[str, Any], order: Iterable[str]) -> dict[str, Any]:
    """The given values (None means not given) as a new mapping in chapter 40
    field order."""
    return {k: copy.deepcopy(values[k]) for k in order if values.get(k) is not None}


def _clear_param(names: Iterable[str]) -> dict[str, Any]:
    names = list(names)
    return array_of(
        enum(names),
        f"Optional fields to remove from the rule, so the loader default applies: any of {names}. "
        "A field cannot be both set and cleared.")


# ------------------------------------------------------------- param fragments

_PROFILE_ID = described(STRING, "pipeline_profile_id of the profile to change")


def _policy(description: str) -> dict[str, Any]:
    return enum(VALUE_DATE_POLICIES, description)


# A nested object whose keys chapter 40 fixes declares `additionalProperties:
# False`: the registry then refuses a misnamed key instead of writing a key the
# loader would ignore.
_CLAIM_END = {
    "type": "object",
    "properties": {
        "custodian_role": described(STRING, "Role the owning product binds to a CustodianProduct"),
        "claim_ref": described(STRING, "The owning product's reference for its claim at that custodian"),
    },
    "required": ["custodian_role", "claim_ref"],
    "additionalProperties": False,
}

_COUNT_COST = {
    "type": "object",
    "properties": {
        "amount": described(NUMBER, "Amount charged per counted transaction"),
        "currency": described(STRING, "ISO 4217 alpha-3 code"),
    },
    "required": ["amount", "currency"],
    "additionalProperties": False,
}

_AMOUNT = {
    "anyOf": [
        {"type": "number"},
        {"type": "object",
         "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}},
         "required": ["amount"],
         "additionalProperties": False},
    ],
}

_OCCURRENCE = described(
    INTEGER,
    "With trigger_id, when several rules of the profile share that trigger: which one, "
    "zero-based among them")
_ON_REFERENCE = described(
    ON_REFERENCE,
    "Accepted because every delete takes it (spec 97 §Delete). Nothing names this rule by "
    "id, so no reference can remain and every value removes the rule.")


# ------------------------------------------------------- pipeline and profiles


@operation(
    "create_pipeline",
    group=_GROUP,
    summary=(
        "Add the pipeline section with pipeline_schema_version v3_runtime when the document "
        "has none."
    ),
    codes=("E_PIPELINE_SCHEMA_VERSION_INVALID",),
)
def create_pipeline(ctx: OpContext, args: dict[str, Any]) -> None:
    if d.pipeline(ctx.doc) is not None:
        raise _refuse(
            "nothing_to_change", "create_pipeline: the document already has a pipeline section")
    ctx.doc["pipeline"] = {"pipeline_schema_version": _SCHEMA_VERSION, "pipeline_profiles": []}


def _require_unused_profile_id(doc: dict[str, Any], profile_id: str) -> None:
    if d.find_profile(doc, profile_id) is not None:
        raise _taken("pipeline profile", profile_id, "E_PIPELINE_PROFILE_DUPLICATE")


@operation(
    "create_profile",
    group=_GROUP,
    summary="Add a pipeline profile with the given id and empty rule lists.",
    params={
        "pipeline_profile_id": described(STRING, "Id of the new profile; unused in the document"),
    },
    required=("pipeline_profile_id",),
    companions=(
        "create_pipeline when the document has no pipeline section",
        "bind_pipeline_profile on each product that runs the profile",
    ),
    codes=("E_PIPELINE_PROFILE_DUPLICATE", "E_PIPELINE_PROFILE_NOT_FOUND"),
)
def create_profile(ctx: OpContext, args: dict[str, Any]) -> None:
    profile_id = args["pipeline_profile_id"]
    _require_id("create_profile", "pipeline_profile_id", profile_id)
    pipeline = d.require_pipeline(ctx.doc)
    _require_unused_profile_id(ctx.doc, profile_id)
    profile: dict[str, Any] = {"pipeline_profile_id": profile_id}
    for key in _RULE_LISTS:
        profile[key] = []
    pipeline["pipeline_profiles"].append(profile)


@operation(
    "clone_profile",
    group=_GROUP,
    summary="Copy a pipeline profile, with every rule it holds, under a new id.",
    params={
        "pipeline_profile_id": described(STRING, "Id of the profile to copy"),
        "new_pipeline_profile_id": described(STRING, "Id of the copy; unused in the document"),
    },
    required=("pipeline_profile_id", "new_pipeline_profile_id"),
    companions=("bind_pipeline_profile on each product that runs the copy",),
    codes=("E_PIPELINE_PROFILE_DUPLICATE", "E_PIPELINE_PROFILE_NOT_FOUND"),
)
def clone_profile(ctx: OpContext, args: dict[str, Any]) -> None:
    new_id = args["new_pipeline_profile_id"]
    _require_id("clone_profile", "new_pipeline_profile_id", new_id)
    pipeline = d.require_pipeline(ctx.doc)
    source = d.require_profile(ctx.doc, args["pipeline_profile_id"])
    _require_unused_profile_id(ctx.doc, new_id)
    clone = copy.deepcopy(source)
    clone["pipeline_profile_id"] = new_id
    pipeline["pipeline_profiles"].append(clone)


# -------------------------------------------------------------------- intents

_DESTINATION_ORDER = (
    "destination_role", "outgoing_intent_id", "value_date_policy", "value_date_offset_days",
    "amount_basis", "currency_mode", "routing_completion_mode",
)

_DESTINATION_FIELDS = {
    "value_date_policy": _policy(
        "destinations[].value_date_policy. Default same_day; a synchronous destination must "
        "use same_day"),
    "value_date_offset_days": described(
        INTEGER, "destinations[].value_date_offset_days (>= 0); required when the policy contains plus_x"),
    "amount_basis": described(
        STRING, "destinations[].amount_basis reference token, for example transaction_intent_amount"),
    "currency_mode": enum(CURRENCY_MODES, "destinations[].currency_mode"),
    "routing_completion_mode": enum(
        ROUTING_COMPLETION_MODES,
        "destinations[].routing_completion_mode; the loader default is synchronous"),
}

_DESTINATION_KEY = {
    "destination_role": described(
        STRING,
        "destinations[].destination_role: a role the product binds in entity_roles (a "
        "local role included), or a ctx.* context reference"),
    "outgoing_intent_id": described(
        STRING,
        "destinations[].outgoing_intent_id: the intent id the destination product receives. "
        "Never a channel message id or a Pop-emitted root id"),
}

_DESTINATION_ITEM = {
    "type": "object",
    "properties": {**_DESTINATION_KEY, **_DESTINATION_FIELDS},
    "required": ["destination_role", "outgoing_intent_id"],
    "additionalProperties": False,
}

_DESTINATION_CODES = (
    "E_PIPELINE_INTENT_ID_RESERVED", "E_SYNC_LEG_VALUE_DATE_INVALID",
    "E_VALUE_DATE_OFFSET_REQUIRED", "E_VALUE_DATE_POLICY_INVALID", "E_CURRENCY_MODE_INVALID",
    "E_ROUTING_COMPLETION_MODE_INVALID", "E_PIPELINE_ROLE_UNRESOLVED",
    "E_PIPELINE_CONTEXT_REF_INVALID",
)


def _check_destination(
    op: str, leg: dict[str, Any], *, reserved: bool = True, sync: bool = True, offset: bool = True,
) -> None:
    """What spec 97 says a destination operation refuses."""
    outgoing = leg.get("outgoing_intent_id")
    if reserved:
        # The id an intent is relabelled into is an intent id: add_intent takes
        # no empty one, so none could ever receive it.
        _require_id(op, "outgoing_intent_id", outgoing)
    if reserved and outgoing in RESERVED_INTENT_IDS:
        raise _refuse(
            "reserved_id",
            f"{op}: outgoing_intent_id '{outgoing}' is a channel message id or a Pop-emitted "
            "root id; a profile never relabels into one",
            codes=("E_PIPELINE_INTENT_ID_RESERVED",), id=outgoing, reserved=list(RESERVED_INTENT_IDS))
    policy = leg.get("value_date_policy")
    mode = leg.get("routing_completion_mode") or _SYNCHRONOUS
    if sync and mode == _SYNCHRONOUS and policy != _SAME_DAY:
        raise _refuse(
            "invalid_argument",
            f"{op}: a synchronous destination uses value_date_policy same_day (got '{policy}'); "
            "a later value date needs routing_completion_mode asynchronous",
            codes=("E_SYNC_LEG_VALUE_DATE_INVALID",), argument="value_date_policy")
    if offset:
        _require_offset(op, policy, leg.get("value_date_offset_days"),
                        "value_date_policy", "value_date_offset_days")


def _new_destination(op: str, given: dict[str, Any]) -> dict[str, Any]:
    _only_known(op, given, _DESTINATION_ORDER, "a destination")
    missing = [k for k in ("destination_role", "outgoing_intent_id") if given.get(k) is None]
    if missing:
        raise _refuse(
            "invalid_argument", f"{op}: a destination needs {missing}", argument="destinations",
            missing=missing)
    values = dict(given)
    if values.get("value_date_policy") is None:
        values["value_date_policy"] = _SAME_DAY
    leg = _ordered(values, _DESTINATION_ORDER)
    _check_destination(op, leg)
    return leg


def _new_destinations(op: str, given: list[dict[str, Any]]) -> list[dict[str, Any]]:
    legs: list[dict[str, Any]] = []
    for item in given:
        leg = _new_destination(op, item)
        key = (leg["destination_role"], leg["outgoing_intent_id"])
        if any((other["destination_role"], other["outgoing_intent_id"]) == key for other in legs):
            raise _taken("destination", f"{key[0]} / {key[1]}")
        legs.append(leg)
    return legs


def _require_intent(profile: dict[str, Any], intent_id: str) -> dict[str, Any]:
    return _require_row(profile, "transaction_intents", "intent_id", intent_id, "intent")


def _destinations(intent: dict[str, Any]) -> list[Any]:
    legs = intent.get("destinations")
    if not isinstance(legs, list):
        legs = []
        intent["destinations"] = legs
    return legs


@operation(
    "add_intent",
    group=_GROUP,
    summary="Add an incoming intent to a profile, with its destinations (none makes it terminal).",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(
            STRING, "transaction_intents[].intent_id: the incoming intent id, matched exactly"),
        "destinations": array_of(
            _DESTINATION_ITEM, "The destinations of the intent; omitted means none"),
    },
    required=("pipeline_profile_id", "intent_id"),
    companions=("set_role_binding for each destination_role that is a bound role",),
    codes=_DESTINATION_CODES + ("E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN", "E_PIPELINE_ROUTE_CYCLE"),
)
def add_intent(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    _require_id("add_intent", "intent_id", args["intent_id"])
    _require_unused_row(profile, "transaction_intents", "intent_id", args["intent_id"], "intent")
    _rows(profile, "transaction_intents").append({
        "intent_id": args["intent_id"],
        "destinations": _new_destinations("add_intent", args.get("destinations") or []),
    })


@operation(
    "update_intent",
    group=_GROUP,
    summary=(
        "Replace the whole destinations list of one intent. The intent id is not changed here."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(STRING, "intent_id of the intent to change"),
        "destinations": array_of(
            _DESTINATION_ITEM, "The new destinations list; [] makes the intent terminal"),
    },
    required=("pipeline_profile_id", "intent_id"),
    companions=("set_role_binding for each destination_role that is a bound role",),
    codes=_DESTINATION_CODES,
)
def update_intent(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    intent = _require_intent(profile, args["intent_id"])
    d.require_any(args, ("destinations",), "update_intent")
    intent["destinations"] = _new_destinations("update_intent", args["destinations"])


def _locate_destination(op: str, intent: dict[str, Any], args: dict[str, Any], profile: dict[str, Any]) -> int:
    legs = _destinations(intent)
    index, role, outgoing = args.get("index"), args.get("destination_role"), args.get("outgoing_intent_id")
    by_key = role is not None or outgoing is not None
    if (index is not None) == by_key or (by_key and (role is None or outgoing is None)):
        raise _refuse(
            "invalid_argument",
            f"{op}: address the destination by index, or by destination_role and "
            "outgoing_intent_id together",
            argument="index")
    details = {"pipeline_profile_id": _pid(profile), "intent_id": intent.get("intent_id")}
    if index is not None:
        if not 0 <= index < len(legs) or not isinstance(legs[index], dict):
            raise d.not_found("destination", f"index {index}", count=len(legs), **details)
        return index
    matches = [i for i, leg in enumerate(legs) if isinstance(leg, dict)
               and leg.get("destination_role") == role and leg.get("outgoing_intent_id") == outgoing]
    if not matches:
        raise d.not_found("destination", f"{role} / {outgoing}", **details)
    if len(matches) > 1:
        raise _refuse(
            "invalid_argument",
            f"{op}: {len(matches)} destinations of intent '{intent.get('intent_id')}' are "
            f"'{role}' / '{outgoing}'; give index (one of {matches})",
            argument="index", indexes=matches)
    return matches[0]


def _require_unused_destination(intent: dict[str, Any], role: Any, outgoing: Any, skip: Optional[int] = None) -> None:
    for i, leg in enumerate(_destinations(intent)):
        if i == skip or not isinstance(leg, dict):
            continue
        if leg.get("destination_role") == role and leg.get("outgoing_intent_id") == outgoing:
            raise _taken("destination", f"{role} / {outgoing}", intent_id=intent.get("intent_id"))


@operation(
    "add_destination",
    group=_GROUP,
    summary="Add one destination to an intent of a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(STRING, "intent_id of the intent that gains the destination"),
        **_DESTINATION_KEY,
        **_DESTINATION_FIELDS,
    },
    required=("pipeline_profile_id", "intent_id", "destination_role", "outgoing_intent_id"),
    companions=(
        "set_role_binding when destination_role is a bound role the product does not bind yet",
        "add_intent for outgoing_intent_id on the profile of the destination product",
    ),
    codes=_DESTINATION_CODES + ("E_PIPELINE_ROUTE_CYCLE", "E_PIPELINE_CONTEXT_REF_UNRESOLVED"),
)
def add_destination(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    intent = _require_intent(profile, args["intent_id"])
    leg = _new_destination("add_destination", {k: args.get(k) for k in _DESTINATION_ORDER})
    _require_unused_destination(intent, leg["destination_role"], leg["outgoing_intent_id"])
    _destinations(intent).append(leg)


_DESTINATION_CLEARABLE = (
    "value_date_offset_days", "amount_basis", "currency_mode", "routing_completion_mode")


@operation(
    "update_destination",
    group=_GROUP,
    summary="Change fields of one destination of an intent. Only the fields given change.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(STRING, "intent_id of the intent that holds the destination"),
        "destination_role": described(
            STRING, "With outgoing_intent_id: the destination to change, by its current role"),
        "outgoing_intent_id": described(
            STRING, "With destination_role: the destination to change, by its current outgoing id"),
        "index": described(
            INTEGER,
            "Instead of destination_role and outgoing_intent_id: zero-based position in the "
            "intent's destinations"),
        "new_destination_role": described(STRING, "New destinations[].destination_role"),
        "new_outgoing_intent_id": described(
            STRING, "New destinations[].outgoing_intent_id; never a reserved id"),
        **_DESTINATION_FIELDS,
        "clear": _clear_param(_DESTINATION_CLEARABLE),
    },
    required=("pipeline_profile_id", "intent_id"),
    codes=_DESTINATION_CODES,
)
def update_destination(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_destination"
    profile = _profile(ctx, args)
    intent = _require_intent(profile, args["intent_id"])
    index = _locate_destination(op, intent, args, profile)
    leg = _destinations(intent)[index]
    touched = _update(
        op, leg, args, _DESTINATION_FIELDS,
        renamed=(("new_destination_role", "destination_role"),
                 ("new_outgoing_intent_id", "outgoing_intent_id")))
    if touched & {"destination_role", "outgoing_intent_id"}:
        _require_unused_destination(
            intent, leg.get("destination_role"), leg.get("outgoing_intent_id"), skip=index)
    _check_destination(
        op, leg,
        reserved="outgoing_intent_id" in touched,
        sync=bool(touched & {"value_date_policy", "routing_completion_mode"}),
        offset=bool(touched & {"value_date_policy", "value_date_offset_days"}))


@operation(
    "delete_destination",
    group=_GROUP,
    summary="Remove one destination from an intent. The intent stays, terminal when it was the last.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(STRING, "intent_id of the intent that holds the destination"),
        "destination_role": described(
            STRING, "With outgoing_intent_id: the destination to remove, by its role"),
        "outgoing_intent_id": described(
            STRING, "With destination_role: the destination to remove, by its outgoing id"),
        "index": described(
            INTEGER,
            "Instead of destination_role and outgoing_intent_id: zero-based position in the "
            "intent's destinations"),
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id", "intent_id"),
    codes=("E_FEE_TRIGGER_UNKNOWN", "W_SPEND_ROUTE_MISSES_INSTRUMENT", "W_CLEARING_ROUTE_MISSES_INSTRUMENT"),
)
def delete_destination(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    intent = _require_intent(profile, args["intent_id"])
    index = _locate_destination("delete_destination", intent, args, profile)
    leg = _destinations(intent).pop(index)
    ctx.will_remove(
        "destination", f"{leg.get('destination_role')} / {leg.get('outgoing_intent_id')}",
        _path(profile, f"transaction_intents[{intent.get('intent_id')}].destinations[{index}]"),
        "deleted by delete_destination")


# -------------------------------------------------------------------- ledgers


@operation(
    "add_ledger",
    group=_GROUP,
    summary="Add a ledger to a profile: ledger_ref, path_pattern and optional normal_side.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(
            STRING, "ledger_construction[].ledger_ref; unused in the profile. Posting rules name it"),
        "path_pattern": described(
            STRING,
            "ledger_construction[].path_pattern: a path template with role placeholders such as "
            "{product_role}; {ctx.holder} makes one row per holder"),
        "normal_side": enum(("debit", "credit"), "ledger_construction[].normal_side (optional)"),
    },
    required=("pipeline_profile_id", "ledger_ref", "path_pattern"),
    codes=(
        "E_LEDGER_REF_NOT_FOUND", "E_LEDGER_NORMAL_SIDE_INVALID", "E_PIPELINE_ROLE_UNRESOLVED",
        "E_CUSTOMER_FUNDS_LEDGER_INVALID",
    ),
)
def add_ledger(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    _require_id("add_ledger", "ledger_ref", args["ledger_ref"])
    _require_unused_row(profile, "ledger_construction", "ledger_ref", args["ledger_ref"], "ledger")
    _rows(profile, "ledger_construction").append(
        _ordered(args, ("ledger_ref", "path_pattern", "normal_side")))


@operation(
    "update_ledger",
    group=_GROUP,
    summary="Change path_pattern and/or normal_side of one ledger of a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(STRING, "ledger_ref of the ledger to change"),
        "path_pattern": described(STRING, "New ledger_construction[].path_pattern"),
        "normal_side": enum(("debit", "credit"), "New ledger_construction[].normal_side"),
        "clear": _clear_param(("normal_side",)),
    },
    required=("pipeline_profile_id", "ledger_ref"),
    codes=("E_LEDGER_NORMAL_SIDE_INVALID", "E_PIPELINE_ROLE_UNRESOLVED", "E_CUSTOMER_FUNDS_LEDGER_INVALID"),
)
def update_ledger(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    ledger = _require_row(profile, "ledger_construction", "ledger_ref", args["ledger_ref"], "ledger")
    _update("update_ledger", ledger, args, ("path_pattern", "normal_side"))


# -------------------------------------------------------------- posting rules

_POSTING_ORDER = (
    "trigger_id", "source_ledger_ref", "destination_ledger_ref", "amount_basis",
    "value_date_policy", "value_date_offset_days",
)

_POSTING_FIELDS = {
    "source_ledger_ref": described(
        STRING, "posting_rules[].source_ledger_ref: a ledger_ref of the profile"),
    "destination_ledger_ref": described(
        STRING, "posting_rules[].destination_ledger_ref: a ledger_ref of the profile"),
    "amount_basis": described(
        STRING,
        "posting_rules[].amount_basis reference token, for example transaction_intent_amount "
        "or fee_amount"),
    "value_date_policy": _policy("posting_rules[].value_date_policy"),
    "value_date_offset_days": described(
        INTEGER, "posting_rules[].value_date_offset_days (>= 0); required when the policy contains plus_x"),
}

_POSTING_CODES = (
    "E_LEDGER_REF_NOT_FOUND", "E_FEE_TRIGGER_UNKNOWN", "E_VALUE_DATE_POLICY_INVALID",
    "E_VALUE_DATE_OFFSET_REQUIRED", "E_CUSTOMER_FUNDS_LEDGER_INVALID",
)

_RULE_ADDRESS = {
    "trigger_id": described(
        STRING,
        "trigger_id of the rule (with occurrence when several rules share it). Give this or index"),
    "occurrence": _OCCURRENCE,
    "index": described(INTEGER, "Instead of trigger_id: zero-based position of the rule in the list"),
}


@operation(
    "add_posting_rule",
    group=_GROUP,
    summary="Add a posting rule: on a trigger, post an amount from one ledger of the profile to another.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "trigger_id": described(
            STRING,
            "posting_rules[].trigger_id: an intent id, a fee id, or a settlement demand id "
            "(the posting then runs when that demand is paid)"),
        **_POSTING_FIELDS,
        "value_date_policy": _policy("posting_rules[].value_date_policy; default same_day"),
    },
    required=("pipeline_profile_id", "trigger_id", "source_ledger_ref", "destination_ledger_ref"),
    companions=("add_ledger for each ledger ref the profile does not declare yet",),
    codes=_POSTING_CODES,
)
def add_posting_rule(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    values = dict(args)
    if values.get("value_date_policy") is None:
        values["value_date_policy"] = _SAME_DAY
    rule = _ordered(values, _POSTING_ORDER)
    _require_offset("add_posting_rule", rule["value_date_policy"], rule.get("value_date_offset_days"),
                    "value_date_policy", "value_date_offset_days")
    _rows(profile, "posting_rules").append(rule)


@operation(
    "update_posting_rule",
    group=_GROUP,
    summary="Change fields of one posting rule of a profile. Only the fields given change.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_RULE_ADDRESS,
        "new_trigger_id": described(STRING, "New posting_rules[].trigger_id"),
        **_POSTING_FIELDS,
        "clear": _clear_param(("amount_basis", "value_date_offset_days")),
    },
    required=("pipeline_profile_id",),
    codes=_POSTING_CODES,
)
def update_posting_rule(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_posting_rule"
    profile = _profile(ctx, args)
    rules = _rows(profile, "posting_rules")
    rule = rules[_locate_by_trigger(op, rules, args, "posting rule", profile)]
    touched = _update(op, rule, args, _POSTING_FIELDS, renamed=(("new_trigger_id", "trigger_id"),))
    if touched & {"value_date_policy", "value_date_offset_days"}:
        _require_offset(op, rule.get("value_date_policy"), rule.get("value_date_offset_days"),
                        "value_date_policy", "value_date_offset_days")


@operation(
    "delete_posting_rule",
    group=_GROUP,
    summary="Remove one posting rule from a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_RULE_ADDRESS,
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id",),
    codes=("E_CUSTOMER_FUNDS_LEDGER_INVALID",),
)
def delete_posting_rule(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    rules = _rows(profile, "posting_rules")
    index = _locate_by_trigger("delete_posting_rule", rules, args, "posting rule", profile)
    rule = rules.pop(index)
    ctx.will_remove(
        "posting rule", str(rule.get("trigger_id")), _path(profile, f"posting_rules[{index}]"),
        "deleted by delete_posting_rule")


# ----------------------------------------------------------------- containers


@operation(
    "add_container",
    group=_GROUP,
    summary="Add a value container to a profile: container_ref and path_pattern.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "container_ref": described(
            STRING,
            "value_container_construction[].container_ref; unused in the profile. Asset "
            "transfers, payment policies and opening rows name it"),
        "path_pattern": described(
            STRING,
            "value_container_construction[].path_pattern: a path template with role "
            "placeholders. {ctx.holder} makes the container context-scoped (one row per holder)"),
    },
    required=("pipeline_profile_id", "container_ref", "path_pattern"),
    companions=(
        "set_container_opening on each product that opens the container with an amount",
    ),
    codes=(
        "E_CONTAINER_REF_NOT_FOUND", "E_BALANCE_CONTAINER_INVALID", "E_HOLDER_CONTAINER_INVALID",
        "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING",
        "E_CUSTOMER_FUNDS_CASH_MISSING", "E_PIPELINE_ROLE_UNRESOLVED",
    ),
)
def add_container(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    _require_id("add_container", "container_ref", args["container_ref"])
    _require_unused_row(
        profile, "value_container_construction", "container_ref", args["container_ref"], "container")
    _rows(profile, "value_container_construction").append(
        _ordered(args, ("container_ref", "path_pattern")))


@operation(
    "update_container",
    group=_GROUP,
    summary="Change the path_pattern of one value container of a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "container_ref": described(STRING, "container_ref of the container to change"),
        "path_pattern": described(STRING, "New value_container_construction[].path_pattern"),
    },
    required=("pipeline_profile_id", "container_ref"),
    codes=(
        "E_BALANCE_CONTAINER_INVALID", "E_HOLDER_CONTAINER_INVALID", "E_CONTEXT_CONTAINER_MISUSE",
        "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING",
        "E_PIPELINE_ROLE_UNRESOLVED",
    ),
)
def update_container(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    container = _require_row(
        profile, "value_container_construction", "container_ref", args["container_ref"], "container")
    d.require_any(args, ("path_pattern",), "update_container")
    d.set_fields(container, args, ("path_pattern",))


# ------------------------------------------------------------ asset transfers

_TRANSFER_ORDER = (
    "trigger_id", "source_container_ref", "source_claim", "destination_container_ref",
    "destination_claim", "amount_basis", "value_date_policy", "value_date_offset_days",
)

_TRANSFER_ENDS = {
    "source_container_ref": described(
        STRING,
        "asset_transfer_rules[].source_container_ref: a container_ref of the profile. Give "
        "this or source_claim, not both"),
    "source_claim": described(
        _CLAIM_END,
        "asset_transfer_rules[].source_claim: a claim of the owning product at a custodian. "
        "Give this or source_container_ref, not both"),
    "destination_container_ref": described(
        STRING,
        "asset_transfer_rules[].destination_container_ref: a container_ref of the profile. "
        "Give this or destination_claim, not both"),
    "destination_claim": described(
        _CLAIM_END,
        "asset_transfer_rules[].destination_claim: a claim of the owning product at a "
        "custodian. Give this or destination_container_ref, not both"),
}

_TRANSFER_FIELDS = {
    "amount_basis": described(
        STRING,
        "asset_transfer_rules[].amount_basis reference token, for example "
        "transaction_intent_amount or fee_amount"),
    "value_date_policy": _policy("asset_transfer_rules[].value_date_policy"),
    "value_date_offset_days": described(
        INTEGER,
        "asset_transfer_rules[].value_date_offset_days (>= 0); required when the policy contains plus_x"),
}

_TRANSFER_CODES = (
    "E_CLAIM_SOURCE_INVALID", "E_CONTAINER_REF_NOT_FOUND", "E_FEE_TRIGGER_UNKNOWN",
    "E_VALUE_DATE_POLICY_INVALID", "E_VALUE_DATE_OFFSET_REQUIRED", "E_CLAIM_REF_INVALID",
    "E_PIPELINE_CONTEXT_REF_INVALID",
)


def _both_ends(op: str, side: str, what: str = "") -> OperationError:
    return _refuse(
        "invalid_argument",
        f"{op}: {what}{side}_container_ref and {side}_claim are both given; a side is exactly "
        "one of a container and a claim",
        codes=("E_CLAIM_SOURCE_INVALID",), argument=f"{side}_claim")


def _new_end(op: str, args: dict[str, Any], side: str) -> None:
    """Add: each side is exactly one of a container ref and a claim end."""
    container, claim = args.get(f"{side}_container_ref"), args.get(f"{side}_claim")
    if container is not None and claim is not None:
        raise _both_ends(op, side)
    if container is None and claim is None:
        raise _refuse(
            "invalid_argument",
            f"{op}: give {side}_container_ref or {side}_claim; a side is exactly one of a "
            "container and a claim",
            codes=("E_CLAIM_SOURCE_INVALID",), argument=f"{side}_container_ref")


def _set_end(op: str, rule: dict[str, Any], args: dict[str, Any], side: str, order: Iterable[str]) -> None:
    """Update: naming one form of a side replaces the other form of it."""
    container_key, claim_key = f"{side}_container_ref", f"{side}_claim"
    container, claim = args.get(container_key), args.get(claim_key)
    if container is None and claim is None:
        return
    if container is not None and claim is not None:
        raise _both_ends(op, side)
    if container is not None:
        rule[container_key] = container
        rule.pop(claim_key, None)
    else:
        rule[claim_key] = copy.deepcopy(claim)
        rule.pop(container_key, None)
    _reorder(rule, order)


@operation(
    "add_asset_transfer",
    group=_GROUP,
    summary=(
        "Add an asset-transfer rule: on a trigger, move an amount between two ends, each a "
        "container of the profile or a claim at a custodian."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "trigger_id": described(
            STRING,
            "asset_transfer_rules[].trigger_id: an intent id, a fee id, or a settlement demand "
            "id (the transfer then runs when that demand is paid)"),
        **_TRANSFER_ENDS,
        **_TRANSFER_FIELDS,
        "value_date_policy": _policy("asset_transfer_rules[].value_date_policy; default same_day"),
    },
    required=("pipeline_profile_id", "trigger_id"),
    companions=(
        "add_container for each container ref the profile does not declare yet",
        "set_product_claim on each product that runs the profile, for each claim end",
    ),
    codes=_TRANSFER_CODES,
)
def add_asset_transfer(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "add_asset_transfer"
    profile = _profile(ctx, args)
    _new_end(op, args, "source")
    _new_end(op, args, "destination")
    values = dict(args)
    if values.get("value_date_policy") is None:
        values["value_date_policy"] = _SAME_DAY
    rule = _ordered(values, _TRANSFER_ORDER)
    _require_offset(op, rule["value_date_policy"], rule.get("value_date_offset_days"),
                    "value_date_policy", "value_date_offset_days")
    _rows(profile, "asset_transfer_rules").append(rule)


@operation(
    "update_asset_transfer",
    group=_GROUP,
    summary=(
        "Change fields of one asset-transfer rule. Naming a container for a side replaces its "
        "claim, and the reverse."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_RULE_ADDRESS,
        "new_trigger_id": described(STRING, "New asset_transfer_rules[].trigger_id"),
        **_TRANSFER_ENDS,
        **_TRANSFER_FIELDS,
        "clear": _clear_param(("amount_basis", "value_date_offset_days")),
    },
    required=("pipeline_profile_id",),
    codes=_TRANSFER_CODES,
)
def update_asset_transfer(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_asset_transfer"
    profile = _profile(ctx, args)
    rules = _rows(profile, "asset_transfer_rules")
    rule = rules[_locate_by_trigger(op, rules, args, "asset transfer", profile)]
    for side in ("source", "destination"):
        _set_end(op, rule, args, side, _TRANSFER_ORDER)
    touched = _update(
        op, rule, args, _TRANSFER_FIELDS, renamed=(("new_trigger_id", "trigger_id"),),
        other=_TRANSFER_ENDS)
    if touched & {"value_date_policy", "value_date_offset_days"}:
        _require_offset(op, rule.get("value_date_policy"), rule.get("value_date_offset_days"),
                        "value_date_policy", "value_date_offset_days")


@operation(
    "delete_asset_transfer",
    group=_GROUP,
    summary="Remove one asset-transfer rule from a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_RULE_ADDRESS,
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id",),
    codes=("W_BALANCE_NOT_FUNDED",),
)
def delete_asset_transfer(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    rules = _rows(profile, "asset_transfer_rules")
    index = _locate_by_trigger("delete_asset_transfer", rules, args, "asset transfer", profile)
    rule = rules.pop(index)
    ctx.will_remove(
        "asset transfer", str(rule.get("trigger_id")), _path(profile, f"asset_transfer_rules[{index}]"),
        "deleted by delete_asset_transfer")


# -------------------------------------------------------- non-payment steps

_STEP_ORDER = (
    "event_type", "date_policy", "date_offset_days", "overdue_amount", "text", "penalty_fee_id",
    "amount_percentage", "fixed_amount", "continue_while_unpaid", "recurrence_date_policy",
    "recurrence_date_offset_days", "recurrence_anchor",
)

_STEP_FIELDS = {
    "event_type": enum(
        NON_PAYMENT_EVENT_TYPES,
        "warning (one operator message per unpaid episode), penalty (a fee invoice "
        "penalty_fee_id), or disable_tx (the creditor product stops serving the debtor)"),
    "date_policy": _policy(
        "When the step falls due, counted from the payment_due_date of the oldest overdue invoice"),
    "date_offset_days": described(
        INTEGER, "Offset of date_policy (>= 0); required when date_policy contains plus_x"),
    "text": described(STRING, "Text of the step, shown to the operator; not empty"),
    "overdue_amount": described(
        _AMOUNT,
        "Optional threshold (> 0): the step also needs the unpaid aggregate to be above this "
        "amount. A number or {amount, currency}"),
    "penalty_fee_id": described(
        STRING,
        "penalty only: id of the penalty fee invoice. Must differ from every fee_id and "
        "settlement_demand_id of the profile"),
    "amount_percentage": described(
        NUMBER,
        "penalty only: share of the unpaid aggregate charged (> 0). A penalty needs this, "
        "fixed_amount, or both"),
    "fixed_amount": described(
        _COUNT_COST,
        "penalty only: a fixed charge {amount, currency}; currency is money.default_currency"),
    "continue_while_unpaid": described(
        BOOLEAN,
        "penalty only: true charges the penalty again while the aggregate stays unpaid, and "
        "then needs recurrence_date_policy and recurrence_anchor"),
    "recurrence_date_policy": _policy(
        "penalty with continue_while_unpaid true: when the penalty recurs"),
    "recurrence_date_offset_days": described(
        INTEGER,
        "Offset of recurrence_date_policy (>= 0); required when that policy contains plus_x"),
    "recurrence_anchor": enum(
        NON_PAYMENT_RECURRENCE_ANCHORS,
        "penalty with continue_while_unpaid true: what the recurrence date is counted from"),
}

_STEP_ITEM = {
    "type": "object",
    "properties": _STEP_FIELDS,
    "required": ["event_type", "date_policy", "text"],
    "additionalProperties": False,
}

_STEP_CODES = (
    "E_NON_PAYMENT_EVENT_TYPE_INVALID", "E_NON_PAYMENT_STEP_INVALID",
    "E_NON_PAYMENT_PENALTY_INVALID", "E_NON_PAYMENT_PENALTY_ID_INVALID",
)

_SEQUENCE_PARAM = array_of(
    _STEP_ITEM,
    "non_payment_sequence: the creditor's steps for this contract (ADR-0007), each warning, "
    "penalty or disable_tx. Replaces the whole sequence")

_STEP_INVALID = "E_NON_PAYMENT_STEP_INVALID"
_PENALTY_INVALID = "E_NON_PAYMENT_PENALTY_INVALID"


def _step_missing(op: str, where: str, missing: list[str], code: str, why: str) -> OperationError:
    return _refuse(
        "missing_required_field", f"{op}: {where} {why}", codes=(code,), missing=missing)


def _check_step(op: str, step: dict[str, Any], where: str) -> None:
    """The step contract of ADR-0007 (chapter 40 `non_payment_sequence`).

    A field the contract requires and the step lacks is named
    (`missing_required_field`). Everything else the contract forbids is
    decided by the schema's own step model, so the editor keeps no second
    copy of those rules.
    """
    missing = [f for f in ("event_type", "date_policy", "text") if step.get(f) is None]
    if missing:
        code = "E_NON_PAYMENT_EVENT_TYPE_INVALID" if "event_type" in missing else _STEP_INVALID
        raise _step_missing(op, where, missing, code, f"needs {missing}")
    _require_offset(op, step.get("date_policy"), step.get("date_offset_days"),
                    f"{where} date_policy", "date_offset_days", code=_STEP_INVALID)
    if step.get("event_type") == "penalty":
        if not step.get("penalty_fee_id"):
            raise _step_missing(
                op, where, ["penalty_fee_id"], "E_NON_PAYMENT_PENALTY_ID_INVALID",
                "is a penalty and needs penalty_fee_id")
        if step.get("amount_percentage") is None and step.get("fixed_amount") is None:
            raise _step_missing(
                op, where, ["amount_percentage", "fixed_amount"], _PENALTY_INVALID,
                "is a penalty and needs amount_percentage, fixed_amount, or both")
        if step.get("continue_while_unpaid") is True:
            missing = [f for f in ("recurrence_date_policy", "recurrence_anchor") if step.get(f) is None]
            if missing:
                raise _step_missing(
                    op, where, missing, _PENALTY_INVALID,
                    f"continues while unpaid and needs {missing}")
            _require_offset(
                op, step.get("recurrence_date_policy"), step.get("recurrence_date_offset_days"),
                f"{where} recurrence_date_policy", "recurrence_date_offset_days", code=_PENALTY_INVALID)
    try:
        NonPaymentStepConfig.model_validate(copy.deepcopy(step))
    except ValidationError as exc:
        problems = [str(e.get("msg", "")) for e in exc.errors()]
        codes = sorted({c for p in problems for c in _CODE.findall(p)}) or [_STEP_INVALID]
        raise _refuse(
            "invalid_argument", f"{op}: {where} is not a valid step: " + "; ".join(problems),
            codes=codes, argument=where) from None


def _contract_ids(profile: dict[str, Any]) -> dict[str, str]:
    """Every `fee_id` and `settlement_demand_id` of the profile, with its kind."""
    ids: dict[str, str] = {}
    for _, fee in d.iter_fees(profile):
        if fee.get("fee_id") is not None:
            ids[fee["fee_id"]] = "fee"
    for _, demand in d.iter_demands(profile):
        if demand.get("settlement_demand_id") is not None:
            ids.setdefault(demand["settlement_demand_id"], "settlement demand")
    return ids


def _penalty_ids(profile: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    contracts = [f for _, f in d.iter_fees(profile)] + [x for _, x in d.iter_demands(profile)]
    for contract in contracts:
        for step in contract.get("non_payment_sequence") or []:
            if isinstance(step, dict) and step.get("penalty_fee_id"):
                ids.add(step["penalty_fee_id"])
    return ids


def _intent_id_use(doc: dict[str, Any], entity_id: str) -> Optional[tuple[str, Any]]:
    """Where an id is known as an intent: `(field, pipeline_profile_id)` of the
    first profile that declares it as an `intent_id`, else of the first that
    relabels into it as an `outgoing_intent_id`. The loader reads both, of
    every profile, as triggers."""
    intents = [(profile, intent) for profile in d.profiles(doc) if isinstance(profile, dict)
               for intent in d.profile_list(profile, "transaction_intents") if isinstance(intent, dict)]
    for profile, intent in intents:
        if intent.get("intent_id") == entity_id:
            return "intent_id", _pid(profile)
    for profile, intent in intents:
        for leg in intent.get("destinations") or []:
            if isinstance(leg, dict) and leg.get("outgoing_intent_id") == entity_id:
                return "outgoing_intent_id", _pid(profile)
    return None


def _require_unused_contract_id(doc: dict[str, Any], profile: dict[str, Any], kind: str, entity_id: str) -> None:
    """A fee id and a demand id share one space in a profile, with the
    penalty fee ids its non-payment steps issue. A trigger names a fee, a
    demand or an intent by id alone, so the id of a new contract is also not
    an intent id or an outgoing intent id of any profile: a trigger that names
    that intent would otherwise read as naming the contract too."""
    taken = _contract_ids(profile).get(entity_id)
    if taken is not None:
        raise _taken(kind, entity_id, pipeline_profile_id=_pid(profile), used_by=taken)
    if entity_id in _penalty_ids(profile):
        raise _taken(
            kind, entity_id, "E_NON_PAYMENT_PENALTY_ID_INVALID",
            pipeline_profile_id=_pid(profile), used_by="penalty_fee_id")
    intent = _intent_id_use(doc, entity_id)
    if intent is not None:
        field_name, profile_id = intent
        raise _refuse(
            "id_in_use",
            f"{kind} id '{entity_id}' is already an {field_name} of profile '{profile_id}'; a "
            "trigger names a fee, a settlement demand or an intent by id alone, so one id is "
            "not both",
            kind=kind, id=entity_id, pipeline_profile_id=_pid(profile), used_by=field_name,
            used_in_profile=profile_id)


def _check_penalty_ids(profile: dict[str, Any], steps: Iterable[Any]) -> None:
    taken = _contract_ids(profile)
    for step in steps:
        penalty_id = step.get("penalty_fee_id") if isinstance(step, dict) else None
        if penalty_id is not None and penalty_id in taken:
            raise _taken(
                "penalty fee", penalty_id, "E_NON_PAYMENT_PENALTY_ID_INVALID",
                pipeline_profile_id=_pid(profile), used_by=taken[penalty_id])


def _new_sequence(op: str, given: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps = []
    for i, item in enumerate(given):
        _only_known(op, item, _STEP_ORDER, f"non_payment_sequence[{i}]")
        step = _ordered(item, _STEP_ORDER)
        _check_step(op, step, f"non_payment_sequence[{i}]")
        steps.append(step)
    return steps


def _write_sequence(op: str, profile: dict[str, Any], contract: dict[str, Any], args: dict[str, Any]) -> None:
    """Write `non_payment_sequence` of a fee or a demand from the arguments;
    an empty list removes the key (omitted means no consequences)."""
    if args.get("non_payment_sequence") is None:
        return
    steps = _new_sequence(op, args["non_payment_sequence"])
    if steps:
        contract["non_payment_sequence"] = steps
    else:
        contract.pop("non_payment_sequence", None)
    _check_penalty_ids(profile, steps)


# ----------------------------------------------------------------------- fees

_FEE_ORDER = (
    "fee_id", "trigger_ids", "beneficiary_role", "beneficiary_product_role", "payer_role",
    "non_payable_statement", "invoice_issue_date_policy", "invoice_issue_date_offset_days",
    "payment_due_date_policy", "payment_due_date_offset_days", "settlement_value_date_policy",
    "settlement_value_date_offset_days", "settlement_trigger_event", "allow_settlement_netting",
    "filter", "count_cost", "amount_percentage", "formula_ref",
)

_DRIVERS = ("count_cost", "amount_percentage", "formula_ref")

_FEE_DATES = (
    ("invoice_issue_date_policy", "invoice_issue_date_offset_days"),
    ("payment_due_date_policy", "payment_due_date_offset_days"),
    ("settlement_value_date_policy", "settlement_value_date_offset_days"),
)

_DRIVER_FIELDS = {
    "count_cost": described(
        _COUNT_COST, "Driver: {amount, currency} charged per counted transaction"),
    "amount_percentage": described(
        NUMBER, "Driver: share of the transaction amount (0.02 is 2%)"),
    "formula_ref": described(
        STRING,
        "Driver: a formula reference the schema accepts; the runtime does not expand it"),
}

_FEE_FIELDS = {
    "trigger_ids": array_of(
        STRING,
        "fees[].trigger_ids: intent ids of any profile, and/or ids of fees earlier in the "
        "same sequence"),
    "beneficiary_role": described(STRING, "fees[].beneficiary_role: the role of the creditor agent"),
    "beneficiary_product_role": described(
        STRING,
        "fees[].beneficiary_product_role: the role of the creditor's product; needed when "
        "that vendor owns more than one product"),
    "payer_role": described(
        STRING,
        "fees[].payer_role: the role of the payer (a bound role or a ctx.* reference). A "
        "payable fee needs it, or a binding of the role payer_role"),
    "non_payable_statement": described(
        BOOLEAN, "true makes the fee an informational statement that is never paid"),
    "invoice_issue_date_policy": _policy("fees[].invoice_issue_date_policy"),
    "invoice_issue_date_offset_days": described(
        INTEGER, "Offset of invoice_issue_date_policy (>= 0); required for a plus_x policy"),
    "payment_due_date_policy": _policy("fees[].payment_due_date_policy"),
    "payment_due_date_offset_days": described(
        INTEGER, "Offset of payment_due_date_policy (>= 0); required for a plus_x policy"),
    "settlement_value_date_policy": _policy("fees[].settlement_value_date_policy"),
    "settlement_value_date_offset_days": described(
        INTEGER, "Offset of settlement_value_date_policy (>= 0); required for a plus_x policy"),
    "settlement_trigger_event": described(
        STRING,
        "fees[].settlement_trigger_event: invoice_transaction_event for deferred fee collection"),
    "allow_settlement_netting": described(BOOLEAN, "fees[].allow_settlement_netting"),
    "filter": described(
        OBJECT, "fees[].filter: future transaction-detail selectors; the runtime does not read it"),
    **_DRIVER_FIELDS,
    "non_payment_sequence": _SEQUENCE_PARAM,
}

_FEE_CLEARABLE = (
    "trigger_ids", "beneficiary_product_role", "payer_role", "non_payable_statement",
    "invoice_issue_date_policy", "invoice_issue_date_offset_days", "payment_due_date_policy",
    "payment_due_date_offset_days", "settlement_value_date_offset_days",
    "settlement_trigger_event", "allow_settlement_netting", "filter", "count_cost",
    "amount_percentage", "formula_ref", "non_payment_sequence",
)

_FEE_CODES = (
    "E_FEE_DRIVER_MISSING", "E_FEE_TRIGGER_UNKNOWN", "E_FEE_CURRENCY_INVALID", "E_FEE_PAYER_MISSING",
    "E_VALUE_DATE_POLICY_INVALID", "E_VALUE_DATE_OFFSET_REQUIRED", "E_PIPELINE_ROLE_UNRESOLVED",
    "E_CREDITOR_RECEIPT_MISSING", "E_INVOICE_PARTY_PRODUCT_MISSING",
    "E_INVOICE_PARTY_PRODUCT_INVALID",
) + _STEP_CODES


def _require_driver(op: str, contract: dict[str, Any], code: str) -> None:
    if all(contract.get(name) is None for name in _DRIVERS):
        raise _refuse(
            "missing_required_field",
            f"{op}: the contract needs at least one amount driver of {list(_DRIVERS)}",
            codes=(code,), missing=list(_DRIVERS))


def _sequence(profile: dict[str, Any], list_key: str, sequence_id: str, companion: str) -> dict[str, Any]:
    sequence = _find_row(d.profile_list(profile, list_key), "sequence_id", sequence_id)
    if sequence is None:
        raise _refuse(
            "missing_companion",
            f"profile '{_pid(profile)}' has no sequence '{sequence_id}' in {list_key}; add it "
            f"first with {companion}",
            companion=companion, sequence_id=sequence_id, pipeline_profile_id=_pid(profile))
    return sequence


def _add_sequence(ctx: OpContext, args: dict[str, Any], op: str, list_key: str, rows_key: str, kind: str) -> None:
    profile = _profile(ctx, args)
    _require_id(op, "sequence_id", args["sequence_id"])
    _require_unused_row(profile, list_key, "sequence_id", args["sequence_id"], kind)
    _rows(profile, list_key).append({"sequence_id": args["sequence_id"], rows_key: []})


@operation(
    "add_fee_sequence",
    group=_GROUP,
    summary="Add an empty fee sequence to a profile. Fees of a sequence run in order.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(STRING, "fee_sequences[].sequence_id; unused among the profile's fee sequences"),
    },
    required=("pipeline_profile_id", "sequence_id"),
    companions=("add_fee for each fee of the sequence",),
)
def add_fee_sequence(ctx: OpContext, args: dict[str, Any]) -> None:
    _add_sequence(ctx, args, "add_fee_sequence", "fee_sequences", "fees", "fee sequence")


@operation(
    "add_fee",
    group=_GROUP,
    summary=(
        "Add a fee contract to a fee sequence: triggers, creditor and payer roles, issue, due "
        "and settlement dates, and at least one amount driver."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(STRING, "sequence_id of the fee sequence that gains the fee"),
        "fee_id": described(
            STRING, "fees[].fee_id; unused among the fee ids and settlement demand ids of the profile"),
        **_FEE_FIELDS,
    },
    required=(
        "pipeline_profile_id", "sequence_id", "fee_id", "beneficiary_role",
        "settlement_value_date_policy",
    ),
    companions=(
        "add_fee_sequence when the sequence does not exist yet",
        "at least one of count_cost, amount_percentage, formula_ref",
        "payer_role, or a binding of the role payer_role, unless non_payable_statement is true",
        "a receipt for fees on the creditor product: fee_claim_ref, or add_payment_policy "
        "with applies_to_category fee",
    ),
    codes=_FEE_CODES,
)
def add_fee(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "add_fee"
    profile = _profile(ctx, args)
    sequence = _sequence(profile, "fee_sequences", args["sequence_id"], "add_fee_sequence")
    _require_id(op, "fee_id", args["fee_id"])
    _require_unused_contract_id(ctx.doc, profile, "fee", args["fee_id"])
    fee = _ordered(args, _FEE_ORDER)
    _require_driver(op, fee, "E_FEE_DRIVER_MISSING")
    for policy_field, offset_field in _FEE_DATES:
        _require_offset(op, fee.get(policy_field), fee.get(offset_field), policy_field, offset_field)
    fees = sequence.get("fees")
    if not isinstance(fees, list):
        fees = []
        sequence["fees"] = fees
    fees.append(fee)
    _write_sequence(op, profile, fee, args)


@operation(
    "update_fee",
    group=_GROUP,
    summary="Change fields of one fee of a profile. Only the fields given change; the fee id stays.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": described(STRING, "fee_id of the fee to change"),
        **_FEE_FIELDS,
        "clear": _clear_param(_FEE_CLEARABLE),
    },
    required=("pipeline_profile_id", "fee_id"),
    companions=("at least one of count_cost, amount_percentage, formula_ref remains",),
    codes=_FEE_CODES,
)
def update_fee(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_fee"
    profile = _profile(ctx, args)
    fee = d.require_fee(profile, args["fee_id"])
    fields = [f for f in _FEE_ORDER if f != "fee_id"]
    _not_set_and_cleared(op, args, "non_payment_sequence")
    touched = _update(op, fee, args, fields, other=("non_payment_sequence",))
    _write_sequence(op, profile, fee, args)
    if touched & set(_DRIVERS):
        _require_driver(op, fee, "E_FEE_DRIVER_MISSING")
    for policy_field, offset_field in _FEE_DATES:
        if touched & {policy_field, offset_field}:
            _require_offset(op, fee.get(policy_field), fee.get(offset_field), policy_field, offset_field)


# --------------------------------------------------------- settlement demands

_DEMAND_ORDER = (
    "settlement_demand_id", "trigger_ids", "creditor_role", "debtor_role",
    "invoice_issue_date_policy", "invoice_issue_date_offset_days", "payment_due_date_policy",
    "payment_due_date_offset_days", "netting", "amount_percentage", "count_cost", "formula_ref",
)

_DEMAND_DATES = (
    ("invoice_issue_date_policy", "invoice_issue_date_offset_days"),
    ("payment_due_date_policy", "payment_due_date_offset_days"),
)

_DEMAND_FIELDS = {
    "trigger_ids": array_of(
        STRING,
        "settlement_demands[].trigger_ids: intent ids and/or settlement demand ids, of this "
        "or another profile (a demand id fires when that demand is paid)"),
    "creditor_role": described(
        STRING, "settlement_demands[].creditor_role: a bound role or a ctx.* reference"),
    "debtor_role": described(
        STRING,
        "settlement_demands[].debtor_role: a bound role, a ctx.* reference, ctx.pop, or "
        "load_payer on the load demand of a funding rail"),
    "invoice_issue_date_policy": _policy("settlement_demands[].invoice_issue_date_policy"),
    "invoice_issue_date_offset_days": described(
        INTEGER, "Offset of invoice_issue_date_policy (>= 0); required for a plus_x policy"),
    "payment_due_date_policy": _policy("settlement_demands[].payment_due_date_policy"),
    "payment_due_date_offset_days": described(
        INTEGER, "Offset of payment_due_date_policy (>= 0); required for a plus_x policy"),
    "netting": described(
        BOOLEAN,
        "settlement_demands[].netting: true (the loader default) joins the signed aggregation "
        "of its grouping tuple; false is invoiced and paid for its own amount"),
    "amount_percentage": described(
        NUMBER, "Driver: share of the transaction amount demanded (1.0 is the whole amount)"),
    "count_cost": _DRIVER_FIELDS["count_cost"],
    "formula_ref": _DRIVER_FIELDS["formula_ref"],
    "non_payment_sequence": _SEQUENCE_PARAM,
}

_DEMAND_CLEARABLE = (
    "trigger_ids", "invoice_issue_date_offset_days", "payment_due_date_offset_days", "netting",
    "amount_percentage", "count_cost", "formula_ref", "non_payment_sequence",
)

_DEMAND_CODES = (
    "E_SETTLEMENT_DEMAND_DRIVER_MISSING", "E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN", "E_NETTING_INVALID",
    "E_FEE_CURRENCY_INVALID", "E_VALUE_DATE_POLICY_INVALID", "E_VALUE_DATE_OFFSET_REQUIRED",
    "E_PIPELINE_ROLE_UNRESOLVED", "E_PIPELINE_CONTEXT_REF_INVALID", "E_CREDITOR_RECEIPT_MISSING",
    "E_INVOICE_PARTY_PRODUCT_MISSING", "E_INVOICE_PARTY_PRODUCT_INVALID", "E_POP_SETTLEMENT_INVALID",
) + _STEP_CODES


@operation(
    "add_settlement_demand_sequence",
    group=_GROUP,
    summary="Add an empty settlement-demand sequence to a profile. Its demands run in order.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(
            STRING,
            "settlement_demand_sequences[].sequence_id; unused among the profile's demand sequences"),
    },
    required=("pipeline_profile_id", "sequence_id"),
    companions=("add_settlement_demand for each demand of the sequence",),
)
def add_settlement_demand_sequence(ctx: OpContext, args: dict[str, Any]) -> None:
    _add_sequence(
        ctx, args, "add_settlement_demand_sequence", "settlement_demand_sequences",
        "settlement_demands", "settlement demand sequence")


@operation(
    "add_settlement_demand",
    group=_GROUP,
    summary=(
        "Add a settlement demand to a demand sequence: triggers, creditor and debtor roles, "
        "issue and due dates, netting, and at least one amount driver."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(STRING, "sequence_id of the demand sequence that gains the demand"),
        "settlement_demand_id": described(
            STRING,
            "settlement_demands[].settlement_demand_id; unused among the fee ids and "
            "settlement demand ids of the profile"),
        **_DEMAND_FIELDS,
    },
    required=(
        "pipeline_profile_id", "sequence_id", "settlement_demand_id", "creditor_role", "debtor_role",
        "invoice_issue_date_policy", "payment_due_date_policy",
    ),
    companions=(
        "add_settlement_demand_sequence when the sequence does not exist yet",
        "at least one of amount_percentage, count_cost, formula_ref",
        "a receipt for settlement demands on the creditor product: settlement_claim_ref, or "
        "add_payment_policy with applies_to_category settlement_demand",
        "a payment source on the debtor product: add_payment_policy with applies_to_category "
        "settlement_demand",
    ),
    codes=_DEMAND_CODES,
)
def add_settlement_demand(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "add_settlement_demand"
    profile = _profile(ctx, args)
    sequence = _sequence(
        profile, "settlement_demand_sequences", args["sequence_id"], "add_settlement_demand_sequence")
    _require_id(op, "settlement_demand_id", args["settlement_demand_id"])
    _require_unused_contract_id(ctx.doc, profile, "settlement demand", args["settlement_demand_id"])
    demand = _ordered(args, _DEMAND_ORDER)
    _require_driver(op, demand, "E_SETTLEMENT_DEMAND_DRIVER_MISSING")
    for policy_field, offset_field in _DEMAND_DATES:
        _require_offset(op, demand.get(policy_field), demand.get(offset_field), policy_field, offset_field)
    demands = sequence.get("settlement_demands")
    if not isinstance(demands, list):
        demands = []
        sequence["settlement_demands"] = demands
    demands.append(demand)
    _write_sequence(op, profile, demand, args)


@operation(
    "update_settlement_demand",
    group=_GROUP,
    summary=(
        "Change fields of one settlement demand of a profile. Only the fields given change; "
        "the demand id stays."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "settlement_demand_id": described(STRING, "settlement_demand_id of the demand to change"),
        **_DEMAND_FIELDS,
        "clear": _clear_param(_DEMAND_CLEARABLE),
    },
    required=("pipeline_profile_id", "settlement_demand_id"),
    companions=("at least one of amount_percentage, count_cost, formula_ref remains",),
    codes=_DEMAND_CODES,
)
def update_settlement_demand(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_settlement_demand"
    profile = _profile(ctx, args)
    demand = d.require_demand(profile, args["settlement_demand_id"])
    fields = [f for f in _DEMAND_ORDER if f != "settlement_demand_id"]
    _not_set_and_cleared(op, args, "non_payment_sequence")
    touched = _update(op, demand, args, fields, other=("non_payment_sequence",))
    _write_sequence(op, profile, demand, args)
    if touched & set(_DRIVERS):
        _require_driver(op, demand, "E_SETTLEMENT_DEMAND_DRIVER_MISSING")
    for policy_field, offset_field in _DEMAND_DATES:
        if touched & {policy_field, offset_field}:
            _require_offset(op, demand.get(policy_field), demand.get(offset_field), policy_field, offset_field)


# ------------------------------------------------------------ payment policies

_POLICY_ORDER = (
    "applies_to_category", "source_container_ref", "source_claim", "auto_pay_enabled",
    "hold_default", "grace_ticks", "non_payable_statement",
)

_POLICY_SOURCE = {
    "source_container_ref": described(
        STRING,
        "settlement_payment_policies[].source_container_ref: the container of the profile "
        "the product pays from, and receives in when it is the creditor. Give this or "
        "source_claim, not both. Never a context-scoped container"),
    "source_claim": described(
        _CLAIM_END,
        "settlement_payment_policies[].source_claim: the claim at a custodian the product "
        "pays from. Give this or source_container_ref, not both"),
}

_POLICY_FIELDS = {
    "auto_pay_enabled": described(
        BOOLEAN, "Pay a due invoice of the category without the operator; loader default true"),
    "hold_default": described(
        BOOLEAN, "Put a new invoice of the category on hold; loader default false"),
    "grace_ticks": described(INTEGER, "Ticks to wait after the due date (>= 0); loader default 0"),
    "non_payable_statement": described(
        BOOLEAN, "true makes invoices of the category informational only; loader default false"),
}

_POLICY_CODES = (
    "E_CLAIM_SOURCE_INVALID", "E_CONTAINER_REF_NOT_FOUND", "E_CONTEXT_CONTAINER_MISUSE",
    "E_CUSTODIAN_CASH_MISSING", "E_CREDITOR_RECEIPT_MISSING", "E_INVOICE_CATEGORY_INVALID",
    "E_GRACE_TICKS_INVALID", "E_CLAIM_REF_INVALID",
)

_CATEGORY = enum(
    INVOICE_CATEGORIES,
    "settlement_payment_policies[].applies_to_category: the invoice category the policy pays; "
    "one policy per category in a profile")


def _require_policy(profile: dict[str, Any], category: str) -> dict[str, Any]:
    return _require_row(
        profile, "settlement_payment_policies", "applies_to_category", category, "payment policy")


@operation(
    "add_payment_policy",
    group=_GROUP,
    summary=(
        "Add the payment policy of one invoice category (fee or settlement_demand): where the "
        "product pays from, autopay, hold and grace."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "applies_to_category": _CATEGORY,
        **_POLICY_SOURCE,
        **_POLICY_FIELDS,
    },
    required=("pipeline_profile_id", "applies_to_category"),
    companions=(
        "add_container when source_container_ref is not a container of the profile yet",
        "set_product_claim on each product that runs the profile, when the source is a claim",
        "set_container_opening on each product that pays from the container",
    ),
    codes=_POLICY_CODES,
)
def add_payment_policy(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "add_payment_policy"
    profile = _profile(ctx, args)
    _require_unused_row(
        profile, "settlement_payment_policies", "applies_to_category",
        args["applies_to_category"], "payment policy")
    _new_end(op, args, "source")
    _rows(profile, "settlement_payment_policies").append(_ordered(args, _POLICY_ORDER))


@operation(
    "update_payment_policy",
    group=_GROUP,
    summary=(
        "Change the payment policy of one invoice category. Naming a container as the source "
        "replaces a claim source, and the reverse."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "applies_to_category": described(_CATEGORY, "Category of the policy to change"),
        **_POLICY_SOURCE,
        **_POLICY_FIELDS,
        "clear": _clear_param(tuple(_POLICY_FIELDS)),
    },
    required=("pipeline_profile_id", "applies_to_category"),
    codes=_POLICY_CODES,
)
def update_payment_policy(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_payment_policy"
    profile = _profile(ctx, args)
    policy = _require_policy(profile, args["applies_to_category"])
    _set_end(op, policy, args, "source", _POLICY_ORDER)
    _update(op, policy, args, _POLICY_FIELDS, other=_POLICY_SOURCE)


@operation(
    "delete_payment_policy",
    group=_GROUP,
    summary="Remove the payment policy of one invoice category from a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "applies_to_category": described(_CATEGORY, "Category of the policy to remove"),
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id", "applies_to_category"),
    codes=("E_CREDITOR_RECEIPT_MISSING", "E_CUSTODIAN_CASH_MISSING"),
)
def delete_payment_policy(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    policy = _require_policy(profile, args["applies_to_category"])
    _rows(profile, "settlement_payment_policies").remove(policy)
    ctx.will_remove(
        "payment policy", args["applies_to_category"],
        _path(profile, f"settlement_payment_policies[{args['applies_to_category']}]"),
        "deleted by delete_payment_policy")


# ---------------------------------------------------------------- ledger maps

_MAP_ORDER = ("ledger_ref", "container_ref", "custodian_role", "claim_ref", "mapping_mode")

_MAP_TARGET = {
    "container_ref": described(
        STRING,
        "ledger_value_container_map[].container_ref: a container of the profile. Give this, "
        "or custodian_role and claim_ref together"),
    "custodian_role": described(
        STRING,
        "ledger_value_container_map[].custodian_role: with claim_ref, maps the ledger to the "
        "owning product's claim at that custodian"),
    "claim_ref": described(
        STRING, "ledger_value_container_map[].claim_ref: with custodian_role, the claim mapped"),
}

_MAP_MODE = enum(
    ("one_to_one", "aggregate"),
    "ledger_value_container_map[].mapping_mode; loader default one_to_one")

_MAP_CODES = (
    "E_CLAIM_SOURCE_INVALID", "E_LEDGER_REF_NOT_FOUND", "E_CONTAINER_REF_NOT_FOUND",
    "E_MAPPING_MODE_INVALID", "E_CLAIM_REF_INVALID",
)


def _check_map_target(op: str, row: dict[str, Any]) -> None:
    """Exactly one of `container_ref` and a claim, and a claim is both of
    `custodian_role` and `claim_ref`."""
    custodian, claim_ref = row.get("custodian_role"), row.get("claim_ref")
    claim = custodian is not None or claim_ref is not None
    if claim and (custodian is None or claim_ref is None):
        raise _refuse(
            "invalid_argument",
            f"{op}: a claim target is custodian_role and claim_ref together",
            codes=("E_CLAIM_SOURCE_INVALID",),
            argument="claim_ref" if claim_ref is None else "custodian_role")
    if (row.get("container_ref") is None) == (not claim):
        raise _refuse(
            "invalid_argument",
            f"{op}: map the ledger to exactly one of container_ref and a claim "
            "(custodian_role and claim_ref)",
            codes=("E_CLAIM_SOURCE_INVALID",), argument="container_ref")


def _require_map(profile: dict[str, Any], ledger_ref: str) -> dict[str, Any]:
    return _require_row(profile, "ledger_value_container_map", "ledger_ref", ledger_ref, "ledger map")


@operation(
    "add_ledger_map",
    group=_GROUP,
    summary=(
        "Map a ledger of a profile to the stock that reconciles it: a container of the "
        "profile, or a claim at a custodian."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(
            STRING, "ledger_value_container_map[].ledger_ref: a ledger of the profile; one map per ledger"),
        **_MAP_TARGET,
        "mapping_mode": _MAP_MODE,
    },
    required=("pipeline_profile_id", "ledger_ref"),
    companions=(
        "add_ledger and add_container for refs the profile does not declare yet",
        "set_product_claim on each product that runs the profile, when the target is a claim",
    ),
    codes=_MAP_CODES,
)
def add_ledger_map(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    _require_unused_row(
        profile, "ledger_value_container_map", "ledger_ref", args["ledger_ref"], "ledger map")
    row = _ordered(args, _MAP_ORDER)
    _check_map_target("add_ledger_map", row)
    _rows(profile, "ledger_value_container_map").append(row)


@operation(
    "update_ledger_map",
    group=_GROUP,
    summary=(
        "Change the map of one ledger. Naming a container replaces a claim target, and the reverse."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(STRING, "ledger_ref of the map to change"),
        **_MAP_TARGET,
        "mapping_mode": _MAP_MODE,
        "clear": _clear_param(("mapping_mode",)),
    },
    required=("pipeline_profile_id", "ledger_ref"),
    codes=_MAP_CODES,
)
def update_ledger_map(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_ledger_map"
    profile = _profile(ctx, args)
    row = _require_map(profile, args["ledger_ref"])
    container = args.get("container_ref")
    claim_given = args.get("custodian_role") is not None or args.get("claim_ref") is not None
    if container is not None and claim_given:
        raise _refuse(
            "invalid_argument",
            f"{op}: container_ref and a claim (custodian_role, claim_ref) are both given; a "
            "ledger maps to exactly one of them",
            codes=("E_CLAIM_SOURCE_INVALID",), argument="container_ref")
    target = container is not None or claim_given
    if container is not None:
        row["container_ref"] = container
        row.pop("custodian_role", None)
        row.pop("claim_ref", None)
    elif claim_given:
        d.set_fields(row, args, ("custodian_role", "claim_ref"))
        row.pop("container_ref", None)
    _update(op, row, args, ("mapping_mode",), other=_MAP_TARGET)
    if target:
        _check_map_target(op, row)
        _reorder(row, _MAP_ORDER)


@operation(
    "delete_ledger_map",
    group=_GROUP,
    summary="Remove the map of one ledger from a profile.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(STRING, "ledger_ref of the map to remove"),
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id", "ledger_ref"),
)
def delete_ledger_map(ctx: OpContext, args: dict[str, Any]) -> None:
    profile = _profile(ctx, args)
    row = _require_map(profile, args["ledger_ref"])
    _rows(profile, "ledger_value_container_map").remove(row)
    ctx.will_remove(
        "ledger map", args["ledger_ref"],
        _path(profile, f"ledger_value_container_map[{args['ledger_ref']}]"),
        "deleted by delete_ledger_map")


# ------------------------------------------------- non-payment step operations

_STEP_TARGET = {
    "fee_id": described(
        STRING, "The fee that carries the step. Give this or settlement_demand_id, not both"),
    "settlement_demand_id": described(
        STRING, "The settlement demand that carries the step. Give this or fee_id, not both"),
}

_STEP_CLEARABLE = tuple(f for f in _STEP_ORDER if f not in ("event_type", "date_policy", "text"))


def _step_contract(op: str, profile: dict[str, Any], args: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """The fee or the demand a step operation names: `(list path, id, contract)`."""
    fee_id, demand_id = args.get("fee_id"), args.get("settlement_demand_id")
    if (fee_id is None) == (demand_id is None):
        raise _refuse(
            "invalid_argument", f"{op}: give exactly one of fee_id or settlement_demand_id",
            argument="fee_id")
    if fee_id is not None:
        found = d.find_fee(profile, fee_id)
        if found is None:
            raise d.not_found("fee", fee_id, pipeline_profile_id=_pid(profile))
        sequence, contract = found
        return f"fee_sequences[{sequence.get('sequence_id')}].fees[{fee_id}]", fee_id, contract
    found = d.find_demand(profile, demand_id)
    if found is None:
        raise d.not_found("settlement demand", demand_id, pipeline_profile_id=_pid(profile))
    sequence, contract = found
    return (
        f"settlement_demand_sequences[{sequence.get('sequence_id')}].settlement_demands[{demand_id}]",
        demand_id, contract)


def _steps(contract: dict[str, Any], *, create: bool = False) -> list[Any]:
    steps = contract.get("non_payment_sequence")
    if not isinstance(steps, list):
        steps = []
        if create:
            contract["non_payment_sequence"] = steps
    return steps


def _require_step(steps: list[Any], index: int, contract_id: str, profile: dict[str, Any]) -> dict[str, Any]:
    if not 0 <= index < len(steps) or not isinstance(steps[index], dict):
        raise d.not_found(
            "non-payment step", f"index {index}", pipeline_profile_id=_pid(profile),
            contract=contract_id, count=len(steps))
    return steps[index]


@operation(
    "add_non_payment_step",
    group=_GROUP,
    summary=(
        "Add one non-payment step (warning, penalty or disable_tx) to the sequence of one fee "
        "or one settlement demand."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_STEP_TARGET,
        "index": described(
            INTEGER,
            "Zero-based position to insert the step at; omitted appends it to the sequence"),
        **_STEP_FIELDS,
    },
    required=("pipeline_profile_id", "event_type", "date_policy", "text"),
    companions=(
        "a penalty needs penalty_fee_id and at least one of amount_percentage, fixed_amount",
        "continue_while_unpaid true needs recurrence_date_policy and recurrence_anchor",
    ),
    codes=_STEP_CODES,
)
def add_non_payment_step(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "add_non_payment_step"
    profile = _profile(ctx, args)
    _, contract_id, contract = _step_contract(op, profile, args)
    step = _ordered(args, _STEP_ORDER)
    _check_step(op, step, "the step")
    _check_penalty_ids(profile, [step])
    steps = _steps(contract)
    index = args.get("index")
    if index is None:
        index = len(steps)
    if not 0 <= index <= len(steps):
        raise _refuse(
            "invalid_argument",
            f"{op}: index {index} is outside the sequence of '{contract_id}' (0..{len(steps)})",
            argument="index", count=len(steps))
    _steps(contract, create=True).insert(index, step)


@operation(
    "update_non_payment_step",
    group=_GROUP,
    summary=(
        "Change fields of one non-payment step of a fee or a settlement demand. The step that "
        "results must still satisfy the step contract."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_STEP_TARGET,
        "index": described(INTEGER, "Zero-based position of the step in the non_payment_sequence"),
        **_STEP_FIELDS,
        "clear": _clear_param(_STEP_CLEARABLE),
    },
    required=("pipeline_profile_id", "index"),
    companions=(
        "changing event_type away from penalty needs the penalty fields cleared in the same call",
    ),
    codes=_STEP_CODES,
)
def update_non_payment_step(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "update_non_payment_step"
    profile = _profile(ctx, args)
    _, contract_id, contract = _step_contract(op, profile, args)
    step = _require_step(_steps(contract), args["index"], contract_id, profile)
    _update(op, step, args, _STEP_ORDER)
    _reorder(step, _STEP_ORDER)
    _check_step(op, step, f"step {args['index']} of '{contract_id}'")
    _check_penalty_ids(profile, [step])


@operation(
    "delete_non_payment_step",
    group=_GROUP,
    summary=(
        "Remove one non-payment step from a fee or a settlement demand. Removing the last "
        "step removes the sequence."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        **_STEP_TARGET,
        "index": described(INTEGER, "Zero-based position of the step in the non_payment_sequence"),
        "on_reference": _ON_REFERENCE,
    },
    required=("pipeline_profile_id", "index"),
)
def delete_non_payment_step(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "delete_non_payment_step"
    profile = _profile(ctx, args)
    contract_path, contract_id, contract = _step_contract(op, profile, args)
    steps = _steps(contract)
    step = _require_step(steps, args["index"], contract_id, profile)
    steps.pop(args["index"])
    if not steps:
        contract.pop("non_payment_sequence", None)
    ctx.will_remove(
        "non-payment step", f"{contract_id} step {args['index']} ({step.get('event_type')})",
        _path(profile, f"{contract_path}.non_payment_sequence[{args['index']}]"),
        "deleted by delete_non_payment_step")
