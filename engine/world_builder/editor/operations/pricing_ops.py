"""Pricing operations (spec 97 §Pricing).

`set_fee_price`, `set_demand_price`, `set_fee_parties`, `set_demand_parties`,
`set_demand_netting`, `set_payment_terms`, `set_non_payment_sequence`.

Pricing in the current contract is the fee and settlement-demand drivers
(`count_cost`, `amount_percentage`, `formula_ref`), the parties and payment
dates of those contracts, and their non-payment terms (ADR-0007). Each
operation changes fields chapter 40 already defines on one fee or one
settlement demand, addressed by `pipeline_profile_id` plus `fee_id` or
`settlement_demand_id`.

A price is not an opening amount: nothing here opens or moves money, so no
money fact is named. Each operation records what it changed, before and
after, as a `pricing` note of the preview.

Refused here, because the spec says an operation refuses it: a profile, fee
or demand that does not exist; a fee or demand left with no driver; a
`plus_x` date policy left without its offset; a settlement-date field on a
demand (a demand has none); a penalty id that is already a fee or demand id
of the profile. Everything else is written and the loader reports it.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from engine.config import models as m
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    BOOLEAN, INTEGER, MONEY, NUMBER, STRING, OpContext, any_of, array_of, choice, described, enum,
    new_id, operation, option, ref, required_when, when,
)

_DRIVERS = ("count_cost", "amount_percentage", "formula_ref")
# The value-date policy tokens of chapter 40; the schema is their one source.
_DATE_POLICIES = tuple(m._VALUE_DATE_POLICIES)
# The policies that need their offset (chapter 40 §Value-date offset rules).
_PLUS_X_POLICIES = tuple(p for p in _DATE_POLICIES if "plus_x" in p)


def _offset(description: str, policy_field: str) -> dict[str, Any]:
    """The offset of a date policy in a new step: required while the policy
    named beside it is a `plus_x` policy."""
    return required_when(described(INTEGER, description), **{policy_field: _PLUS_X_POLICIES})

_COUNT_COST = {
    "type": "object",
    "properties": {
        "amount": described(NUMBER, "Cost per counted unit"),
        "currency": described(
            STRING,
            "ISO 4217 alpha-3. Omitted: the currency the driver already has, "
            "else money.default_currency"),
    },
    "required": ["amount"],
    # A misnamed key is refused by the registry, not dropped.
    "additionalProperties": False,
}

# The registry's money schema with its object form closed: `overdue_amount`
# is written as given, so a key it does not have would reach the document.
_MONEY = {**MONEY, "anyOf": [
    {**form, "additionalProperties": False} if form.get("type") == "object" else form
    for form in MONEY["anyOf"]]}

_PROFILE_ID = ref("profile", "pipeline_profile_id of the profile that authors the contract")
# A fee, a demand or a role of a contract is named inside that profile.
_IN_PROFILE = {"profile": "pipeline_profile_id"}
_FEE_ID = ref("fee", "fee_id of one fee of that profile", **_IN_PROFILE)
_DEMAND_ID = ref("demand", "settlement_demand_id of one settlement demand of that profile", **_IN_PROFILE)
# An operation on one contract names a fee or a settlement demand.
_ONE_CONTRACT = choice(
    option("fee", "fee_id"), option("settlement demand", "settlement_demand_id"), required=True)


def _role(description: str, *, also: Any = None) -> dict[str, Any]:
    """A party of a contract: a role the products that run the profile bind,
    or a `ctx.` context reference."""
    return ref("role", description, context=True, also=also, **_IN_PROFILE)


# -------------------------------------------------------------------- helpers


def _fee(ctx: OpContext, args: dict[str, Any]) -> dict[str, Any]:
    profile = d.require_profile(ctx.doc, args["pipeline_profile_id"])
    return d.require_fee(profile, args["fee_id"])


def _demand(ctx: OpContext, args: dict[str, Any]) -> dict[str, Any]:
    profile = d.require_profile(ctx.doc, args["pipeline_profile_id"])
    return d.require_demand(profile, args["settlement_demand_id"])


def _contract(ctx: OpContext, args: dict[str, Any], op: str) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """The fee or the demand an operation on either addresses:
    `(kind, id, contract, profile)` with kind `fee` or `settlement_demand`."""
    fee_id = args.get("fee_id")
    demand_id = args.get("settlement_demand_id")
    if fee_id is None and demand_id is None:
        raise OperationError(
            "missing_argument",
            f"{op}: give fee_id or settlement_demand_id (exactly one)",
            details={"missing": ["fee_id | settlement_demand_id"]})
    if fee_id is not None and demand_id is not None:
        raise OperationError(
            "invalid_argument",
            f"{op}: give fee_id or settlement_demand_id, not both",
            details={"argument": "settlement_demand_id"})
    profile = d.require_profile(ctx.doc, args["pipeline_profile_id"])
    if fee_id is not None:
        return "fee", fee_id, d.require_fee(profile, fee_id), profile
    return "settlement_demand", demand_id, d.require_demand(profile, demand_id), profile


def _id_data(args: dict[str, Any], kind: str, entity_id: str) -> dict[str, Any]:
    key = "fee_id" if kind == "fee" else "settlement_demand_id"
    return {"pipeline_profile_id": args["pipeline_profile_id"], key: entity_id}


def _pick(contract: dict[str, Any], names: Any) -> dict[str, Any]:
    """The authored values of `names` on a contract (absent keys left out)."""
    return {n: copy.deepcopy(contract[n]) for n in names if n in contract}


def _shown(value: Any) -> str:
    if value is None:
        return "not set"
    if isinstance(value, list):
        return f"{len(value)} step(s)"
    return repr(value)


def _note(ctx: OpContext, op: str, kind: str, entity_id: str, args: dict[str, Any],
          before: dict[str, Any], after: dict[str, Any]) -> None:
    """Record what a pricing operation changed. The preview shows `before`
    and `after` (the fields this operation covers, as authored); the message
    names the fields that differ."""
    label = "fee" if kind == "fee" else "settlement demand"
    changed = [name for name in dict.fromkeys([*before, *after])
               if before.get(name) != after.get(name)]
    what = "; ".join(
        f"{name}: {_shown(before.get(name))} -> {_shown(after.get(name))}" for name in changed
    ) or "no field changed"
    ctx.note(
        "pricing",
        f"{op}: {label} '{entity_id}' of profile '{args['pipeline_profile_id']}': {what}",
        **_id_data(args, kind, entity_id), changed=changed, before=before, after=after)


def _clear_list(args: dict[str, Any], op: str, allowed: tuple[str, ...], why_not: str) -> list[str]:
    """The `clear` argument, checked against the fields this operation may
    remove and against the fields the same call sets."""
    clear = list(args.get("clear") or [])
    refused = [name for name in clear if name not in allowed]
    if refused:
        raise OperationError(
            "not_allowed", f"{op}: cannot clear {refused}: {why_not}",
            details={"argument": "clear", "fields": refused, "clearable": list(allowed)})
    both = [name for name in clear if args.get(name) is not None]
    if both:
        raise OperationError(
            "invalid_argument", f"{op}: {both} is both set and cleared; give one",
            details={"argument": "clear", "fields": both})
    return clear


def _require_non_empty(args: dict[str, Any], names: Any, op: str) -> None:
    for name in names:
        value = args.get(name)
        if isinstance(value, str) and not value.strip():
            raise OperationError(
                "invalid_argument", f"{op}: {name} must not be empty",
                details={"argument": name})


# -------------------------------------------------------------------- drivers


def _set_drivers(ctx: OpContext, args: dict[str, Any], op: str, kind: str, entity_id: str,
                 contract: dict[str, Any], missing_code: str) -> None:
    if not args.get("clear"):
        d.require_any(args, _DRIVERS, op)
    clear = _clear_list(args, op, _DRIVERS, "clear takes driver names")
    before = _pick(contract, _DRIVERS)
    if args.get("count_cost") is not None:
        cost = args["count_cost"]
        existing = contract.get("count_cost")
        currency = cost.get("currency") or (
            existing.get("currency") if isinstance(existing, dict) else None)
        currency = d.require_currency(ctx.doc, currency, f"{op}: count_cost")
        contract["count_cost"] = {"amount": cost["amount"], "currency": currency}
    d.set_fields(contract, args, ("amount_percentage", "formula_ref"))
    for name in clear:
        contract.pop(name, None)
    if not any(contract.get(name) is not None for name in _DRIVERS):
        label = "fee" if kind == "fee" else "settlement demand"
        raise OperationError(
            "missing_required_field",
            f"{op}: {label} '{entity_id}' would be left with no amount driver; at least one "
            f"of {list(_DRIVERS)} remains",
            details={"missing": list(_DRIVERS), "at_least": 1, "codes": [missing_code],
                     **_id_data(args, kind, entity_id)})
    _note(ctx, op, kind, entity_id, args, before, _pick(contract, _DRIVERS))


_DRIVER_PARAMS = {
    "count_cost": described(
        _COUNT_COST, "Driver count_cost: a cost per counted unit, {amount, currency}"),
    "amount_percentage": described(
        NUMBER, "Driver amount_percentage: a fraction of the triggering amount (0.02 is 2%)"),
    "formula_ref": described(
        STRING,
        "Driver formula_ref: a name the schema accepts. The runtime does not expand it; "
        "the editor gives it no meaning"),
    "clear": array_of(
        enum(_DRIVERS), "Drivers to remove. At least one driver must remain after the operation"),
}


@operation(
    "set_fee_price",
    group="pricing",
    summary=(
        "Set the price of one fee: count_cost, amount_percentage and/or formula_ref. "
        "At least one driver remains."
    ),
    params={"pipeline_profile_id": _PROFILE_ID, "fee_id": _FEE_ID, **_DRIVER_PARAMS},
    required=("pipeline_profile_id", "fee_id"),
    codes=("E_FEE_DRIVER_MISSING", "E_FEE_CURRENCY_INVALID"),
)
def set_fee_price(ctx: OpContext, args: dict[str, Any]) -> None:
    fee = _fee(ctx, args)
    _set_drivers(ctx, args, "set_fee_price", "fee", args["fee_id"], fee, "E_FEE_DRIVER_MISSING")


@operation(
    "set_demand_price",
    group="pricing",
    summary=(
        "Set the amount drivers of one settlement demand: count_cost, amount_percentage "
        "and/or formula_ref. At least one driver remains."
    ),
    params={"pipeline_profile_id": _PROFILE_ID, "settlement_demand_id": _DEMAND_ID, **_DRIVER_PARAMS},
    required=("pipeline_profile_id", "settlement_demand_id"),
    codes=("E_SETTLEMENT_DEMAND_DRIVER_MISSING", "E_FEE_CURRENCY_INVALID"),
)
def set_demand_price(ctx: OpContext, args: dict[str, Any]) -> None:
    demand = _demand(ctx, args)
    _set_drivers(
        ctx, args, "set_demand_price", "settlement_demand", args["settlement_demand_id"],
        demand, "E_SETTLEMENT_DEMAND_DRIVER_MISSING")


# -------------------------------------------------------------------- parties


_FEE_PARTIES = ("beneficiary_role", "payer_role", "beneficiary_product_role")
_FEE_PARTIES_CLEARABLE = ("payer_role", "beneficiary_product_role")
_ROLE_HELP = "a role bound on the product, or a context reference (ctx.instrument, ctx.pop, ...)"


@operation(
    "set_fee_parties",
    group="pricing",
    summary="Set the parties of one fee: beneficiary_role, payer_role, beneficiary_product_role.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": _FEE_ID,
        "beneficiary_role": _role(f"The creditor of the fee: {_ROLE_HELP}"),
        "payer_role": _role(f"The debtor of the fee: {_ROLE_HELP}"),
        "beneficiary_product_role": _role(
            "The role naming which product of the beneficiary owns the fee contract; needed "
            "when the beneficiary vendor owns more than one product"),
        "clear": array_of(
            enum(_FEE_PARTIES_CLEARABLE),
            "Optional party fields to remove. beneficiary_role is required on a fee and "
            "cannot be cleared"),
    },
    required=("pipeline_profile_id", "fee_id"),
    codes=(
        "E_PIPELINE_ROLE_UNRESOLVED", "E_PIPELINE_CONTEXT_REF_INVALID",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_INVOICE_PARTY_PRODUCT_MISSING",
        "E_INVOICE_PARTY_PRODUCT_INVALID", "E_FEE_PAYER_MISSING", "E_CREDITOR_RECEIPT_MISSING",
    ),
)
def set_fee_parties(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "set_fee_parties"
    if not args.get("clear"):
        d.require_any(args, _FEE_PARTIES, op)
    _require_non_empty(args, _FEE_PARTIES, op)
    clear = _clear_list(
        args, op, _FEE_PARTIES_CLEARABLE, "beneficiary_role is required on a fee")
    fee = _fee(ctx, args)
    before = _pick(fee, _FEE_PARTIES)
    d.set_fields(fee, args, _FEE_PARTIES)
    for name in clear:
        fee.pop(name, None)
    _note(ctx, op, "fee", args["fee_id"], args, before, _pick(fee, _FEE_PARTIES))


_DEMAND_PARTIES = ("creditor_role", "debtor_role")


@operation(
    "set_demand_parties",
    group="pricing",
    summary="Set the parties of one settlement demand: creditor_role and debtor_role.",
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "settlement_demand_id": _DEMAND_ID,
        "creditor_role": _role(f"Who is owed: {_ROLE_HELP}"),
        "debtor_role": _role(
            f"Who owes: {_ROLE_HELP}. '{m.LOAD_PAYER_ROLE}' is allowed only as the debtor of "
            f"'{m.SD_LOAD_POP_TO_RAIL}'", also=(m.LOAD_PAYER_ROLE,)),
    },
    required=("pipeline_profile_id", "settlement_demand_id"),
    codes=(
        "E_PIPELINE_ROLE_UNRESOLVED", "E_PIPELINE_CONTEXT_REF_INVALID",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_POP_SETTLEMENT_INVALID",
        "E_INVOICE_PARTY_PRODUCT_MISSING", "E_INVOICE_PARTY_PRODUCT_INVALID",
        "E_CREDITOR_RECEIPT_MISSING",
    ),
)
def set_demand_parties(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "set_demand_parties"
    d.require_any(args, _DEMAND_PARTIES, op)
    _require_non_empty(args, _DEMAND_PARTIES, op)
    demand = _demand(ctx, args)
    before = _pick(demand, _DEMAND_PARTIES)
    d.set_fields(demand, args, _DEMAND_PARTIES)
    _note(ctx, op, "settlement_demand", args["settlement_demand_id"], args,
          before, _pick(demand, _DEMAND_PARTIES))


@operation(
    "set_demand_netting",
    group="pricing",
    summary=(
        "Set netting on one settlement demand: true joins the signed aggregation of its "
        "grouping tuple, false is invoiced and paid for its own amount."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "settlement_demand_id": _DEMAND_ID,
        "netting": described(BOOLEAN, "settlement_demands[].netting (the loader's default is true)"),
    },
    required=("pipeline_profile_id", "settlement_demand_id", "netting"),
    codes=("E_NETTING_INVALID",),
)
def set_demand_netting(ctx: OpContext, args: dict[str, Any]) -> None:
    demand = _demand(ctx, args)
    before = _pick(demand, ("netting",))
    demand["netting"] = args["netting"]
    _note(ctx, "set_demand_netting", "settlement_demand", args["settlement_demand_id"], args,
          before, _pick(demand, ("netting",)))


# -------------------------------------------------------------- payment terms


# (policy field, offset field) pairs of a contract. A fee has all three; a
# settlement demand has no settlement date of its own.
_ISSUE = ("invoice_issue_date_policy", "invoice_issue_date_offset_days")
_DUE = ("payment_due_date_policy", "payment_due_date_offset_days")
_SETTLEMENT = ("settlement_value_date_policy", "settlement_value_date_offset_days")
_TRIGGER_EVENT = "settlement_trigger_event"
_FEE_TERMS = _ISSUE + _DUE + _SETTLEMENT + (_TRIGGER_EVENT,)
_DEMAND_TERMS = _ISSUE + _DUE
_FEE_ONLY_TERMS = _SETTLEMENT + (_TRIGGER_EVENT,)
# What the schema leaves optional, so `clear` may remove it.
_FEE_TERMS_CLEARABLE = _ISSUE + _DUE + (_SETTLEMENT[1], _TRIGGER_EVENT)
_DEMAND_TERMS_CLEARABLE = (_ISSUE[1], _DUE[1])


@operation(
    "set_payment_terms",
    group="pricing",
    summary=(
        "Set the payment terms of one fee or one settlement demand: invoice issue date, "
        "payment due date, and on a fee the settlement date and settlement_trigger_event."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": described(_FEE_ID, "The fee to change. Give exactly one of fee_id / settlement_demand_id"),
        "settlement_demand_id": described(
            _DEMAND_ID, "The settlement demand to change. Give exactly one of fee_id / settlement_demand_id"),
        "invoice_issue_date_policy": enum(_DATE_POLICIES, "When the invoice is issued"),
        "invoice_issue_date_offset_days": described(
            INTEGER,
            "Offset of the issue date (>= 0); a plus_x policy needs it, here or already on the contract"),
        "payment_due_date_policy": enum(_DATE_POLICIES, "When payment is due"),
        "payment_due_date_offset_days": described(
            INTEGER,
            "Offset of the due date (>= 0); a plus_x policy needs it, here or already on the contract"),
        "settlement_value_date_policy": enum(
            _DATE_POLICIES, "Fee only: the settlement value date. A settlement demand has none"),
        "settlement_value_date_offset_days": described(
            INTEGER,
            "Fee only: offset of the settlement date (>= 0); a plus_x policy needs it, here or "
            "already on the contract"),
        "settlement_trigger_event": described(
            STRING, "Fee only: invoice_transaction_event for deferred fee collection"),
        "clear": array_of(
            enum(_FEE_TERMS_CLEARABLE),
            "Optional term fields to remove. On a fee an issue or due policy that is removed "
            "falls back to the settlement date; on a demand only the two offsets are optional"),
    },
    required=("pipeline_profile_id",),
    choices=(_ONE_CONTRACT,),
    companions=(
        "a date policy that contains plus_x needs its _offset_days in the same operation or "
        "already on the contract",
    ),
    codes=("E_VALUE_DATE_POLICY_INVALID", "E_VALUE_DATE_OFFSET_REQUIRED"),
)
def set_payment_terms(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "set_payment_terms"
    kind, entity_id, contract, _ = _contract(ctx, args, op)
    is_fee = kind == "fee"
    if not is_fee:
        given = [n for n in _FEE_ONLY_TERMS if args.get(n) is not None]
        given += [n for n in (args.get("clear") or []) if n in _FEE_ONLY_TERMS]
        if given:
            raise OperationError(
                "not_allowed",
                f"{op}: a settlement demand has no {sorted(set(given))}; it is issued and due "
                "by invoice_issue_date_* and payment_due_date_*. Those fields belong to a fee",
                details={"fields": sorted(set(given)), **_id_data(args, kind, entity_id)})
    terms = _FEE_TERMS if is_fee else _DEMAND_TERMS
    if not args.get("clear"):
        d.require_any(args, terms, op)
    clear = _clear_list(
        args, op, _FEE_TERMS_CLEARABLE if is_fee else _DEMAND_TERMS_CLEARABLE,
        "the schema requires that field on a fee" if is_fee
        else "the schema requires both date policies on a settlement demand")
    before = _pick(contract, terms)
    written = d.set_fields(contract, args, terms)
    for name in clear:
        contract.pop(name, None)
    touched = set(written) | set(clear)
    pairs = (_ISSUE, _DUE, _SETTLEMENT) if is_fee else (_ISSUE, _DUE)
    missing = [
        offset for policy, offset in pairs
        if (policy in touched or offset in touched)
        and isinstance(contract.get(policy), str) and "plus_x" in contract[policy]
        and contract.get(offset) is None
    ]
    if missing:
        raise OperationError(
            "missing_required_field",
            f"{op}: a date policy that contains plus_x needs its offset; give {missing}",
            details={"missing": missing, "codes": ["E_VALUE_DATE_OFFSET_REQUIRED"],
                     **_id_data(args, kind, entity_id)})
    _note(ctx, op, kind, entity_id, args, before, _pick(contract, terms))


# ------------------------------------------------------- non-payment sequence


_PENALTY_ONLY = {"event_type": "penalty"}
_RECURRING_ONLY = {"event_type": "penalty", "continue_while_unpaid": True}
_STEP_PROPERTIES: dict[str, dict[str, Any]] = {
    "event_type": enum(m.NON_PAYMENT_EVENT_TYPES, "What the step does"),
    "date_policy": enum(
        _DATE_POLICIES,
        "When the step fires, counted from the payment_due_date of the oldest overdue invoice"),
    "date_offset_days": _offset(
        "Offset (>= 0); required when date_policy contains plus_x", "date_policy"),
    "text": described(STRING, "The message of the step (non-empty)"),
    "overdue_amount": described(
        _MONEY,
        "Optional: the step also needs the unpaid aggregate to be above this amount (> 0): "
        "a number, or {amount, currency}. Written as given"),
    "penalty_fee_id": when(required_when(new_id(
        "fee", "Penalty step: id of the fee invoice it issues; not a fee or demand id of the profile"),
        **_PENALTY_ONLY), **_PENALTY_ONLY),
    "amount_percentage": when(described(
        NUMBER, "Penalty step: fraction of the unpaid aggregate (> 0)"), **_PENALTY_ONLY),
    "fixed_amount": when(described(
        {"type": "object",
         "properties": {
             "amount": described(NUMBER, "The amount charged"),
             "currency": described(STRING, "ISO 4217 alpha-3 code"),
         },
         "required": ["amount", "currency"],
         "additionalProperties": False},
        "Penalty step: a fixed charge {amount, currency}"), **_PENALTY_ONLY),
    "continue_while_unpaid": when(described(
        BOOLEAN, "Penalty step: true repeats the penalty while the aggregate stays unpaid"),
        **_PENALTY_ONLY),
    "recurrence_date_policy": when(required_when(enum(
        _DATE_POLICIES, "Penalty step with continue_while_unpaid: when it repeats"),
        **_RECURRING_ONLY), **_RECURRING_ONLY),
    "recurrence_date_offset_days": when(_offset(
        "Offset of the recurrence (>= 0); required when its policy contains plus_x",
        "recurrence_date_policy"), **_RECURRING_ONLY),
    "recurrence_anchor": when(required_when(enum(
        m.NON_PAYMENT_RECURRENCE_ANCHORS, "What the recurrence is counted from"),
        **_RECURRING_ONLY), **_RECURRING_ONLY),
}
_STEP = {
    "type": "object",
    "description": "One step of the sequence: a warning, a penalty or disable_tx",
    "properties": _STEP_PROPERTIES,
    "required": ["event_type", "date_policy", "text"],
    "additionalProperties": False,
    # The step contract of ADR-0007, which the loader reports
    # (E_NON_PAYMENT_PENALTY_INVALID).
    "x-any-of": [any_of(
        "amount_percentage", "fixed_amount",
        text="A penalty needs amount_percentage, fixed_amount, or both", when=_PENALTY_ONLY)],
}


def _sequence_summary(sequence: Any) -> Optional[list[dict[str, Any]]]:
    if not isinstance(sequence, list):
        return None
    return copy.deepcopy(sequence)


@operation(
    "set_non_payment_sequence",
    group="pricing",
    summary=(
        "Replace the whole non-payment sequence (warning, penalty, disable_tx steps) of one "
        "fee or one settlement demand; an empty list or remove: true removes it."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": described(_FEE_ID, "The fee to change. Give exactly one of fee_id / settlement_demand_id"),
        "settlement_demand_id": described(
            _DEMAND_ID, "The settlement demand to change. Give exactly one of fee_id / settlement_demand_id"),
        "steps": array_of(
            _STEP,
            "The new sequence, in order; it replaces every step the contract has. [] removes "
            "the sequence"),
        "remove": described(BOOLEAN, "true removes non_payment_sequence from the contract"),
    },
    required=("pipeline_profile_id",),
    choices=(
        _ONE_CONTRACT,
        choice(option("replace", "steps"), option("remove", "remove"), required=True),
    ),
    codes=(
        "E_NON_PAYMENT_EVENT_TYPE_INVALID", "E_NON_PAYMENT_STEP_INVALID",
        "E_NON_PAYMENT_PENALTY_INVALID", "E_NON_PAYMENT_PENALTY_ID_INVALID",
    ),
)
def set_non_payment_sequence(ctx: OpContext, args: dict[str, Any]) -> None:
    op = "set_non_payment_sequence"
    kind, entity_id, contract, profile = _contract(ctx, args, op)
    steps = args.get("steps")
    remove = bool(args.get("remove"))
    if steps is None and not remove:
        raise OperationError(
            "nothing_to_change", f"{op}: give steps (the new sequence) or remove: true",
            details={"accepted": ["steps", "remove"]})
    if remove and steps:
        raise OperationError(
            "invalid_argument", f"{op}: steps and remove: true are both given; give one",
            details={"argument": "remove"})
    before = _sequence_summary(contract.get("non_payment_sequence"))
    if remove or not steps:
        contract.pop("non_payment_sequence", None)
        _note(ctx, op, kind, entity_id, args,
              {"non_payment_sequence": before}, {"non_payment_sequence": None})
        return
    # A misnamed step field never reaches here: the step schema is closed
    # (`additionalProperties: False`), so the registry refuses it.
    for index, step in enumerate(steps):
        penalty_fee_id = step.get("penalty_fee_id")
        if penalty_fee_id is not None and d.contract_kind_of(profile, penalty_fee_id) is not None:
            raise OperationError(
                "id_in_use",
                f"{op}: steps[{index}].penalty_fee_id '{penalty_fee_id}' is already a fee or "
                f"settlement demand id of profile '{args['pipeline_profile_id']}'",
                details={"kind": "penalty fee", "id": penalty_fee_id, "index": index,
                         "codes": ["E_NON_PAYMENT_PENALTY_ID_INVALID"]})
    # A null inside a step means "not given"; the document does not carry it.
    contract["non_payment_sequence"] = [
        {k: copy.deepcopy(v) for k, v in step.items() if v is not None} for step in steps]
    _note(ctx, op, kind, entity_id, args,
          {"non_payment_sequence": before},
          {"non_payment_sequence": _sequence_summary(contract["non_payment_sequence"])})
