"""Pop operations (spec 97 §Pops).

`create_pop`, `update_pop`, `clone_pop`, `set_own_funds`,
`bind_pop_custodian`, `unbind_pop_custodian`, `create_spending_need`,
`update_spending_need`, `delete_spending_need`, `create_product_link`,
`update_product_link`, `delete_product_link`, `create_channel_link`,
`update_channel_link`, `delete_channel_link`.

Each writes fields chapter 40 defines on `world.pops[]`. A value the loader
would reject is still written (a draft may be invalid). An operation refuses
only what spec 97 says it refuses: an id that is missing or taken, a link
target that is missing or of the wrong class, and three companions that must
hold once the whole batch has been applied:

- the shares of one Pop's `spending_needs` sum to 1,
- one Pop's `channel_links[].spend_share` sum to at most 1,
- a banked Pop's opening claim is the custodian's row for `(pop_id,
  claim_ref)`: `(1 - cash_share) x opening_amount x pop_count` when
  `cash_share` is below 1, and no row at all when it is 1.

An operation that writes an amount names it in the preview (spec 97 §Money
facts the editor must be able to name): the Pop's cash, the Pop's bank claim,
the instrument opening balance of a link, and the Load a link's target drives.
The Load is named from the document the batch leaves: the profile of the
funding rail the instrument binds and the debtor role its load demand authors,
or what is missing for a Load to settle. It follows the link the operation
wrote, so a Pop or an instrument renamed later in the batch is named by its
new id; when a later operation removes the link, the Load is still named, as
the operation wrote it. The Pop's bank claim is named once per
batch: when the batch writes the Pop's row with `set_deposit_opening`, that
operation names it.

An id an operation writes (a new `pop_id`, the category of a new need, the
target of a new link, a custodian) is never empty or whitespace only.

The retired `daily_load`, `daily_withdraw` and `daily_transact_count` are not
arguments of any operation here.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from engine.config.models import (
    CTX_POP_PLACEHOLDER,
    CUSTODIAN_PRODUCT_CLASS,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    DEFAULT_POP_CLAIM_REF,
    FUNDING_RAIL_ROLE,
    INSTRUMENT_PRODUCT_CLASSES,
    LOAD_PAYER_ROLE,
    NEED_GEOGRAPHIES,
    NEED_PRESENCES,
    POP_CASH_CONTAINER_REF,
    SD_LOAD_POP_TO_RAIL,
)
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    BOOLEAN, GIVEN, INTEGER, MONEY, NUMBER, STRING, FinalIds, OpContext, array_of, described, enum,
    new_id, operation, ref, required_when,
)

#: The class a channel link must point at (spec 50 `E_CHANNEL_LINK_CLASS_INVALID`).
_CHANNEL_CLASS = "SinkChannelProduct"

# Tolerances of the loader for the two share sums (spec 50
# `E_SPENDING_NEEDS_INVALID`, `E_CHANNEL_SHARE_INVALID`), so the editor never
# refuses a batch the loader would accept.
_NEED_SUM_TOLERANCE = 1e-6
_CHANNEL_SUM_TOLERANCE = 1e-9


# --------------------------------------------------------------------- schemas

_POP_ID = ref("pop", "world.pops[].pop_id of the Pop to change")

_CUSTODIAN_REF = {
    "type": "object",
    "properties": {
        "vendor_id": ref(
            "vendor", "vendor that owns the custodian product (optional: narrows product_id)",
            of="product_id"),
        "product_id": ref(
            "product", "product_id of a CustodianProduct",
            classes=(CUSTODIAN_PRODUCT_CLASS,), vendor="vendor_id"),
    },
    "required": ["product_id"],
    "additionalProperties": False,
    "description": "own_funds.custodian_product: the CustodianProduct that holds the Pop's claim",
}
_CASH_SHARE = described(
    NUMBER,
    "own_funds.cash_share in [0, 1]: the share of the opening amount and of income held as cash. "
    "Required with a custodian; 1 when no custodian is bound")
_CLAIM_REF = new_id(
    "claim", f"own_funds.claim_ref: the Pop's reference for its claim at the custodian "
             f"(default '{DEFAULT_POP_CLAIM_REF}')")

_OWN_FUNDS_FIELDS = ("opening_amount", "daily_income", "custodian_product", "cash_share", "claim_ref")
#: Optional own_funds fields `set_own_funds` can take out again: without
#: `claim_ref` the Pop's claim has the default reference.
_OWN_FUNDS_CLEARABLE = ("claim_ref",)
#: The operation of the vendors-and-products family that writes one custodian
#: opening row, and names that row in the preview itself.
_SET_DEPOSIT_OPENING = "set_deposit_opening"
_OWN_FUNDS = {
    "type": "object",
    "properties": {
        "opening_amount": described(MONEY, "own_funds.opening_amount: own money per unit of pop_count at world start"),
        "daily_income": described(MONEY, "own_funds.daily_income: income per unit of pop_count per tick"),
        "custodian_product": _CUSTODIAN_REF,
        # With a custodian the share is required (`_write_own_funds` refuses).
        "cash_share": required_when(_CASH_SHARE, custodian_product=GIVEN),
        "claim_ref": _CLAIM_REF,
    },
    "required": ["opening_amount", "daily_income"],
    "additionalProperties": False,
    "description": "world.pops[].own_funds",
}

_NEED_KEY = ("geography", "category", "presence")
_NEED_FIELDS = _NEED_KEY + ("share", "avg_ticket")
_GEOGRAPHY = enum(NEED_GEOGRAPHIES, "spending_needs[].geography")
_CATEGORY = described(STRING, "spending_needs[].category (free text, not empty)")
_PRESENCE = enum(NEED_PRESENCES, "spending_needs[].presence")
_NEED_SHARE = described(NUMBER, "spending_needs[].share in [0, 1]; one Pop's shares sum to 1")
_AVG_TICKET = described(MONEY, "spending_needs[].avg_ticket (> 0)")
_NEED = {
    "type": "object",
    "description": "One spending need: where, what and how it is spent, its share and average ticket",
    "properties": {
        "geography": _GEOGRAPHY, "category": _CATEGORY, "presence": _PRESENCE,
        "share": _NEED_SHARE, "avg_ticket": _AVG_TICKET,
    },
    "required": list(_NEED_FIELDS),
    "additionalProperties": False,
}

_LINK_VENDOR = ref(
    "vendor", "vendor_id of the linked product (optional: narrows product_id)", of="product_id")


def _instrument(description: str) -> dict[str, Any]:
    """An instrument a Pop may hold: a product of an instrument class."""
    return ref("product", description, classes=INSTRUMENT_PRODUCT_CLASSES, vendor="vendor_id")


def _channel(description: str) -> dict[str, Any]:
    """A channel a Pop may spend at."""
    return ref("product", description, classes=(_CHANNEL_CLASS,), vendor="vendor_id")


def _linked(kind: str, description: str) -> dict[str, Any]:
    """The product of one existing link of the addressed Pop."""
    return ref(kind, description, pop="pop_id", vendor="vendor_id")
_PRODUCT_LINK_FIELDS = (
    "known", "onboarded_count", "load_target_amount", "loads_per_month",
    "withdraws_per_month", "opening_balance", "daily_attrition",
)
_PRODUCT_LINK_MONEY = ("load_target_amount", "opening_balance")
_PRODUCT_LINK_PARAMS = {
    "known": described(BOOLEAN, "product_links[].known: the Pop knows the instrument and may onboard to it (default true on create)"),
    "onboarded_count": described(INTEGER, "product_links[].onboarded_count: whole persons already onboarded, 0..pop_count (default 0 on create)"),
    "load_target_amount": described(MONEY, "product_links[].load_target_amount: target balance per onboarded unit"),
    "loads_per_month": described(NUMBER, "product_links[].loads_per_month: times per 30 ticks the active mass loads (>= 0)"),
    "withdraws_per_month": described(NUMBER, "product_links[].withdraws_per_month: times per 30 ticks the active mass withdraws (>= 0)"),
    "opening_balance": described(
        MONEY, "product_links[].opening_balance: the Pop's already settled balance at the instrument at world "
               "start, covered by the issuer's opening customer_funds_cash_container"),
    "daily_attrition": described(NUMBER, "product_links[].daily_attrition in [0, 1]: share of active mass that becomes dormant each tick"),
}
_PRODUCT_LINK = {
    "type": "object",
    "description": "One instrument the Pop holds",
    "properties": {
        "vendor_id": _LINK_VENDOR,
        "product_id": _instrument("product_id of the instrument"),
        **_PRODUCT_LINK_PARAMS,
    },
    "required": ["product_id"],
    "additionalProperties": False,
}

_CHANNEL_LINK_FIELDS = ("known", "spend_share")
_CHANNEL_LINK_PARAMS = {
    "known": described(BOOLEAN, "channel_links[].known: the Pop spends at this channel (default true on create)"),
    "spend_share": described(NUMBER, "channel_links[].spend_share in [0, 1]; one Pop's shares sum to at most 1"),
}
_CHANNEL_LINK = {
    "type": "object",
    "description": "One channel the Pop spends at",
    "properties": {
        "vendor_id": _LINK_VENDOR,
        "product_id": _channel("product_id of the SinkChannelProduct"),
        **_CHANNEL_LINK_PARAMS,
    },
    "required": ["product_id", "spend_share"],
    "additionalProperties": False,
}

_POP_FIELDS = (
    "pop_label", "pop_count", "daily_onboard", "daily_active", "daily_transact_amount",
    "refund_to_purchase_ratio", "region_id",
)
_POP_PARAMS = {
    "pop_label": described(STRING, "world.pops[].pop_label"),
    "pop_count": described(INTEGER, "world.pops[].pop_count: whole persons in the segment (> 0)"),
    "daily_onboard": described(NUMBER, "world.pops[].daily_onboard in [0, 1]"),
    "daily_active": described(NUMBER, "world.pops[].daily_active in [0, 1]"),
    "daily_transact_amount": described(MONEY, "world.pops[].daily_transact_amount: spend per active person per tick (>= 0)"),
    "refund_to_purchase_ratio": described(NUMBER, "world.pops[].refund_to_purchase_ratio in [0, 1]; 0 disables returns"),
    "region_id": ref("region", "world.pops[].region_id of an authored region"),
}

_OWN_FUNDS_CODES = (
    "E_POP_OWN_FUNDS_INVALID", "E_CUSTODIAN_INVALID", "E_CASH_SHARE_INVALID",
    "E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID",
    "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
)
_OPENING_COMPANION = (
    "when the Pop is banked and cash_share is below 1: set_deposit_opening on the custodian in the "
    "same batch (holder_id = pop_id, claim_ref = own_funds.claim_ref, opening_amount = "
    "(1 - cash_share) x opening_amount x pop_count); when cash_share is 1: no such row "
    "(clear_deposit_opening)"
)
_RAIL_DEBTOR_COMPANION = (
    f"the funding rail's {SD_LOAD_POP_TO_RAIL}.debtor_role is '{LOAD_PAYER_ROLE}' while any Pop binds "
    "a custodian and 'ctx.pop' while none does; binding the first Pop or unbinding the last one "
    "needs that role changed (set_demand_parties)"
)
_NEED_COMPANION = "after the batch the spending_needs shares of the Pop sum to 1"
_CHANNEL_COMPANION = "after the batch the channel_links spend_share of the Pop sum to at most 1"


# --------------------------------------------------------------------- helpers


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


def _pop_list(pop: dict[str, Any], key: str, *, create: bool = False) -> list[Any]:
    return d.child(pop, key, path=f"world.pops[{pop.get('pop_id')}].{key}", kind=list, create=create)


def _own_funds(pop: dict[str, Any]) -> Optional[dict[str, Any]]:
    own = pop.get("own_funds")
    return own if isinstance(own, dict) else None


def _custodian_of(own: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    ref = own.get("custodian_product") if own else None
    return ref if isinstance(ref, dict) else None


def _claim_ref(own: dict[str, Any]) -> Any:
    return own.get("claim_ref", DEFAULT_POP_CLAIM_REF)


def _effective_cash_share(own: dict[str, Any]) -> float:
    """`1` for an unbanked Pop (spec 40 §Money storage)."""
    share = _number(own.get("cash_share"))
    if _custodian_of(own) is None or share is None:
        return 1.0
    return share


def _require_custodian(doc: dict[str, Any], ref: dict[str, Any], op: str) -> dict[str, str]:
    """The `custodian_product` object to write: the product exists and is a
    `CustodianProduct` (spec 50 `E_CUSTODIAN_INVALID`)."""
    d.require_id(ref["product_id"], f"{op}: custodian_product.product_id")
    found = d.find_product(doc, ref["product_id"], ref.get("vendor_id"))
    if found is None:
        error = d.not_found("product", ref["product_id"], vendor_id=ref.get("vendor_id"))
        error.details["codes"] = ["E_CUSTODIAN_INVALID"]
        raise error
    vendor, product = found
    if product.get("product_class") != CUSTODIAN_PRODUCT_CLASS:
        raise OperationError(
            "not_allowed",
            f"{op}: product '{product.get('product_id')}' is a '{product.get('product_class')}'; "
            f"a Pop's custodian is a {CUSTODIAN_PRODUCT_CLASS}",
            details={"kind": "product", "id": product.get("product_id"),
                     "vendor_id": vendor.get("vendor_id"),
                     "product_class": product.get("product_class"),
                     "codes": ["E_CUSTODIAN_INVALID"]})
    return {"vendor_id": vendor.get("vendor_id"), "product_id": product.get("product_id")}


def _claim_rows(custodian: dict[str, Any], holder_id: Any, claim_ref: Any) -> list[dict[str, Any]]:
    rows = custodian.get("deposit_opening_balances")
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)
            and r.get("holder_id") == holder_id and r.get("claim_ref") == claim_ref]


def _claim_opening(doc: dict[str, Any], pop: dict[str, Any]) -> Optional[float]:
    """`(1 - cash_share) x opening_amount x pop_count`, at the emitted scale.
    None when the Pop's fields are not numbers (the loader reports that)."""
    own = _own_funds(pop)
    count = _number(pop.get("pop_count"))
    share = _number(own.get("cash_share")) if own else None
    if own is None or count is None or share is None:
        return None
    return round((1.0 - share) * d.money_amount(own.get("opening_amount")) * count, _amount_scale_dp(doc))


def _check_claim_opening(doc: dict[str, Any], pop: dict[str, Any], op: str) -> None:
    """The required companion of a banked Pop (spec 97 §Pops, spec 40 §Money
    storage, `E_POP_CLAIM_OPENING_INVALID`), read on the final document."""
    own = _own_funds(pop)
    ref = _custodian_of(own)
    if own is None or ref is None:
        return
    found = d.find_product(doc, ref.get("product_id"), ref.get("vendor_id"))
    if found is None or found[1].get("product_class") != CUSTODIAN_PRODUCT_CLASS:
        return  # E_CUSTODIAN_INVALID is the loader's to report
    share = _number(own.get("cash_share"))
    amount = _claim_opening(doc, pop)
    if share is None or amount is None:
        return  # E_CASH_SHARE_INVALID / E_POP_COUNT_INVALID are the loader's
    vendor, custodian = found
    pop_id = pop.get("pop_id")
    claim_ref = _claim_ref(own)
    rows = _claim_rows(custodian, pop_id, claim_ref)
    expected = {
        "vendor_id": vendor.get("vendor_id"),
        "product_id": custodian.get("product_id"),
        "holder_id": pop_id,
        "claim_ref": claim_ref,
        "opening_amount": amount,
        "currency": d.default_currency(doc),
    }
    where = (f"Pop '{pop_id}' (cash_share {share:g}) at custodian "
             f"({expected['vendor_id']}, {expected['product_id']})")
    codes = ["E_POP_CLAIM_OPENING_INVALID"]
    if share >= 1.0:
        if rows:
            expected["opening_amount"] = None
            raise OperationError(
                "missing_companion",
                f"{op}: {where} keeps everything as cash and opens with no claim, and the custodian "
                f"still authors a deposit_opening_balances[] row for ({pop_id}, {claim_ref}); "
                "remove it in the same batch with clear_deposit_opening",
                details={"companion": "clear_deposit_opening", "expected": expected,
                         "found": copy.deepcopy(rows[0]), "codes": codes})
        return
    if not rows:
        raise OperationError(
            "missing_companion",
            f"{op}: {where} opens with a claim of {amount} = (1 - cash_share) x opening_amount x "
            f"pop_count, and the custodian has no deposit_opening_balances[] row for "
            f"({pop_id}, {claim_ref}); add it in the same batch with set_deposit_opening",
            details={"companion": "set_deposit_opening", "expected": expected, "found": None,
                     "codes": codes})
    authored = _number(rows[0].get("opening_amount"))
    exact = (1.0 - share) * d.money_amount(own.get("opening_amount")) * float(pop.get("pop_count"))
    half_unit = 0.5 * 10 ** -_amount_scale_dp(doc)
    if authored is None or not (abs(authored - exact) <= half_unit + 1e-9):
        raise OperationError(
            "missing_companion",
            f"{op}: {where}: the row ({pop_id}, {claim_ref}) opens at {rows[0].get('opening_amount')}; "
            f"(1 - cash_share) x opening_amount x pop_count is {amount}; set it in the same batch "
            "with set_deposit_opening",
            details={"companion": "set_deposit_opening", "expected": expected,
                     "found": copy.deepcopy(rows[0]), "codes": codes})


def _final_pop(ctx: OpContext, doc: dict[str, Any], pop_id: Any) -> Optional[dict[str, Any]]:
    """For a deferred check: the Pop an operation knew as `pop_id`, under the
    id it has at the end of the batch. None when the batch deleted it."""
    return d.find_pop(doc, ctx.ids.of("pop", pop_id))


def _defer_claim_opening(ctx: OpContext, pop_id: str, op: str) -> None:
    def check(doc: dict[str, Any]) -> None:
        pop = _final_pop(ctx, doc, pop_id)
        if pop is not None:  # a Pop deleted later in the batch is not checked here
            _check_claim_opening(doc, pop, op)
    ctx.defer(check)


def _defer_need_shares(ctx: OpContext, operated_pop_id: str, op: str) -> None:
    def check(doc: dict[str, Any]) -> None:
        pop = _final_pop(ctx, doc, operated_pop_id)
        if pop is None:
            return
        pop_id = pop.get("pop_id")
        needs = [n for n in _pop_list(pop, "spending_needs") if isinstance(n, dict)]
        total = sum(_number(n.get("share")) or 0.0 for n in needs)
        if not needs or abs(total - 1.0) > _NEED_SUM_TOLERANCE:
            raise OperationError(
                "invalid_argument",
                f"{op}: after the batch the spending_needs shares of Pop '{pop_id}' sum to "
                f"{total:.6f} over {len(needs)} need(s); they must sum to 1. Change the other "
                "shares in the same batch",
                details={"argument": "share", "pop_id": pop_id, "sum": round(total, 6),
                         "needs": len(needs), "codes": ["E_SPENDING_NEEDS_INVALID"]})
    ctx.defer(check)


def _defer_channel_shares(ctx: OpContext, operated_pop_id: str, op: str) -> None:
    def check(doc: dict[str, Any]) -> None:
        pop = _final_pop(ctx, doc, operated_pop_id)
        if pop is None:
            return
        pop_id = pop.get("pop_id")
        total = sum(_number(link.get("spend_share")) or 0.0
                    for link in _pop_list(pop, "channel_links") if isinstance(link, dict))
        if total > 1.0 + _CHANNEL_SUM_TOLERANCE:
            raise OperationError(
                "invalid_argument",
                f"{op}: after the batch the channel_links spend_share of Pop '{pop_id}' sum to "
                f"{total:.6f}; they must sum to at most 1. Lower another link in the same batch",
                details={"argument": "spend_share", "pop_id": pop_id, "sum": round(total, 6),
                         "codes": ["E_CHANNEL_SHARE_INVALID"]})
    ctx.defer(check)


# ----------------------------------------------------------------- money facts


def _own_funds_facts(ctx: OpContext, pop: dict[str, Any]) -> None:
    """Name the Pop cash and, for a banked Pop, the Pop bank claim (spec 97
    §Money facts the editor must be able to name)."""
    own = _own_funds(pop)
    if own is None:
        return
    # The values are those of this moment; the ids are asked again after the
    # batch, so a Pop or a custodian renamed later is named by its final id.
    operated_pop_id = pop.get("pop_id")
    count = _number(pop.get("pop_count"))
    pop_count = pop.get("pop_count")
    per_unit = d.money_amount(own.get("opening_amount"))
    share = _effective_cash_share(own)
    scale = _amount_scale_dp(ctx.doc)

    def cash(ids: FinalIds) -> dict[str, Any]:
        pop_id = ids.of("pop", operated_pop_id)
        return dict(
            amount="Pop cash",
            profile_and_field=(f"built-in container '{POP_CASH_CONTAINER_REF}' (not authored); "
                               "world.pops[].own_funds.opening_amount and cash_share"),
            holder=f"Pop '{pop_id}'",
            opening_amount=None if count is None else round(share * per_unit * count, scale),
            payment_source="the Pop's cash in hand",
            runtime_resolution=("income is split by cash_share; cash pays the remainder of a Load "
                                "after the claim, and MAL absorption"),
            pop_id=pop_id, cash_share=share, opening_amount_per_unit=per_unit, pop_count=pop_count,
        )

    ctx.money_fact_by(cash)
    operated_ref = copy.deepcopy(_custodian_of(own))
    if operated_ref is None:
        return
    claim_ref = _claim_ref(own)

    def claim(ids: FinalIds) -> dict[str, Any]:
        pop_id = ids.of("pop", operated_pop_id)
        ref = ids.ref(operated_ref)
        return dict(
            amount="Pop bank claim",
            profile_and_field=(f"deposit_opening_balances[] on custodian product "
                               f"({ref.get('vendor_id')}, {ref.get('product_id')})"),
            holder=f"holder_id '{pop_id}', claim_ref '{claim_ref}'",
            opening_amount=(None if count is None
                            else round((1.0 - share) * per_unit * count, scale) if share < 1.0 else 0.0),
            payment_source="the custodian's cash behind that row",
            runtime_resolution=("claim first, then cash; a row exists only while cash_share is below 1 "
                                "(E_POP_CLAIM_OPENING_INVALID)"),
            pop_id=pop_id, cash_share=share, claim_ref=claim_ref,
            custodian_product=ref,
        )

    _defer_single_claim_fact(ctx, ctx.money_fact_by(claim))


def _defer_single_claim_fact(ctx: OpContext, fact: dict[str, Any]) -> None:
    """Name the Pop bank claim once per batch. When the same batch writes the
    Pop's row with `set_deposit_opening`, that operation names the row with
    the amount it wrote, and the `fact` this family emitted is dropped.

    Read after the batch: the fact then names the Pop and the custodian by
    their final ids, and the ids in the arguments of each applied
    `set_deposit_opening` are followed to their final ids the same way."""

    def check(doc: dict[str, Any]) -> None:
        pop_id, claim_ref, ref = fact["pop_id"], fact["claim_ref"], fact["custodian_product"]
        found = d.find_product(doc, ref.get("product_id"), ref.get("vendor_id"))
        if found is None or not _claim_rows(found[1], pop_id, claim_ref):
            return  # no row at the end of the batch: nothing else names the claim
        vendor, custodian = found
        for entry, ids in ctx.applied():
            args = entry.get("args") or {}
            if entry.get("op") != _SET_DEPOSIT_OPENING or args.get("claim_ref") != claim_ref:
                continue
            vendor_id, product_id = ids.product(args.get("product_id"), args.get("vendor_id"))
            if (ids.of(("pop", "product"), args.get("holder_id")) == pop_id
                    and product_id == custodian.get("product_id")
                    and vendor_id in (None, vendor.get("vendor_id"))):
                ctx.money_facts[:] = [f for f in ctx.money_facts if f is not fact]
                return
    ctx.defer(check)


def _opening_balance_fact(ctx: OpContext, pop: dict[str, Any], link: dict[str, Any]) -> None:
    """Name the instrument opening balance a product link writes."""
    found = d.find_product(ctx.doc, link.get("product_id"), link.get("vendor_id"))
    issuer_cash: Any = None
    if found is not None:
        row = next((r for r in d.container_openings(found[1]) if isinstance(r, dict)
                    and r.get("container_ref") == CUSTOMER_FUNDS_CASH_CONTAINER_REF), None)
        issuer_cash = row.get("opening_amount") if row else None
    links_total = 0.0
    for other in d.pops(ctx.doc):
        if not isinstance(other, dict):
            continue
        for entry in _pop_list(other, "product_links"):
            if (isinstance(entry, dict) and entry.get("vendor_id") == link.get("vendor_id")
                    and entry.get("product_id") == link.get("product_id")):
                links_total += d.money_amount(entry.get("opening_balance"))
    # An instrument that is in the document and holds no balances.
    has_balance = found is None or bool(found[1].get("balance_container_ref"))
    operated = (pop.get("pop_id"), link.get("vendor_id"), link.get("product_id"))
    opening = d.money_amount(link.get("opening_balance"))

    def fact(ids: FinalIds) -> dict[str, Any]:
        # The Pop and the instrument by the ids they have after the batch.
        pop_id = ids.of("pop", operated[0])
        vendor_id, product_id = ids.product(operated[2], operated[1])
        return dict(
            amount="Instrument opening balance",
            profile_and_field="world.pops[].product_links[].opening_balance",
            holder=f"Pop '{pop_id}' on instrument ({vendor_id}, {product_id})",
            opening_amount=opening,
            payment_source=(
                (f"the issuer's '{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' opening in "
                 "value_container_balances of that instrument") if has_balance else
                ("none: the instrument has no balance_container_ref, so it holds no balance for "
                 "the Pop and no issuer cash stands behind one")),
            runtime_resolution=(
                ("already settled funds: opens the Pop's customer_funds row; "
                 "E_OPENING_CASH_SHORT when the issuer's opening cash is below the sum "
                 "of the link opening balances") if has_balance else
                ("no balance opens: an opening_balance above 0 on this link is "
                 "E_OPENING_BALANCE_WITHOUT_CONTAINER")),
            pop_id=pop_id, vendor_id=vendor_id, product_id=product_id,
            issuer_cash_opening=issuer_cash, link_opening_balances_total=links_total,
        )

    ctx.money_fact_by(fact)


def _load_route(doc: dict[str, Any], link: dict[str, Any]) -> dict[str, Any]:
    """What the document authors for a Load to the instrument of `link`: the
    funding rail the instrument binds, that rail's profile and the load
    demand of that profile. `missing` says what is not there, with the code
    the loader or the runtime gives for it."""
    route: dict[str, Any] = {"rail": None, "profile_id": None, "debtor_role": None, "missing": None}
    target = f"({link.get('vendor_id')}, {link.get('product_id')})"
    found = d.find_product(doc, link.get("product_id"), link.get("vendor_id"))
    if found is None:
        route["missing"] = (f"instrument {target} is not in the document", "E_LINK_TARGET_MISSING")
        return route
    instrument = found[1]
    if not instrument.get("balance_container_ref"):
        route["missing"] = (f"instrument {target} has no balance_container_ref", "NO_BALANCE_CONTAINER")
        return route
    rail = d.resolve_role_product(doc, instrument, FUNDING_RAIL_ROLE)
    if rail is None:
        route["missing"] = (
            f"instrument {target} binds no product as '{FUNDING_RAIL_ROLE}'", "E_FUNDING_RAIL_UNBOUND")
        return route
    rail_vendor, rail_product = rail
    route["rail"] = {"vendor_id": rail_vendor.get("vendor_id"), "product_id": rail_product.get("product_id")}
    where = f"funding rail ({rail_vendor.get('vendor_id')}, {rail_product.get('product_id')})"
    profile_id = rail_product.get("pipeline_profile_id")
    profile = d.find_profile(doc, profile_id) if profile_id else None
    if profile is None:
        route["missing"] = (
            (f"{where} binds profile '{profile_id}', which is not in the document" if profile_id
             else f"{where} binds no pipeline profile"), "E_POP_SETTLEMENT_INVALID")
        return route
    route["profile_id"] = profile_id
    demand = d.find_demand(profile, SD_LOAD_POP_TO_RAIL)
    if demand is None:
        route["missing"] = (
            f"profile '{profile_id}' of {where} has no settlement demand '{SD_LOAD_POP_TO_RAIL}'",
            "E_POP_SETTLEMENT_INVALID")
        return route
    route["debtor_role"] = demand[1].get("debtor_role")
    return route


def _load_fact(ctx: OpContext, pop: dict[str, Any], link: dict[str, Any], op: str) -> None:
    """Name the Load a link's `load_target_amount` drives, as the document
    authors it: the settlement demand of the profile of the funding rail the
    instrument binds. Nothing opens at authoring: the amount comes from each
    accepted Load. When the rail, its profile or the demand is not in the
    document the fact says what is missing instead of naming a payment.

    The fact is read from the document the batch leaves, since a later
    operation of the batch may bind the rail, bank the Pop or change the
    debtor role. The link is followed as the entry this operation wrote, not
    by the ids it had then, so a later rename of the Pop or of the instrument
    is named under the new id. A fact is never dropped: when a later operation
    of the batch takes the link (or its Pop) out of the document, the fact
    names what this operation wrote, read when it ran, and says so."""
    kit = ctx.in_kit
    written = _load_fact_content(ctx.doc, pop, link)

    def name(doc: dict[str, Any]) -> None:
        pop_left = any(row is pop for row in d.pops(doc))
        if pop_left and any(row is link for row in _pop_list(pop, "product_links")):
            content = _load_fact_content(doc, pop, link)
        else:
            what = (f"the link of Pop '{written['pop_id']}' to instrument "
                    f"({written['vendor_id']}, {written['product_id']})")
            gone = what if pop_left else f"Pop '{written['pop_id']}'"
            content = dict(written, removed_later_in_batch=(
                f"a later operation of the batch removed {gone}; this names {what} as the "
                "operation wrote it, with the ids and the document of that moment"))
        ctx.money_fact(**{**content, "operation": op, "from_kit": kit})
    ctx.defer(name)


def _load_fact_content(doc: dict[str, Any], pop: dict[str, Any], link: dict[str, Any]) -> dict[str, Any]:
    """The Load fact of one link of `pop`, read from `doc`: the arguments of
    `OpContext.money_fact`."""
    pop_id = pop.get("pop_id")
    route = _load_route(doc, link)
    extra = dict(
        pop_id=pop_id, vendor_id=link.get("vendor_id"), product_id=link.get("product_id"),
        load_target_amount_per_unit=d.money_amount(link.get("load_target_amount")),
        loads_per_month=link.get("loads_per_month"),
        funding_rail_product=route["rail"], pipeline_profile_id=route["profile_id"],
        debtor_role=route["debtor_role"],
    )
    if route["missing"] is not None:
        what, code = route["missing"]
        return dict(
            amount="Load",
            profile_and_field=f"none: {what}; world.pops[].product_links[].load_target_amount is written",
            holder=f"Pop '{pop_id}'",
            opening_amount=None,
            payment_source="none: no Load of this link can settle while that is missing",
            runtime_resolution=(
                "every Load of this link is rejected NO_BALANCE_CONTAINER; no demand accrues and "
                "the Pop's own funds stay (ADR-0005 decision 46)" if code == "NO_BALANCE_CONTAINER"
                else f"the loader reports {code}; no '{SD_LOAD_POP_TO_RAIL}' demand can accrue"),
            missing=what, codes=[code], **extra)
    role = route["debtor_role"]
    where = (f"profile '{route['profile_id']}' settlement demand '{SD_LOAD_POP_TO_RAIL}' of funding rail "
             f"({route['rail']['vendor_id']}, {route['rail']['product_id']}), debtor_role '{role}'; "
             "driven by world.pops[].product_links[].load_target_amount and loads_per_month")
    # Spec 40 §Money storage: the load demand names `load_payer` while any Pop
    # binds a custodian and `ctx.pop` while none does; `load_payer` is the
    # Pop's custodian for a banked Load and the Pop otherwise.
    any_banked = any(_custodian_of(_own_funds(other)) is not None
                     for other in d.pops(doc) if isinstance(other, dict))
    expected = LOAD_PAYER_ROLE if any_banked else CTX_POP_PLACEHOLDER
    if role != expected:
        return dict(
            amount="Load", profile_and_field=where,
            holder=f"debtor_role '{role}', for a Load of Pop '{pop_id}'",
            opening_amount=None,
            payment_source=f"none until that debtor_role is '{expected}': the loader rejects the world",
            runtime_resolution=(
                f"E_POP_SETTLEMENT_INVALID: the demand names '{expected}' while "
                f"{'a' if any_banked else 'no'} Pop binds a custodian (set_demand_parties)"),
            codes=["E_POP_SETTLEMENT_INVALID"], **extra)
    custodian = _custodian_of(_own_funds(pop))
    banked = custodian is not None
    return dict(
        amount="Load", profile_and_field=where,
        holder=(f"debtor_role '{role}' resolves to the custodian '{custodian.get('product_id')}' "
                f"of Pop '{pop_id}', for the Pop" if banked
                else f"debtor_role '{role}' resolves to '{CTX_POP_PLACEHOLDER}': Pop '{pop_id}'"),
        opening_amount=None,
        payment_source=("the Pop's claim at its custodian, then the Pop's cash" if banked
                        else "the Pop's cash"),
        runtime_resolution=("ADR-0008: the amount is the accepted Load; "
                            + ("claim first, then cash; " if banked else "paid from the Pop's cash; ")
                            + "the balance rises when the rail has paid the issuer"),
        **extra)


def _note_defaults(ctx: OpContext, what: str, item: dict[str, Any], defaults: dict[str, Any]) -> None:
    used = {key: value for key, value in defaults.items() if item.get(key) is None}
    if used:
        ctx.note("default_applied", f"{what}: not given, written as {used}", defaults=used)


# ------------------------------------------------------------------ own funds


def _write_own_funds(ctx: OpContext, pop: dict[str, Any], given: dict[str, Any], op: str) -> None:
    """Write the given `own_funds` fields onto the Pop and name the amounts."""
    doc = ctx.doc
    own = d.child(pop, "own_funds", path=f"world.pops[{pop.get('pop_id')}].own_funds", create=True)
    for key in ("opening_amount", "daily_income"):
        if given.get(key) is not None:
            own[key] = d.money_value(doc, given[key], own.get(key), field=key)
    if given.get("custodian_product") is not None:
        own["custodian_product"] = _require_custodian(doc, given["custodian_product"], op)
    d.set_fields(own, given, ("cash_share", "claim_ref"))
    for name in given.get("clear") or []:
        own.pop(name, None)

    missing = [key for key in ("opening_amount", "daily_income") if key not in own]
    if missing:
        raise OperationError(
            "missing_money_fact",
            f"{op}: Pop '{pop.get('pop_id')}' has no own_funds.{' / own_funds.'.join(missing)}; "
            "both are required",
            details={"missing": missing, "codes": ["E_POP_OWN_FUNDS_INVALID"]})
    banked = _custodian_of(own) is not None
    if banked and own.get("cash_share") is None:
        raise OperationError(
            "missing_companion",
            f"{op}: Pop '{pop.get('pop_id')}' binds a custodian; own_funds.cash_share is required with it",
            details={"companion": "cash_share", "missing": ["cash_share"],
                     "codes": ["E_CASH_SHARE_INVALID"]})
    share = _number(given.get("cash_share"))
    if not banked and share is not None and share != 1.0:
        raise OperationError(
            "missing_companion",
            f"{op}: Pop '{pop.get('pop_id')}' binds no custodian, so everything is cash and "
            f"cash_share is 1, got {share:g}; give custodian_product (or use bind_pop_custodian)",
            details={"companion": "custodian_product", "missing": ["custodian_product"],
                     "codes": ["E_CASH_SHARE_INVALID"]})
    _own_funds_facts(ctx, pop)


def _claim_state(doc: dict[str, Any], pop: dict[str, Any]) -> Any:
    """What decides the Pop's opening claim row; compared before and after."""
    own = _own_funds(pop) or {}
    ref = _custodian_of(own)
    return (
        (ref.get("vendor_id"), ref.get("product_id")) if ref else None,
        own.get("cash_share"), d.money_amount(own.get("opening_amount")),
        _claim_ref(own), pop.get("pop_count"),
    )


def _note_stale_claim_row(ctx: OpContext, pop: dict[str, Any], before: Any) -> None:
    """Say so when the Pop's claim moved (another custodian or claim_ref) and
    its row at the previous place is still authored: this operation does not
    remove it, and the loader reports a row no holder declares."""
    previous_ref, _, _, previous_claim_ref, _ = before
    if previous_ref is None:
        return
    own = _own_funds(pop) or {}
    ref = _custodian_of(own)
    current = (ref.get("vendor_id"), ref.get("product_id")) if ref else None
    if (previous_ref, previous_claim_ref) == (current, _claim_ref(own)):
        return
    found = d.find_product(ctx.doc, previous_ref[1], previous_ref[0])
    if found is None or not _claim_rows(found[1], pop.get("pop_id"), previous_claim_ref):
        return
    ctx.note(
        "stale_deposit_opening",
        f"Pop '{pop.get('pop_id')}' no longer declares the claim '{previous_claim_ref}' at custodian "
        f"({previous_ref[0]}, {previous_ref[1]}); its deposit_opening_balances[] row there is "
        "left in place. Remove it with clear_deposit_opening",
        pop_id=pop.get("pop_id"), claim_ref=previous_claim_ref,
        custodian_product={"vendor_id": previous_ref[0], "product_id": previous_ref[1]},
        codes=["E_CLAIM_REF_INVALID"])


# --------------------------------------------------------------- link writers


def _resolve_target(doc: dict[str, Any], item: dict[str, Any], code: str,
                    op: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The `(vendor, product)` a new link points at. A link names its target
    by id, so an empty id is refused before any lookup."""
    d.require_id(item["product_id"], f"{op}: product_id")
    if item.get("vendor_id") is not None:
        d.require_id(item["vendor_id"], f"{op}: vendor_id")
    found = d.find_product(doc, item["product_id"], item.get("vendor_id"))
    if found is None:
        error = d.not_found("product", item["product_id"], vendor_id=item.get("vendor_id"))
        error.details["codes"] = [code]
        raise error
    return found


def _find_link(rows: list[Any], product_id: str, vendor_id: Optional[str]) -> list[dict[str, Any]]:
    return [r for r in rows if isinstance(r, dict) and r.get("product_id") == product_id
            and (vendor_id is None or r.get("vendor_id") == vendor_id)]


def _require_link(pop: dict[str, Any], list_key: str, kind: str, args: dict[str, Any]) -> dict[str, Any]:
    matches = _find_link(_pop_list(pop, list_key), args["product_id"], args.get("vendor_id"))
    if not matches:
        raise d.not_found(kind, args["product_id"], pop_id=pop.get("pop_id"),
                          vendor_id=args.get("vendor_id"))
    return matches[0]


def _add_product_link(ctx: OpContext, pop: dict[str, Any], item: dict[str, Any], op: str) -> dict[str, Any]:
    vendor, product = _resolve_target(ctx.doc, item, "E_LINK_TARGET_MISSING", op)
    rows = _pop_list(pop, "product_links", create=True)
    if _find_link(rows, product.get("product_id"), vendor.get("vendor_id")):
        raise OperationError(
            "id_in_use",
            f"{op}: Pop '{pop.get('pop_id')}' already links to instrument "
            f"({vendor.get('vendor_id')}, {product.get('product_id')}); change it with update_product_link",
            details={"kind": "product link", "id": product.get("product_id"),
                     "vendor_id": vendor.get("vendor_id"), "pop_id": pop.get("pop_id")})
    link: dict[str, Any] = {
        "vendor_id": vendor.get("vendor_id"),
        "product_id": product.get("product_id"),
        "known": True if item.get("known") is None else item["known"],
        "onboarded_count": 0 if item.get("onboarded_count") is None else item["onboarded_count"],
    }
    for key in _PRODUCT_LINK_FIELDS[2:]:
        if item.get(key) is None:
            continue
        link[key] = (d.money_value(ctx.doc, item[key], field=key)
                     if key in _PRODUCT_LINK_MONEY else item[key])
    rows.append(link)
    _note_defaults(ctx, f"product link of Pop '{pop.get('pop_id')}' to '{link['product_id']}'",
                   item, {"known": True, "onboarded_count": 0})
    if item.get("opening_balance") is not None:
        _opening_balance_fact(ctx, pop, link)
    if item.get("load_target_amount") is not None:
        _load_fact(ctx, pop, link, op)
    return link


def _add_channel_link(ctx: OpContext, pop: dict[str, Any], item: dict[str, Any], op: str) -> dict[str, Any]:
    vendor, product = _resolve_target(ctx.doc, item, "E_CHANNEL_LINK_TARGET_MISSING", op)
    if product.get("product_class") != _CHANNEL_CLASS:
        raise OperationError(
            "not_allowed",
            f"{op}: product '{product.get('product_id')}' is a '{product.get('product_class')}'; "
            f"a channel link points at a {_CHANNEL_CLASS}",
            details={"kind": "product", "id": product.get("product_id"),
                     "vendor_id": vendor.get("vendor_id"),
                     "product_class": product.get("product_class"),
                     "codes": ["E_CHANNEL_LINK_CLASS_INVALID"]})
    rows = _pop_list(pop, "channel_links", create=True)
    if _find_link(rows, product.get("product_id"), vendor.get("vendor_id")):
        raise OperationError(
            "id_in_use",
            f"{op}: Pop '{pop.get('pop_id')}' already links to channel "
            f"({vendor.get('vendor_id')}, {product.get('product_id')}); change it with update_channel_link",
            details={"kind": "channel link", "id": product.get("product_id"),
                     "vendor_id": vendor.get("vendor_id"), "pop_id": pop.get("pop_id"),
                     "codes": ["E_CHANNEL_LINK_DUPLICATE"]})
    link = {
        "vendor_id": vendor.get("vendor_id"),
        "product_id": product.get("product_id"),
        "known": True if item.get("known") is None else item["known"],
        "spend_share": item["spend_share"],
    }
    rows.append(link)
    _note_defaults(ctx, f"channel link of Pop '{pop.get('pop_id')}' to '{link['product_id']}'",
                   item, {"known": True})
    return link


def _need_key(need: dict[str, Any]) -> tuple[Any, Any, Any]:
    return (need.get("geography"), need.get("category"), need.get("presence"))


def _find_need(pop: dict[str, Any], key: tuple[Any, Any, Any]) -> Optional[dict[str, Any]]:
    return next((n for n in _pop_list(pop, "spending_needs")
                 if isinstance(n, dict) and _need_key(n) == key), None)


def _require_need(pop: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    key = _need_key(args)
    need = _find_need(pop, key)
    if need is None:
        raise d.not_found("spending need", "/".join(str(k) for k in key), pop_id=pop.get("pop_id"))
    return need


def _add_need(ctx: OpContext, pop: dict[str, Any], item: dict[str, Any], op: str) -> None:
    # geography and presence are enumerations; category is the free part of the key.
    d.require_id(item["category"], f"{op}: category")
    key = _need_key(item)
    if _find_need(pop, key) is not None:
        raise OperationError(
            "id_in_use",
            f"{op}: Pop '{pop.get('pop_id')}' already has the spending need "
            f"{'/'.join(str(k) for k in key)}; change it with update_spending_need",
            details={"kind": "spending need", "id": "/".join(str(k) for k in key),
                     "pop_id": pop.get("pop_id")})
    _pop_list(pop, "spending_needs", create=True).append({
        "geography": item["geography"],
        "category": item["category"],
        "presence": item["presence"],
        "share": item["share"],
        "avg_ticket": d.money_value(ctx.doc, item["avg_ticket"], field="avg_ticket"),
    })


# ------------------------------------------------------------------------ pops


@operation(
    "create_pop",
    group="pops",
    summary=(
        "Create a Pop: id, label, pop_count, rates, spend amount, refund ratio, own_funds and a "
        "non-empty spending_needs list whose shares sum to 1. Links may start empty."
    ),
    params={
        "pop_id": new_id("pop", "world.pops[].pop_id; unused in the document"),
        **_POP_PARAMS,
        "own_funds": _OWN_FUNDS,
        "spending_needs": array_of(_NEED, "world.pops[].spending_needs: at least one need; shares sum to 1"),
        "product_links": array_of(_PRODUCT_LINK, "world.pops[].product_links: instruments held (may be empty)"),
        "channel_links": array_of(_CHANNEL_LINK, "world.pops[].channel_links: channels used (may be empty)"),
    },
    required=(
        "pop_id", "pop_label", "pop_count", "daily_onboard", "daily_active",
        "daily_transact_amount", "refund_to_purchase_ratio", "own_funds", "spending_needs",
    ),
    companions=(
        _NEED_COMPANION, _CHANNEL_COMPANION, _OPENING_COMPANION,
        "product_links may start empty only when the author adds them before export",
    ),
    codes=(
        "E_WORLD_MISSING_POP", "E_POP_COUNT_INVALID", "E_RATE_OUT_OF_RANGE", "E_TXN_PARAM_INVALID",
        "E_REFUND_RATIO_OUT_OF_RANGE", "E_SPENDING_NEEDS_INVALID", "E_REGION_NOT_FOUND",
        "E_LINK_TARGET_MISSING", "E_ONBOARDED_COUNT_INVALID", "E_CHANNEL_LINK_TARGET_MISSING",
        "E_CHANNEL_LINK_CLASS_INVALID", "E_CHANNEL_LINK_DUPLICATE", "E_CHANNEL_SHARE_INVALID",
    ) + _OWN_FUNDS_CODES,
)
def create_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    pop_id = d.require_id(args["pop_id"], "create_pop: pop_id")
    d.require_unused_pop_id(doc, pop_id)
    needs = args["spending_needs"]
    if not needs:
        raise OperationError(
            "invalid_argument", "create_pop: spending_needs must hold at least one need",
            details={"argument": "spending_needs", "codes": ["E_SPENDING_NEEDS_INVALID"]})
    pop: dict[str, Any] = {
        "pop_id": pop_id,
        "pop_label": args["pop_label"],
        "pop_count": args["pop_count"],
        "daily_onboard": args["daily_onboard"],
        "daily_active": args["daily_active"],
        "daily_transact_amount": d.money_value(
            doc, args["daily_transact_amount"], field="daily_transact_amount"),
        "refund_to_purchase_ratio": args["refund_to_purchase_ratio"],
        "spending_needs": [],
        "own_funds": {},
        "product_links": [],
        "channel_links": [],
    }
    if args.get("region_id") is not None:
        pop["region_id"] = args["region_id"]
    for item in needs:
        _add_need(ctx, pop, item, "create_pop")
    # The Pop joins the document before its funds and links are written, so
    # the money facts and the document's money form see it.
    d.pops(doc, create=True).append(pop)
    _write_own_funds(ctx, pop, args["own_funds"], "create_pop")
    for item in args.get("product_links") or []:
        _add_product_link(ctx, pop, item, "create_pop")
    for item in args.get("channel_links") or []:
        _add_channel_link(ctx, pop, item, "create_pop")
    _defer_need_shares(ctx, pop_id, "create_pop")
    _defer_channel_shares(ctx, pop_id, "create_pop")
    _defer_claim_opening(ctx, pop_id, "create_pop")


@operation(
    "update_pop",
    group="pops",
    summary="Change a Pop's label, pop_count, rates, spend amount, refund ratio or region.",
    params={"pop_id": _POP_ID, **_POP_PARAMS},
    required=("pop_id",),
    companions=(
        "changing pop_count of a banked Pop with cash_share below 1 changes its opening claim: "
        "set_deposit_opening on the custodian in the same batch",
    ),
    codes=(
        "E_POP_COUNT_INVALID", "E_RATE_OUT_OF_RANGE", "E_TXN_PARAM_INVALID",
        "E_REFUND_RATIO_OUT_OF_RANGE", "E_REGION_NOT_FOUND", "E_ONBOARDED_COUNT_INVALID",
        "E_POP_CLAIM_OPENING_INVALID", "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
    ),
)
def update_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, _POP_FIELDS, "update_pop")
    pop = d.require_pop(ctx.doc, args["pop_id"])
    before = _claim_state(ctx.doc, pop)
    d.set_fields(pop, args, [f for f in _POP_FIELDS if f != "daily_transact_amount"])
    if args.get("daily_transact_amount") is not None:
        pop["daily_transact_amount"] = d.money_value(
            ctx.doc, args["daily_transact_amount"], pop.get("daily_transact_amount"),
            field="daily_transact_amount")
    if _claim_state(ctx.doc, pop) != before:
        # pop_count is a factor of the Pop's opening cash and opening claim.
        _own_funds_facts(ctx, pop)
        _defer_claim_opening(ctx, args["pop_id"], "update_pop")


@operation(
    "clone_pop",
    group="pops",
    summary=(
        "Copy a Pop under a new pop_id, with its links, needs and own funds. A custodian opening "
        "row is not copied: set the new one with set_deposit_opening."
    ),
    params={
        "pop_id": ref("pop", "pop_id of the Pop to copy"),
        "new_pop_id": new_id("pop", "pop_id of the copy; unused in the document"),
        "pop_label": described(STRING, "pop_label of the copy (default: the source label)"),
    },
    required=("pop_id", "new_pop_id"),
    companions=(_OPENING_COMPANION,),
    codes=("E_POP_CLAIM_OPENING_INVALID", "E_CLAIM_REF_INVALID"),
)
def clone_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    source = d.require_pop(doc, args["pop_id"])
    new_id = d.require_id(args["new_pop_id"], "clone_pop: new_pop_id")
    d.require_unused_pop_id(doc, new_id)
    clone = copy.deepcopy(source)
    clone["pop_id"] = new_id
    if args.get("pop_label") is not None:
        clone["pop_label"] = args["pop_label"]
    rows = d.pops(doc, create=True)
    rows.insert(rows.index(source) + 1, clone)
    _own_funds_facts(ctx, clone)
    for link in _pop_list(clone, "product_links"):
        if isinstance(link, dict) and d.money_amount(link.get("opening_balance")) > 0:
            _opening_balance_fact(ctx, clone, link)
    _defer_claim_opening(ctx, new_id, "clone_pop")


@operation(
    "set_own_funds",
    group="pops",
    summary=(
        "Set a Pop's own_funds: opening_amount and daily_income per unit, and optionally its "
        "custodian, cash_share and claim_ref. Fields not given are kept."
    ),
    params={
        "pop_id": _POP_ID,
        "opening_amount": _OWN_FUNDS["properties"]["opening_amount"],
        "daily_income": _OWN_FUNDS["properties"]["daily_income"],
        "custodian_product": _CUSTODIAN_REF,
        "cash_share": _CASH_SHARE,
        "claim_ref": _CLAIM_REF,
        "clear": array_of(
            enum(_OWN_FUNDS_CLEARABLE),
            f"Optional fields to remove from own_funds: claim_ref (the claim then has the default "
            f"reference '{DEFAULT_POP_CLAIM_REF}')"),
    },
    required=("pop_id",),
    companions=(
        "a Pop with no own_funds yet needs both opening_amount and daily_income",
        "cash_share is required with custodian_product; unbind with unbind_pop_custodian",
        _OPENING_COMPANION,
    ),
    codes=_OWN_FUNDS_CODES,
)
def set_own_funds(ctx: OpContext, args: dict[str, Any]) -> None:
    clear = list(args.get("clear") or [])
    both = [name for name in clear if args.get(name) is not None]
    if both:
        raise OperationError(
            "invalid_argument", f"set_own_funds: {both} cannot be both set and cleared",
            details={"argument": "clear", "fields": both})
    if not clear:
        d.require_any(args, _OWN_FUNDS_FIELDS, "set_own_funds")
    pop = d.require_pop(ctx.doc, args["pop_id"])
    before = _claim_state(ctx.doc, pop)
    _write_own_funds(ctx, pop, args, "set_own_funds")
    if _claim_state(ctx.doc, pop) != before:
        _note_stale_claim_row(ctx, pop, before)
        _defer_claim_opening(ctx, args["pop_id"], "set_own_funds")


@operation(
    "bind_pop_custodian",
    group="pops",
    summary=(
        "Bind a Pop to a custodian: own_funds.custodian_product, cash_share and optional claim_ref. "
        "With cash_share below 1 the same batch sets the Pop's deposit opening row on that custodian."
    ),
    params={
        "pop_id": _POP_ID,
        "custodian_product": _CUSTODIAN_REF,
        "cash_share": _CASH_SHARE,
        "claim_ref": _CLAIM_REF,
    },
    required=("pop_id", "custodian_product", "cash_share"),
    companions=(_OPENING_COMPANION, _RAIL_DEBTOR_COMPANION),
    codes=(
        "E_CUSTODIAN_INVALID", "E_CASH_SHARE_INVALID", "E_CLAIM_REF_INVALID",
        "E_POP_CLAIM_OPENING_INVALID", "E_CUSTODIAN_CASH_SHORT", "E_CLAIM_OPENING_CURRENCY_INVALID",
        "E_POP_SETTLEMENT_INVALID",
    ),
)
def bind_pop_custodian(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    before = _claim_state(ctx.doc, pop)
    _write_own_funds(ctx, pop, args, "bind_pop_custodian")
    _note_stale_claim_row(ctx, pop, before)
    _defer_claim_opening(ctx, args["pop_id"], "bind_pop_custodian")


@operation(
    "unbind_pop_custodian",
    group="pops",
    summary=(
        "Unbind a Pop from its custodian: clears own_funds.custodian_product, sets cash_share to 1 "
        "and removes the Pop's deposit opening row on that custodian when one exists."
    ),
    params={"pop_id": _POP_ID},
    required=("pop_id",),
    companions=(_RAIL_DEBTOR_COMPANION,),
    codes=(
        "E_CASH_SHARE_INVALID", "E_POP_CLAIM_OPENING_INVALID", "E_CLAIM_REF_INVALID",
        "E_POP_SETTLEMENT_INVALID",
    ),
)
def unbind_pop_custodian(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    pop_id = args["pop_id"]
    pop = d.require_pop(doc, pop_id)
    own = _own_funds(pop)
    ref = _custodian_of(own)
    if own is None or ref is None:
        raise OperationError(
            "nothing_to_change", f"unbind_pop_custodian: Pop '{pop_id}' binds no custodian",
            details={"pop_id": pop_id})
    claim_ref = _claim_ref(own)
    found = d.find_product(doc, ref.get("product_id"), ref.get("vendor_id"))
    if found is not None and isinstance(found[1].get("deposit_opening_balances"), list):
        rows = found[1]["deposit_opening_balances"]
        for row in _claim_rows(found[1], pop_id, claim_ref):
            rows.remove(row)
            ctx.will_remove(
                "deposit_opening", f"{pop_id}/{claim_ref}",
                f"world.vendor_agents[{found[0].get('vendor_id')}].products[{found[1].get('product_id')}]"
                f".deposit_opening_balances[{pop_id}/{claim_ref}]",
                "an unbanked Pop opens with no claim; the row would name a claim no holder declares")
    del own["custodian_product"]
    own["cash_share"] = 1.0
    _own_funds_facts(ctx, pop)


# -------------------------------------------------------------- spending needs


@operation(
    "create_spending_need",
    group="pops",
    summary="Add a spending need (geography, category, presence) with its share and avg_ticket to a Pop.",
    params={
        "pop_id": _POP_ID,
        "geography": _GEOGRAPHY, "category": _CATEGORY, "presence": _PRESENCE,
        "share": _NEED_SHARE, "avg_ticket": _AVG_TICKET,
    },
    required=("pop_id",) + _NEED_FIELDS,
    companions=(_NEED_COMPANION,),
    codes=("E_SPENDING_NEEDS_INVALID", "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH"),
)
def create_spending_need(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    _add_need(ctx, pop, args, "create_spending_need")
    _defer_need_shares(ctx, args["pop_id"], "create_spending_need")


@operation(
    "update_spending_need",
    group="pops",
    summary=(
        "Change one spending need of a Pop, addressed by its key (geography, category, presence): "
        "share, avg_ticket, or the key itself."
    ),
    params={
        "pop_id": _POP_ID,
        "geography": described(_GEOGRAPHY, "geography of the need to change (part of its key)"),
        "category": described(_CATEGORY, "category of the need to change (part of its key)"),
        "presence": described(_PRESENCE, "presence of the need to change (part of its key)"),
        "share": _NEED_SHARE,
        "avg_ticket": _AVG_TICKET,
        "new_geography": described(_GEOGRAPHY, "new spending_needs[].geography"),
        "new_category": described(_CATEGORY, "new spending_needs[].category"),
        "new_presence": described(_PRESENCE, "new spending_needs[].presence"),
    },
    required=("pop_id",) + _NEED_KEY,
    companions=(_NEED_COMPANION,),
    codes=("E_SPENDING_NEEDS_INVALID", "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH"),
)
def update_spending_need(ctx: OpContext, args: dict[str, Any]) -> None:
    fields = ("share", "avg_ticket", "new_geography", "new_category", "new_presence")
    d.require_any(args, fields, "update_spending_need")
    pop = d.require_pop(ctx.doc, args["pop_id"])
    need = _require_need(pop, args)
    if args.get("new_category") is not None:
        d.require_id(args["new_category"], "update_spending_need: new_category")
    new_key = tuple(
        args[f"new_{part}"] if args.get(f"new_{part}") is not None else need.get(part)
        for part in _NEED_KEY)
    if new_key != _need_key(need):
        if _find_need(pop, new_key) is not None:
            raise OperationError(
                "id_in_use",
                f"update_spending_need: Pop '{args['pop_id']}' already has the spending need "
                f"{'/'.join(str(k) for k in new_key)}",
                details={"kind": "spending need", "id": "/".join(str(k) for k in new_key),
                         "pop_id": args["pop_id"]})
        for part, value in zip(_NEED_KEY, new_key):
            need[part] = value
    if args.get("share") is not None:
        need["share"] = args["share"]
    if args.get("avg_ticket") is not None:
        need["avg_ticket"] = d.money_value(
            ctx.doc, args["avg_ticket"], need.get("avg_ticket"), field="avg_ticket")
    _defer_need_shares(ctx, args["pop_id"], "update_spending_need")


@operation(
    "delete_spending_need",
    group="pops",
    summary="Remove one spending need of a Pop, addressed by its key (geography, category, presence).",
    params={
        "pop_id": _POP_ID,
        "geography": described(_GEOGRAPHY, "geography of the need to remove (part of its key)"),
        "category": described(_CATEGORY, "category of the need to remove (part of its key)"),
        "presence": described(_PRESENCE, "presence of the need to remove (part of its key)"),
    },
    required=("pop_id",) + _NEED_KEY,
    companions=(_NEED_COMPANION, "a Pop keeps at least one spending need"),
    codes=("E_SPENDING_NEEDS_INVALID",),
)
def delete_spending_need(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    need = _require_need(pop, args)
    _pop_list(pop, "spending_needs").remove(need)
    _defer_need_shares(ctx, args["pop_id"], "delete_spending_need")


# --------------------------------------------------------------- product links

_LINK_ADDRESS = {
    "pop_id": _POP_ID,
    "vendor_id": _LINK_VENDOR,
}


@operation(
    "create_product_link",
    group="pops",
    summary=(
        "Link a Pop to an instrument it holds: known, onboarded_count, load target, load and "
        "withdraw cadence, opening balance and attrition."
    ),
    params={
        **_LINK_ADDRESS,
        "product_id": _instrument("product_id of the instrument; the product exists"),
        **_PRODUCT_LINK_PARAMS,
    },
    required=("pop_id", "product_id"),
    companions=(
        "an opening_balance above 0 needs a balance_container_ref on the instrument and is covered "
        "by the issuer's customer_funds_cash_container opening (set_container_opening)",
    ),
    codes=(
        "E_LINK_TARGET_MISSING", "E_ONBOARDED_COUNT_INVALID", "E_POP_LINK_AMOUNT_INVALID",
        "E_FUNDING_CADENCE_INVALID", "E_ATTRITION_OUT_OF_RANGE", "E_RATE_OUT_OF_RANGE",
        "E_OPENING_BALANCE_WITHOUT_CONTAINER", "E_OPENING_CASH_SHORT",
        "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
    ),
)
def create_product_link(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    _add_product_link(ctx, pop, args, "create_product_link")


@operation(
    "update_product_link",
    group="pops",
    summary=(
        "Change one product link of a Pop, addressed by the instrument (vendor_id, product_id): "
        "known, onboarded_count, load target, cadence, opening balance, attrition."
    ),
    params={
        **_LINK_ADDRESS,
        "product_id": _linked("product_link", "product_id of the linked instrument"),
        **_PRODUCT_LINK_PARAMS,
    },
    required=("pop_id", "product_id"),
    companions=(
        "an opening_balance above 0 needs a balance_container_ref on the instrument and is covered "
        "by the issuer's customer_funds_cash_container opening (set_container_opening)",
    ),
    codes=(
        "E_ONBOARDED_COUNT_INVALID", "E_POP_LINK_AMOUNT_INVALID", "E_FUNDING_CADENCE_INVALID",
        "E_ATTRITION_OUT_OF_RANGE", "E_OPENING_BALANCE_WITHOUT_CONTAINER", "E_OPENING_CASH_SHORT",
        "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
    ),
)
def update_product_link(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, _PRODUCT_LINK_FIELDS, "update_product_link")
    pop = d.require_pop(ctx.doc, args["pop_id"])
    link = _require_link(pop, "product_links", "product link", args)
    for key in _PRODUCT_LINK_FIELDS:
        if args.get(key) is None:
            continue
        link[key] = (d.money_value(ctx.doc, args[key], link.get(key), field=key)
                     if key in _PRODUCT_LINK_MONEY else args[key])
    if args.get("opening_balance") is not None:
        _opening_balance_fact(ctx, pop, link)
    if args.get("load_target_amount") is not None:
        _load_fact(ctx, pop, link, "update_product_link")


@operation(
    "delete_product_link",
    group="pops",
    summary="Remove one product link of a Pop, addressed by the instrument (vendor_id, product_id).",
    params={
        **_LINK_ADDRESS,
        "product_id": _linked("product_link", "product_id of the linked instrument"),
    },
    required=("pop_id", "product_id"),
    codes=("E_LINK_TARGET_MISSING", "E_OPENING_CASH_SHORT"),
)
def delete_product_link(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    link = _require_link(pop, "product_links", "product link", args)
    _pop_list(pop, "product_links").remove(link)


# --------------------------------------------------------------- channel links


@operation(
    "create_channel_link",
    group="pops",
    summary="Link a Pop to a channel (SinkChannelProduct) it spends at, with known and spend_share.",
    params={
        **_LINK_ADDRESS,
        "product_id": _channel("product_id of the channel; an existing SinkChannelProduct"),
        **_CHANNEL_LINK_PARAMS,
    },
    required=("pop_id", "product_id", "spend_share"),
    companions=(_CHANNEL_COMPANION,),
    codes=(
        "E_CHANNEL_LINK_TARGET_MISSING", "E_CHANNEL_LINK_CLASS_INVALID", "E_CHANNEL_LINK_DUPLICATE",
        "E_CHANNEL_SHARE_INVALID",
    ),
)
def create_channel_link(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    _add_channel_link(ctx, pop, args, "create_channel_link")
    _defer_channel_shares(ctx, args["pop_id"], "create_channel_link")


@operation(
    "update_channel_link",
    group="pops",
    summary="Change one channel link of a Pop, addressed by the channel (vendor_id, product_id): known, spend_share.",
    params={
        **_LINK_ADDRESS,
        "product_id": _linked("channel_link", "product_id of the linked channel"),
        **_CHANNEL_LINK_PARAMS,
    },
    required=("pop_id", "product_id"),
    companions=(_CHANNEL_COMPANION,),
    codes=("E_CHANNEL_SHARE_INVALID",),
)
def update_channel_link(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, _CHANNEL_LINK_FIELDS, "update_channel_link")
    pop = d.require_pop(ctx.doc, args["pop_id"])
    link = _require_link(pop, "channel_links", "channel link", args)
    d.set_fields(link, args, _CHANNEL_LINK_FIELDS)
    _defer_channel_shares(ctx, args["pop_id"], "update_channel_link")


@operation(
    "delete_channel_link",
    group="pops",
    summary="Remove one channel link of a Pop, addressed by the channel (vendor_id, product_id).",
    params={
        **_LINK_ADDRESS,
        "product_id": _linked("channel_link", "product_id of the linked channel"),
    },
    required=("pop_id", "product_id"),
    codes=("E_CHANNEL_LINK_TARGET_MISSING",),
)
def delete_channel_link(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    link = _require_link(pop, "channel_links", "channel link", args)
    _pop_list(pop, "channel_links").remove(link)
