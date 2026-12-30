"""Operation family `kits` (spec 97 §Kits, ADR-0012 decisions 7 and 13).
Registered on import.

A kit is a named batch of primitive operations. Its handler never writes the
document: it builds the batch (`kit_profiles`) and applies each primitive with
`ctx.apply`, so the preview's expanded batch is exactly what will be written.

Four rules hold for every kit here.

**Ids and names.** `vendor_id`, `product_id` and `pipeline_profile_id` are
required arguments. Every other name a kit writes (a container ref, a claim
ref, a sequence id, a fee id that is no contract token, an intermediate intent
id, a role name, a label) is an optional argument with a suggested default.
A suggestion that is used is recorded as a `default_applied` note with the
field and the value, so the preview shows it. Suggestions are not engine
constants and none is an id of a shipped world.

**Money.** A kit names every amount it writes (spec 97 §Money facts the
editor must be able to name). The primitives `set_container_opening`,
`set_deposit_opening`, `bind_pop_custodian` / `set_own_funds` and
`create_product_link` name the rows they write; a kit adds what they do not:
the settlement demands of a rail and of an issuer (the Load and Withdraw rows
of the table), each fee contract, and a raise of backing cash. A money fact
the author must give and did not is refused with `missing_money_fact` before
anything is applied, with every missing fact named at once. Money arguments
are therefore not in the registry's required tuple.

**Backing cash.** Three kits open an amount another party's cash must cover:
an issuer's claims and a Pop's claim at a custodian (`E_CUSTODIAN_CASH_SHORT`)
and a link's opening balance at the issuer (`E_OPENING_CASH_SHORT`). Each
takes `top_up_backing_cash`. When it is true the kit raises that cash opening
by the same amount and says so in a money fact. When it is not, the kit
checks the cash already there and refuses with `missing_money_fact` if it
would be short. The cash container of a custodian is found as chapter 40
defines it (the container its payment policies are sourced from), never by a
name; the issuer's is the contract token `customer_funds_cash_container`.

**Parties.** A kit that needs a party that must already exist (the issuer its
funding rail and its correspondent; `kit_bank_pop` the Pop and the custodian;
the attach kits the Pop and the product; a channel or a path sink the product
its bound destination names) refuses with `missing_companion` and names the
kit or operation that creates it.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from engine.config.models import (
    CHANNEL_MESSAGE_PATTERNS,
    CONTEXT_REF_PREFIX,
    CORRESPONDENT_ROLE,
    CTX_POP_PLACEHOLDER,
    CUSTODIAN_PRODUCT_CLASS,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    DEFAULT_POP_CLAIM_REF,
    FEE_FUNDING_RAIL_LOAD,
    FUNDING_RAIL_ROLE,
    INSTRUMENT_PRODUCT_CLASSES,
    LOAD_FUNDING_INTENT_ID,
    LOAD_PAYER_ROLE,
    NEED_GEOGRAPHIES,
    NEED_PRESENCES,
    RESERVED_INTENT_IDS,
    SD_LOAD_POP_TO_RAIL,
    SD_LOAD_RAIL_TO_ISSUER,
    SD_WITHDRAW_ISSUER_TO_RAIL,
    SD_WITHDRAW_RAIL_TO_POP,
    SINK_PRODUCT_CLASSES,
    is_holder_scoped_pattern,
)
from engine.pipeline.postings import CUSTOMER_FUNDS_LEDGER_REF
from engine.pipeline.role_resolver import CTX_INSTRUMENT
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.operations import kit_profiles as kp
from engine.world_builder.editor.registry import (
    BOOLEAN,
    INTEGER,
    MONEY,
    NUMBER,
    STRING,
    FinalIds,
    OpContext,
    array_of,
    described,
    enum,
    operation,
)

_GROUP = "kits"

# The registry's money schema with its object form closed, so a kit refuses a
# key a money object does not have instead of handing it on to be dropped.
_MONEY = {**MONEY, "anyOf": [
    {**form, "additionalProperties": False} if form.get("type") == "object" else form
    for form in MONEY["anyOf"]]}

# Product class names (spec 31 §Product classes): contract tokens.
_PREPAID_CLASS = "RetailPayment-Card-Prepaid"
_SINK_CLASS, _CHANNEL_CLASS = SINK_PRODUCT_CLASSES
assert _PREPAID_CLASS in INSTRUMENT_PRODUCT_CLASSES
assert (_SINK_CLASS, _CHANNEL_CLASS) == ("SinkProduct", "SinkChannelProduct")

# Suggested names. They are defaults of optional arguments, shown in the
# preview when used; an author who wants other names gives them.
_SELF_AGENT_ROLE = "self_agent"
_SELF_PRODUCT_ROLE = "self_product"
_SUGGESTED_SPEND_INTENT = "Purchase"
_SUGGESTED_REFUND_INTENT = "Refund"
# Spec 97 §Kits names the payout intent of the rail kit.
_SUGGESTED_PAYOUT_INTENT = "Withdraw-Payout"

_HOPS = ("acquirer", "scheme", "processor")


# ===================================================================== helpers


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _amount_scale_dp(doc: dict[str, Any]) -> int:
    simulation = doc.get("simulation")
    scale = simulation.get("amount_scale_dp") if isinstance(simulation, dict) else None
    if isinstance(scale, bool) or not isinstance(scale, int) or scale < 0:
        return 2
    return scale


def _clean(value: float) -> float:
    """A sum of authored amounts without binary noise."""
    return round(value, 9)


def _apply(ctx: OpContext, ops: list[kp.Op]) -> None:
    for name, op_args in ops:
        ctx.apply(name, op_args)


def _ensure_pipeline(ctx: OpContext) -> None:
    if d.pipeline(ctx.doc) is None:
        ctx.apply("create_pipeline", {})


def _suggest(ctx: OpContext, kit: str, field: str, value: Any, why: str = "") -> Any:
    """Record a suggested default the kit is about to write."""
    ctx.note(
        "default_applied",
        f"{kit}: {field} was not given; suggested {value!r}" + (f" ({why})" if why else ""),
        kit=kit, field=field, value=copy.deepcopy(value))
    return value


def _label(ctx: OpContext, kit: str, args: dict[str, Any], key: str, entity_id: str) -> str:
    if args.get(key) is not None:
        return args[key]
    return _suggest(ctx, kit, key, entity_id, "the id itself")


def _only_keys(kit: str, value: dict[str, Any], allowed: Any, what: str) -> None:
    """Refuse a key a nested object does not take (the registry checks the
    top level only), so a misnamed field is named, not dropped."""
    unknown = sorted(str(k) for k in value if k not in allowed)
    if unknown:
        raise OperationError(
            "unknown_argument",
            f"{kit}: {what} has unknown key(s) {unknown}; it takes {sorted(allowed)}",
            details={"unknown": unknown, "accepted": sorted(allowed), "argument": what})


class _Names:
    """The optional `names` argument of a kit: the author's names over the
    kit's suggestions. A suggestion is noted the first time it is used."""

    def __init__(self, ctx: OpContext, kit: str, args: dict[str, Any],
                 suggestions: dict[str, str]) -> None:
        given = args.get("names") or {}
        _only_keys(kit, given, suggestions, "names")
        for key, value in given.items():
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise OperationError(
                    "invalid_argument", f"{kit}: names.{key} must be a non-empty string",
                    details={"argument": f"names.{key}"})
        self._ctx, self._kit = ctx, kit
        self._given = {k: v for k, v in given.items() if v is not None}
        self._suggestions = suggestions
        self._noted: set[str] = set()

    def given(self, key: str) -> Optional[str]:
        return self._given.get(key)

    def __getitem__(self, key: str) -> str:
        if key in self._given:
            return self._given[key]
        value = self._suggestions[key]
        if key not in self._noted:
            self._noted.add(key)
            _suggest(self._ctx, self._kit, f"names.{key}", value)
        return value


def _names_param(entries: dict[str, str]) -> dict[str, Any]:
    """The schema of a `names` argument: one optional string per name."""
    return {
        "type": "object",
        "description": (
            "Optional names the kit writes inside the profile and the product. Each has a "
            "suggested default; a suggestion that is used is shown in the preview as a "
            "default_applied note."),
        "properties": {key: described(STRING, text) for key, text in entries.items()},
        "additionalProperties": False,
    }


class _Missing:
    """The money facts the author did not give, collected so that one refusal
    names every one of them (spec 97 §Kits)."""

    def __init__(self, kit: str) -> None:
        self.kit = kit
        self.names: list[str] = []
        self.facts: list[str] = []
        self.details: dict[str, Any] = {}

    def need(self, name: str, fact: str, **details: Any) -> None:
        if name not in self.names:
            self.names.append(name)
            self.facts.append(fact)
        for key, value in details.items():
            if key == "codes":
                self.details["codes"] = sorted(set(self.details.get("codes", [])) | set(value))
            else:
                self.details[key] = value

    def raise_if_any(self) -> None:
        if not self.names:
            return
        raise OperationError(
            "missing_money_fact",
            f"{self.kit}: the kit moves or opens money and these facts were not given: "
            + "; ".join(f"{name} ({fact})" for name, fact in zip(self.names, self.facts)),
            details={"missing": list(self.names), "facts": list(self.facts), **self.details})


def _opening(args: dict[str, Any], key: str, missing: _Missing, fact: str, prefix: str = "") -> float:
    value = _number(args.get(key))
    if value is None:
        missing.need(prefix + key, fact)
        return 0.0
    return value


def _currency(doc: dict[str, Any], args: dict[str, Any], missing: _Missing, what: str,
              prefix: str = "") -> Optional[str]:
    """The currency of a container opening: the one given, else
    `money.default_currency`; a missing fact when the document names neither."""
    if args.get("currency"):
        return args["currency"]
    currency = d.default_currency(doc)
    if currency is None:
        missing.need(
            prefix + "currency",
            f"the currency of {what}: none was given and the document has no "
            "money.default_currency (set_money)",
            companion="set_money")
    return currency


def _need_default_currency(doc: dict[str, Any], missing: _Missing, what: str) -> Optional[str]:
    """An opening claim row is in `money.default_currency` and in nothing else
    (`E_CLAIM_OPENING_CURRENCY_INVALID`)."""
    currency = d.default_currency(doc)
    if currency is None:
        missing.need(
            "money.default_currency",
            f"the currency of {what}: an opening claim row is in money.default_currency, and "
            "the document has none (set_money)",
            companion="set_money", codes=["E_CLAIM_OPENING_CURRENCY_INVALID"])
    return currency


def _non_negative(kit: str, key: str, value: float, why: str) -> None:
    if value < 0:
        raise OperationError(
            "invalid_argument", f"{kit}: {key} must not be below zero ({why}); got {value:g}",
            details={"argument": key})


def _party(kit: str, doc: dict[str, Any], ref: dict[str, Any], argument: str, what: str,
           companion: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """A product that must already be in the document."""
    _only_keys(kit, ref, ("vendor_id", "product_id"), argument)
    found = d.find_product(doc, ref["product_id"], ref.get("vendor_id"))
    if found is None:
        raise OperationError(
            "missing_companion",
            f"{kit}: {what} '{ref['product_id']}' is not in the document; create it first with "
            f"{companion}",
            details={"companion": companion, "argument": argument, "kind": "product",
                     "id": ref["product_id"], "vendor_id": ref.get("vendor_id")})
    return found


def _custodian(kit: str, doc: dict[str, Any], ref: dict[str, Any],
               argument: str) -> tuple[dict[str, Any], dict[str, Any]]:
    vendor, product = _party(kit, doc, ref, argument, "custodian product", "kit_custodian_bank")
    if product.get("product_class") != CUSTODIAN_PRODUCT_CLASS:
        raise OperationError(
            "not_allowed",
            f"{kit}: product '{product.get('product_id')}' is a '{product.get('product_class')}'; "
            f"{argument} names a {CUSTODIAN_PRODUCT_CLASS} (kit_custodian_bank creates one)",
            details={"argument": argument, "kind": "product", "id": product.get("product_id"),
                     "product_class": product.get("product_class"),
                     "companion": "kit_custodian_bank", "codes": ["E_CUSTODIAN_INVALID"]})
    return vendor, product


def _pop(kit: str, doc: dict[str, Any], pop_id: str) -> dict[str, Any]:
    pop = d.find_pop(doc, pop_id)
    if pop is None:
        raise OperationError(
            "missing_companion",
            f"{kit}: Pop '{pop_id}' is not in the document; create it first with create_pop",
            details={"companion": "create_pop", "argument": "pop_id", "kind": "pop", "id": pop_id})
    return pop


def _cash_container_ref(profile: Optional[dict[str, Any]]) -> Optional[str]:
    """The cash container of a custodian profile as chapter 40 defines it: the
    container its payment policies are sourced from (the `settlement_demand`
    policy first), else its first container that is not context-scoped."""
    if profile is None:
        return None
    policies = [p for p in d.profile_list(profile, "settlement_payment_policies") if isinstance(p, dict)]
    for policy in sorted(policies, key=lambda p: p.get("applies_to_category") != kp.DEMAND_CATEGORY):
        if policy.get("source_container_ref") is not None:
            return policy["source_container_ref"]
    for container in d.profile_list(profile, "value_container_construction"):
        if isinstance(container, dict) and not is_holder_scoped_pattern(
                str(container.get("path_pattern") or "")):
            return container.get("container_ref")
    return None


def _container_opening(product: dict[str, Any], container_ref: Any) -> Optional[dict[str, Any]]:
    return next((row for row in d.container_openings(product)
                 if isinstance(row, dict) and row.get("container_ref") == container_ref), None)


def _deposit_rows(custodian: dict[str, Any]) -> list[dict[str, Any]]:
    return d.rows(custodian, "deposit_opening_balances")


def _any_banked(doc: dict[str, Any]) -> bool:
    for pop in d.pops(doc):
        own = pop.get("own_funds") if isinstance(pop, dict) else None
        if isinstance(own, dict) and isinstance(own.get("custodian_product"), dict):
            return True
    return False


def _backing_plan(
    kit: str, doc: dict[str, Any], *, holder_vendor: dict[str, Any], holder: dict[str, Any],
    container_ref: Optional[str], committed: float, added: float, top_up: Optional[bool],
    missing: _Missing, what: str, code: str, currency: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Decide how the cash behind `added` is found.

    `holder` is the product whose container `container_ref` must cover
    `committed + added` (`committed`: what it already backs). With `top_up`
    the plan raises the container's opening by `added`. Without it the cash
    already there must cover the total, else the payment source is a missing
    money fact. Returns the plan of the raise, or None when nothing is raised.
    """
    if added <= 0:
        return None
    if container_ref is None:
        if top_up:
            raise OperationError(
                "missing_companion",
                f"{kit}: product '{holder.get('product_id')}' declares no cash container, so "
                f"{what} has no cash to raise; add one with add_container",
                details={"companion": "add_container", "product_id": holder.get("product_id"),
                         "codes": [code]})
        return None  # the loader reports the missing container
    row = _container_opening(holder, container_ref)
    existing = d.money_amount(row.get("opening_amount")) if row else 0.0
    needed = _clean(committed + added)
    if top_up:
        return {
            "product_id": holder.get("product_id"), "vendor_id": holder_vendor.get("vendor_id"),
            "container_ref": container_ref, "from": existing, "by": added,
            "to": _clean(existing + added), "needed": needed, "code": code,
            "currency": currency or (row or {}).get("currency"),
        }
    if existing + 1e-9 < needed:
        missing.need(
            "top_up_backing_cash",
            f"the payment source of {what}: container '{container_ref}' of product "
            f"'{holder.get('product_id')}' opens at {existing:g} and must cover {needed:g} "
            f"({code}); pass top_up_backing_cash: true to raise it by {added:g}, or raise it "
            "first with set_container_opening",
            codes=[code], shortfall=_clean(needed - existing),
            backing={"product_id": holder.get("product_id"), "container_ref": container_ref,
                     "opening_amount": existing, "needed": needed})
    return None


def _final_container(ids: FinalIds, container_ref: Any, profile_id: Any) -> Any:
    """A container of a profile by the reference it has after the batch."""
    return ids.of("container", container_ref, profile_id) if profile_id else container_ref


def _apply_backing(ctx: OpContext, kit: str, plan: Optional[dict[str, Any]], what: Any) -> None:
    """Raise the backing cash a plan decided on, and say so. `what` is the
    text of what the cash stands behind, or `what(ids)` when that text names a
    party by id: the fact names every party by its id after the batch."""
    if plan is None:
        return
    op_args = {"product_id": plan["product_id"], "vendor_id": plan["vendor_id"],
               "container_ref": plan["container_ref"], "opening_amount": plan["to"]}
    if plan["currency"]:
        op_args["currency"] = plan["currency"]
    ctx.apply("set_container_opening", op_args)
    found = d.find_product(ctx.doc, plan["product_id"], plan["vendor_id"])
    profile_id = found[1].get("pipeline_profile_id") if found is not None else None

    def fact(ids: FinalIds) -> dict[str, Any]:
        vendor_id, product_id = ids.product(plan["product_id"], plan["vendor_id"])
        container_ref = _final_container(ids, plan["container_ref"], profile_id)
        what_text = what(ids) if callable(what) else what
        return dict(
            amount="Backing cash top-up",
            profile_and_field=(f"product '{product_id}' pipeline_role_bindings."
                               f"value_container_balances[container_ref={container_ref}]"
                               ".opening_amount"),
            holder=f"product '{product_id}' of vendor '{vendor_id}'",
            opening_amount={"from": plan["from"], "raised_by": plan["by"], "to": plan["to"]},
            payment_source=(f"new opening cash of container '{container_ref}': the kit raises "
                            f"it by the amount it opens ({what_text})"),
            runtime_resolution=(f"the cash behind {what_text}; it must cover {plan['needed']:g} after "
                                f"this kit, else {plan['code']}"),
            kit=kit, product_id=product_id, container_ref=container_ref)

    ctx.money_fact_by(fact)
    if plan["to"] + 1e-9 < plan["needed"]:
        ctx.note(
            "backing_cash_still_short",
            f"{kit}: container '{plan['container_ref']}' of product '{plan['product_id']}' was "
            f"already short before this kit; it opens at {plan['to']:g} and must cover "
            f"{plan['needed']:g} ({plan['code']})",
            kit=kit, product_id=plan["product_id"], container_ref=plan["container_ref"],
            codes=[plan["code"]])


# ------------------------------------------------------------------------ fees

_FEE_TERMS = (
    ("invoice_issue_date_policy", "invoice_issue_date_offset_days"),
    ("payment_due_date_policy", "payment_due_date_offset_days"),
    ("settlement_value_date_policy", "settlement_value_date_offset_days"),
)
_FEE_KEYS = ("count_cost", "amount_percentage", "payer_role", "trigger_ids") + tuple(
    key for pair in _FEE_TERMS for key in pair)

_FEE_PARAM = {
    "type": "object",
    "description": (
        "An optional fee the product charges. Given: the fee is authored with its receipt. "
        "Omitted: no fee. It needs a price (count_cost and/or amount_percentage) and payer_role."),
    "properties": {
        "count_cost": {
            "type": "object",
            "properties": {"amount": NUMBER,
                           "currency": described(STRING, "Defaults to money.default_currency")},
            "required": ["amount"],
            "additionalProperties": False,
            "description": "Price: an amount charged per counted transaction",
        },
        "amount_percentage": described(NUMBER, "Price: share of the transaction amount (0.02 is 2%)"),
        "payer_role": described(
            STRING, "The role that pays: a ctx.* reference such as ctx.instrument, or a bound role"),
        "trigger_ids": array_of(STRING, "The intent ids the fee accrues on"),
        **{key: described(STRING, f"fees[].{key}; suggested same_day") for key, _ in _FEE_TERMS},
        **{key: described(INTEGER, f"fees[].{key}; required for a plus_x policy") for _, key in _FEE_TERMS},
    },
    "additionalProperties": False,
}
# A fee whose triggers the kit decides (the fees of a rail).
_FIXED_TRIGGER_FEE_PARAM = {
    **_FEE_PARAM,
    "properties": {k: v for k, v in _FEE_PARAM["properties"].items() if k != "trigger_ids"},
}


def _fee_plan(kit: str, doc: dict[str, Any], fee: Any, where: str, missing: _Missing,
              takes_triggers: bool = True) -> Optional[dict[str, Any]]:
    """Read one fee argument. The price and the payer are money facts: a fee
    that is given without them is refused, not completed by a guess."""
    if fee is None:
        return None
    _only_keys(kit, fee, [k for k in _FEE_KEYS if takes_triggers or k != "trigger_ids"], where)
    price: dict[str, Any] = {}
    if fee.get("count_cost") is not None:
        cost = fee["count_cost"]
        _only_keys(kit, cost, ("amount", "currency"), f"{where}.count_cost")
        currency = cost.get("currency") or d.default_currency(doc)
        if currency is None:
            missing.need(
                f"{where}.count_cost.currency",
                "the currency of the fee's count_cost: none was given and the document has no "
                "money.default_currency (set_money)", companion="set_money")
        price["count_cost"] = {"amount": cost.get("amount"), "currency": currency}
    if fee.get("amount_percentage") is not None:
        price["amount_percentage"] = fee["amount_percentage"]
    if not price:
        missing.need(f"{where}.amount_percentage",
                     "the fee price: amount_percentage and/or count_cost {amount, currency}")
    if not fee.get("payer_role"):
        missing.need(
            f"{where}.payer_role",
            "the payment source of the fee: the role that pays it (ctx.instrument for the "
            "issuer of the instrument, or a role the product binds)")
    terms = {key: fee[key] for pair in _FEE_TERMS for key in pair if fee.get(key) is not None}
    return {"price": price, "payer_role": fee.get("payer_role"), "terms": terms,
            "trigger_ids": list(fee["trigger_ids"]) if fee.get("trigger_ids") is not None else None}


def _fee_terms(ctx: OpContext, kit: str, where: str, plan: dict[str, Any]) -> dict[str, Any]:
    terms = dict(plan["terms"])
    for policy_key, _offset_key in _FEE_TERMS:
        if policy_key not in terms:
            terms[policy_key] = _suggest(ctx, kit, f"{where}.{policy_key}", kp.SAME_DAY)
    return terms


def _price_text(price: dict[str, Any]) -> str:
    parts: list[str] = []
    if "count_cost" in price:
        cost = price["count_cost"]
        parts.append(f"count_cost {cost.get('amount')} {cost.get('currency')} per transaction")
    if "amount_percentage" in price:
        parts.append(f"amount_percentage {price['amount_percentage']}")
    return " and ".join(parts)


def _author_fee(ctx: OpContext, kit: str, where: str, plan: dict[str, Any], *, profile_id: str,
                sequence_id: str, fee_id: str, trigger_ids: list[str], vendor_id: str,
                product_id: str, self_agent_role: str, self_product_role: str,
                receipt_container_ref: str) -> None:
    """Apply one fee contract and name it (spec 97 §Money facts, row Fee)."""
    ctx.apply(*kp.fee_contract(
        profile_id, sequence_id, fee_id, trigger_ids=trigger_ids,
        beneficiary_role=self_agent_role, beneficiary_product_role=self_product_role,
        payer_role=plan["payer_role"], price=plan["price"],
        terms=_fee_terms(ctx, kit, where, plan)))
    operated = dict(profile_id=profile_id, fee_id=fee_id, vendor_id=vendor_id, product_id=product_id,
                    container_ref=receipt_container_ref)
    price_text, triggers = _price_text(plan["price"]), list(trigger_ids)

    def fact(ids: FinalIds) -> dict[str, Any]:
        # The profile, the fee, the creditor and its container by the ids
        # they have after the batch.
        profile_id, fee_id = ids.pair("fee", operated["fee_id"], operated["profile_id"])
        vendor_id, product_id = ids.product(operated["product_id"], operated["vendor_id"])
        container_ref = _final_container(ids, operated["container_ref"], operated["profile_id"])
        return dict(
            amount="Fee",
            profile_and_field=(f"profile '{profile_id}' fee_sequences[{sequence_id}].fees[{fee_id}]: "
                               f"{price_text}, triggers {triggers}"),
            holder=f"creditor product '{product_id}' of vendor '{vendor_id}'",
            opening_amount=None,
            payment_source=(f"the payer '{plan['payer_role']}' pays from its own fee payment source "
                            "(its fee claim or its fee payment policy); the creditor's receipt is the "
                            f"fee payment policy of profile '{profile_id}', container "
                            f"'{container_ref}'"),
            runtime_resolution=("nothing opens at authoring: the fee accrues on each trigger, is "
                                f"folded into a fee invoice ({kp.FEE_SETTLEMENT_TRIGGER_EVENT}), then "
                                "paid by autopay or by the operator (ADR-0005, ADR-0008 decision 81)"),
            kit=kit, pipeline_profile_id=profile_id, fee_id=fee_id, product_id=product_id)

    ctx.money_fact_by(fact)


def _demand_fact(ctx: OpContext, kit: str, *, amount: str, profile_id: str, demand_id: str,
                 texts: Any) -> None:
    """Name one settlement demand a kit authors. `texts(ids)` gives `holder`,
    `payment_source` and `runtime_resolution`, with every party named by the
    id `ids` gives for it: the id it has after the batch."""
    operated = (profile_id, demand_id)

    def fact(ids: FinalIds) -> dict[str, Any]:
        profile_id, demand_id = ids.pair("demand", operated[1], operated[0])
        return dict(
            amount=amount,
            profile_and_field=f"profile '{profile_id}' settlement demand '{demand_id}'",
            opening_amount=None, **texts(ids),
            kit=kit, pipeline_profile_id=profile_id, settlement_demand_id=demand_id)

    ctx.money_fact_by(fact)


# ---------------------------------------------------------------- shared params

_LABELS = {
    "vendor_label": described(STRING, "vendor_label; suggested: the vendor_id"),
    "product_label": described(STRING, "product_label; suggested: the product_id"),
}
_PARTY_IDS = {
    "vendor_id": described(STRING, "vendor_id of the vendor the kit creates; unused in the document"),
    "product_id": described(STRING, "product_id of the product the kit creates; unused in the document"),
    "pipeline_profile_id": described(
        STRING, "pipeline_profile_id of the profile the kit creates; unused in the document"),
}
_PARTY_REQUIRED = ("vendor_id", "product_id", "pipeline_profile_id")
_OPERATIONAL = described(BOOLEAN, "world.vendor_agents[].operational; true when omitted")
_CURRENCY = described(
    STRING, "Currency of the container opening(s); money.default_currency when omitted. A "
            "missing money fact when the document names neither")
_TOP_UP = described(
    BOOLEAN,
    "true: raise the cash that must back the amounts this kit opens by the same amount, and "
    "say so in the preview. Omitted or false: the cash already there must cover them, else "
    "the kit is refused with missing_money_fact")
_PRODUCT_REF = {
    "type": "object",
    "properties": {
        "vendor_id": described(STRING, "Optional: the vendor that owns it, to narrow the lookup"),
        "product_id": described(STRING, "product_id of a product of the document"),
    },
    "required": ["product_id"],
    "additionalProperties": False,
}
_SELECTOR = {
    "type": "object",
    "description": "A role selector: {product_id} (agent_id may accompany it), {agent_id} or {local: true}",
    "properties": {"agent_id": STRING, "product_id": STRING, "local": BOOLEAN},
    "additionalProperties": False,
}
_SELF_NAMES = {
    "self_agent_role": f"Role bound to the vendor; suggested '{_SELF_AGENT_ROLE}'",
    "self_product_role": (f"Role bound to the product, also its default_product_role; suggested "
                          f"'{_SELF_PRODUCT_ROLE}'"),
}
_SELF_SUGGESTIONS = {"self_agent_role": _SELF_AGENT_ROLE, "self_product_role": _SELF_PRODUCT_ROLE}
_FRICTION = {
    "type": "object",
    "properties": {"min": NUMBER, "max": NUMBER},
    "required": ["min", "max"],
    "additionalProperties": False,
}


def _vendor_product(vendor_id: str, product_id: str, product_label: str, product_class: str,
                    profile_id: str, names: _Names, **extra: Any) -> dict[str, Any]:
    """The first product of a vendor a kit creates: its class, its profile,
    its own two roles and whatever the class needs."""
    roles = kp.self_roles(vendor_id, product_id, self_agent_role=names["self_agent_role"],
                          self_product_role=names["self_product_role"])
    roles.update(extra.pop("entity_roles", {}))
    return {
        "product_id": product_id,
        "product_label": product_label,
        "product_class": product_class,
        "pipeline_profile_id": profile_id,
        "entity_roles": roles,
        "default_product_role": names["self_product_role"],
        **{key: value for key, value in extra.items() if value is not None},
    }


def _destination(kit: str, doc: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Where a channel or a path sink forwards: a context reference, or a
    bound role with the selector the new product binds it to."""
    role, selector = args["destination_role"], args.get("destination_selector")
    if role.startswith(CONTEXT_REF_PREFIX):
        if selector is not None:
            raise OperationError(
                "invalid_argument",
                f"{kit}: destination_role '{role}' is a context reference: it resolves from the "
                "intent and takes no destination_selector",
                details={"argument": "destination_selector"})
        return {}
    if selector is None:
        raise OperationError(
            "missing_argument",
            f"{kit}: destination_role '{role}' is a bound role; give destination_selector, the "
            "product (or local sink) the new product binds it to",
            details={"missing": ["destination_selector"]})
    _only_keys(kit, selector, ("agent_id", "product_id", "local"), "destination_selector")
    product_id = selector.get("product_id")
    if product_id and d.find_product(doc, product_id, selector.get("agent_id")) is None:
        raise OperationError(
            "missing_companion",
            f"{kit}: destination_selector names product '{product_id}', which is not in the "
            "document; create the downstream party first (kit_path_sink for an acquirer, a "
            "scheme or a processor)",
            details={"companion": "kit_path_sink", "argument": "destination_selector",
                     "kind": "product", "id": product_id, "vendor_id": selector.get("agent_id"),
                     "codes": ["E_PIPELINE_CONTEXT_REF_UNRESOLVED"]})
    return {role: copy.deepcopy(selector)}


def _check_intent_id(kit: str, argument: str, value: Any) -> None:
    if not isinstance(value, str) or not value.strip():
        raise OperationError(
            "invalid_argument", f"{kit}: {argument} must be a non-empty intent id",
            details={"argument": argument})
    if value in RESERVED_INTENT_IDS:
        raise OperationError(
            "reserved_id",
            f"{kit}: {argument} '{value}' is a channel message id or a Pop-emitted root id; no "
            "profile relabels into one, so no product downstream of a channel receives it",
            details={"argument": argument, "id": value, "reserved": list(RESERVED_INTENT_IDS),
                     "codes": ["E_PIPELINE_INTENT_ID_RESERVED"]})


# ============================================================= kit_custodian_bank


@operation(
    "kit_custodian_bank",
    group=_GROUP,
    kit=True,
    shape="Custodian bank",
    authors=(
        "Vendor, CustodianProduct, custodian profile (cash container, one {ctx.holder} deposit "
        "container, payment policies sourced from cash, Load forwarded as Load-Funding to "
        "ctx.instrument.funding_rail_product), cash opening, role bindings self_agent and "
        "self_product"),
    summary=(
        "Create a custodian bank: the vendor, its CustodianProduct and its profile, with the "
        "opening cash that backs the claims it will hold."),
    params={
        **_PARTY_IDS,
        **_LABELS,
        "operational": _OPERATIONAL,
        "cash_opening_amount": described(
            NUMBER,
            "Money fact, required: the custodian's opening cash. It must cover the sum of the "
            "opening claim rows it will hold; 0 is a legal explicit value"),
        "currency": _CURRENCY,
        "names": _names_param({
            **_SELF_NAMES,
            "cash_container_ref": "Cash container of the profile; suggested 'cash_container'",
            "deposits_container_ref": (
                "The {ctx.holder} deposit container of the profile; suggested 'deposits_container'"),
        }),
    },
    required=_PARTY_REQUIRED,
    companions=(
        "money fact: cash_opening_amount (and currency when the document has no money.default_currency)",
        "kit_prepaid_issuer / kit_bank_pop: the holders whose claims this custodian keeps",
    ),
    codes=(
        "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING",
        "E_LOAD_FUNDING_UNFORWARDED", "E_CUSTODIAN_CASH_SHORT", "E_CUSTODIAN_INVALID",
    ),
)
def kit_custodian_bank(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_custodian_bank", ctx.doc
    missing = _Missing(kit)
    cash = _opening(args, "cash_opening_amount", missing,
                    "the opening cash of the custodian's cash container: it backs every claim "
                    "row the custodian holds; 0 is a legal explicit value")
    currency = _currency(doc, args, missing, "the custodian's opening cash")
    missing.raise_if_any()
    _non_negative(kit, "cash_opening_amount", cash, "a custodian is not a sink class")

    names = _Names(ctx, kit, args, {
        **_SELF_SUGGESTIONS,
        "cash_container_ref": "cash_container",
        "deposits_container_ref": "deposits_container",
    })
    vendor_id, product_id, profile_id = args["vendor_id"], args["product_id"], args["pipeline_profile_id"]
    _ensure_pipeline(ctx)
    _apply(ctx, kp.custodian_profile(
        profile_id, self_product_role=names["self_product_role"],
        cash_container_ref=names["cash_container_ref"],
        deposits_container_ref=names["deposits_container_ref"]))
    ctx.apply(*kp.create_vendor(
        vendor_id, _label(ctx, kit, args, "vendor_label", vendor_id),
        _vendor_product(vendor_id, product_id, _label(ctx, kit, args, "product_label", product_id),
                        CUSTODIAN_PRODUCT_CLASS, profile_id, names),
        args.get("operational")))
    # Names the amount "Custodian cash" (spec 97 §Money facts).
    ctx.apply("set_container_opening", {
        "product_id": product_id, "vendor_id": vendor_id,
        "container_ref": names["cash_container_ref"], "opening_amount": cash, "currency": currency})


# ============================================================== kit_funding_rail


@operation(
    "kit_funding_rail",
    group=_GROUP,
    kit=True,
    shape="Funding rail",
    authors=(
        "Vendor, sink product, rail profile (Load, Load-Funding, Withdraw-Payout, "
        "sd_load_pop_to_rail with debtor load_payer or ctx.pop as the world requires, "
        "sd_withdraw_rail_to_pop, netting false, fee receipt policy)"),
    summary=(
        "Create a funding rail: the vendor, its sink product and the rail profile that settles "
        "loads with the payer and the issuer and withdrawals with the issuer and the Pop."),
    params={
        **_PARTY_IDS,
        **_LABELS,
        "operational": _OPERATIONAL,
        "settlement_opening_amount": described(
            NUMBER,
            "Money fact, required: the opening amount of the rail's settlement container, which "
            "it pays from and receives in. A sink class may open below zero; 0 is a legal "
            "explicit value"),
        "currency": _CURRENCY,
        "load_fee": described(
            _FIXED_TRIGGER_FEE_PARAM,
            f"Optional fee on a load ('{FEE_FUNDING_RAIL_LOAD}', triggered by Load and "
            f"{LOAD_FUNDING_INTENT_ID}). It needs a price and payer_role"),
        "withdraw_fee": described(
            _FIXED_TRIGGER_FEE_PARAM,
            "Optional fee on a withdrawal payout (triggered by the payout intent). It needs a "
            "price and payer_role"),
        "names": _names_param({
            **_SELF_NAMES,
            "settlement_container_ref": "The rail's container; suggested 'settlement_container'",
            "demand_sequence_id": "Settlement-demand sequence; suggested 'funding_settlement_demands'",
            "withdraw_payout_intent_id": (
                "The intent the issuer forwards a Withdraw under; suggested "
                f"'{_SUGGESTED_PAYOUT_INTENT}'. The issuer kit must use the same id"),
            "fee_sequence_id": "Fee sequence, written only with a fee; suggested 'rail_fees'",
            "withdraw_fee_id": "Id of the withdraw fee; suggested 'fee_<product_id>_withdraw'",
        }),
    },
    required=_PARTY_REQUIRED,
    companions=(
        "money fact: settlement_opening_amount (and currency when the document has no "
        "money.default_currency); a fee needs its price and payer_role",
        f"kit_prepaid_issuer: declares {SD_WITHDRAW_ISSUER_TO_RAIL}, the trigger of "
        f"{SD_WITHDRAW_RAIL_TO_POP}, and binds this product as {FUNDING_RAIL_ROLE}",
        f"{SD_LOAD_POP_TO_RAIL}.debtor_role is '{LOAD_PAYER_ROLE}' when a Pop of the document "
        f"binds a custodian and '{CTX_POP_PLACEHOLDER}' when none does; kit_bank_pop switches it",
    ),
    codes=(
        "E_POP_SETTLEMENT_INVALID", "E_LOAD_FUNDING_UNTRIGGERED", "E_CREDITOR_RECEIPT_MISSING",
        "E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN", "E_FUNDING_RAIL_UNBOUND", "E_NETTING_INVALID",
    ),
)
def kit_funding_rail(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_funding_rail", ctx.doc
    missing = _Missing(kit)
    opening = _opening(args, "settlement_opening_amount", missing,
                       "the opening amount of the rail's settlement container, its payment "
                       "source for the issuer and the Pop; 0 is a legal explicit value")
    currency = _currency(doc, args, missing, "the rail's settlement container opening")
    fees = {key: _fee_plan(kit, doc, args.get(key), key, missing, takes_triggers=False)
            for key in ("load_fee", "withdraw_fee")}
    missing.raise_if_any()

    vendor_id, product_id, profile_id = args["vendor_id"], args["product_id"], args["pipeline_profile_id"]
    names = _Names(ctx, kit, args, {
        **_SELF_SUGGESTIONS,
        "settlement_container_ref": "settlement_container",
        "demand_sequence_id": "funding_settlement_demands",
        "withdraw_payout_intent_id": _SUGGESTED_PAYOUT_INTENT,
        "fee_sequence_id": "rail_fees",
        "withdraw_fee_id": f"fee_{product_id}_withdraw",
    })
    payout = names["withdraw_payout_intent_id"]
    _check_intent_id(kit, "names.withdraw_payout_intent_id", payout)
    banked = _any_banked(doc)
    debtor = LOAD_PAYER_ROLE if banked else CTX_POP_PLACEHOLDER
    ctx.note(
        "load_debtor_chosen",
        f"{kit}: {SD_LOAD_POP_TO_RAIL}.debtor_role is '{debtor}': "
        + ("a Pop of the document binds a custodian" if banked
           else "no Pop of the document binds a custodian; kit_bank_pop switches it to "
                f"'{LOAD_PAYER_ROLE}' when the first Pop is banked"),
        kit=kit, field="debtor_role", value=debtor, settlement_demand_id=SD_LOAD_POP_TO_RAIL)
    container = names["settlement_container_ref"]

    _ensure_pipeline(ctx)
    _apply(ctx, kp.funding_rail_profile(
        profile_id, self_product_role=names["self_product_role"],
        settlement_container_ref=container, demand_sequence_id=names["demand_sequence_id"],
        withdraw_payout_intent_id=payout, load_debtor_role=debtor))
    if any(plan is not None for plan in fees.values()):
        ctx.apply("add_fee_sequence", {"pipeline_profile_id": profile_id,
                                       "sequence_id": names["fee_sequence_id"]})
    ctx.apply(*kp.create_vendor(
        vendor_id, _label(ctx, kit, args, "vendor_label", vendor_id),
        _vendor_product(vendor_id, product_id, _label(ctx, kit, args, "product_label", product_id),
                        _SINK_CLASS, profile_id, names),
        args.get("operational")))
    fee_common = {"profile_id": profile_id, "vendor_id": vendor_id, "product_id": product_id,
                  "self_agent_role": names["self_agent_role"],
                  "self_product_role": names["self_product_role"],
                  "receipt_container_ref": container}
    if fees["load_fee"] is not None:
        _author_fee(ctx, kit, "load_fee", fees["load_fee"], sequence_id=names["fee_sequence_id"],
                    fee_id=kp.RAIL_LOAD_FEE_ID, trigger_ids=[kp.LOAD_ROOT, LOAD_FUNDING_INTENT_ID],
                    **fee_common)
    if fees["withdraw_fee"] is not None:
        _author_fee(ctx, kit, "withdraw_fee", fees["withdraw_fee"],
                    sequence_id=names["fee_sequence_id"], fee_id=names["withdraw_fee_id"],
                    trigger_ids=[payout], **fee_common)
    # Names the amount "Path-sink or rail vault".
    ctx.apply("set_container_opening", {
        "product_id": product_id, "vendor_id": vendor_id, "container_ref": container,
        "opening_amount": opening, "currency": currency})

    def rail(ids: FinalIds) -> str:
        final_vendor_id, final_product_id = ids.product(product_id, vendor_id)
        return f"rail product '{final_product_id}' of vendor '{final_vendor_id}'"

    _demand_fact(
        ctx, kit, amount="Load", profile_id=profile_id, demand_id=SD_LOAD_POP_TO_RAIL,
        texts=lambda ids: dict(
            holder=(f"creditor: {rail(ids)}; debtor '{debtor}': "
                    + ("the custodian of a banked Pop, for the Pop; the Pop itself when it is unbanked"
                       if banked else "the Pop of the Load")),
            payment_source=("the Pop's claim at its custodian, then the Pop's cash" if banked
                            else "the Pop's cash"),
            runtime_resolution=(
                "nothing opens at authoring: the amount is each accepted Load (triggers "
                f"{kp.LOAD_ROOT} and {LOAD_FUNDING_INTENT_ID}); same_day, netting false; when it is "
                f"paid the issuer's {SD_LOAD_RAIL_TO_ISSUER} accrues against this rail (ADR-0008)")))
    _demand_fact(
        ctx, kit, amount="Withdraw", profile_id=profile_id, demand_id=SD_WITHDRAW_RAIL_TO_POP,
        texts=lambda ids: dict(
            holder=f"creditor '{CTX_POP_PLACEHOLDER}': the Pop of the Withdraw; debtor: {rail(ids)}",
            payment_source=(f"the rail's container '{_final_container(ids, container, profile_id)}', "
                            "named by its settlement_demand payment policy"),
            runtime_resolution=(
                "nothing opens at authoring: it accrues when the issuer has paid "
                f"{SD_WITHDRAW_ISSUER_TO_RAIL}; when paid the Pop's claim rises if it binds a "
                "custodian, otherwise its cash (ADR-0008 decisions 93-95)")))


# ============================================================ kit_prepaid_issuer


def _rail_payout_intents(doc: dict[str, Any], rail: dict[str, Any]) -> list[str]:
    """The intents of the rail's profile that are neither `Load` nor
    `Load-Funding`: what an issuer may forward a `Withdraw` under."""
    profile_id = rail.get("pipeline_profile_id")
    profile = d.find_profile(doc, profile_id) if profile_id else None
    if profile is None:
        return []
    return [intent["intent_id"] for intent in d.profile_list(profile, "transaction_intents")
            if isinstance(intent, dict) and isinstance(intent.get("intent_id"), str)
            and intent["intent_id"] not in (kp.LOAD_ROOT, LOAD_FUNDING_INTENT_ID)]


@operation(
    "kit_prepaid_issuer",
    group=_GROUP,
    kit=True,
    shape="Prepaid issuer",
    authors=(
        "Vendor, prepaid product, issuer profile (customer-funds ledger and container with "
        "{ctx.holder}, customer_funds_cash_container, settlement and fee claims, load and "
        "withdraw demands and postings, spend and refund postings), funding_rail_product, "
        "correspondent_product, opening customer-funds cash"),
    summary=(
        "Create a prepaid issuer: the vendor, its RetailPayment-Card-Prepaid product and its "
        "profile, bound to an existing funding rail and an existing correspondent custodian, "
        "with its customer-funds cash and its two claims at the correspondent."),
    params={
        **_PARTY_IDS,
        **_LABELS,
        "operational": _OPERATIONAL,
        "onboarding_friction": described(_FRICTION, "onboarding_friction {min, max}; none when omitted"),
        "transaction_friction": described(_FRICTION, "transaction_friction {min, max}; none when omitted"),
        "funding_rail_product": described(
            _PRODUCT_REF, f"The existing rail product bound as {FUNDING_RAIL_ROLE} (kit_funding_rail)"),
        "correspondent_product": described(
            _PRODUCT_REF,
            f"Money fact, required: the existing CustodianProduct bound as {CORRESPONDENT_ROLE}, "
            "which holds the issuer's settlement and fee claims (kit_custodian_bank)"),
        "customer_funds_cash_opening_amount": described(
            NUMBER,
            f"Money fact, required: the opening of '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}', at least "
            "the sum of product_links[].opening_balance on links to the instrument; 0 is a legal "
            "explicit value"),
        "settlement_claim_opening_amount": described(
            NUMBER, "Money fact, required: the opening of the settlement claim at the correspondent"),
        "fee_claim_opening_amount": described(
            NUMBER, "Money fact, required: the opening of the fee claim at the correspondent"),
        "currency": _CURRENCY,
        "top_up_backing_cash": _TOP_UP,
        "spend_intent_id": described(
            STRING,
            "The incoming intent id of a money-moving purchase at the instrument, as the last "
            f"hop of the spend route relabels it; suggested '{_SUGGESTED_SPEND_INTENT}'"),
        "refund_intent_id": described(
            STRING,
            "The incoming intent id of a money-moving refund at the instrument; suggested "
            f"'{_SUGGESTED_REFUND_INTENT}'"),
        "names": _names_param({
            **_SELF_NAMES,
            "balance_container_ref": (
                "The {ctx.holder} container that is the instrument balance "
                "(balance_container_ref); suggested 'balance_container'"),
            "settlement_claim_ref": "claim_ref of the settlement claim; suggested 'settlement_claim'",
            "fee_claim_ref": "claim_ref of the fee claim; suggested 'fee_claim'",
            "demand_sequence_id": "Settlement-demand sequence; suggested 'funding_settlement_demands'",
            "withdraw_payout_intent_id": (
                "The id a Withdraw is forwarded to the rail under. Read from the rail's profile "
                f"when it declares exactly one such intent; else suggested '{_SUGGESTED_PAYOUT_INTENT}'"),
        }),
    },
    required=_PARTY_REQUIRED + ("funding_rail_product",),
    companions=(
        "kit_funding_rail: funding_rail_product must exist",
        "kit_custodian_bank: correspondent_product must exist and be a CustodianProduct",
        "money facts: customer_funds_cash_opening_amount, settlement_claim_opening_amount, "
        "fee_claim_opening_amount, correspondent_product, and top_up_backing_cash when the "
        "correspondent's cash does not cover the two claims",
        "kit_channel / kit_four_party_card_path: the last hop relabels into spend_intent_id "
        "and refund_intent_id",
        "kit_attach_instrument: the links whose opening balances the customer-funds cash covers",
    ),
    codes=(
        "E_FUNDING_RAIL_UNBOUND", "E_CORRESPONDENT_UNBOUND", "E_CUSTODIAN_INVALID",
        "E_POP_SETTLEMENT_INVALID", "E_BALANCE_CONTAINER_INVALID", "E_HOLDER_CONTAINER_INVALID",
        "E_CUSTOMER_FUNDS_CASH_MISSING", "E_CUSTOMER_FUNDS_LEDGER_INVALID", "E_CLAIM_REF_INVALID",
        "E_CLAIM_CUSTODIAN_INVALID", "E_CLAIM_SOURCE_INVALID", "E_CREDITOR_RECEIPT_MISSING",
        "E_OPENING_CASH_SHORT", "E_CUSTODIAN_CASH_SHORT", "E_CLAIM_OPENING_CURRENCY_INVALID",
        "W_BALANCE_NOT_FUNDED",
    ),
)
def kit_prepaid_issuer(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_prepaid_issuer", ctx.doc
    vendor_id, product_id, profile_id = args["vendor_id"], args["product_id"], args["pipeline_profile_id"]

    missing = _Missing(kit)
    customer_cash = _opening(
        args, "customer_funds_cash_opening_amount", missing,
        f"the opening of the issuer's '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}', the cash behind "
        "customer balances; 0 is a legal explicit value")
    settlement_opening = _opening(
        args, "settlement_claim_opening_amount", missing,
        "the opening of the issuer's settlement claim at the correspondent, its payment source "
        "for settlement demands")
    fee_opening = _opening(
        args, "fee_claim_opening_amount", missing,
        "the opening of the issuer's fee claim at the correspondent, its payment source for fees")
    currency = _currency(doc, args, missing, f"the '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' opening")
    _need_default_currency(doc, missing, "the issuer's two opening claim rows")
    correspondent_ref = args.get("correspondent_product")
    correspondent: Optional[tuple[dict[str, Any], dict[str, Any]]] = None
    if correspondent_ref is None:
        missing.need(
            "correspondent_product",
            "the custodian that holds the issuer's settlement and fee claims: an existing "
            f"{CUSTODIAN_PRODUCT_CLASS}, bound as {CORRESPONDENT_ROLE}")
    else:
        found = d.find_product(doc, correspondent_ref["product_id"], correspondent_ref.get("vendor_id"))
        if found is not None and found[1].get("product_class") == CUSTODIAN_PRODUCT_CLASS:
            correspondent = found
    for key, value in (("customer_funds_cash_opening_amount", customer_cash),
                       ("settlement_claim_opening_amount", settlement_opening),
                       ("fee_claim_opening_amount", fee_opening)):
        _non_negative(kit, key, value, "an instrument and a claim do not open below zero")

    names = _Names(ctx, kit, args, {
        **_SELF_SUGGESTIONS,
        "balance_container_ref": "balance_container",
        "settlement_claim_ref": "settlement_claim",
        "fee_claim_ref": "fee_claim",
        "demand_sequence_id": "funding_settlement_demands",
        "withdraw_payout_intent_id": _SUGGESTED_PAYOUT_INTENT,
    })
    settlement_ref, fee_ref = names["settlement_claim_ref"], names["fee_claim_ref"]
    if settlement_ref == fee_ref:
        raise OperationError(
            "invalid_argument",
            f"{kit}: names.settlement_claim_ref and names.fee_claim_ref are both '{settlement_ref}'; "
            "a holder declares a claim_ref once at one custodian",
            details={"argument": "names.fee_claim_ref", "codes": ["E_CLAIM_REF_INVALID"]})

    backing = None
    if correspondent is not None:
        custodian_vendor, custodian = correspondent
        replaced = sum(d.money_amount(row.get("opening_amount")) for row in _deposit_rows(custodian)
                       if row.get("holder_id") == product_id
                       and row.get("claim_ref") in (settlement_ref, fee_ref))
        rows_total = sum(d.money_amount(row.get("opening_amount")) for row in _deposit_rows(custodian))
        profile_of_custodian = (d.find_profile(doc, custodian.get("pipeline_profile_id"))
                                if custodian.get("pipeline_profile_id") else None)
        backing = _backing_plan(
            kit, doc, holder_vendor=custodian_vendor, holder=custodian,
            container_ref=_cash_container_ref(profile_of_custodian),
            committed=rows_total - replaced, added=_clean(settlement_opening + fee_opening),
            top_up=args.get("top_up_backing_cash"), missing=missing,
            what="the issuer's settlement and fee claim openings", code="E_CUSTODIAN_CASH_SHORT")
    missing.raise_if_any()

    # Parties that must already exist.
    rail_vendor, rail = _party(kit, doc, args["funding_rail_product"], "funding_rail_product",
                               "funding rail product", "kit_funding_rail")
    custodian_vendor, custodian = _custodian(kit, doc, correspondent_ref, "correspondent_product")

    # An id that is given is checked as given: an empty one is refused below,
    # not replaced by the suggestion.
    spend_id = args["spend_intent_id"] if args.get("spend_intent_id") is not None else _suggest(
        ctx, kit, "spend_intent_id", _SUGGESTED_SPEND_INTENT,
        "the last hop of the spend route must relabel a money-moving purchase into it")
    refund_id = args["refund_intent_id"] if args.get("refund_intent_id") is not None else _suggest(
        ctx, kit, "refund_intent_id", _SUGGESTED_REFUND_INTENT,
        "the last hop of the spend route must relabel a money-moving refund into it")
    _check_intent_id(kit, "spend_intent_id", spend_id)
    _check_intent_id(kit, "refund_intent_id", refund_id)
    if spend_id == refund_id:
        raise OperationError(
            "invalid_argument",
            f"{kit}: spend_intent_id and refund_intent_id are both '{spend_id}'; a purchase and "
            "a refund post in opposite directions",
            details={"argument": "refund_intent_id"})

    payout = names.given("withdraw_payout_intent_id")
    if payout is None:
        declared = _rail_payout_intents(doc, rail)
        if len(declared) == 1:
            payout = declared[0]
            ctx.note(
                "read_from_document",
                f"{kit}: names.withdraw_payout_intent_id was not given; the profile of rail "
                f"product '{rail.get('product_id')}' declares '{payout}', which is used",
                kit=kit, field="names.withdraw_payout_intent_id", value=payout)
        else:
            payout = names["withdraw_payout_intent_id"]
    _check_intent_id(kit, "names.withdraw_payout_intent_id", payout)

    balance_ref = names["balance_container_ref"]
    if balance_ref == CUSTOMER_FUNDS_CASH_CONTAINER_REF:
        raise OperationError(
            "invalid_argument",
            f"{kit}: names.balance_container_ref '{balance_ref}' is the issuer's customer-funds "
            "cash container; the balance container is another, context-scoped container",
            details={"argument": "names.balance_container_ref"})
    settlement_claim = {"custodian_role": CORRESPONDENT_ROLE, "claim_ref": settlement_ref}
    fee_claim = {"custodian_role": CORRESPONDENT_ROLE, "claim_ref": fee_ref}

    _ensure_pipeline(ctx)
    _apply(ctx, kp.issuer_profile(
        profile_id, self_product_role=names["self_product_role"], balance_container_ref=balance_ref,
        settlement_claim_ref=settlement_ref, fee_claim_ref=fee_ref,
        demand_sequence_id=names["demand_sequence_id"], withdraw_payout_intent_id=payout,
        spend_intent_id=spend_id, refund_intent_id=refund_id))
    ctx.apply(*kp.create_vendor(
        vendor_id, _label(ctx, kit, args, "vendor_label", vendor_id),
        _vendor_product(
            vendor_id, product_id, _label(ctx, kit, args, "product_label", product_id),
            _PREPAID_CLASS, profile_id, names,
            onboarding_friction=args.get("onboarding_friction"),
            transaction_friction=args.get("transaction_friction"),
            balance_container_ref=balance_ref,
            entity_roles={
                FUNDING_RAIL_ROLE: {"product_id": rail.get("product_id")},
                CORRESPONDENT_ROLE: {"product_id": custodian.get("product_id")},
            },
            claims=[{"claim_ref": settlement_ref, "custodian_role": CORRESPONDENT_ROLE},
                    {"claim_ref": fee_ref, "custodian_role": CORRESPONDENT_ROLE}],
            settlement_claim_ref=settlement_claim, fee_claim_ref=fee_claim),
        args.get("operational")))
    # Names "Issuer customer-funds cash", "Issuer settlement claim" and "Issuer fee claim".
    ctx.apply("set_container_opening", {
        "product_id": product_id, "vendor_id": vendor_id,
        "container_ref": CUSTOMER_FUNDS_CASH_CONTAINER_REF, "opening_amount": customer_cash,
        "currency": currency})
    custodian_address = {"product_id": custodian.get("product_id"),
                         "vendor_id": custodian_vendor.get("vendor_id")}
    for claim_ref, amount in ((settlement_ref, settlement_opening), (fee_ref, fee_opening)):
        ctx.apply("set_deposit_opening", {
            **custodian_address, "holder_id": product_id, "claim_ref": claim_ref,
            "opening_amount": amount})
    _apply_backing(ctx, kit, backing, "the issuer's settlement and fee claim openings")

    # The parties of the two demands, as (vendor_id, product_id) of this moment.
    rail_key = (rail_vendor.get("vendor_id"), rail.get("product_id"))
    custodian_key = (custodian_vendor.get("vendor_id"), custodian.get("product_id"))

    def issuer(ids: FinalIds) -> str:
        final_vendor_id, final_product_id = ids.product(product_id, vendor_id)
        return f"issuer product '{final_product_id}' of vendor '{final_vendor_id}'"

    def rail_text(ids: FinalIds) -> str:
        final_vendor_id, final_product_id = ids.product(rail_key[1], rail_key[0])
        return f"rail product '{final_product_id}' of vendor '{final_vendor_id}'"

    def claim_text(ids: FinalIds) -> str:
        return (f"claim '{settlement_ref}' at correspondent "
                f"'{ids.product(custodian_key[1], custodian_key[0])[1]}' (settlement_claim_ref)")

    def balance(ids: FinalIds) -> Any:
        return _final_container(ids, balance_ref, profile_id)

    _demand_fact(
        ctx, kit, amount="Load", profile_id=profile_id, demand_id=SD_LOAD_RAIL_TO_ISSUER,
        texts=lambda ids: dict(
            holder=(f"creditor: {issuer(ids)}, received in its {claim_text(ids)}; "
                    f"debtor: {rail_text(ids)}"),
            payment_source="the rail's settlement_demand payment policy (its settlement container)",
            runtime_resolution=(
                f"nothing opens at authoring: it accrues when {SD_LOAD_POP_TO_RAIL} is paid; when "
                f"it is paid the settlement claim and the correspondent's cash rise, then "
                f"'{CUSTOMER_FUNDS_LEDGER_REF}' and container '{balance(ids)}' of the Pop rise, cash "
                f"moves to '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' and the settlement claim falls "
                "(ADR-0008)")))
    _demand_fact(
        ctx, kit, amount="Withdraw", profile_id=profile_id, demand_id=SD_WITHDRAW_ISSUER_TO_RAIL,
        texts=lambda ids: dict(
            holder=f"the Pop of the Withdraw; creditor: {rail_text(ids)}; debtor: {issuer(ids)}",
            payment_source=f"the issuer's settlement path: its {claim_text(ids)}",
            runtime_resolution=(
                f"nothing opens at authoring: acceptance posts the Pop's '{CUSTOMER_FUNDS_LEDGER_REF}' "
                f"to '{kp.SETTLEMENT_FUNDS_LEDGER_REF}'; the demand accrues on {kp.WITHDRAW_ROOT}; "
                f"when paid it posts to '{kp.WITHDRAWN_FUNDS_LEDGER_REF}', the Pop's row of "
                f"'{balance(ids)}' falls and the rail's {SD_WITHDRAW_RAIL_TO_POP} accrues; an unpaid "
                "payment is retried (ADR-0008 decisions 93-95)")))


# ================================================================= kit_path_sink

_FORWARD = {
    "type": "object",
    "properties": {
        "intent_id": described(STRING, "The incoming intent id, matched exactly"),
        "outgoing_intent_id": described(
            STRING, "The id the destination receives; never a channel message id or a root id"),
    },
    "required": ["intent_id", "outgoing_intent_id"],
    "additionalProperties": False,
}
_PATH_SINK_PARAMS = {
    **_PARTY_IDS,
    **_LABELS,
    "operational": _OPERATIONAL,
    "fee": described(
        _FEE_PARAM,
        "Optional fee the sink charges, with its receipt (a container and a fee payment policy). "
        "It needs a price and payer_role. trigger_ids: suggested every incoming intent id of forwards"),
    "receipt_opening_amount": described(
        NUMBER,
        "Money fact, required with a fee: the opening amount of the container the sink receives "
        "its fees in; 0 is a legal explicit value"),
    "currency": _CURRENCY,
    "names": _names_param({
        **_SELF_NAMES,
        "receipt_container_ref": (
            "The container the fee is received in, written only with a fee; suggested "
            "'settlement_container'"),
        "fee_sequence_id": "Fee sequence, written only with a fee; suggested 'sink_fees'",
        "fee_id": "Id of the fee; suggested 'fee_<product_id>'",
    }),
}
_PATH_SINK_NESTED = tuple(k for k in _PATH_SINK_PARAMS)


def _path_sink_missing(kit: str, doc: dict[str, Any], args: dict[str, Any], missing: _Missing,
                       prefix: str = "") -> tuple[Optional[dict[str, Any]], float, Optional[str]]:
    """The money facts a path sink needs: none without a fee; with one, its
    price, its payer, and the opening of the container it is received in."""
    fee = _fee_plan(kit, doc, args.get("fee"), prefix + "fee", missing)
    if fee is None:
        if args.get("receipt_opening_amount") is not None:
            raise OperationError(
                "invalid_argument",
                f"{kit}: {prefix}receipt_opening_amount is given without {prefix}fee; a path sink "
                "has a container only for the fee it receives",
                details={"argument": prefix + "receipt_opening_amount"})
        return None, 0.0, None
    opening = _opening(
        args, "receipt_opening_amount", missing,
        "the opening amount of the container the sink receives its fee in; 0 is a legal "
        "explicit value", prefix)
    currency = _currency(doc, args, missing, "the sink's receipt container opening", prefix)
    return fee, opening, currency


@operation(
    "kit_path_sink",
    group=_GROUP,
    kit=True,
    shape="Path sink",
    authors=(
        "Vendor, sink product, and a profile that forwards the named incoming intents to a "
        "named destination role. Used for acquirer, scheme, and processor."),
    summary=(
        "Create a party on the spend path: the vendor, its sink product and a profile that "
        "forwards each named incoming intent to one destination role under a named outgoing id."),
    params={
        **_PATH_SINK_PARAMS,
        "forwards": array_of(
            _FORWARD, "The incoming intents and the id each is forwarded under (at least one)"),
        "destination_role": described(
            STRING,
            "Where every intent is forwarded: a context reference (ctx.instrument, "
            "ctx.instrument.<role>), or a role name the new product binds with destination_selector"),
        "destination_selector": described(
            _SELECTOR, "Required when destination_role is a bound role: what the role is bound to"),
    },
    required=_PARTY_REQUIRED + ("forwards", "destination_role"),
    companions=(
        "the upstream party forwards under the intent_id of each forward; the destination's "
        "profile handles each outgoing_intent_id",
        "money facts, with a fee only: its price, fee.payer_role and receipt_opening_amount",
    ),
    codes=(
        "E_PIPELINE_INTENT_ID_RESERVED", "E_PIPELINE_ROLE_UNRESOLVED",
        "E_PIPELINE_CONTEXT_REF_INVALID", "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
        "E_PIPELINE_ROUTE_CYCLE", "E_FEE_TRIGGER_UNKNOWN", "E_CREDITOR_RECEIPT_MISSING",
        "W_SPEND_ROUTE_MISSES_INSTRUMENT", "W_CLEARING_ROUTE_MISSES_INSTRUMENT",
    ),
)
def kit_path_sink(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_path_sink", ctx.doc
    vendor_id, product_id, profile_id = args["vendor_id"], args["product_id"], args["pipeline_profile_id"]
    missing = _Missing(kit)
    fee, opening, currency = _path_sink_missing(kit, doc, args, missing)
    missing.raise_if_any()

    forwards = [(f["intent_id"], f["outgoing_intent_id"]) for f in args["forwards"]]
    if not forwards:
        raise OperationError(
            "invalid_argument", f"{kit}: forwards must name at least one incoming intent",
            details={"argument": "forwards"})
    if len(set(forwards)) != len(forwards):
        raise OperationError(
            "invalid_argument", f"{kit}: forwards names the same intent and outgoing id twice",
            details={"argument": "forwards"})
    destination_role = args["destination_role"]
    bound = _destination(kit, doc, args)

    names = _Names(ctx, kit, args, {
        **_SELF_SUGGESTIONS,
        "receipt_container_ref": "settlement_container",
        "fee_sequence_id": "sink_fees",
        "fee_id": f"fee_{product_id}",
    })
    _ensure_pipeline(ctx)
    ctx.apply(*kp.create_profile(profile_id))
    _apply(ctx, kp.forwarding_intents(profile_id, forwards, destination_role))
    if fee is not None:
        _apply(ctx, kp.receipt_container(
            profile_id, self_product_role=names["self_product_role"],
            container_ref=names["receipt_container_ref"]))
        ctx.apply("add_fee_sequence", {"pipeline_profile_id": profile_id,
                                       "sequence_id": names["fee_sequence_id"]})
    ctx.apply(*kp.create_vendor(
        vendor_id, _label(ctx, kit, args, "vendor_label", vendor_id),
        _vendor_product(vendor_id, product_id, _label(ctx, kit, args, "product_label", product_id),
                        _SINK_CLASS, profile_id, names, entity_roles=bound),
        args.get("operational")))
    if fee is None:
        return
    trigger_ids = fee["trigger_ids"]
    if trigger_ids is None:
        trigger_ids = _suggest(ctx, kit, "fee.trigger_ids",
                               list(dict.fromkeys(incoming for incoming, _ in forwards)),
                               "every incoming intent of forwards")
    _author_fee(ctx, kit, "fee", fee, profile_id=profile_id, sequence_id=names["fee_sequence_id"],
                fee_id=names["fee_id"], trigger_ids=trigger_ids, vendor_id=vendor_id,
                product_id=product_id, self_agent_role=names["self_agent_role"],
                self_product_role=names["self_product_role"],
                receipt_container_ref=names["receipt_container_ref"])
    # Names the amount "Path-sink or rail vault".
    ctx.apply("set_container_opening", {
        "product_id": product_id, "vendor_id": vendor_id,
        "container_ref": names["receipt_container_ref"], "opening_amount": opening,
        "currency": currency})


# =================================================================== kit_channel

_SERVED_NEED = {
    "type": "object",
    "properties": {"geography": enum(NEED_GEOGRAPHIES), "category": STRING,
                   "presence": enum(NEED_PRESENCES)},
    "required": ["geography", "category", "presence"],
    "additionalProperties": False,
}
_CHANNEL_FIELDS = {
    "accepted_instrument_classes": array_of(
        STRING, "Instrument classes the channel accepts (at least one)"),
    "message_pattern": enum(
        CHANNEL_MESSAGE_PATTERNS,
        "single_message: Spend / Return decide and move money in one message. dual_message: "
        "an authorization, then a clearing after capture_delay_days"),
    "capture_delay_days": described(INTEGER, "Integer >= 1; required for dual_message, not taken otherwise"),
    "capture_rate": described(NUMBER, "In [0, 1]; dual_message only; loader default 1"),
    "served_needs": array_of(_SERVED_NEED, "The needs the channel serves (may be empty)"),
    "coding_table": {
        "type": "object",
        "description": "category -> {mcc (four digits), threeds_rate in [0, 1]}; needs a 'default' entry",
    },
}
_CHANNEL_REQUIRED = ("accepted_instrument_classes", "message_pattern", "served_needs", "coding_table")
_CHANNEL_PARAMS = {
    **_PARTY_IDS,
    **_LABELS,
    "operational": _OPERATIONAL,
    **_CHANNEL_FIELDS,
    "names": _names_param(_SELF_NAMES),
}


def _suggested_final_intents(spend: str, refund: str) -> dict[str, str]:
    """The id each channel message becomes at the instrument, given the ids
    of the money-moving purchase and refund there."""
    spend_auth, refund_auth = kp.authorization_message_ids()
    finals = {spend_auth: f"{spend}-Authorization", refund_auth: f"{refund}-Authorization"}
    for pattern in CHANNEL_MESSAGE_PATTERNS:
        purchase, reversal = kp.money_moving_message_ids(pattern)
        finals[purchase], finals[reversal] = spend, refund
    return finals


def _check_capture(kit: str, args: dict[str, Any], where: str = "") -> None:
    pattern = args["message_pattern"]
    if pattern == kp.DUAL_MESSAGE:
        if args.get("capture_delay_days") is None:
            raise OperationError(
                "missing_argument",
                f"{kit}: {where}capture_delay_days is required for a dual_message channel "
                "(integer >= 1)",
                details={"missing": [where + "capture_delay_days"],
                         "codes": ["E_CHANNEL_CAPTURE_PARAM_INVALID"]})
        return
    given = [key for key in ("capture_delay_days", "capture_rate") if args.get(key) is not None]
    if given:
        raise OperationError(
            "not_allowed",
            f"{kit}: {where}{' and '.join(given)} belong to a dual_message channel; this one is "
            f"{pattern}",
            details={"fields": [where + key for key in given],
                     "codes": ["E_CHANNEL_CAPTURE_PARAM_INVALID"]})


@operation(
    "kit_channel",
    group=_GROUP,
    kit=True,
    shape="Channel",
    authors=(
        "Vendor, SinkChannelProduct, acceptance, message pattern, served needs, coding table, "
        "channel profile with the message ids that pattern requires"),
    summary=(
        "Create a channel: the vendor, its SinkChannelProduct and a profile that forwards each "
        "message of its pattern to one destination role under a named outgoing id."),
    params={
        **_CHANNEL_PARAMS,
        "destination_role": described(
            STRING,
            "Where every message is forwarded: ctx.instrument (straight to the instrument), "
            "another context reference, or a role name bound with destination_selector (an acquirer)"),
        "destination_selector": described(
            _SELECTOR, "Required when destination_role is a bound role: what the role is bound to"),
        "outgoing_intent_ids": {
            "type": "object",
            "description": (
                "The id each message is forwarded under: message id -> outgoing id. The messages "
                "are Spend and Return for single_message; Spend-Authorization, Spend-Clearing, "
                "Return-Authorization and Return-Clearing for dual_message. Suggested: "
                f"'{_SUGGESTED_SPEND_INTENT}' / '{_SUGGESTED_REFUND_INTENT}' for the money-moving "
                "messages and those ids with '-Authorization' for the authorizations"),
        },
    },
    required=_PARTY_REQUIRED + _CHANNEL_REQUIRED + ("destination_role",),
    companions=(
        "the destination handles each outgoing id: an issuer profile posts on the ids of the "
        "money-moving messages (kit_prepaid_issuer spend_intent_id / refund_intent_id)",
        "kit_attach_channel: the Pops that spend here",
    ),
    codes=(
        "E_CHANNEL_ACCEPTANCE_INVALID", "E_CHANNEL_MESSAGE_PATTERN_INVALID",
        "E_CHANNEL_CAPTURE_PARAM_INVALID", "E_CHANNEL_NEEDS_INVALID", "E_INVALID_PRODUCT_CLASS",
        "E_PIPELINE_INTENT_ID_RESERVED", "E_PIPELINE_ROLE_UNRESOLVED",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "W_SPEND_ROUTE_MISSES_INSTRUMENT",
        "W_CLEARING_ROUTE_MISSES_INSTRUMENT", "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT",
    ),
)
def kit_channel(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_channel", ctx.doc
    vendor_id, product_id, profile_id = args["vendor_id"], args["product_id"], args["pipeline_profile_id"]
    _check_capture(kit, args)
    messages = kp.channel_message_ids(args["message_pattern"])
    given = args.get("outgoing_intent_ids") or {}
    _only_keys(kit, given, messages, "outgoing_intent_ids")
    suggested = _suggested_final_intents(_SUGGESTED_SPEND_INTENT, _SUGGESTED_REFUND_INTENT)
    forwards: list[tuple[str, str]] = []
    for message in messages:
        outgoing = given.get(message)
        if outgoing is None:
            outgoing = _suggest(ctx, kit, f"outgoing_intent_ids.{message}", suggested[message])
        _check_intent_id(kit, f"outgoing_intent_ids.{message}", outgoing)
        forwards.append((message, outgoing))
    if len({outgoing for _, outgoing in forwards}) != len(forwards):
        raise OperationError(
            "invalid_argument",
            f"{kit}: outgoing_intent_ids gives two messages the same outgoing id; each message "
            "is forwarded under its own id",
            details={"argument": "outgoing_intent_ids"})
    destination_role = args["destination_role"]
    bound = _destination(kit, doc, args)

    names = _Names(ctx, kit, args, _SELF_SUGGESTIONS)
    _ensure_pipeline(ctx)
    ctx.apply(*kp.create_profile(profile_id))
    _apply(ctx, kp.forwarding_intents(profile_id, forwards, destination_role))
    ctx.apply(*kp.create_vendor(
        vendor_id, _label(ctx, kit, args, "vendor_label", vendor_id),
        _vendor_product(
            vendor_id, product_id, _label(ctx, kit, args, "product_label", product_id),
            _CHANNEL_CLASS, profile_id, names, entity_roles=bound,
            **{key: copy.deepcopy(args.get(key)) for key in _CHANNEL_FIELDS}),
        args.get("operational")))


# ====================================================== kit_four_party_card_path


def _nested(properties: dict[str, Any], required: tuple[str, ...], description: str) -> dict[str, Any]:
    return {"type": "object", "description": description, "properties": copy.deepcopy(properties),
            "required": list(required), "additionalProperties": False}


_INSTRUMENT_INTENTS = {
    "type": "object",
    "description": (
        "The ids the instrument receives, as the processor relabels them: spend and refund are "
        "the money-moving ids an issuer profile posts on; the two authorization ids are used by "
        "a dual_message channel only"),
    "properties": {
        "spend": described(STRING, "Money-moving purchase at the instrument"),
        "refund": described(STRING, "Money-moving refund at the instrument"),
        "spend_authorization": described(STRING, "Purchase authorization; suggested '<spend>-Authorization'"),
        "refund_authorization": described(STRING, "Refund authorization; suggested '<refund>-Authorization'"),
    },
    "additionalProperties": False,
}
_HOP_INTENTS = {
    "type": "object",
    "description": (
        "Intermediate intent ids: hop (acquirer | scheme | processor) -> {message id -> the id "
        "that hop receives}. Suggested '<Hop>-<the id at the instrument>'"),
    "properties": {hop: {"type": "object"} for hop in _HOPS},
    "additionalProperties": False,
}


def _money_postings(profile: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The intent ids an issuer profile posts a purchase and a refund on:
    the triggers of its postings between `customer_funds` and
    `settlement_funds` that are neither a root, a fee nor a settlement demand."""
    not_intents = set(RESERVED_INTENT_IDS)
    not_intents |= {SD_LOAD_POP_TO_RAIL, SD_LOAD_RAIL_TO_ISSUER, SD_WITHDRAW_ISSUER_TO_RAIL,
                    SD_WITHDRAW_RAIL_TO_POP}
    spends: list[str] = []
    refunds: list[str] = []
    for rule in d.rows(profile, "posting_rules"):
        # An intent id is a string; a fee or a demand of the profile is not one.
        trigger_id = rule.get("trigger_id")
        if (not isinstance(trigger_id, str) or trigger_id in not_intents
                or d.contract_kind_of(profile, trigger_id) is not None):
            continue
        ends = (rule.get("source_ledger_ref"), rule.get("destination_ledger_ref"))
        if ends == (CUSTOMER_FUNDS_LEDGER_REF, kp.SETTLEMENT_FUNDS_LEDGER_REF):
            spends.append(rule["trigger_id"])
        elif ends == (kp.SETTLEMENT_FUNDS_LEDGER_REF, CUSTOMER_FUNDS_LEDGER_REF):
            refunds.append(rule["trigger_id"])
    return list(dict.fromkeys(spends)), list(dict.fromkeys(refunds))


def _instrument_intents(ctx: OpContext, kit: str, args: dict[str, Any]) -> dict[str, str]:
    """The id of each channel message at the instrument. Given ids win; a
    named instrument profile is read; what is left is a noted suggestion."""
    doc = ctx.doc
    given = args.get("instrument_intents") or {}
    _only_keys(kit, given, _INSTRUMENT_INTENTS["properties"], "instrument_intents")
    spend, refund = given.get("spend"), given.get("refund")
    profile_id = args.get("instrument_profile_id")
    if profile_id is not None:
        profile = d.find_profile(doc, profile_id)
        if profile is None:
            raise OperationError(
                "missing_companion",
                f"{kit}: instrument_profile_id '{profile_id}' is not a profile of the document; "
                "create the issuer first with kit_prepaid_issuer, or give instrument_intents",
                details={"companion": "kit_prepaid_issuer", "argument": "instrument_profile_id",
                         "kind": "pipeline profile", "id": profile_id})
        spends, refunds = _money_postings(profile)
        for key, value, found in (("spend", spend, spends), ("refund", refund, refunds)):
            if value is not None:
                continue
            if len(found) != 1:
                raise OperationError(
                    "missing_argument",
                    f"{kit}: profile '{profile_id}' posts a {key} between "
                    f"'{CUSTOMER_FUNDS_LEDGER_REF}' and '{kp.SETTLEMENT_FUNDS_LEDGER_REF}' on "
                    f"{len(found)} intent ids ({found}), so the id cannot be read; give "
                    f"instrument_intents.{key}",
                    details={"missing": [f"instrument_intents.{key}"], "found": found,
                             "pipeline_profile_id": profile_id})
            ctx.note(
                "read_from_document",
                f"{kit}: instrument_intents.{key} was not given; profile '{profile_id}' posts "
                f"it on '{found[0]}', which is used",
                kit=kit, field=f"instrument_intents.{key}", value=found[0])
            if key == "spend":
                spend = found[0]
            else:
                refund = found[0]
    if spend is None:
        spend = _suggest(ctx, kit, "instrument_intents.spend", _SUGGESTED_SPEND_INTENT)
    if refund is None:
        refund = _suggest(ctx, kit, "instrument_intents.refund", _SUGGESTED_REFUND_INTENT)
    finals = _suggested_final_intents(spend, refund)
    spend_auth, refund_auth = kp.authorization_message_ids()
    dual = args["channel"]["message_pattern"] == kp.DUAL_MESSAGE
    for key, message in (("spend_authorization", spend_auth), ("refund_authorization", refund_auth)):
        if given.get(key) is not None:
            if not dual:
                raise OperationError(
                    "not_allowed",
                    f"{kit}: instrument_intents.{key} belongs to a dual_message channel; this "
                    "one is single_message and sends no authorization",
                    details={"fields": [f"instrument_intents.{key}"]})
            finals[message] = given[key]
        elif dual:
            _suggest(ctx, kit, f"instrument_intents.{key}", finals[message])
    for message, value in finals.items():
        _check_intent_id(kit, f"instrument_intents ({message})", value)
    return finals


def _instrument_handles(doc: dict[str, Any], intent_id: str) -> bool:
    """Whether a profile an instrument binds has a rule triggered by the id."""
    for _vendor, product in d.iter_products(doc):
        if product.get("product_class") not in INSTRUMENT_PRODUCT_CLASSES:
            continue
        profile = d.find_profile(doc, product.get("pipeline_profile_id") or "")
        if profile is None:
            continue
        for key in ("posting_rules", "asset_transfer_rules"):
            if any(isinstance(rule, dict) and rule.get("trigger_id") == intent_id
                   for rule in d.profile_list(profile, key)):
                return True
    return False


@operation(
    "kit_four_party_card_path",
    group=_GROUP,
    kit=True,
    shape="Four-party card path",
    authors=(
        "Channel, acquirer, scheme, and processor kits, wired so a card Spend reaches "
        "ctx.instrument"),
    summary=(
        "Create a channel, an acquirer, a scheme and a processor, wired channel -> acquirer -> "
        "scheme -> processor -> ctx.instrument, so that every message of the channel reaches "
        "the instrument under the ids its issuer profile handles."),
    params={
        "channel": _nested(
            _CHANNEL_PARAMS, _PARTY_REQUIRED + _CHANNEL_REQUIRED,
            "The channel: the arguments of kit_channel without its destination and outgoing ids"),
        **{hop: _nested(
            _PATH_SINK_PARAMS, _PARTY_REQUIRED,
            f"The {hop}: the arguments of kit_path_sink without forwards and its destination. "
            "fee.trigger_ids: suggested the id this hop receives the money-moving purchase under")
           for hop in _HOPS},
        "instrument_profile_id": described(
            STRING,
            "An issuer profile of the document. The purchase and refund ids it posts on are read "
            "from it, so the processor relabels into them. Give this or instrument_intents"),
        "instrument_intents": _INSTRUMENT_INTENTS,
        "hop_intent_ids": _HOP_INTENTS,
        "names": _names_param({
            "acquirer_role": "Role the channel binds to the acquirer; suggested 'acquirer'",
            "scheme_role": "Role the acquirer binds to the scheme; suggested 'scheme'",
            "processor_role": "Role the scheme binds to the processor; suggested 'processor'",
        }),
    },
    required=("channel",) + _HOPS,
    companions=(
        "kit_prepaid_issuer: the issuer whose profile posts on the ids the processor relabels "
        "into (instrument_profile_id reads them)",
        "money facts, per hop with a fee: its price, fee.payer_role and receipt_opening_amount",
        "kit_attach_channel: the Pops that spend at the channel",
    ),
    codes=(
        "E_CHANNEL_ACCEPTANCE_INVALID", "E_CHANNEL_MESSAGE_PATTERN_INVALID",
        "E_CHANNEL_CAPTURE_PARAM_INVALID", "E_CHANNEL_NEEDS_INVALID",
        "E_PIPELINE_INTENT_ID_RESERVED", "E_PIPELINE_ROLE_UNRESOLVED",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_PIPELINE_ROUTE_CYCLE",
        "E_CREDITOR_RECEIPT_MISSING", "W_SPEND_ROUTE_MISSES_INSTRUMENT",
        "W_CLEARING_ROUTE_MISSES_INSTRUMENT",
    ),
)
def kit_four_party_card_path(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_four_party_card_path", ctx.doc
    channel = args["channel"]
    _only_keys(kit, channel, _CHANNEL_PARAMS, "channel")
    for hop in _HOPS:
        _only_keys(kit, args[hop], _PATH_SINK_NESTED, hop)

    # Every missing money fact of the three sinks, named at once and before
    # anything is applied.
    missing = _Missing(kit)
    for hop in _HOPS:
        _path_sink_missing(kit, doc, args[hop], missing, prefix=f"{hop}.")
    missing.raise_if_any()
    _check_capture(kit, channel, "channel.")

    messages = kp.channel_message_ids(channel["message_pattern"])
    finals = _instrument_intents(ctx, kit, args)
    purchase_message, _refund_message = kp.money_moving_message_ids(channel["message_pattern"])
    if not _instrument_handles(doc, finals[purchase_message]):
        ctx.note(
            "instrument_intent_unhandled",
            f"{kit}: no profile bound by an instrument of the document has a posting or an "
            f"asset transfer triggered by '{finals[purchase_message]}', the id a purchase "
            "reaches the instrument under; an issuer profile must post on it "
            "(kit_prepaid_issuer spend_intent_id)",
            kit=kit, intent_id=finals[purchase_message])

    hop_given = args.get("hop_intent_ids") or {}
    _only_keys(kit, hop_given, _HOPS, "hop_intent_ids")
    hop_ids: dict[str, dict[str, str]] = {}
    for hop in _HOPS:
        given = hop_given.get(hop) or {}
        _only_keys(kit, given, messages, f"hop_intent_ids.{hop}")
        ids: dict[str, str] = {}
        for message in messages:
            value = given.get(message)
            if value is None:
                value = _suggest(ctx, kit, f"hop_intent_ids.{hop}.{message}",
                                 f"{hop.capitalize()}-{finals[message]}")
            _check_intent_id(kit, f"hop_intent_ids.{hop}.{message}", value)
            ids[message] = value
        hop_ids[hop] = ids
    for where, ids in (("instrument_intents", {m: finals[m] for m in messages}),
                       *((f"hop_intent_ids.{hop}", hop_ids[hop]) for hop in _HOPS)):
        if len(set(ids.values())) != len(ids):
            raise OperationError(
                "invalid_argument",
                f"{kit}: {where} gives two messages the same id ({ids}); each message keeps "
                "its own id at every hop",
                details={"argument": where})

    names = _Names(ctx, kit, args, {
        "acquirer_role": "acquirer", "scheme_role": "scheme", "processor_role": "processor"})

    def sink(hop: str, outgoing: dict[str, str], destination_role: str,
             downstream: Optional[str]) -> None:
        sink_args = copy.deepcopy(args[hop])
        fee = sink_args.get("fee")
        if isinstance(fee, dict) and fee.get("trigger_ids") is None:
            fee["trigger_ids"] = _suggest(
                ctx, kit, f"{hop}.fee.trigger_ids", [hop_ids[hop][purchase_message]],
                "the id this hop receives the money-moving purchase under")
        sink_args["forwards"] = [
            {"intent_id": hop_ids[hop][message], "outgoing_intent_id": outgoing[message]}
            for message in messages]
        sink_args["destination_role"] = destination_role
        if downstream is not None:
            sink_args["destination_selector"] = {
                "agent_id": args[downstream]["vendor_id"], "product_id": args[downstream]["product_id"]}
        ctx.apply("kit_path_sink", sink_args)

    # Downstream first, so that each bound destination exists when it is named.
    sink("processor", finals, CTX_INSTRUMENT, None)
    sink("scheme", hop_ids["processor"], names["processor_role"], "processor")
    sink("acquirer", hop_ids["scheme"], names["scheme_role"], "scheme")
    channel_args = copy.deepcopy(channel)
    channel_args["destination_role"] = names["acquirer_role"]
    channel_args["destination_selector"] = {
        "agent_id": args["acquirer"]["vendor_id"], "product_id": args["acquirer"]["product_id"]}
    channel_args["outgoing_intent_ids"] = dict(hop_ids["acquirer"])
    ctx.apply("kit_channel", channel_args)


# ================================================================== kit_bank_pop


def _profiles_with_demand(doc: dict[str, Any], demand_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for profile in d.profiles(doc):
        if not isinstance(profile, dict):
            continue
        found = d.find_demand(profile, demand_id)
        if found is not None:
            out.append((profile, found[1]))
    return out


@operation(
    "kit_bank_pop",
    group=_GROUP,
    kit=True,
    shape="Banked Pop",
    authors="Pop own funds bound to a custodian, cash_share, and the custodian opening row",
    summary=(
        "Bank a Pop: bind its own funds to a custodian with a cash_share, write its opening "
        "claim row on that custodian, and switch the load demand's debtor to load_payer."),
    params={
        "pop_id": described(STRING, "The existing Pop to bank"),
        "custodian_product": described(
            _PRODUCT_REF,
            "Money fact, required: the existing CustodianProduct that holds the Pop's claim "
            "(kit_custodian_bank)"),
        "cash_share": described(
            NUMBER,
            "Money fact, required: own_funds.cash_share in [0, 1], the share of the opening "
            "amount and of income held as cash; the rest is the claim"),
        "claim_ref": described(
            STRING, f"own_funds.claim_ref; the Pop's current one, else the loader default "
                    f"'{DEFAULT_POP_CLAIM_REF}'"),
        "opening_amount": described(
            _MONEY, "own_funds.opening_amount per unit of pop_count; kept when omitted"),
        "daily_income": described(_MONEY, "own_funds.daily_income per unit per tick; kept when omitted"),
        "top_up_backing_cash": _TOP_UP,
    },
    required=("pop_id",),
    companions=(
        "create_pop: the Pop must exist",
        "kit_custodian_bank: custodian_product must exist and be a CustodianProduct",
        "money facts: custodian_product, cash_share, and top_up_backing_cash when the "
        "custodian's cash does not cover the Pop's claim",
        f"every profile that declares {SD_LOAD_POP_TO_RAIL} gets debtor_role '{LOAD_PAYER_ROLE}' "
        f"and the trigger {LOAD_FUNDING_INTENT_ID}",
    ),
    codes=(
        "E_CUSTODIAN_INVALID", "E_CASH_SHARE_INVALID", "E_CLAIM_REF_INVALID",
        "E_POP_CLAIM_OPENING_INVALID", "E_CUSTODIAN_CASH_SHORT", "E_CLAIM_OPENING_CURRENCY_INVALID",
        "E_POP_SETTLEMENT_INVALID", "E_LOAD_FUNDING_UNTRIGGERED",
    ),
)
def kit_bank_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_bank_pop", ctx.doc
    pop_id = args["pop_id"]
    pop = _pop(kit, doc, pop_id)
    own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}

    missing = _Missing(kit)
    share = _number(args.get("cash_share"))
    if share is None:
        missing.need(
            "cash_share",
            "own_funds.cash_share in [0, 1]: how the Pop's opening amount and income split "
            "between cash in hand and its claim at the custodian")
    custodian_ref = args.get("custodian_product")
    if custodian_ref is None:
        missing.need(
            "custodian_product",
            f"the custodian that holds the Pop's claim: an existing {CUSTODIAN_PRODUCT_CLASS}")
    opening_given = args.get("opening_amount")
    per_unit = d.money_amount(opening_given if opening_given is not None else own.get("opening_amount"))
    if opening_given is None and own.get("opening_amount") is None:
        missing.need(
            "opening_amount",
            "own_funds.opening_amount: the Pop has none, and the claim opens at "
            "(1 - cash_share) x opening_amount x pop_count")
    if args.get("daily_income") is None and own.get("daily_income") is None:
        missing.need("daily_income", "own_funds.daily_income: the Pop has none; it is split by cash_share")
    if share is not None and share < 1.0:
        _need_default_currency(doc, missing, "the Pop's opening claim row")
    if share is not None and not 0.0 <= share <= 1.0:
        raise OperationError(
            "invalid_argument", f"{kit}: cash_share must be in [0, 1], got {share:g}",
            details={"argument": "cash_share", "codes": ["E_CASH_SHARE_INVALID"]})

    if args.get("claim_ref") is not None:
        # An empty claim_ref is not "not given": the Pop would be bound under
        # it while the opening row was written under another one.
        d.require_id(args["claim_ref"], f"{kit}: claim_ref")
    claim_ref = args.get("claim_ref") or own.get("claim_ref") or DEFAULT_POP_CLAIM_REF
    count = _number(pop.get("pop_count")) or 0.0
    claim_amount = 0.0
    if share is not None:
        claim_amount = round((1.0 - share) * per_unit * count, _amount_scale_dp(doc))

    found = None
    if custodian_ref is not None:
        found = d.find_product(doc, custodian_ref["product_id"], custodian_ref.get("vendor_id"))
        if found is not None and found[1].get("product_class") != CUSTODIAN_PRODUCT_CLASS:
            found = None
    backing = None
    stale_row = None
    if found is not None and share is not None:
        custodian_vendor, custodian = found
        current = own.get("custodian_product") if isinstance(own.get("custodian_product"), dict) else None
        if current is not None:
            same = (current.get("product_id") == custodian.get("product_id")
                    and current.get("vendor_id") == custodian_vendor.get("vendor_id"))
            if same:
                raise OperationError(
                    "id_in_use",
                    f"{kit}: Pop '{pop_id}' is already banked at custodian "
                    f"'{custodian.get('product_id')}'; change its funds with set_own_funds and "
                    "set_deposit_opening",
                    details={"kind": "pop claim", "id": f"{pop_id}/{own.get('claim_ref', DEFAULT_POP_CLAIM_REF)}",
                             "pop_id": pop_id, "product_id": custodian.get("product_id")})
            raise OperationError(
                "not_allowed",
                f"{kit}: Pop '{pop_id}' is banked at another custodian "
                f"('{current.get('product_id')}'); unbind it first with unbind_pop_custodian",
                details={"companion": "unbind_pop_custodian", "pop_id": pop_id,
                         "custodian_product": copy.deepcopy(current)})
        stale_row = next((row for row in _deposit_rows(custodian)
                          if row.get("holder_id") == pop_id and row.get("claim_ref") == claim_ref), None)
        replaced = d.money_amount(stale_row.get("opening_amount")) if stale_row else 0.0
        rows_total = sum(d.money_amount(row.get("opening_amount")) for row in _deposit_rows(custodian))
        profile_of_custodian = (d.find_profile(doc, custodian.get("pipeline_profile_id"))
                                if custodian.get("pipeline_profile_id") else None)
        backing = _backing_plan(
            kit, doc, holder_vendor=custodian_vendor, holder=custodian,
            container_ref=_cash_container_ref(profile_of_custodian),
            committed=rows_total - replaced, added=claim_amount,
            top_up=args.get("top_up_backing_cash"), missing=missing,
            what=f"the opening claim of Pop '{pop_id}'", code="E_CUSTODIAN_CASH_SHORT")
    missing.raise_if_any()

    custodian_vendor, custodian = _custodian(kit, doc, custodian_ref, "custodian_product")
    custodian_address = {"vendor_id": custodian_vendor.get("vendor_id"),
                         "product_id": custodian.get("product_id")}
    # Names "Pop cash" and "Pop bank claim".
    bind_args: dict[str, Any] = {"pop_id": pop_id, "custodian_product": dict(custodian_address),
                                 "cash_share": share}
    if args.get("claim_ref") is not None:
        bind_args["claim_ref"] = args["claim_ref"]
    funds = {key: args[key] for key in ("opening_amount", "daily_income") if args.get(key) is not None}
    if funds:
        ctx.apply("set_own_funds", {**bind_args, **funds})
    else:
        ctx.apply("bind_pop_custodian", bind_args)
    if share < 1.0:
        ctx.apply("set_deposit_opening", {
            **custodian_address, "holder_id": pop_id, "claim_ref": claim_ref,
            "opening_amount": claim_amount})
    elif stale_row is not None:
        # Decision 80: a banked Pop that keeps everything as cash has no row.
        ctx.apply("clear_deposit_opening", {**custodian_address, "holder_id": pop_id,
                                            "claim_ref": claim_ref})
    _apply_backing(ctx, kit, backing,
                   lambda ids: f"the opening claim of Pop '{ids.of('pop', pop_id)}'")

    # Spec 40 §Money storage: once a Pop is banked the load demand names
    # `load_payer`, and a rail that can receive Load-Funding triggers on it.
    for profile, demand in _profiles_with_demand(doc, SD_LOAD_POP_TO_RAIL):
        profile_id = profile.get("pipeline_profile_id")
        if demand.get("debtor_role") != LOAD_PAYER_ROLE:
            previous = demand.get("debtor_role")
            ctx.apply("set_demand_parties", {
                "pipeline_profile_id": profile_id, "settlement_demand_id": SD_LOAD_POP_TO_RAIL,
                "debtor_role": LOAD_PAYER_ROLE})
            ctx.note(
                "load_debtor_switched",
                f"{kit}: {SD_LOAD_POP_TO_RAIL}.debtor_role of profile '{profile_id}' was "
                f"'{previous}' and is now '{LOAD_PAYER_ROLE}': a Pop binds a custodian, so the "
                "debtor of a load is its custodian for a banked Pop and the Pop itself otherwise "
                "(E_POP_SETTLEMENT_INVALID)",
                kit=kit, pipeline_profile_id=profile_id, field="debtor_role",
                value=LOAD_PAYER_ROLE, previous=previous, codes=["E_POP_SETTLEMENT_INVALID"])
        triggers = demand.get("trigger_ids") if isinstance(demand.get("trigger_ids"), list) else []
        if LOAD_FUNDING_INTENT_ID not in triggers:
            ctx.apply("update_settlement_demand", {
                "pipeline_profile_id": profile_id, "settlement_demand_id": SD_LOAD_POP_TO_RAIL,
                "trigger_ids": [*triggers, LOAD_FUNDING_INTENT_ID]})
            ctx.note(
                "load_funding_trigger_added",
                f"{kit}: {SD_LOAD_POP_TO_RAIL} of profile '{profile_id}' now also triggers on "
                f"'{LOAD_FUNDING_INTENT_ID}', the intent a custodian forwards a banked Load under "
                "(E_LOAD_FUNDING_UNTRIGGERED)",
                kit=kit, pipeline_profile_id=profile_id, codes=["E_LOAD_FUNDING_UNTRIGGERED"])
        fee = d.find_fee(profile, FEE_FUNDING_RAIL_LOAD)
        fee_triggers = (fee[1].get("trigger_ids") if fee is not None
                        and isinstance(fee[1].get("trigger_ids"), list) else None)
        if fee_triggers is not None and LOAD_FUNDING_INTENT_ID not in fee_triggers:
            ctx.apply("update_fee", {
                "pipeline_profile_id": profile_id, "fee_id": FEE_FUNDING_RAIL_LOAD,
                "trigger_ids": [*fee_triggers, LOAD_FUNDING_INTENT_ID]})
            ctx.note(
                "load_funding_trigger_added",
                f"{kit}: fee '{FEE_FUNDING_RAIL_LOAD}' of profile '{profile_id}' now also "
                f"triggers on '{LOAD_FUNDING_INTENT_ID}' (E_LOAD_FUNDING_UNTRIGGERED)",
                kit=kit, pipeline_profile_id=profile_id, codes=["E_LOAD_FUNDING_UNTRIGGERED"])


# ========================================================== kit_attach_instrument


def _links_opening_total(doc: dict[str, Any], vendor_id: Any, product_id: Any) -> float:
    total = 0.0
    for pop in d.pops(doc):
        for link in d.rows(pop, "product_links"):
            if link.get("vendor_id") == vendor_id and link.get("product_id") == product_id:
                total += d.money_amount(link.get("opening_balance"))
    return total


@operation(
    "kit_attach_instrument",
    group=_GROUP,
    kit=True,
    shape="Instrument link",
    authors=(
        "Product link from a Pop to an instrument, with load target, cadence, opening balance, "
        "and attrition"),
    summary=(
        "Link a Pop to an instrument: the product link with its load target, load and withdraw "
        "cadence, opening balance and attrition, covered by the issuer's customer-funds cash."),
    params={
        "pop_id": described(STRING, "The existing Pop"),
        "vendor_id": described(STRING, "Optional: the vendor that owns the instrument, to narrow the lookup"),
        "product_id": described(STRING, "product_id of the existing instrument"),
        "load_target_amount": described(
            _MONEY, "Money fact, required: target balance per onboarded unit; it drives each "
                   "Load. 0 is a legal explicit value (the Pop never loads)"),
        "opening_balance": described(
            _MONEY, "Money fact, required: the Pop's already settled balance at the instrument "
                   "at world start, covered by the issuer's customer-funds cash; 0 is a legal "
                   "explicit value"),
        "loads_per_month": described(NUMBER, "Times per 30 ticks the active mass loads; suggested 1"),
        "withdraws_per_month": described(NUMBER, "Times per 30 ticks the active mass withdraws; suggested 0"),
        "daily_attrition": described(NUMBER, "Share of active mass that becomes dormant each tick; suggested 0"),
        "known": described(BOOLEAN, "product_links[].known; true when omitted"),
        "onboarded_count": described(INTEGER, "Whole persons already onboarded; 0 when omitted"),
        "currency": described(
            STRING, "Currency of a new customer-funds cash row when top_up_backing_cash writes "
                    "one; money.default_currency when omitted"),
        "top_up_backing_cash": _TOP_UP,
    },
    required=("pop_id", "product_id"),
    companions=(
        "create_pop: the Pop must exist",
        "kit_prepaid_issuer: the instrument must exist",
        "money facts: load_target_amount, opening_balance, and top_up_backing_cash when the "
        f"issuer's '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' does not cover the opening balance",
    ),
    codes=(
        "E_LINK_TARGET_MISSING", "E_ONBOARDED_COUNT_INVALID", "E_POP_LINK_AMOUNT_INVALID",
        "E_FUNDING_CADENCE_INVALID", "E_ATTRITION_OUT_OF_RANGE", "E_OPENING_CASH_SHORT",
        "E_OPENING_BALANCE_WITHOUT_CONTAINER", "W_POP_NEVER_LOADS",
    ),
)
def kit_attach_instrument(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_attach_instrument", ctx.doc
    pop_id = args["pop_id"]
    _pop(kit, doc, pop_id)
    instrument_vendor, instrument = _party(
        kit, doc, {"product_id": args["product_id"],
                   **({"vendor_id": args["vendor_id"]} if args.get("vendor_id") else {})},
        "product_id", "instrument", "kit_prepaid_issuer")
    product_id, vendor_id = instrument.get("product_id"), instrument_vendor.get("vendor_id")
    if instrument.get("product_class") not in INSTRUMENT_PRODUCT_CLASSES:
        raise OperationError(
            "not_allowed",
            f"{kit}: product '{product_id}' is a '{instrument.get('product_class')}'; a Pop holds "
            f"an instrument class ({', '.join(INSTRUMENT_PRODUCT_CLASSES)}). A channel is linked "
            "with kit_attach_channel",
            details={"kind": "product", "id": product_id,
                     "product_class": instrument.get("product_class")})

    missing = _Missing(kit)
    if args.get("load_target_amount") is None:
        missing.need(
            "load_target_amount",
            "product_links[].load_target_amount: the balance per onboarded unit each Load "
            "fills toward; 0 is a legal explicit value")
    if args.get("opening_balance") is None:
        missing.need(
            "opening_balance",
            "product_links[].opening_balance: the Pop's already settled balance at the "
            "instrument at world start; 0 is a legal explicit value")
    opening = d.money_amount(args.get("opening_balance"))
    backing = None
    if opening > 0:
        if instrument.get("balance_container_ref") is None:
            raise OperationError(
                "not_allowed",
                f"{kit}: instrument '{product_id}' names no balance_container_ref, so it holds "
                "no balance and a link to it opens with none; give opening_balance 0",
                details={"argument": "opening_balance", "product_id": product_id,
                         "codes": ["E_OPENING_BALANCE_WITHOUT_CONTAINER"]})
        top_up = args.get("top_up_backing_cash")
        row = _container_opening(instrument, CUSTOMER_FUNDS_CASH_CONTAINER_REF)
        currency = args.get("currency") or (row or {}).get("currency") or d.default_currency(doc)
        if top_up and currency is None:
            missing.need(
                "currency",
                f"the currency of the '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' opening the kit "
                "raises: none was given and the document has no money.default_currency",
                companion="set_money")
        backing = _backing_plan(
            kit, doc, holder_vendor=instrument_vendor, holder=instrument,
            container_ref=CUSTOMER_FUNDS_CASH_CONTAINER_REF,
            committed=_links_opening_total(doc, vendor_id, product_id), added=opening,
            top_up=top_up, missing=missing,
            what=f"the opening balance of Pop '{pop_id}' at instrument '{product_id}'",
            code="E_OPENING_CASH_SHORT", currency=currency)
    missing.raise_if_any()

    link: dict[str, Any] = {
        "pop_id": pop_id, "vendor_id": vendor_id, "product_id": product_id,
        "load_target_amount": args["load_target_amount"],
        "opening_balance": args["opening_balance"],
    }
    for key, suggestion in (("loads_per_month", 1), ("withdraws_per_month", 0), ("daily_attrition", 0)):
        link[key] = args[key] if args.get(key) is not None else _suggest(ctx, kit, key, suggestion)
    for key in ("known", "onboarded_count"):
        if args.get(key) is not None:
            link[key] = args[key]
    # The cash first, so the link's own money fact reads the covering amount.
    _apply_backing(
        ctx, kit, backing,
        lambda ids: (f"the opening balance of Pop '{ids.of('pop', pop_id)}' at instrument "
                     f"'{ids.product(product_id, vendor_id)[1]}'"))
    # Names "Instrument opening balance" and "Load".
    ctx.apply("create_product_link", link)


# ============================================================ kit_attach_channel


@operation(
    "kit_attach_channel",
    group=_GROUP,
    kit=True,
    shape="Channel link",
    authors="Channel link from a Pop to a channel, with spend_share",
    summary="Link a Pop to a channel: the channel link with its spend_share.",
    params={
        "pop_id": described(STRING, "The existing Pop"),
        "vendor_id": described(STRING, "Optional: the vendor that owns the channel, to narrow the lookup"),
        "product_id": described(STRING, "product_id of the existing SinkChannelProduct"),
        "spend_share": described(
            NUMBER, "channel_links[].spend_share in [0, 1]; one Pop's shares sum to at most 1"),
        "known": described(BOOLEAN, "channel_links[].known; true when omitted"),
    },
    required=("pop_id", "product_id", "spend_share"),
    companions=(
        "create_pop: the Pop must exist",
        "kit_channel / kit_four_party_card_path: the channel must exist",
        "kit_attach_instrument: an instrument of a class the channel accepts",
    ),
    codes=(
        "E_CHANNEL_LINK_TARGET_MISSING", "E_CHANNEL_LINK_CLASS_INVALID", "E_CHANNEL_LINK_DUPLICATE",
        "E_CHANNEL_SHARE_INVALID", "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT", "W_NEED_UNSERVED",
    ),
)
def kit_attach_channel(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_attach_channel", ctx.doc
    _pop(kit, doc, args["pop_id"])
    channel_vendor, channel = _party(
        kit, doc, {"product_id": args["product_id"],
                   **({"vendor_id": args["vendor_id"]} if args.get("vendor_id") else {})},
        "product_id", "channel", "kit_channel")
    link: dict[str, Any] = {
        "pop_id": args["pop_id"], "vendor_id": channel_vendor.get("vendor_id"),
        "product_id": channel.get("product_id"), "spend_share": args["spend_share"],
    }
    if args.get("known") is not None:
        link["known"] = args["known"]
    ctx.apply("create_channel_link", link)
