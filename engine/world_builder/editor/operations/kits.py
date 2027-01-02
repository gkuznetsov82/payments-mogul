"""Operation family `kits` (spec 97 §Kits, ADR-0012 decisions 7 and 13).
Registered on import.

A kit is a named batch of primitive operations. Its handler never writes the
document: it builds the batch (`kit_profiles`) and applies each primitive with
`ctx.apply`, so the preview's expanded batch is exactly what will be written.

Seven rules hold for every kit here.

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
of the table), each fee contract, and a raise of backing cash. Where the row
of an opening depends on what the kit builds (the scheme's settlement
container), the kit tells the primitive which row it is, so the amount is
named once. A money fact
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

**Fitting existing routes** (spec 97 §Fitting kits to existing routes;
ADR-0012 decisions 32-37). A purchase lowers a balance when the issuer
profile has a posting that debits `customer_funds`, triggered by the id the
purchase reaches the instrument under or by an id the instrument's profile
forwards it as; the other ledger may be any ledger. A purchase or refund
intent id the author gives is always used. One that is omitted is read from
the document as it stands at that point of the batch (`routes.World`): one
distinct candidate is used and noted as `read_from_document`; several are
refused with `missing_argument`, with the argument and the candidates; none
leaves the kit's own suggestion. An omitted authorization id is read from
existing routes; when they give no single answer it is chosen from the
incoming ids the destination declares and no channel yet delivers for that
authorization: one is used, several or none are asked for, and only a
destination that declares no such id takes the kit's suggestion, which the
kit then declares there (`_fit_authorization`). `kit_prepaid_issuer` binds,
by the same copy-or-ask rule, the roles routes read through
`ctx.instrument.<role>`, on a destination leg or in a fee or a settlement
demand, and declares the purchase and refund ids it posts on as incoming
intents of its own profile, so that an issuer built before any channel
loads. A mismatch a batch still leaves is not a kit's to refuse: the
preview reports it (`routes.route_mismatches`).

**Role names.** Two role arguments of one party a kit creates that resolve
to the same role name are refused, and the refusal names both arguments
(`_PartyRoles`): the kit never keeps one binding and drops the other.

**Forms.** Every argument, at every depth, is declared with the catalog
vocabulary of the registry (spec 97 §Editor UI), so a form needs no raw JSON:
a new id (`new_id`), an existing party (`ref`), a role selector, a map with
authored keys, one field per channel message under the pattern that has it,
each money fact the kit requires (`money_fact`: always, or with the case it
is required in) and each value read from the draft when omitted
(`from_document`). The destination of a channel or a path sink is a choice:
a role the new product binds, with its selector, or a context reference
alone. A picker of a purchase or refund id offers the ids of its own
direction (`routes.World.posting_direction`, `money_moving_deliveries`). The
picker of an issuer profile offers the profiles that post on
`customer_funds`, the picker of a funding rail the products whose profile
declares `Load`, the picker of a custodian the `CustodianProduct`s (ADR-0012
decision 38). The marks are hints: a typed id a picker does not offer is
taken, and the handlers make every refusal.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from engine.config.models import (
    _VALUE_DATE_POLICIES as VALUE_DATE_POLICIES,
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
from engine.world_builder.editor import routes
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.operations import kit_profiles as kp
from engine.world_builder.editor.registry import (
    BOOLEAN,
    GIVEN,
    INTEGER,
    MONEY,
    NUMBER,
    STRING,
    FinalIds,
    OpContext,
    any_of,
    array_of,
    choice,
    described,
    enum,
    from_document,
    mapping_of,
    money_fact,
    new_id,
    operation,
    option,
    ref,
    required_when,
    role_selector,
    text,
    when,
)

_GROUP = "kits"

# Product class names (spec 31 §Product classes): contract tokens.
_PREPAID_CLASS = "RetailPayment-Card-Prepaid"
_SINK_CLASS, _CHANNEL_CLASS = SINK_PRODUCT_CLASSES
assert _PREPAID_CLASS in INSTRUMENT_PRODUCT_CLASSES
assert (_SINK_CLASS, _CHANNEL_CLASS) == ("SinkProduct", "SinkChannelProduct")
# Every class a product may have (spec 50 `E_INVALID_PRODUCT_CLASS`).
_PRODUCT_CLASSES = INSTRUMENT_PRODUCT_CLASSES + SINK_PRODUCT_CLASSES + (CUSTODIAN_PRODUCT_CLASS,)
# The date policies that need an offset (spec 40 §Value-date offset rules).
_PLUS_X_POLICIES = tuple(policy for policy in VALUE_DATE_POLICIES if "plus_x" in policy)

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
                 suggestions: dict[str, str], where: str = "names") -> None:
        given = args.get("names") or {}
        _only_keys(kit, given, suggestions, where)
        for key, value in given.items():
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise OperationError(
                    "invalid_argument", f"{kit}: {where}.{key} must be a non-empty string",
                    details={"argument": f"{where}.{key}"})
        self._ctx, self._kit, self._where = ctx, kit, where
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
            _suggest(self._ctx, self._kit, f"{self._where}.{key}", value)
        return value


def _names_param(entries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The schema of a `names` argument: one optional name per key, each
    declared as the kind of id it is."""
    return {
        "type": "object",
        "description": (
            "Optional names the kit writes inside the profile and the product. Each has a "
            "suggested default; a suggestion that is used is shown in the preview as a "
            "default_applied note."),
        "properties": copy.deepcopy(entries),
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
            "invalid_argument", f"{kit}: {key} must not be below zero ({why}); got {d.amount_text(value)}",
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
            f"'{holder.get('product_id')}' opens at {d.amount_text(existing)} and must cover {d.amount_text(needed)} "
            f"({code}); pass top_up_backing_cash: true to raise it by {d.amount_text(added)}, or raise it "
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
            runtime_resolution=(f"the cash behind {what_text}; it must cover {d.amount_text(plan['needed'])} after "
                                f"this kit, else {plan['code']}"),
            kit=kit, product_id=product_id, container_ref=container_ref)

    ctx.money_fact_by(fact)
    if plan["to"] + 1e-9 < plan["needed"]:
        ctx.note(
            "backing_cash_still_short",
            f"{kit}: container '{plan['container_ref']}' of product '{plan['product_id']}' was "
            f"already short before this kit; it opens at {d.amount_text(plan['to'])} and must cover "
            f"{d.amount_text(plan['needed'])} ({plan['code']})",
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

_NO_DEFAULT_CURRENCY = "when the document has no money.default_currency"
_READS_DEFAULT_CURRENCY = "money.default_currency of the document"


def _policy_fields(pairs: Any, where: str) -> dict[str, dict[str, Any]]:
    """The date policies of a contract, each with its offset: a policy is one
    of the chapter 40 tokens, and its offset is required for a plus_x one."""
    fields: dict[str, dict[str, Any]] = {}
    for policy_key, offset_key in pairs:
        fields[policy_key] = enum(VALUE_DATE_POLICIES, f"{where}.{policy_key}; suggested same_day")
        fields[offset_key] = required_when(
            described(INTEGER, f"{where}.{offset_key} (>= 0); required for a plus_x policy"),
            **{policy_key: _PLUS_X_POLICIES})
    return fields


_FEE_PRICE = "a fee needs a price: count_cost, amount_percentage, or both"
_FEE_PARAM = {
    "type": "object",
    "description": (
        "An optional fee the product charges. Given: the fee is authored with its receipt. "
        "Omitted: no fee. It needs a price (count_cost and/or amount_percentage) and payer_role."),
    "properties": {
        "count_cost": money_fact({
            "type": "object",
            "properties": {
                "amount": described(NUMBER, "The amount charged per counted transaction"),
                "currency": money_fact(
                    from_document(described(STRING, "ISO 4217 alpha-3; money.default_currency when omitted"),
                                  _READS_DEFAULT_CURRENCY),
                    "Fee", condition=_NO_DEFAULT_CURRENCY),
            },
            "required": ["amount"],
            "additionalProperties": False,
            "description": "Price: an amount charged per counted transaction",
        }, "Fee", condition="when amount_percentage is not given"),
        "amount_percentage": money_fact(
            described(NUMBER, "Price: share of the transaction amount (0.02 is 2%)"),
            "Fee", condition="when count_cost is not given"),
        # The product is the one the kit creates, so no role of the draft is
        # its own: the picker offers the context references.
        "payer_role": money_fact(ref(
            "role", "Money fact, required with a fee: the role that pays. A ctx.* reference such "
                    "as ctx.instrument, or a role the new product binds",
            context=True, product="product_id"), "Fee"),
        "trigger_ids": array_of(
            ref("trigger", "An intent id the product receives"), "The intent ids the fee accrues on"),
        **_policy_fields(_FEE_TERMS, "fees[]"),
    },
    "additionalProperties": False,
    "x-any-of": [any_of("count_cost", "amount_percentage", text=_FEE_PRICE)],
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
                 texts: Any, terms: str = "") -> None:
    """Name one settlement demand a kit authors. `texts(ids)` gives `holder`,
    `payment_source` and `runtime_resolution`, with every party named by the
    id `ids` gives for it: the id it has after the batch. `terms` adds the
    fields of the demand that decide its amount."""
    operated = (profile_id, demand_id)

    def fact(ids: FinalIds) -> dict[str, Any]:
        profile_id, demand_id = ids.pair("demand", operated[1], operated[0])
        return dict(
            amount=amount,
            profile_and_field=(f"profile '{profile_id}' settlement demand '{demand_id}'"
                               + (f", {terms}" if terms else "")),
            opening_amount=None, **texts(ids),
            kit=kit, pipeline_profile_id=profile_id, settlement_demand_id=demand_id)

    ctx.money_fact_by(fact)


# ---------------------------------------------------------------- shared params

_LABELS = {
    "vendor_label": described(STRING, "vendor_label; suggested: the vendor_id"),
    "product_label": described(STRING, "product_label; suggested: the product_id"),
}
_PARTY_IDS = {
    "vendor_id": new_id("vendor", "vendor_id of the vendor the kit creates; unused in the document"),
    "product_id": new_id("product", "product_id of the product the kit creates; unused in the document"),
    "pipeline_profile_id": new_id(
        "profile", "pipeline_profile_id of the profile the kit creates; unused in the document"),
}
_PARTY_REQUIRED = ("vendor_id", "product_id", "pipeline_profile_id")
_OPERATIONAL = described(BOOLEAN, "world.vendor_agents[].operational; true when omitted")


def _currency_param(row: str, condition: str = _NO_DEFAULT_CURRENCY) -> dict[str, Any]:
    """The currency of a container opening: read from the document when
    omitted, and a money fact of `row` when the document names none."""
    return money_fact(
        from_document(
            described(STRING, "Currency of the container opening (ISO 4217 alpha-3); "
                              "money.default_currency when omitted. A missing money fact when "
                              "the document names neither"),
            _READS_DEFAULT_CURRENCY),
        row, condition=condition)


def _top_up_param(row: str, condition: str) -> dict[str, Any]:
    """`top_up_backing_cash`: a money fact of `row` when the cash is short."""
    return money_fact(
        described(
            BOOLEAN,
            "true: raise the cash that must back the amounts this kit opens by the same amount, "
            "and say so in the preview. Omitted or false: the cash already there must cover "
            "them, else the kit is refused with missing_money_fact"),
        row, condition=condition)


def _product_ref(description: str, what: str, *, classes: Any = None,
                 where: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """A product that is already in the document, with its optional vendor.
    `classes` and `where` narrow what the picker of the product offers (spec
    97 §Companion fixes, ADR-0012 decision 38); a typed id it does not offer
    is still taken, and the kit makes every refusal."""
    return {
        "type": "object",
        "description": description,
        "properties": {
            "vendor_id": ref(
                "vendor", "Optional: the vendor that owns it, to narrow the lookup", of="product_id"),
            "product_id": ref("product", f"product_id of {what}", classes=classes, where=where,
                              vendor="vendor_id"),
        },
        "required": ["product_id"],
        "additionalProperties": False,
    }


def _linked_product(what: str, classes: Any) -> dict[str, dict[str, Any]]:
    """The `product_id` / `vendor_id` pair of an attach kit."""
    return {
        "vendor_id": ref(
            "vendor", f"Optional: the vendor that owns {what}, to narrow the lookup", of="product_id"),
        "product_id": ref("product", f"product_id of {what}", classes=classes, vendor="vendor_id"),
    }


_POP_ID = ref("pop", "The existing Pop")


def _destination_role(description: str) -> dict[str, Any]:
    """Where a new channel or path sink forwards. The product is the one the
    kit creates, so no role of the draft is its own: the context references
    are on offer, and a role name it will bind is typed."""
    return ref("role", description, context=True, product="product_id")


_DESTINATION_SELECTOR = role_selector(
    "Required when destination_role is a bound role: what the new product binds the role to")
# The two ways to say where a new channel or path sink forwards, as
# `_destination` takes them: a role the new product binds, which needs the
# selector, or a context reference, which takes none. A form marks the
# selector before submit by the alternative the author chose.
_DESTINATION_CHOICE = choice(
    option("bound role", "destination_selector", also=("destination_role",)),
    option("context reference", "destination_role"),
    required=True)
_SELF_NAMES = {
    "self_agent_role": new_id("role", f"Role bound to the vendor; suggested '{_SELF_AGENT_ROLE}'"),
    "self_product_role": new_id(
        "role", f"Role bound to the product, also its default_product_role; suggested "
                f"'{_SELF_PRODUCT_ROLE}'"),
}
_SELF_SUGGESTIONS = {"self_agent_role": _SELF_AGENT_ROLE, "self_product_role": _SELF_PRODUCT_ROLE}
_FRICTION = {
    "type": "object",
    "properties": {
        "min": described(NUMBER, "Lower bound, in [0, 1]"),
        "max": described(NUMBER, "Upper bound, in [0, 1], not below min"),
    },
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


def _own_role_names(party: dict[str, Any]) -> dict[str, Any]:
    """The names a kit binds to the vendor and to the product it creates,
    keyed as `names` takes them: the author's, else the kit's suggestions.
    Read from the arguments of the party, so no suggestion is noted."""
    given = party.get("names")
    given = given if isinstance(given, dict) else {}
    return {key: given.get(key) or suggestion for key, suggestion in _SELF_SUGGESTIONS.items()}


class _PartyRoles:
    """The role names a kit binds on one party it creates, each with the
    argument that gives it (spec 97 §Fitting kits to existing routes, Shared
    role names; ADR-0012 decision 36).

    A role binding is keyed by its name, so two arguments that resolve to
    the same name would leave one binding: the product's own role, a
    destination, a path role or a role a route reads would then name another
    party, and nothing in the preview would say so. `claim` refuses the
    second argument and names both."""

    def __init__(self, kit: str, party: str) -> None:
        self.kit, self.party = kit, party
        self._argument_of: dict[str, str] = {}

    def claim(self, argument: str, role: Any) -> None:
        if not isinstance(role, str):
            return  # not a name: the argument check of the kit refuses it
        first = self._argument_of.setdefault(role, argument)
        if first == argument:
            return
        raise OperationError(
            "invalid_argument",
            f"{self.kit}: {first} and {argument} are both '{role}': they are two roles of "
            f"{self.party}, and one role name holds one binding. Give one of them another "
            "name; the kit does not keep one binding and drop the other",
            details={"arguments": [first, argument], "fields": [first, argument], "role": role})


def _party_roles(kit: str, party: dict[str, Any], prefix: str = "", what: str = "the new product") -> _PartyRoles:
    """The roles of a party a kit creates, with the two it binds to the
    party's own vendor and product claimed: a refusal when both resolve to
    one name. `prefix` is the path of the party's arguments in the kit."""
    roles = _PartyRoles(kit, what)
    for key, name in _own_role_names(party).items():
        roles.claim(f"{prefix}names.{key}", name)
    return roles


def _destination(kit: str, doc: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Where a channel or a path sink forwards: a context reference, or a
    bound role with the selector the new product binds it to. The bound
    role is not one the kit binds to the new party itself, and those two
    are not one name (`_PartyRoles`)."""
    role, selector = args["destination_role"], args.get("destination_selector")
    roles = _party_roles(kit, args)
    if role.startswith(CONTEXT_REF_PREFIX):
        if selector is not None:
            raise OperationError(
                "invalid_argument",
                f"{kit}: destination_role '{role}' is a context reference: it resolves from the "
                "intent and takes no destination_selector",
                details={"argument": "destination_selector"})
        return {}
    roles.claim("destination_role", role)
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


# ------------------------------------------------------ fitting existing routes


class _Choices:
    """The arguments the document gives no single answer for, collected so
    that one refusal names every one of them with its candidates (spec 97
    §Fitting kits to existing routes). A candidate is the value the argument
    takes: an intent id, or a role selector."""

    def __init__(self, kit: str) -> None:
        self.kit = kit
        self.missing: list[str] = []
        self.candidates: dict[str, list[Any]] = {}
        #: Further keys of the refusal's details.
        self.details: dict[str, Any] = {}
        self._texts: list[str] = []

    def ask(self, argument: str, candidates: list[Any], why: str) -> None:
        if argument in self.missing:
            return
        self.missing.append(argument)
        self.candidates[argument] = copy.deepcopy(candidates)
        listed = ", ".join(repr(c) for c in candidates) if candidates else "none"
        self._texts.append(f"{argument}: {why} (candidates: {listed})")

    def raise_if_any(self) -> None:
        if not self.missing:
            return
        raise OperationError(
            "missing_argument",
            f"{self.kit}: the document does not give one answer for {', '.join(self.missing)}; "
            "give the argument. " + "; ".join(self._texts),
            details={"missing": list(self.missing), "candidates": copy.deepcopy(self.candidates),
                     **copy.deepcopy(self.details)})


def _read(ctx: OpContext, kit: str, field: str, value: Any, where: str) -> Any:
    """Record a value the kit read from the document, and where."""
    ctx.note(
        "read_from_document",
        f"{kit}: {field} was not given; {value!r} is used: {where}",
        kit=kit, field=field, value=copy.deepcopy(value), source=where)
    return value


def _fit(ctx: OpContext, kit: str, argument: str, sources: dict[str, list[str]],
         choices: Optional[_Choices], what: str) -> Optional[str]:
    """One omitted intent id against its candidates. `sources` maps each
    candidate to where it was read. One candidate is used and noted. Several
    are a choice for the author when `choices` is given. None, or several
    without `choices`, gives None: the kit's own suggestion is used."""
    ids = list(sources)
    if len(ids) == 1:
        return _read(ctx, kit, argument, ids[0], "; ".join(dict.fromkeys(sources[ids[0]])))
    if ids and choices is not None:
        choices.ask(argument, ids, f"{what} is read under {len(ids)} ids")
    return None


def _source(sources: dict[str, list[str]], intent_id: str, where: str) -> None:
    found = sources.setdefault(intent_id, [])
    if where not in found:
        found.append(where)


def _posted_sources(world: routes.World, profile: Any, profile_id: Any, direction: str,
                    instrument: Optional[routes.Key] = None,
                    sources: Optional[dict[str, list[str]]] = None) -> dict[str, list[str]]:
    """The purchase ids, or the refund ids, of an issuer profile, each with
    where it was read: a posting of that direction runs on it, or the
    profile forwards it as an id one runs on (ADR-0012 decision 32)."""
    sources = {} if sources is None else sources
    whose = f"profile '{profile_id}'" + (f" of instrument '{instrument[1]}'" if instrument else "")
    for intent_id in world.posting_triggers(profile)[direction]:
        _source(sources, intent_id, f"{whose} posts a {direction} on it")
    for intent_id, forwarded in world.forwarded_as(profile, instrument)[direction].items():
        _source(sources, intent_id,
                f"{whose} forwards it as {', '.join(repr(i) for i in forwarded)}, which it posts a "
                f"{direction} on")
    return sources


def _posted_by_instruments(world: routes.World, direction: str,
                           instruments: list[routes.Key]) -> dict[str, list[str]]:
    """The ids the issuer profiles those instruments bind post a purchase or a
    refund on."""
    sources: dict[str, list[str]] = {}
    for instrument in instruments:
        _posted_sources(world, world.profile_of(instrument),
                        world.products[instrument].get("pipeline_profile_id"), direction,
                        instrument, sources)
    return sources


def _delivered_to_instruments(world: routes.World, kind: tuple[str, bool],
                              instruments: list[routes.Key]) -> dict[str, list[str]]:
    """The ids under which existing channels deliver a message of `kind` to
    one of `instruments`."""
    sources: dict[str, list[str]] = {}
    for channel in world.channels():
        for message in world.messages(channel):
            if message.kind != kind:
                continue
            for instrument in world.accepted_instruments(channel):
                if instrument not in instruments:
                    continue
                for intent_id in world.walk(channel, message.message_id, instrument=instrument).arriving_ids:
                    _source(sources, intent_id,
                            f"{message.message_id} from channel '{channel[1]}' reaches instrument "
                            f"'{instrument[1]}' under it")
    return sources


def _delivered_to_products(world: routes.World, kind: tuple[str, bool],
                           targets: list[routes.Key]) -> dict[str, list[str]]:
    """The ids under which existing channels forward a message of `kind` to
    one of the products `targets`, at any depth of the route."""
    sources: dict[str, list[str]] = {}
    for channel in world.channels():
        for message in world.messages(channel):
            if message.kind != kind:
                continue
            # A channel that accepts no instrument yet still forwards over its bound roles.
            for instrument in world.accepted_instruments(channel) or [None]:
                arrivals = world.walk(channel, message.message_id, instrument=instrument).arrivals
                for target in targets:
                    if target == channel:
                        continue
                    for intent_id in arrivals.get(target, []):
                        _source(sources, intent_id,
                                f"{message.message_id} from channel '{channel[1]}' reaches product "
                                f"'{target[1]}' under it")
    return sources


def _declared_and_posted(world: routes.World, direction: str, targets: list[routes.Key],
                         instruments: list[routes.Key], origin: routes.Key) -> dict[str, list[str]]:
    """The incoming ids the profiles of `targets` declare whose path ends at
    one of `instruments` under an id that instrument's profile posts on for
    `direction`. `origin` is the channel about to be created."""
    sources: dict[str, list[str]] = {}
    for target in targets:
        profile = world.profile_of(target) or {}
        for intent in d.rows(profile, "transaction_intents"):
            intent_id = intent.get("intent_id")
            if not isinstance(intent_id, str) or not intent_id:
                continue
            for instrument in instruments:
                walk = world.walk(target, intent_id, instrument=instrument, origin=origin, upstream=origin)
                if set(walk.arriving_ids) & set(world.posted_by(instrument)[direction]):
                    _source(sources, intent_id,
                            f"the profile of product '{target[1]}' declares it, and its path reaches "
                            f"instrument '{instrument[1]}' under an id that instrument's profile "
                            f"posts a {direction} on")
    return sources


def _clean_selector(selector: dict[str, Any]) -> dict[str, Any]:
    """A role selector with the keys it has and nothing else."""
    return {key: selector[key] for key in ("agent_id", "product_id", "local") if selector.get(key)}


# ---------------------------------------------- an omitted authorization id
#
# ADR-0012 decision 33. An authorization moves no money, so no posting gives
# its id away. Existing routes are asked first: the id they deliver for that
# authorization message. When they give no single answer the destination is
# asked: the incoming ids its profile declares and no channel yet delivers.
# An id a channel delivers for another message is that message's id, and an
# id this kit call forwards another of its messages under is taken: neither
# is a candidate. One candidate is used; several, or none while the
# destination declares incoming ids, are the author's to choose. Only a
# destination that declares no incoming id takes the kit's own suggestion,
# which the kit then declares there.

#: One destination of an authorization: the product (None when only the
#: profile is named), the profile id and the profile.
_Destination = tuple[Optional[routes.Key], str, dict[str, Any]]


def _destinations(world: routes.World, products: list[routes.Key]) -> list[_Destination]:
    """The profiles the products a message is forwarded to bind, each once."""
    found: list[_Destination] = []
    for key in products:
        profile_id = world.products.get(key, {}).get("pipeline_profile_id")
        profile = world.profiles.get(profile_id) if isinstance(profile_id, str) else None
        if profile is not None and all(profile_id != seen for _key, seen, _profile in found):
            found.append((key, profile_id, profile))
    return found


def _authorization_incoming_ids(world: routes.World, profile: dict[str, Any]) -> list[str]:
    """The incoming ids of a destination's profile an authorization may be
    forwarded under: the intent ids it declares, less the root and channel
    message ids (no profile relabels into one) and less the ids the profile
    posts a purchase or a refund on (an authorization that arrived under one
    would move money)."""
    posted = world.posted_ids(profile)
    moving = set(posted[routes.PURCHASE]) | set(posted[routes.REFUND])
    found: list[str] = []
    for intent in d.rows(profile, "transaction_intents"):
        intent_id = intent.get("intent_id")
        if (isinstance(intent_id, str) and intent_id and intent_id not in RESERVED_INTENT_IDS
                and intent_id not in moving and intent_id not in found):
            found.append(intent_id)
    return found


def _ids_in_use(world: routes.World, products: list[routes.Key], *, instruments: bool) -> set[str]:
    """The ids existing channels deliver to those products, under any of
    their messages: to instruments as the end of a route, to other products
    at any depth of one."""
    kinds = {message.kind for pattern in CHANNEL_MESSAGE_PATTERNS for message in routes.messages_of(pattern)}
    read = _delivered_to_instruments if instruments else _delivered_to_products
    return {intent_id for kind in kinds for intent_id in read(world, kind, products)}


def _named(destinations: list[_Destination]) -> str:
    return ", ".join(
        f"profile '{profile_id}'" + (f" of product '{key[1]}'" if key is not None else "")
        for key, profile_id, _profile in destinations)


def _fit_authorization(ctx: OpContext, kit: str, argument: str, message_id: str, *,
                       world: routes.World, delivered: dict[str, list[str]],
                       destinations: list[_Destination], in_use: set[str], taken: set[str],
                       choices: _Choices) -> tuple[Optional[str], bool]:
    """One omitted authorization id. `delivered` maps each id existing
    routes deliver for that authorization message to where it was read;
    `in_use` holds the ids existing channels deliver to the destination
    under any message; `taken` holds the ids this kit call forwards its
    other messages under.

    Returns `(id, declare)`: the id read, with where it was read noted; or
    `(None, False)` when the author is asked (`choices`); or `(None, True)`
    when the destination declares no incoming id, so that the kit's own
    suggestion is used and declared on the destination."""
    ids = list(delivered)
    if len(ids) == 1:
        return _read(ctx, kit, argument, ids[0], "; ".join(dict.fromkeys(delivered[ids[0]]))), False
    declared_by = [_authorization_incoming_ids(world, profile) for _key, _id, profile in destinations]
    declared = list(dict.fromkeys(i for own in declared_by for i in own))
    if not declared:
        return None, True
    candidates = [i for i in declared
                  if all(i in own for own in declared_by) and i not in delivered
                  and i not in in_use and i not in taken]
    where = _named(destinations)
    if len(candidates) == 1:
        return _read(
            ctx, kit, argument, candidates[0],
            f"{where} declares it as an incoming intent, no channel delivers a message under "
            f"it yet, and it is the one such id left for {message_id}"), False
    routes_say = (f"existing routes deliver {message_id} under {len(ids)} ids "
                  f"({', '.join(repr(i) for i in ids)})" if ids
                  else f"no existing route delivers {message_id} to the destination")
    choices.ask(
        argument, candidates or declared,
        f"{routes_say}, and {where} declares "
        + (f"{len(candidates)} incoming ids no channel delivers a message under yet" if candidates
           else "no incoming id that is still free for it; its incoming ids are listed"))
    choices.details.setdefault("destination_incoming_ids", {})[argument] = list(declared)
    return None, False


def _declare_on_destinations(ctx: OpContext, kit: str, argument: str, intent_id: str,
                             destinations: list[_Destination]) -> None:
    """Declare an authorization id the kit suggested as an incoming intent,
    with no onward route, of each destination profile."""
    for _key, profile_id, _profile in destinations:
        profile = d.find_profile(ctx.doc, profile_id)
        if profile is None or any(row.get("intent_id") == intent_id
                                  for row in d.rows(profile, "transaction_intents")):
            continue
        ctx.apply(*kp.terminal_intent(profile_id, intent_id))
        ctx.note(
            "intent_declared",
            f"{kit}: {argument} '{intent_id}' is the kit's suggestion, and profile '{profile_id}' "
            "of the destination declared no incoming id an authorization could be forwarded "
            "under: the id is declared there as an incoming intent with no onward route",
            kit=kit, field=argument, value=intent_id, pipeline_profile_id=profile_id)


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
        "cash_opening_amount": money_fact(described(
            NUMBER,
            "Money fact, required: the custodian's opening cash. It must cover the sum of the "
            "opening claim rows it will hold; 0 is a legal explicit value"), "Custodian cash"),
        "currency": _currency_param("Custodian cash"),
        "names": _names_param({
            **_SELF_NAMES,
            "cash_container_ref": new_id(
                "container", "Cash container of the profile; suggested 'cash_container'"),
            "deposits_container_ref": new_id(
                "container",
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
    _party_roles(kit, args)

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
        "settlement_opening_amount": money_fact(described(
            NUMBER,
            "Money fact, required: the opening amount of the rail's settlement container, which "
            "it pays from and receives in. A sink class may open below zero; 0 is a legal "
            "explicit value"), "Path-sink or rail vault"),
        "currency": _currency_param("Path-sink or rail vault"),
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
            "settlement_container_ref": new_id(
                "container", "The rail's container; suggested 'settlement_container'"),
            "demand_sequence_id": new_id(
                "demand_sequence", "Settlement-demand sequence; suggested 'funding_settlement_demands'"),
            "withdraw_payout_intent_id": new_id(
                "intent", "The intent the issuer forwards a Withdraw under; suggested "
                          f"'{_SUGGESTED_PAYOUT_INTENT}'. The issuer kit must use the same id"),
            "fee_sequence_id": new_id(
                "fee_sequence", "Fee sequence, written only with a fee; suggested 'rail_fees'"),
            "withdraw_fee_id": new_id(
                "fee", "Id of the withdraw fee; suggested 'fee_<product_id>_withdraw'"),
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
        "E_FEE_TRIGGER_UNKNOWN", "E_FUNDING_RAIL_UNBOUND", "E_NETTING_INVALID",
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
    _party_roles(kit, args)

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


def _given_instrument_roles(kit: str, doc: dict[str, Any], args: dict[str, Any],
                            bound: _PartyRoles) -> dict[str, dict[str, Any]]:
    """The `instrument_roles` the author gave, checked: a role name no other
    argument of the kit binds on the new instrument (`bound`), and a
    selector that selects an existing party, or the instrument the kit is
    about to create (a fee may name the instrument's own product through a
    role)."""
    given = args.get("instrument_roles") or {}
    out: dict[str, dict[str, Any]] = {}
    for role, selector in given.items():
        argument = f"instrument_roles.{role}"
        if (not isinstance(role, str) or not role.strip() or role.startswith(CONTEXT_REF_PREFIX)
                or routes.instrument_role_name(f"{CTX_INSTRUMENT}.{role}") is None):
            raise OperationError(
                "invalid_argument",
                f"{kit}: instrument_roles names role {role!r}; a role name is letters, digits "
                "and '_' and does not begin with 'ctx.'",
                details={"argument": "instrument_roles", "codes": ["E_PIPELINE_ROLE_NAME_RESERVED"]})
        bound.claim(argument, role)
        if not isinstance(selector, dict):
            raise OperationError(
                "invalid_argument",
                f"{kit}: {argument} must be a role selector: {{product_id}}, {{agent_id}} or "
                "{local: true}",
                details={"argument": argument})
        _only_keys(kit, selector, ("agent_id", "product_id", "local"), argument)
        key = routes.selector_key(selector)
        if key is None or (key[2] and (key[0] or key[1])):
            raise OperationError(
                "invalid_argument",
                f"{kit}: {argument} must select a product, a vendor or the local sink, and "
                "local goes with neither id",
                details={"argument": argument, "codes": ["E_PIPELINE_ROLE_SELECTOR_INVALID"]})
        product_id = selector.get("product_id")
        own = product_id == args["product_id"] and selector.get("agent_id") in (None, args["vendor_id"])
        if product_id and not own and d.find_product(doc, product_id, selector.get("agent_id")) is None:
            raise OperationError(
                "missing_companion",
                f"{kit}: {argument} names product '{product_id}', which is not in the document; "
                "create that party first (kit_path_sink for a scheme or a processor)",
                details={"companion": "kit_path_sink", "argument": argument, "kind": "product",
                         "id": product_id, "vendor_id": selector.get("agent_id"),
                         "codes": ["E_PIPELINE_CONTEXT_REF_UNRESOLVED"]})
        out[role] = _clean_selector(selector)
    return out


def _role_candidates(world: routes.World, role: str, channels: list[routes.Key],
                     new_instrument: routes.Key) -> list[dict[str, Any]]:
    """The distinct selectors the existing instruments those channels accept
    bind for a role. Two selectors that name the same product are one."""
    seen: set[Any] = set()
    found: list[dict[str, Any]] = []
    for channel in channels:
        for instrument in world.accepted_instruments(channel):
            if instrument == new_instrument:
                continue
            selector = routes.entity_roles_of(world.products[instrument]).get(role)
            key = routes.selector_key(selector)
            if key is None:
                continue
            identity = world.selector_target(selector)[1] or key
            if identity not in seen:
                seen.add(identity)
                found.append(_clean_selector(selector))
    return found


def _fit_issuer(ctx: OpContext, kit: str, args: dict[str, Any], *, vendor_id: str, product_id: str,
                balance_container_ref: str, bound: dict[str, dict[str, Any]],
                role_arguments: _PartyRoles,
                ) -> tuple[Optional[str], Optional[str], dict[str, dict[str, Any]]]:
    """Fit a new prepaid issuer to the routes of the document (spec 97
    §Fitting kits to existing routes).

    The routes are followed to the instrument the kit is about to create, with
    the roles it will bind. Returns the purchase id and the refund id read
    from the document (None: not read; the author's id or the kit's
    suggestion stands) and the roles to bind beyond `bound`: the author's
    `instrument_roles`, and each role a route reads through
    `ctx.instrument.<role>`, on a destination leg or in a fee or a
    settlement demand the message triggers on its way (ADR-0012 decision
    35), for which the instruments already there give one selector."""
    given_roles = _given_instrument_roles(kit, ctx.doc, args, role_arguments)
    world = routes.World(ctx.doc)
    roles = {**copy.deepcopy(bound), **copy.deepcopy(given_roles)}
    instrument = world.add_product(vendor_id, {
        "product_id": product_id, "product_class": _PREPAID_CLASS,
        "balance_container_ref": balance_container_ref,
        "pipeline_role_bindings": {"entity_roles": roles}})
    extra = dict(given_roles)
    if instrument is None:
        return None, None, extra  # the id is taken; creating the party refuses it by name
    channels = world.channels_accepting(_PREPAID_CLASS)
    choices = _Choices(kit)
    while True:
        walks = [(channel, message, world.walk(channel, message.message_id, instrument=instrument))
                 for channel in channels for message in world.messages(channel)]
        readers: dict[str, list[routes.Key]] = {}
        # What reads each role: a destination leg, a fee or a settlement demand.
        read_in: dict[str, list[str]] = {}
        for channel, _message, walk in walks:
            for role in walk.unbound_instrument_roles:
                if channel not in readers.setdefault(role, []):
                    readers[role].append(channel)
                for reader in walk.role_readers.get(role, []):
                    if reader not in read_in.setdefault(role, []):
                        read_in[role].append(reader)
        progressed = False
        for role in sorted(readers):
            argument = f"instrument_roles.{role}"
            if argument in choices.missing:
                continue
            read_by = ", ".join(f"'{channel[1]}'" for channel in readers[role])
            reads = (f"routes from channel(s) {read_by} read role '{role}' through "
                     f"{CTX_INSTRUMENT}.{role} ({'; '.join(read_in.get(role, []))})")
            candidates = _role_candidates(world, role, readers[role], instrument)
            if len(candidates) == 1:
                roles[role] = extra[role] = _read(
                    ctx, kit, argument, candidates[0],
                    f"{reads}, and the instruments those channels accept bind it to this one "
                    "selector")
                progressed = True
            else:
                choices.ask(
                    argument, candidates,
                    f"{reads}, and the instruments those channels accept bind it to "
                    f"{len(candidates)} selectors")
        if not progressed:
            break
    # The ids depend on the roles: a route is followed only once they are bound.
    choices.raise_if_any()

    found: dict[str, Optional[str]] = {routes.PURCHASE: None, routes.REFUND: None}
    for direction, argument in ((routes.PURCHASE, "spend_intent_id"), (routes.REFUND, "refund_intent_id")):
        if args.get(argument) is not None:
            continue
        sources: dict[str, list[str]] = {}
        for channel, message, walk in walks:
            if message.kind != (direction, True):
                continue
            for intent_id in walk.arriving_ids:
                _source(sources, intent_id,
                        f"{message.message_id} from channel '{channel[1]}' reaches the new "
                        "instrument under it")
        if not sources:
            sources = _posted_by_instruments(
                world, direction, [key for key in world.instruments() if key != instrument])
        found[direction] = _fit(ctx, kit, argument, sources, choices,
                                f"a money-moving {direction} at the new instrument")
    choices.raise_if_any()
    return found[routes.PURCHASE], found[routes.REFUND], extra


_READS_ROUTES = (
    "the id the routes of the document deliver to the new instrument, else the id the issuer "
    "profiles of the other instruments post on")
_INSTRUMENT_ROLES = from_document(mapping_of(
    role_selector("What the new instrument binds the role to"),
    "Optional: role name -> selector, the roles the new instrument binds beyond the kit's "
    "own. Existing routes may forward through ctx.instrument.<role> (a scheme, a "
    "processor), and a fee or a settlement demand on a route may name a party through "
    "ctx.instrument.<role>. A role a route reads and this map omits is read from the "
    "instruments already in the document when they bind it to one selector; when they "
    "give several, or none, the preview fails and names the role with the candidates. A "
    "role name another argument of the kit binds on the instrument is refused, and the "
    "refusal names both arguments",
    key=new_id("role", "A role name routes read through ctx.instrument.<role>; not one the kit "
                       "binds itself, and not beginning with 'ctx.'")),
    "the selector the instruments already in the document bind for each role a route reads "
    "through ctx.instrument.<role>, on a destination leg or in a fee or a settlement demand")


@operation(
    "kit_prepaid_issuer",
    group=_GROUP,
    kit=True,
    shape="Prepaid issuer",
    authors=(
        "Vendor, prepaid product, issuer profile (customer-funds ledger and container with "
        "{ctx.holder}, customer_funds_cash_container, settlement and fee claims, load and "
        "withdraw demands and postings, spend and refund postings, the purchase and refund "
        "intent ids those postings use, declared as incoming intents with no onward route, and "
        "a terminal Onboard intent), funding_rail_product, correspondent_product, the roles "
        "existing routes read through ctx.instrument.<role>, including roles a fee or "
        "settlement demand reads, opening customer-funds cash"),
    summary=(
        "Create a prepaid issuer: the vendor, its RetailPayment-Card-Prepaid product and its "
        "profile, bound to an existing funding rail and an existing correspondent custodian, "
        "with its customer-funds cash and its two claims at the correspondent. It posts "
        "purchases and refunds on the ids the routes of the document deliver, declares those "
        "ids on its own profile so that it loads before any channel forwards them, and binds "
        "the roles those routes read from the instrument."),
    params={
        **_PARTY_IDS,
        **_LABELS,
        "operational": _OPERATIONAL,
        "onboarding_friction": described(_FRICTION, "onboarding_friction {min, max}; none when omitted"),
        "transaction_friction": described(_FRICTION, "transaction_friction {min, max}; none when omitted"),
        # On offer: the products whose profile declares `Load`, which a
        # funding rail receives (ADR-0012 decision 38).
        "funding_rail_product": _product_ref(
            f"The existing rail product bound as {FUNDING_RAIL_ROLE} (kit_funding_rail): a "
            f"product whose profile declares the intent {kp.LOAD_ROOT}",
            "the funding rail", where={"declares_load": True}),
        "correspondent_product": money_fact(_product_ref(
            f"Money fact, required: the existing CustodianProduct bound as {CORRESPONDENT_ROLE}, "
            "which holds the issuer's settlement and fee claims and whose cash backs them "
            "(kit_custodian_bank)",
            "a CustodianProduct", classes=(CUSTODIAN_PRODUCT_CLASS,)),
            "Issuer settlement claim"),
        "customer_funds_cash_opening_amount": money_fact(described(
            NUMBER,
            f"Money fact, required: the opening of '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}', at least "
            "the sum of product_links[].opening_balance on links to the instrument; 0 is a legal "
            "explicit value"), "Issuer customer-funds cash"),
        "settlement_claim_opening_amount": money_fact(described(
            NUMBER,
            "Money fact, required: the opening of the settlement claim at the correspondent. It "
            "is the float the issuer pays settlement from and credits refunds from before the "
            "day's receipts arrive: behind a card scheme that settles net, it must cover what "
            "the refunds of a day exceed its purchases by; 0 is a legal explicit value"),
            "Issuer settlement claim"),
        "fee_claim_opening_amount": money_fact(described(
            NUMBER, "Money fact, required: the opening of the fee claim at the correspondent, "
                    "which pays the issuer's fees; 0 is a legal explicit value"),
            "Issuer fee claim"),
        "currency": _currency_param("Issuer customer-funds cash"),
        "top_up_backing_cash": _top_up_param(
            "Custodian cash",
            "when the correspondent's cash does not cover the two claim openings"),
        # On offer: the ids under which the routes of the draft hand a
        # money-moving purchase, or refund, to an instrument.
        "spend_intent_id": from_document(ref(
            "outgoing_intent",
            "The intent id the profile posts a purchase on: the id a money-moving purchase "
            "reaches the instrument under. Omitted: the id the routes of the document deliver "
            "to the new instrument, else the id the issuer profiles of the other instruments "
            "post on; several candidates fail the preview and are listed; none: suggested "
            f"'{_SUGGESTED_SPEND_INTENT}'",
            where={"delivers_purchase": True}), _READS_ROUTES),
        "refund_intent_id": from_document(ref(
            "outgoing_intent",
            "The intent id the profile posts a refund on. Omitted: read like spend_intent_id; "
            f"none: suggested '{_SUGGESTED_REFUND_INTENT}'",
            where={"delivers_refund": True}), _READS_ROUTES),
        "instrument_roles": _INSTRUMENT_ROLES,
        "names": _names_param({
            **_SELF_NAMES,
            "balance_container_ref": new_id(
                "container", "The {ctx.holder} container that is the instrument balance "
                             "(balance_container_ref); suggested 'balance_container'"),
            "settlement_claim_ref": new_id(
                "claim", "claim_ref of the settlement claim; suggested 'settlement_claim'"),
            "fee_claim_ref": new_id("claim", "claim_ref of the fee claim; suggested 'fee_claim'"),
            "demand_sequence_id": new_id(
                "demand_sequence", "Settlement-demand sequence; suggested 'funding_settlement_demands'"),
            "withdraw_payout_intent_id": from_document(new_id(
                "outgoing_intent",
                "The id a Withdraw is forwarded to the rail under. Read from the rail's profile "
                f"when it declares exactly one such intent; else suggested '{_SUGGESTED_PAYOUT_INTENT}'"),
                "the one intent the rail's profile declares beside Load and Load-Funding"),
        }),
    },
    required=_PARTY_REQUIRED + ("funding_rail_product",),
    companions=(
        "kit_funding_rail: funding_rail_product must exist",
        "kit_custodian_bank: correspondent_product must exist and be a CustodianProduct",
        "money facts: customer_funds_cash_opening_amount, settlement_claim_opening_amount, "
        "fee_claim_opening_amount, correspondent_product, and top_up_backing_cash when the "
        "correspondent's cash does not cover the two claims",
        "kit_channel / kit_four_party_card_path: the last hop delivers a purchase and a "
        "refund under spend_intent_id and refund_intent_id, which the profile declares as "
        "incoming intents with no onward route; a route that delivers another id is reported "
        "in the preview (route_mismatches)",
        "behind a scheme that settles net (kit_four_party_card_path): "
        "settlement_claim_opening_amount covers what the refunds of a day exceed its purchases by",
        "instrument_roles: one selector per role a route reads through ctx.instrument.<role>, "
        "on a destination leg or in a fee or a settlement demand, when the instruments already "
        "in the document do not give exactly one",
        "two role arguments that resolve to one role name (names.self_agent_role, "
        "names.self_product_role, funding_rail_product, correspondent_product, a key of "
        "instrument_roles) are refused, and the refusal names both",
        "kit_attach_instrument: the links whose opening balances the customer-funds cash covers",
        "add_fee may be triggered by Onboard; the profile declares the Onboard intent",
    ),
    codes=(
        "E_FUNDING_RAIL_UNBOUND", "E_CORRESPONDENT_UNBOUND", "E_CUSTODIAN_INVALID",
        "E_POP_SETTLEMENT_INVALID", "E_BALANCE_CONTAINER_INVALID", "E_HOLDER_CONTAINER_INVALID",
        "E_CUSTOMER_FUNDS_CASH_MISSING", "E_CUSTOMER_FUNDS_LEDGER_INVALID", "E_CLAIM_REF_INVALID",
        "E_CLAIM_CUSTODIAN_INVALID", "E_CLAIM_SOURCE_INVALID", "E_CREDITOR_RECEIPT_MISSING",
        "E_OPENING_CASH_SHORT", "E_CUSTODIAN_CASH_SHORT", "E_CLAIM_OPENING_CURRENCY_INVALID",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_FEE_TRIGGER_UNKNOWN", "W_BALANCE_NOT_FUNDED",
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

    balance_ref = names["balance_container_ref"]
    # The roles the kit binds on the new instrument, each by its argument:
    # its own two, the two the contract names, then the author's
    # `instrument_roles` (claimed where they are read).
    role_arguments = _party_roles(kit, args, what="the new instrument")
    role_arguments.claim("funding_rail_product", FUNDING_RAIL_ROLE)
    role_arguments.claim("correspondent_product", CORRESPONDENT_ROLE)
    own_roles = {
        **kp.self_roles(vendor_id, product_id, self_agent_role=names["self_agent_role"],
                        self_product_role=names["self_product_role"]),
        FUNDING_RAIL_ROLE: {"product_id": rail.get("product_id")},
        CORRESPONDENT_ROLE: {"product_id": custodian.get("product_id")},
    }
    read_spend, read_refund, instrument_roles = _fit_issuer(
        ctx, kit, args, vendor_id=vendor_id, product_id=product_id,
        balance_container_ref=balance_ref, bound=own_roles, role_arguments=role_arguments)
    # An id that is given is checked as given: an empty one is refused below,
    # not replaced by a read id or by the suggestion.
    if args.get("spend_intent_id") is not None:
        spend_id = args["spend_intent_id"]
    else:
        spend_id = read_spend or _suggest(
            ctx, kit, "spend_intent_id", _SUGGESTED_SPEND_INTENT,
            "no route and no issuer profile of the document gives one; the last hop of the "
            "spend route must deliver a money-moving purchase under it")
    if args.get("refund_intent_id") is not None:
        refund_id = args["refund_intent_id"]
    else:
        refund_id = read_refund or _suggest(
            ctx, kit, "refund_intent_id", _SUGGESTED_REFUND_INTENT,
            "no route and no issuer profile of the document gives one; the last hop of the "
            "spend route must deliver a money-moving refund under it")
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
            payout = _read(
                ctx, kit, "names.withdraw_payout_intent_id", declared[0],
                f"the profile of rail product '{rail.get('product_id')}' declares it, and no "
                f"other intent beside {kp.LOAD_ROOT} and {LOAD_FUNDING_INTENT_ID}")
        else:
            payout = names["withdraw_payout_intent_id"]
    _check_intent_id(kit, "names.withdraw_payout_intent_id", payout)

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
                **copy.deepcopy(instrument_roles),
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
    "description": "One incoming intent and the id it is forwarded under",
    "properties": {
        "intent_id": new_id("intent", "The incoming intent id, matched exactly"),
        "outgoing_intent_id": new_id(
            "outgoing_intent", "The id the destination receives; never a channel message id or a root id"),
    },
    "required": ["intent_id", "outgoing_intent_id"],
    "additionalProperties": False,
}
_DESTINATION_ROLE_HELP = (
    "a context reference (ctx.instrument, ctx.instrument.<role>), or a role name the new "
    "product binds with destination_selector")
_WITH_A_FEE = "with a fee"
_PATH_SINK_PARAMS = {
    **_PARTY_IDS,
    **_LABELS,
    "operational": _OPERATIONAL,
    "fee": described(
        _FEE_PARAM,
        "Optional fee the sink charges, with its receipt (a container and a fee payment policy). "
        "It needs a price and payer_role. trigger_ids: suggested every incoming intent id of forwards"),
    # A path sink has a container only for the fee it receives.
    "receipt_opening_amount": when(required_when(money_fact(described(
        NUMBER,
        "Money fact, required with a fee: the opening amount of the container the sink receives "
        "its fees in; 0 is a legal explicit value"),
        "Path-sink or rail vault", condition=_WITH_A_FEE), fee=GIVEN), fee=GIVEN),
    "currency": when(_currency_param(
        "Path-sink or rail vault", f"{_WITH_A_FEE}, {_NO_DEFAULT_CURRENCY}"), fee=GIVEN),
    "names": _names_param({
        **_SELF_NAMES,
        "receipt_container_ref": new_id(
            "container", "The container the fee is received in, written only with a fee; suggested "
                         "'settlement_container'"),
        "fee_sequence_id": new_id(
            "fee_sequence", "Fee sequence, written only with a fee; suggested 'sink_fees'"),
        "fee_id": new_id("fee", "Id of the fee; suggested 'fee_<product_id>'"),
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
        "forwards each named incoming intent to one destination role under a named outgoing "
        "id. It authors no settlement; kit_four_party_card_path settles at its scheme."),
    params={
        **_PATH_SINK_PARAMS,
        "forwards": array_of(
            _FORWARD, "The incoming intents and the id each is forwarded under (at least one)"),
        "destination_role": _destination_role(
            f"Where every intent is forwarded: {_DESTINATION_ROLE_HELP}"),
        "destination_selector": _DESTINATION_SELECTOR,
    },
    required=_PARTY_REQUIRED + ("forwards", "destination_role"),
    choices=(_DESTINATION_CHOICE,),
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
    "description": "One need the channel serves: geography, category and presence",
    "properties": {
        "geography": enum(NEED_GEOGRAPHIES, "Where the need is spent"),
        "category": described(STRING, "The need category (free text)"),
        "presence": enum(NEED_PRESENCES, "How the need is spent"),
    },
    "required": ["geography", "category", "presence"],
    "additionalProperties": False,
}
# One `coding_table` entry (spec 40 §Stage 5), in the shape `create_product`
# takes it: the kit hands the table on as given.
_CODING_ENTRY = {
    "type": "object",
    "description": "What the channel writes on a spend of that category",
    "properties": {
        "mcc": text("Merchant category code: four digits"),
        "threeds_rate": described(NUMBER, "3DS rate in [0, 1]"),
    },
    "required": ["mcc", "threeds_rate"],
    "additionalProperties": False,
}
_CODING_TABLE = mapping_of(
    _CODING_ENTRY,
    "coding_table: category -> {mcc (four digits), threeds_rate in [0, 1]}; needs a 'default' entry",
    key=described(STRING, "A need category the channel codes on its own"),
    fixed={"default": required_when(described(
        _CODING_ENTRY, "The entry of every category the table does not name"))},
)
_DUAL_ONLY = {"message_pattern": kp.DUAL_MESSAGE}
_CHANNEL_FIELDS = {
    "accepted_instrument_classes": array_of(
        enum(_PRODUCT_CLASSES, "A product class"), "Instrument classes the channel accepts (at least one)"),
    "message_pattern": enum(
        CHANNEL_MESSAGE_PATTERNS,
        "single_message: Spend / Return decide and move money in one message. dual_message: "
        "an authorization, then a clearing after capture_delay_days"),
    "capture_delay_days": when(required_when(
        described(INTEGER, "Integer >= 1; required for dual_message, not taken otherwise"),
        **_DUAL_ONLY), **_DUAL_ONLY),
    "capture_rate": when(
        described(NUMBER, "In [0, 1]; dual_message only; loader default 1"), **_DUAL_ONLY),
    "served_needs": array_of(_SERVED_NEED, "The needs the channel serves (may be empty)"),
    "coding_table": _CODING_TABLE,
}
_CHANNEL_REQUIRED = ("accepted_instrument_classes", "message_pattern", "served_needs", "coding_table")
_CHANNEL_PARAMS = {
    **_PARTY_IDS,
    **_LABELS,
    "operational": _OPERATIONAL,
    **_CHANNEL_FIELDS,
    "names": _names_param(_SELF_NAMES),
}


def _per_message(description: str, pattern_argument: str, field: Any) -> dict[str, Any]:
    """A group with one field per channel message id. `field(message)` is the
    schema of one; it is shown while `pattern_argument` holds the pattern
    that has the message."""
    properties: dict[str, Any] = {}
    for pattern in CHANNEL_MESSAGE_PATTERNS:
        for message in routes.messages_of(pattern):
            properties[message.message_id] = when(field(message), **{pattern_argument: pattern})
    return {"type": "object", "description": description, "properties": properties,
            "additionalProperties": False}


def _message_words(message: routes.Message) -> str:
    return f"the {'money-moving ' if message.money_moving else ''}{message.direction}" + (
        "" if message.money_moving else " authorization")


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


def _forward_targets(world: routes.World, role: str, bound: dict[str, Any],
                     instruments: list[routes.Key]) -> list[routes.Key]:
    """The existing products a new channel forwards to: the product its bound
    role selects, or the products `ctx.instrument.<role>` resolves to for the
    instruments the channel accepts."""
    if role in bound:
        target = world.selector_target(bound[role])[1]
        return [target] if target is not None else []
    name = routes.instrument_role_name(role)
    targets: list[routes.Key] = []
    if name is not None:
        for instrument in instruments:
            target = world.selector_target(routes.entity_roles_of(world.products[instrument]).get(name))[1]
            if target is not None and target not in targets:
                targets.append(target)
    return targets


def _channel_forwards(ctx: OpContext, kit: str, args: dict[str, Any], bound: dict[str, Any],
                      channel: routes.Key,
                      ) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[_Destination]]:
    """The id each message of a new channel is forwarded under (spec 97
    §Fitting kits to existing routes). An id the author gives is used. An
    omitted one is read from the document: forwarding to `ctx.instrument`,
    from the issuer profiles of the instruments the channel accepts;
    forwarding to an existing product, from the ids existing channels send
    the same kind of message to that product under. An authorization id
    that existing routes give no single answer for is chosen from the
    destination's incoming ids (`_fit_authorization`).

    Returns the forwards; for each authorization id that is the kit's own
    suggestion, `(argument, id)`; and the destinations, on which the kit
    declares those ids (`_declare_on_destinations`)."""
    messages = routes.messages_of(args["message_pattern"])
    given = args.get("outgoing_intent_ids") or {}
    _only_keys(kit, given, [m.message_id for m in messages], "outgoing_intent_ids")
    world = routes.World(ctx.doc)
    accepted = world.instruments_of_classes(args["accepted_instrument_classes"])
    role = args["destination_role"]
    to_instrument = role == CTX_INSTRUMENT
    targets = [] if to_instrument else _forward_targets(world, role, bound, accepted)

    def argument_of(message: routes.Message) -> str:
        return f"outgoing_intent_ids.{message.message_id}"

    choices = _Choices(kit)
    suggested = _suggested_final_intents(_SUGGESTED_SPEND_INTENT, _SUGGESTED_REFUND_INTENT)
    outgoing: dict[str, str] = {
        m.message_id: given[m.message_id] for m in messages if given.get(m.message_id) is not None}
    # The ids that move money first: an authorization id is none of them.
    for message in messages:
        if message.message_id in outgoing or not message.money_moving:
            continue
        if to_instrument:
            sources = _posted_by_instruments(world, message.direction, accepted)
        else:
            sources = _delivered_to_products(world, message.kind, targets)
            if not sources:
                sources = _declared_and_posted(world, message.direction, targets, accepted, channel)
        found = _fit(ctx, kit, argument_of(message), sources, choices,
                     f"the id of a money-moving {message.direction} ({message.message_id})")
        if found is not None:
            outgoing[message.message_id] = found
        elif argument_of(message) not in choices.missing:
            outgoing[message.message_id] = _suggest(ctx, kit, argument_of(message),
                                                    suggested[message.message_id])
    destinations = _destinations(world, accepted if to_instrument else targets)
    in_use = _ids_in_use(world, accepted if to_instrument else targets, instruments=to_instrument)
    declare: list[tuple[str, str]] = []
    for message in messages:
        if message.message_id in outgoing or message.money_moving:
            continue
        delivered = (_delivered_to_instruments(world, message.kind, accepted) if to_instrument
                     else _delivered_to_products(world, message.kind, targets))
        found, suggest = _fit_authorization(
            ctx, kit, argument_of(message), message.message_id, world=world, delivered=delivered,
            destinations=destinations, in_use=in_use, taken=set(outgoing.values()), choices=choices)
        if found is not None:
            outgoing[message.message_id] = found
        elif suggest:
            outgoing[message.message_id] = _suggest(
                ctx, kit, argument_of(message), suggested[message.message_id],
                "no existing route gives one id and the destination declares no incoming id "
                "an authorization could be forwarded under")
            declare.append((argument_of(message), outgoing[message.message_id]))
    # Every message the author is asked about, in one refusal.
    choices.raise_if_any()

    forwards: list[tuple[str, str]] = []
    for message in messages:
        _check_intent_id(kit, argument_of(message), outgoing[message.message_id])
        forwards.append((message.message_id, outgoing[message.message_id]))
    if len({outgoing_id for _, outgoing_id in forwards}) != len(forwards):
        raise OperationError(
            "invalid_argument",
            f"{kit}: outgoing_intent_ids gives two messages the same outgoing id "
            f"({dict(forwards)}); each message is forwarded under its own id",
            details={"argument": "outgoing_intent_ids"})
    return forwards, declare, destinations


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
        "message of its pattern to one destination role, under the ids the instruments or the "
        "next party of the document already handle. An authorization id the document gives no "
        "single answer for is asked for; the kit's own suggestion is used only where the "
        "destination declares no incoming id, and is then declared on the destination's "
        "profile. It authors no settlement."),
    params={
        **_CHANNEL_PARAMS,
        "destination_role": _destination_role(
            "Where every message is forwarded: ctx.instrument (straight to the instrument), "
            "another context reference, or a role name bound with destination_selector (an acquirer)"),
        "destination_selector": _DESTINATION_SELECTOR,
        "outgoing_intent_ids": _per_message(
            "The id each message is forwarded under: message id -> outgoing id. The messages "
            "are Spend and Return for single_message; Spend-Authorization, Spend-Clearing, "
            "Return-Authorization and Return-Clearing for dual_message. An omitted id is "
            "read from the document. Forwarding to ctx.instrument: the ids the issuer "
            "profiles of the accepted instruments post on. Forwarding to an existing "
            "product (a bound role, or ctx.instrument.<role>): the ids existing channels "
            "send the same kind of message to that product under. Several candidates for a "
            "money-moving message fail the preview and are listed. None: suggested "
            f"'{_SUGGESTED_SPEND_INTENT}' / '{_SUGGESTED_REFUND_INTENT}'. An authorization id "
            "existing routes give no single answer for is chosen from the incoming ids the "
            "destination's profile declares and no channel delivers for that authorization "
            "yet: one is used; several, or none while the destination declares incoming ids, "
            "fail the preview and are listed. Only when the destination declares no such id "
            "is the suggestion used (those ids with '-Authorization'), and the kit declares "
            "it on the destination's profile",
            "message_pattern",
            lambda message: from_document(
                new_id("outgoing_intent",
                       f"The id {message.message_id} ({_message_words(message)}) is forwarded under"),
                "the id the destination already handles: the id the issuer profiles of the "
                "accepted instruments post on, or the id existing channels send the same kind of "
                "message to that product under; for an authorization, else the one incoming id "
                "the destination declares and no channel delivers for it yet")),
    },
    required=_PARTY_REQUIRED + _CHANNEL_REQUIRED + ("destination_role",),
    choices=(_DESTINATION_CHOICE,),
    companions=(
        "the destination handles each outgoing id: an issuer profile posts on the ids of the "
        "money-moving messages (kit_prepaid_issuer spend_intent_id / refund_intent_id); a "
        "route that delivers another id is reported in the preview (route_mismatches)",
        "an authorization id the destination must forward is one its profile declares "
        "(add_intent): the kit asks for it when the destination's incoming ids give no "
        "single answer, and declares its own suggestion only on a destination that declares "
        "no incoming id an authorization could use",
        "destination_role is not names.self_agent_role or names.self_product_role, and those "
        "two differ: two role arguments that resolve to one name are refused, naming both",
        "kit_attach_channel: the Pops that spend here",
        "settlement between issuer and scheme is authored by kit_four_party_card_path, not here",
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
    destination_role = args["destination_role"]
    bound = _destination(kit, doc, args)
    forwards, declare, destinations = _channel_forwards(ctx, kit, args, bound, (vendor_id, product_id))

    names = _Names(ctx, kit, args, _SELF_SUGGESTIONS)
    _ensure_pipeline(ctx)
    # ADR-0012 decision 33: an authorization id that is the kit's suggestion
    # is declared on the destination.
    for argument, intent_id in declare:
        _declare_on_destinations(ctx, kit, argument, intent_id, destinations)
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


_CHANNEL_PATTERN = "channel.message_pattern"
_READS_ISSUER_IDS = (
    "the id the named instrument_profile_id posts on, else the id the issuer profiles of the "
    "instruments the channel accepts post on")
_READS_DELIVERED_IDS = (
    "the id existing routes deliver to the instrument, else the one incoming id the "
    "instrument's profile declares and no channel delivers for that authorization yet")
_INSTRUMENT_INTENTS = {
    "type": "object",
    "description": (
        "The ids the instrument receives, as the processor relabels them: spend and refund are "
        "the money-moving ids an issuer profile posts on; the two authorization ids are used by "
        "a dual_message channel only. An omitted spend or refund id is read from "
        "instrument_profile_id when that is given, else from the issuer profiles of the "
        "instruments the channel accepts; several candidates fail the preview and are listed"),
    "properties": {
        # The ids an issuer profile posts on are the triggers of its purchase
        # postings and of its refund postings: each picker offers its own.
        "spend": from_document(ref(
            "posting_rule", "Money-moving purchase at the instrument; with no candidate, suggested "
                            f"'{_SUGGESTED_SPEND_INTENT}'",
            where={"posts": routes.PURCHASE}, profile="instrument_profile_id"), _READS_ISSUER_IDS),
        "refund": from_document(ref(
            "posting_rule", "Money-moving refund at the instrument; with no candidate, suggested "
                            f"'{_SUGGESTED_REFUND_INTENT}'",
            where={"posts": routes.REFUND}, profile="instrument_profile_id"), _READS_ISSUER_IDS),
        "spend_authorization": when(from_document(new_id(
            "outgoing_intent", "Purchase authorization. Omitted: the id existing routes deliver to "
                               "the instrument; else the one incoming id its profile declares "
                               "and no channel delivers for it yet (several, or none while it "
                               "declares such ids, fail the preview); else suggested "
                               "'<spend>-Authorization', declared on that profile"),
            _READS_DELIVERED_IDS), **{_CHANNEL_PATTERN: kp.DUAL_MESSAGE}),
        "refund_authorization": when(from_document(new_id(
            "outgoing_intent", "Refund authorization. Omitted: read like spend_authorization; "
                               "else suggested '<refund>-Authorization', declared on that "
                               "profile"),
            _READS_DELIVERED_IDS), **{_CHANNEL_PATTERN: kp.DUAL_MESSAGE}),
    },
    "additionalProperties": False,
}
# The roles of the path, as `names` takes them: the suggestion of each, and
# the party of the kit that binds it (the one upstream of the party it names).
_PATH_ROLE_SUGGESTIONS = {"acquirer_role": "acquirer", "scheme_role": "scheme", "processor_role": "processor"}
_PATH_ROLE_BOUND_BY = {"acquirer_role": "channel", "scheme_role": "acquirer", "processor_role": "scheme"}
_HOP_INTENTS = {
    "type": "object",
    "description": (
        "Intermediate intent ids: hop (acquirer | scheme | processor) -> {message id -> the id "
        "that hop receives}. Suggested '<Hop>-<the id at the instrument>'"),
    "properties": {
        hop: _per_message(
            f"The id the {hop} receives each message of the channel under",
            _CHANNEL_PATTERN,
            lambda message, hop=hop: new_id(
                "intent", f"The id the {hop} receives {message.message_id} "
                          f"({_message_words(message)}) under; suggested "
                          f"'{hop.capitalize()}-<the id at the instrument>'"))
        for hop in _HOPS},
    "additionalProperties": False,
}

# The dates the two settlement demands of the scheme share.
_SETTLEMENT_TERMS = (
    ("invoice_issue_date_policy", "invoice_issue_date_offset_days"),
    ("payment_due_date_policy", "payment_due_date_offset_days"),
)
_SETTLEMENT = {
    "type": "object",
    "description": (
        "Optional dates of the purchase and refund settlement demands the kit authors on the "
        "scheme's profile. Both demands share them, so that they net. Each policy is "
        "suggested same_day"),
    "properties": _policy_fields(_SETTLEMENT_TERMS, "settlement_demands[] of both demands"),
    "additionalProperties": False,
}
_SCHEME_NAMES = {
    **_SELF_NAMES,
    "settlement_container_ref": new_id(
        "container", "The scheme's one container: it receives purchase settlement and fees and "
                     "pays net refunds; suggested 'settlement_container'"),
    "demand_sequence_id": new_id(
        "demand_sequence", "Settlement-demand sequence; suggested 'card_settlement_demands'"),
    "purchase_demand_id": new_id(
        "demand", "Id of the purchase settlement demand; suggested 'sd_<product_id>_purchase'"),
    "refund_demand_id": new_id(
        "demand", "Id of the refund settlement demand; suggested 'sd_<product_id>_refund'"),
    "fee_sequence_id": new_id(
        "fee_sequence", "Fee sequence, written only with a fee; suggested 'sink_fees'"),
    "fee_id": new_id("fee", "Id of the fee; suggested 'fee_<product_id>'"),
}
# The scheme of the four-party kit: a path sink whose container settles
# purchases and refunds, so it always has one and its opening is always given.
_SCHEME_PARAMS = {
    **_PARTY_IDS,
    **_LABELS,
    "operational": _OPERATIONAL,
    "fee": described(
        _FEE_PARAM,
        "Optional fee the scheme charges, received in its settlement container. It needs a "
        "price and payer_role. trigger_ids: suggested the id the scheme receives the "
        "money-moving purchase under"),
    "settlement_opening_amount": money_fact(described(
        NUMBER,
        "Money fact, required: the opening amount of the scheme's settlement container, which "
        "receives purchase settlement and pays net refunds. It is a sink's container: it may "
        "open below zero, and paying a net refund may take it below zero; 0 is a legal "
        "explicit value"),
        "Scheme settlement container"),
    "currency": _currency_param("Scheme settlement container"),
    "names": _names_param(_SCHEME_NAMES),
}


def _instrument_intents(ctx: OpContext, kit: str, args: dict[str, Any],
                        ) -> tuple[dict[str, str], list[tuple[str, str]], list[_Destination]]:
    """The id of each channel message at the instrument (spec 97 §Fitting kits
    to existing routes). Given ids win. An omitted purchase or refund id is
    read from the named instrument profile, else from the issuer profiles of
    the instruments the new channel accepts; an omitted authorization id from
    the ids existing routes deliver to those instruments, else from the
    incoming ids their profiles declare (`_fit_authorization`).

    Returns the ids; for each authorization id that is the kit's own
    suggestion, `(argument, id)`; and the destinations, the issuer profiles
    on which the kit declares those ids."""
    doc = ctx.doc
    given = args.get("instrument_intents") or {}
    _only_keys(kit, given, _INSTRUMENT_INTENTS["properties"], "instrument_intents")
    world = routes.World(doc)
    instruments = world.instruments_of_classes(args["channel"]["accepted_instrument_classes"])
    profile_id = args.get("instrument_profile_id")
    named: Optional[dict[str, Any]] = None
    if profile_id is not None:
        named = d.find_profile(doc, profile_id)
        if named is None:
            raise OperationError(
                "missing_companion",
                f"{kit}: instrument_profile_id '{profile_id}' is not a profile of the document; "
                "create the issuer first with kit_prepaid_issuer, or give instrument_intents",
                details={"companion": "kit_prepaid_issuer", "argument": "instrument_profile_id",
                         "kind": "pipeline profile", "id": profile_id})
        instruments = [key for key in world.instruments()
                       if world.products[key].get("pipeline_profile_id") == profile_id]

    choices = _Choices(kit)
    money: dict[str, Optional[str]] = {}
    for key, direction in (("spend", routes.PURCHASE), ("refund", routes.REFUND)):
        argument = f"instrument_intents.{key}"
        if given.get(key) is not None:
            continue
        if named is not None:
            sources = _posted_sources(world, named, profile_id, direction)
            if not sources:
                # A named profile is asked for its ids: one that has none is
                # not replaced by a suggestion.
                choices.ask(
                    argument, [],
                    f"profile '{profile_id}' posts no {direction}: no posting of it "
                    f"{'debits' if direction == routes.PURCHASE else 'credits'} "
                    f"'{CUSTOMER_FUNDS_LEDGER_REF}' on an intent id")
        else:
            sources = _posted_by_instruments(world, direction, instruments)
        money[key] = _fit(ctx, kit, argument, sources, choices,
                          f"the id of a money-moving {direction} at the instrument")
    choices.raise_if_any()
    # An id that is given is checked as given: an empty one is refused below,
    # not replaced by a read id or by the suggestion.
    spend = given["spend"] if given.get("spend") is not None else (
        money["spend"] or _suggest(ctx, kit, "instrument_intents.spend", _SUGGESTED_SPEND_INTENT))
    refund = given["refund"] if given.get("refund") is not None else (
        money["refund"] or _suggest(ctx, kit, "instrument_intents.refund", _SUGGESTED_REFUND_INTENT))

    finals = _suggested_final_intents(spend, refund)
    spend_auth, refund_auth = kp.authorization_message_ids()
    dual = args["channel"]["message_pattern"] == kp.DUAL_MESSAGE
    authorizations = (("spend_authorization", spend_auth, routes.PURCHASE),
                      ("refund_authorization", refund_auth, routes.REFUND))
    for key, message, _direction in authorizations:
        if given.get(key) is None:
            continue
        if not dual:
            raise OperationError(
                "not_allowed",
                f"{kit}: instrument_intents.{key} belongs to a dual_message channel; this "
                "one is single_message and sends no authorization",
                details={"fields": [f"instrument_intents.{key}"]})
        finals[message] = given[key]
    # The destination of the last hop: the named issuer profile, else the
    # profiles of the instruments the new channel accepts.
    destinations = ([(None, profile_id, named)] if named is not None
                    else _destinations(world, instruments))
    declare: list[tuple[str, str]] = []
    in_use = _ids_in_use(world, instruments, instruments=True)
    taken = {spend, refund, *(given[key] for key, _m, _d in authorizations if given.get(key) is not None)}
    for key, message, direction in authorizations:
        argument = f"instrument_intents.{key}"
        if given.get(key) is not None or not dual:
            continue
        read, suggest = _fit_authorization(
            ctx, kit, argument, message, world=world,
            delivered=_delivered_to_instruments(world, (direction, False), instruments),
            destinations=destinations, in_use=in_use, taken=taken, choices=choices)
        if read is not None:
            finals[message] = read
        elif suggest:
            _suggest(ctx, kit, argument, finals[message],
                     "no existing route gives one id and the instrument's profile declares no "
                     "incoming id an authorization could be forwarded under")
            declare.append((argument, finals[message]))
        else:
            continue
        taken.add(finals[message])
    choices.raise_if_any()
    for message, value in finals.items():
        _check_intent_id(kit, f"instrument_intents ({message})", value)
    return finals, declare, destinations


def _settlement_terms(ctx: OpContext, kit: str, args: dict[str, Any]) -> dict[str, Any]:
    """The dates the two settlement demands share: the author's, else the
    suggestion `same_day`, noted."""
    given = args.get("settlement") or {}
    _only_keys(kit, given, _SETTLEMENT["properties"], "settlement")
    terms: dict[str, Any] = {}
    for policy_key, offset_key in _SETTLEMENT_TERMS:
        if given.get(policy_key) is not None:
            terms[policy_key] = given[policy_key]
        else:
            terms[policy_key] = _suggest(ctx, kit, f"settlement.{policy_key}", kp.SAME_DAY)
        if given.get(offset_key) is not None:
            terms[offset_key] = given[offset_key]
    return terms


def _scheme_settlement(ctx: OpContext, kit: str, args: dict[str, Any], *, purchase_trigger_id: str,
                       refund_trigger_id: str, fee: Optional[dict[str, Any]], opening: float,
                       currency: Optional[str]) -> None:
    """Author purchase and refund settlement on the scheme's profile and name
    the money it moves (spec 97 §Settlement in the four-party kit, §Money
    facts: Scheme settlement container, Purchase settlement, Refund
    settlement). The scheme's product and profile exist already."""
    scheme = args["scheme"]
    vendor_id, product_id, profile_id = scheme["vendor_id"], scheme["product_id"], scheme["pipeline_profile_id"]
    names = _Names(ctx, kit, scheme, {
        **_SELF_SUGGESTIONS,
        "settlement_container_ref": "settlement_container",
        "demand_sequence_id": "card_settlement_demands",
        "purchase_demand_id": f"sd_{product_id}_purchase",
        "refund_demand_id": f"sd_{product_id}_refund",
        "fee_sequence_id": "sink_fees",
        "fee_id": f"fee_{product_id}",
    }, where="scheme.names")
    # The path sink bound the scheme's own two roles and noted them.
    self_agent_role = names.given("self_agent_role") or _SELF_AGENT_ROLE
    self_product_role = names.given("self_product_role") or _SELF_PRODUCT_ROLE
    container = names["settlement_container_ref"]
    purchase_id, refund_id = names["purchase_demand_id"], names["refund_demand_id"]
    if purchase_id == refund_id:
        raise OperationError(
            "invalid_argument",
            f"{kit}: scheme.names.purchase_demand_id and scheme.names.refund_demand_id are both "
            f"'{purchase_id}'; the two demands are two contracts",
            details={"argument": "scheme.names.refund_demand_id"})
    terms = _settlement_terms(ctx, kit, args)

    _apply(ctx, kp.scheme_settlement(
        profile_id, self_product_role=self_product_role, container_ref=container,
        demand_sequence_id=names["demand_sequence_id"], purchase_demand_id=purchase_id,
        refund_demand_id=refund_id, purchase_trigger_id=purchase_trigger_id,
        refund_trigger_id=refund_trigger_id, terms=terms))
    if fee is not None:
        ctx.apply("add_fee_sequence", {"pipeline_profile_id": profile_id,
                                       "sequence_id": names["fee_sequence_id"]})
        trigger_ids = fee["trigger_ids"]
        if trigger_ids is None:
            trigger_ids = _suggest(ctx, kit, "scheme.fee.trigger_ids", [purchase_trigger_id],
                                   "the id this hop receives the money-moving purchase under")
        _author_fee(ctx, kit, "scheme.fee", fee, profile_id=profile_id,
                    sequence_id=names["fee_sequence_id"], fee_id=names["fee_id"],
                    trigger_ids=trigger_ids, vendor_id=vendor_id, product_id=product_id,
                    self_agent_role=self_agent_role, self_product_role=self_product_role,
                    receipt_container_ref=container)

    def scheme_text(ids: FinalIds) -> str:
        final_vendor_id, final_product_id = ids.product(product_id, vendor_id)
        return f"scheme product '{final_product_id}' of vendor '{final_vendor_id}'"

    def container_fact(ids: FinalIds) -> dict[str, Any]:
        final_vendor_id, final_product_id = ids.product(product_id, vendor_id)
        final_profile_id = ids.of("profile", profile_id)
        final_container = _final_container(ids, container, profile_id)
        return dict(
            amount="Scheme settlement container",
            profile_and_field=(
                f"profile '{final_profile_id}' container '{final_container}'; product "
                f"'{final_product_id}' pipeline_role_bindings.value_container_balances"
                f"[container_ref={final_container}].opening_amount"),
            holder=scheme_text(ids),
            opening_amount={"amount": opening, "currency": currency,
                            "given_as": "scheme.settlement_opening_amount"},
            payment_source=(f"that container, through the {kp.DEMAND_CATEGORY} payment policy of "
                            f"profile '{final_profile_id}'"),
            runtime_resolution=(
                "receives purchase settlement and pays net refunds; the fee payment policy "
                "sourced from the same container receives a scheme fee and any penalty fee; "
                "E_CREDITOR_RECEIPT_MISSING is met by the policies"),
            operation=kit, kit=kit, pipeline_profile_id=final_profile_id,
            product_id=final_product_id, vendor_id=final_vendor_id, container_ref=final_container)

    # The primitive names the opening it writes, once. On its own it would
    # name a sink's container as a vault; this one is the scheme's settlement
    # container, so the kit says which row of spec 97 §Money facts it is.
    ctx.apply("set_container_opening", {
        "product_id": product_id, "vendor_id": vendor_id, "container_ref": container,
        "opening_amount": opening, "currency": currency}, money_fact=container_fact)
    whole = "amount_percentage 1.0, netting true"
    _demand_fact(
        ctx, kit, amount="Purchase settlement", profile_id=profile_id, demand_id=purchase_id,
        terms=whole,
        texts=lambda ids: dict(
            holder=(f"creditor: {scheme_text(ids)}; debtor '{CTX_INSTRUMENT}': the instrument of "
                    "the purchase"),
            payment_source=("the issuer's settlement claim at its correspondent, filled by the "
                            "issuer's transfer on the same purchase"),
            runtime_resolution=(
                "nothing opens at authoring: the amount is each cleared or single-message "
                f"purchase, accrued when the scheme receives '{purchase_trigger_id}'; netted with "
                "refunds of the same grouping; paid into container "
                f"'{_final_container(ids, container, profile_id)}' (ADR-0005 decision 45, ADR-0008)")))
    _demand_fact(
        ctx, kit, amount="Refund settlement", profile_id=profile_id, demand_id=refund_id,
        terms=whole,
        texts=lambda ids: dict(
            holder=(f"creditor '{CTX_INSTRUMENT}': the instrument of the refund; debtor: "
                    f"{scheme_text(ids)}"),
            payment_source=(f"the scheme's container "
                            f"'{_final_container(ids, container, profile_id)}'"),
            runtime_resolution=(
                "nothing opens at authoring: the amount is each refund, accrued when the scheme "
                f"receives '{refund_trigger_id}'; netted against purchases. The issuer's refund "
                "transfer credits the balance from the issuer's settlement claim in the tick of "
                "the refund; the scheme's net refund payment reaches that claim later, in the "
                "settlement pass of the tick. So the issuer's settlement claim needs an opening "
                "float for a day on which refunds exceed purchases, of the amount by which they "
                "do: without it the refund transfer fails for lack of funds and the balance is "
                "not credited")))


@operation(
    "kit_four_party_card_path",
    group=_GROUP,
    kit=True,
    shape="Four-party card path",
    authors=(
        "Channel, acquirer, scheme, and processor kits, wired so a card Spend reaches "
        "ctx.instrument, with purchase and refund settlement on the scheme (two netted "
        "settlement demands for the full amount, one settlement container with its "
        "settlement_demand and fee payment policies)"),
    summary=(
        "Create a channel, an acquirer, a scheme and a processor, wired channel -> acquirer -> "
        "scheme -> processor -> ctx.instrument, so that every message of the channel reaches "
        "the instrument under the ids its issuer profile posts on, and settle purchases and "
        "refunds between the instrument and the scheme. An authorization id the kit suggests "
        "itself is declared on the issuer profile it is delivered to."),
    params={
        "channel": _nested(
            _CHANNEL_PARAMS, _PARTY_REQUIRED + _CHANNEL_REQUIRED,
            "The channel: the arguments of kit_channel without its destination and outgoing ids"),
        **{hop: _nested(
            _SCHEME_PARAMS if hop == "scheme" else _PATH_SINK_PARAMS, _PARTY_REQUIRED,
            (f"The {hop}: its ids, an optional fee, and settlement_opening_amount, the required "
             "opening of the container that receives purchase settlement and pays net refunds. "
             "fee.trigger_ids: suggested the id this hop receives the money-moving purchase under"
             if hop == "scheme" else
             f"The {hop}: the arguments of kit_path_sink without forwards and its destination. "
             "fee.trigger_ids: suggested the id this hop receives the money-moving purchase under"))
           for hop in _HOPS},
        # On offer: the profiles that post on `customer_funds` (ADR-0012
        # decision 38).
        "instrument_profile_id": ref(
            "profile",
            "Optional: an issuer profile of the document, one that posts on "
            f"{CUSTOMER_FUNDS_LEDGER_REF}. The purchase and refund ids it posts "
            "on are read from it, so the processor relabels into them; a profile that posts "
            "none fails the preview. Omitted: the ids are read from the issuer profiles of the "
            "instruments the channel accepts, and several candidates fail the preview",
            where={"posts_customer_funds": True}),
        "instrument_intents": _INSTRUMENT_INTENTS,
        "hop_intent_ids": _HOP_INTENTS,
        "settlement": _SETTLEMENT,
        "names": _names_param({
            "acquirer_role": new_id("role", "Role the channel binds to the acquirer; suggested 'acquirer'"),
            "scheme_role": new_id("role", "Role the acquirer binds to the scheme; suggested 'scheme'"),
            "processor_role": new_id("role", "Role the scheme binds to the processor; suggested 'processor'"),
        }),
    },
    required=("channel",) + _HOPS,
    companions=(
        "kit_prepaid_issuer: the issuer whose profile posts on the ids the processor relabels "
        "into; its settlement claim pays purchase settlement and receives a net refund",
        "the issuer's settlement_claim_opening_amount: a float that covers what the refunds of "
        "a day exceed its purchases by; the issuer credits a refund from the claim in the tick, "
        "and the scheme's net refund payment arrives in the settlement pass",
        "money fact, always: scheme.settlement_opening_amount (0 is allowed)",
        "money facts, per hop with a fee: its price and fee.payer_role; for the acquirer and "
        "the processor also receipt_opening_amount",
        "kit_attach_channel: the Pops that spend at the channel",
        "the roles of one party differ: names.acquirer_role and the channel's own two, "
        "names.scheme_role and the acquirer's, names.processor_role and the scheme's; two "
        "that resolve to one name are refused, naming both arguments",
    ),
    codes=(
        "E_CHANNEL_ACCEPTANCE_INVALID", "E_CHANNEL_MESSAGE_PATTERN_INVALID",
        "E_CHANNEL_CAPTURE_PARAM_INVALID", "E_CHANNEL_NEEDS_INVALID",
        "E_PIPELINE_INTENT_ID_RESERVED", "E_PIPELINE_ROLE_UNRESOLVED",
        "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_PIPELINE_ROUTE_CYCLE",
        "E_CREDITOR_RECEIPT_MISSING", "E_INVOICE_PARTY_PRODUCT_MISSING",
        "W_SPEND_ROUTE_MISSES_INSTRUMENT", "W_CLEARING_ROUTE_MISSES_INSTRUMENT",
    ),
)
def kit_four_party_card_path(ctx: OpContext, args: dict[str, Any]) -> None:
    kit, doc = "kit_four_party_card_path", ctx.doc
    channel = args["channel"]
    _only_keys(kit, channel, _CHANNEL_PARAMS, "channel")
    for hop in _HOPS:
        _only_keys(kit, args[hop], _SCHEME_PARAMS if hop == "scheme" else _PATH_SINK_NESTED, hop)

    # Every missing money fact of the three sinks, named at once and before
    # anything is applied. The scheme's container opening is always one.
    missing = _Missing(kit)
    scheme_fee: Optional[dict[str, Any]] = None
    scheme_opening, scheme_currency = 0.0, None
    for hop in _HOPS:
        if hop != "scheme":
            _path_sink_missing(kit, doc, args[hop], missing, prefix=f"{hop}.")
            continue
        scheme_fee = _fee_plan(kit, doc, args[hop].get("fee"), "scheme.fee", missing)
        scheme_opening = _opening(
            args[hop], "settlement_opening_amount", missing,
            "the opening amount of the scheme's settlement container, which receives purchase "
            "settlement and pays net refunds; 0 is a legal explicit value", "scheme.")
        scheme_currency = _currency(doc, args[hop], missing,
                                    "the scheme's settlement container opening", "scheme.")
    missing.raise_if_any()
    _check_capture(kit, channel, "channel.")

    messages = kp.channel_message_ids(channel["message_pattern"])
    finals, declare, destinations = _instrument_intents(ctx, kit, args)
    purchase_message, refund_message = kp.money_moving_message_ids(channel["message_pattern"])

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

    names = _Names(ctx, kit, args, _PATH_ROLE_SUGGESTIONS)
    # Each role of the path is bound by the party upstream of the one it
    # names, beside that party's own two roles. Checked here, where the
    # arguments are known by their names in this kit: the nested kit would
    # name its own `destination_role` and `names`.
    for party in ("channel", *_HOPS):
        party_roles = _party_roles(kit, args[party], f"{party}.", f"the new {party}")
        for key, upstream in _PATH_ROLE_BOUND_BY.items():
            if upstream == party:
                party_roles.claim(f"names.{key}", names.given(key) or _PATH_ROLE_SUGGESTIONS[key])

    def sink(hop: str, outgoing: dict[str, str], destination_role: str,
             downstream: Optional[str]) -> None:
        sink_args = copy.deepcopy(args[hop])
        if hop == "scheme":
            # The path sink creates the party and its forwards; the container,
            # the fee and the settlement are authored after it.
            for key in ("fee", "settlement_opening_amount", "currency"):
                sink_args.pop(key, None)
            own = {key: value for key, value in (sink_args.pop("names", None) or {}).items()
                   if key in _SELF_NAMES}
            if own:
                sink_args["names"] = own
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

    # ADR-0012 decision 33: an authorization id that is the kit's suggestion
    # is declared on the issuer profile the processor delivers it to.
    for argument, intent_id in declare:
        _declare_on_destinations(ctx, kit, argument, intent_id, destinations)
    # Downstream first, so that each bound destination exists when it is named.
    sink("processor", finals, CTX_INSTRUMENT, None)
    sink("scheme", hop_ids["processor"], names["processor_role"], "processor")
    _scheme_settlement(
        ctx, kit, args, purchase_trigger_id=hop_ids["scheme"][purchase_message],
        refund_trigger_id=hop_ids["scheme"][refund_message], fee=scheme_fee,
        opening=scheme_opening, currency=scheme_currency)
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
        "pop_id": ref("pop", "The existing Pop to bank"),
        "custodian_product": money_fact(_product_ref(
            "Money fact, required: the existing CustodianProduct that holds the Pop's claim "
            "(kit_custodian_bank)",
            "a CustodianProduct", classes=(CUSTODIAN_PRODUCT_CLASS,)), "Pop bank claim"),
        "cash_share": money_fact(described(
            NUMBER,
            "Money fact, required: own_funds.cash_share in [0, 1], the share of the opening "
            "amount and of income held as cash; the rest is the claim"), "Pop cash"),
        "claim_ref": from_document(new_id(
            "claim", f"own_funds.claim_ref; the Pop's current one, else the loader default "
                     f"'{DEFAULT_POP_CLAIM_REF}'"),
            "the Pop's own_funds.claim_ref"),
        "opening_amount": money_fact(from_document(described(
            MONEY, "own_funds.opening_amount per unit of pop_count; kept when omitted"),
            "the Pop's own_funds.opening_amount"),
            "Pop cash", condition="when the Pop has no own_funds.opening_amount"),
        "daily_income": money_fact(from_document(described(
            MONEY, "own_funds.daily_income per unit per tick; kept when omitted"),
            "the Pop's own_funds.daily_income"),
            "Pop cash", condition="when the Pop has no own_funds.daily_income"),
        "top_up_backing_cash": _top_up_param(
            "Custodian cash", "when the custodian's cash does not cover the Pop's claim"),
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
        "pop_id": _POP_ID,
        **_linked_product("the existing instrument", INSTRUMENT_PRODUCT_CLASSES),
        "load_target_amount": money_fact(described(
            MONEY, "Money fact, required: target balance per onboarded unit; it drives each "
                   "Load. 0 is a legal explicit value (the Pop never loads)"), "Load"),
        "opening_balance": money_fact(described(
            MONEY, "Money fact, required: the Pop's already settled balance at the instrument "
                   "at world start, covered by the issuer's customer-funds cash; 0 is a legal "
                   "explicit value"), "Instrument opening balance"),
        "loads_per_month": described(NUMBER, "Times per 30 ticks the active mass loads; suggested 1"),
        "withdraws_per_month": described(NUMBER, "Times per 30 ticks the active mass withdraws; suggested 0"),
        "daily_attrition": described(NUMBER, "Share of active mass that becomes dormant each tick; suggested 0"),
        "known": described(BOOLEAN, "product_links[].known; true when omitted"),
        "onboarded_count": described(INTEGER, "Whole persons already onboarded; 0 when omitted"),
        "currency": money_fact(from_document(described(
            STRING, "Currency of a new customer-funds cash row when top_up_backing_cash writes "
                    "one; the row's own currency, else money.default_currency when omitted"),
            "the currency of the issuer's customer-funds cash row, else money.default_currency"),
            "Issuer customer-funds cash",
            condition="when top_up_backing_cash writes a new cash row and the document has no "
                      "money.default_currency"),
        "top_up_backing_cash": _top_up_param(
            "Issuer customer-funds cash",
            "when the issuer's customer-funds cash does not cover the opening balance"),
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
        "pop_id": _POP_ID,
        **_linked_product("the existing SinkChannelProduct", (_CHANNEL_CLASS,)),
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
