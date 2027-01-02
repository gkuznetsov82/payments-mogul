"""Companion fixes a preview offers (spec 97 §Companion fixes, ADR-0012
decisions 28, 34 and 38).

`companion_fixes(before, after, validation, renames)` is computed on the
document the whole batch leaves. An entry is a list of catalog operations the
author may add to the same batch; the editor never applies one unasked. Every
entry is `{fix_id, kind, code, text, operations}`:

- `kind: "fix"` repairs the loader code `code`. A fix changes who is named
  on a contract and opens no money.
- `kind: "offer"` is an optional change the loader does not ask for; its
  `code` is null. A document whose offer the author leaves alone stays as it
  is written.

`withheld_fixes(before, after, validation, renames)` lists, as
`{code, reason, text}`, the sides a fix was kept from because the role it
would bind would add a product to the settlement chain of an instrument
(decision 38). It is filled whether or not a fix repairs other sides.

There is one fix per loader code, and only for a code the validation of the
previewed document reports:

`E_INVOICE_PARTY_PRODUCT_MISSING` (ADR-0008 decision 86)
    A vendor owned one product before the batch and owns more after it, and
    a fee or settlement-demand side names that vendor through a role bound
    with `agent_id` alone. A vendor or a product the batch renamed is the
    same vendor and the same product: `renames` says which id each has now.
    Each such side is pointed at a role that names a product.

    A side written as a bound role is read on every product that binds its
    profile. A side written as `ctx.instrument.<role>` is read on every
    instrument that binds `<role>`: the products of an instrument class and
    the products a Pop links. On each of those products the product such a
    side stands for is:

    - the side already names a product there (a `product_id` selector, the
      fee's `beneficiary_product_role`, or `local` in a bound role): that
      product;
    - the side names a vendor alone that owns one product: that product,
      which is where the payment lands at run time;
    - the side names alone a vendor the batch gave more products: the
      product the vendor owned before the batch. On a product the batch
      added to that same vendor it is that product itself, the one that
      accrues the item or the instrument of the intent: nothing paid or was
      received for it before;
    - anything else (an unbound role, a vendor that already owned several
      products, an agent that is no vendor, `local` read through the
      instrument): not known, and the side gets no fix.

    The role is one every such product already binds to its product, or a
    new name bound on each of them with `set_role_binding`. The original
    role is left as it was. A bound side is set to the role, a
    `ctx.instrument.<role>` side to `ctx.instrument.<that role>`. The
    beneficiary of a fee keeps its role and is given
    `beneficiary_product_role`. Any other context reference names its party
    for an intent and is never such a side. A side that is such a side and
    gets no fix is named in the text of the fix when the fix repairs another
    side. When it repairs none, no fix is offered and the loader's error
    stands, with nothing naming the side.

    A new role is never bound on an instrument when it would name a product
    the instrument does not name yet. When a settlement demand is paid, the
    items it triggers run at every product the instrument of its chain names
    by `product_id`. A role that adds a product there makes that product's
    profile run for the instrument's demands too, so the product would no
    longer pay and receive as before the batch. Such a side gets no fix, and
    is named as the paragraph above says. A role that names the instrument
    itself, or a product the instrument already names by `product_id`, adds
    nothing and is bound.

`E_POP_SETTLEMENT_INVALID`
    The debtor of a rail's `sd_load_pop_to_rail` is out of step with whether
    any Pop binds a custodian. The fix is the switch `kit_bank_pop` makes
    itself: `load_payer` and the `Load-Funding` triggers once a Pop is
    banked, `ctx.pop` when none is.

The offer (decision 34)
    A custodian forwards a banked `Load` to the rail as `Load-Funding`. The
    kit and the debtor fix add that trigger to `sd_load_pop_to_rail` and to
    `fee_funding_rail_load`, the two contracts the loader requires it on. Any
    other fee of a rail profile (a profile that authors
    `sd_load_pop_to_rail`) whose triggers include `Load` and omit
    `Load-Funding` does not accrue on a banked load. Each such fee is one
    offer: `update_fee` with its triggers plus `Load-Funding`. It is offered
    while a Pop of the document the batch leaves binds a custodian, and

    - no Pop bound one before the batch, or
    - the batch created or changed that rail profile (its fees included), or
    - the debtor fix to `load_payer` is offered in the same preview.

    So an author who left a fee for unbanked loads only is not asked again
    by an edit elsewhere. The offer changes no opening amount and no payment
    source.

Everything is read from the two documents. A draft may hold anything, so
every reader passes over what is not the shape chapter 40 gives it.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterator, Optional

from engine.config.models import (
    CONTEXT_REF_PREFIX,
    CTX_POP_PLACEHOLDER,
    FEE_FUNDING_RAIL_LOAD,
    FUNDING_RAIL_ROLE,
    INSTRUMENT_PRODUCT_CLASSES,
    LOAD_FUNDING_INTENT_ID,
    LOAD_PAYER_ROLE,
    SD_LOAD_POP_TO_RAIL,
)
from engine.world_builder.editor import document as d


logger = logging.getLogger(__name__)

PARTY_PRODUCT_MISSING = "E_INVOICE_PARTY_PRODUCT_MISSING"
POP_SETTLEMENT_INVALID = "E_POP_SETTLEMENT_INVALID"

# Spec 40 §Intent of payer_role: a fee that authors no `payer_role` is paid by
# the role the product binds under the field's own name.
_IMPLIED_PAYER_ROLE = "payer_role"

_ROLE_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
# Spec 40 §Context role references: `ctx.instrument.<role>` is `<role>` as
# the instrument product of the intent binds it.
_INSTRUMENT_ROLE_PREFIX = CONTEXT_REF_PREFIX + "instrument."
_NOT_A_ROLE_CHAR_RE = re.compile(r"[^a-zA-Z0-9_]")


#: `kind` of an entry of `companion_fixes[]`.
KIND_FIX = "fix"
KIND_OFFER = "offer"


def of_kind(entries: Any, kind: str) -> list[dict[str, Any]]:
    """The entries of a `companion_fixes[]` list of one kind. Every entry
    carries its `kind`; nothing else is read as one."""
    return [entry for entry in entries if isinstance(entry, dict) and entry.get("kind") == kind] \
        if isinstance(entries, list) else []

#: `reason` of a withheld fix: the role the fix would bind on an instrument
#: names a product the instrument does not name yet.
WOULD_ADD_PRODUCT_TO_SETTLEMENT_CHAIN = "would_add_product_to_settlement_chain"

# The root a Pop emits to fund an instrument (spec 40): the id an unbanked
# load reaches the rail under. A banked one arrives as `Load-Funding`.
_LOAD_ROOT = "Load"
_LOAD_FUNDING_OFFER = "load_funding_trigger"


def companion_fixes(before: Optional[dict[str, Any]], after: dict[str, Any],
                    validation: dict[str, Any], renames: Any) -> list[dict[str, Any]]:
    """The fixes and the offers of the document a batch leaves: `before` is
    the session document, `after` the document of the preview, `validation`
    the loader's answer on `after`. `renames` is the batch's record of the ids
    it renamed (`OpContext.renames`, asked for the id a product of `before`
    has in `after`); an empty record (`registry.NO_RENAMES`) when the batch
    renamed nothing. Fixes come first, then offers. Empty when no rule of spec
    97 §Companion fixes applies. Never raises on a malformed draft."""
    return _findings(before, after, validation, renames)[0]


def withheld_fixes(before: Optional[dict[str, Any]], after: dict[str, Any],
                   validation: dict[str, Any], renames: Any) -> list[dict[str, Any]]:
    """The fixes the document a batch leaves does not get, with the reason:
    one `{code, reason, text}` per loader code whose fix was kept from some
    contract side because the role it would bind would add a product to the
    settlement chain of an instrument. Same arguments as `companion_fixes`.
    Empty when nothing was withheld. Never raises on a malformed draft."""
    return _findings(before, after, validation, renames)[1]


def _findings(before: Any, after: Any, validation: Any,
              renames: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """`(companion fixes and offers, withheld fixes)`."""
    if not isinstance(after, dict):
        return [], []
    codes = _reported_codes(validation)
    fixes: list[dict[str, Any]] = []
    withheld: list[dict[str, Any]] = []

    def guarded(what: str, rule: Any, nothing: Any) -> Any:
        try:
            return rule()
        except Exception as exc:  # noqa: BLE001 - a draft may hold anything; nothing is offered
            logger.warning("no companion %s: the draft could not be read (%s: %s)",
                           what, type(exc).__name__, exc)
            return nothing

    if PARTY_PRODUCT_MISSING in codes:
        fix, kept_off = guarded(f"fix for {PARTY_PRODUCT_MISSING}",
                                lambda: _party_product_findings(before, after, renames), (None, []))
        if fix is not None:
            fixes.append(fix)
        if kept_off:
            withheld.append(_withheld(PARTY_PRODUCT_MISSING, kept_off))
    debtor_fix = None
    if POP_SETTLEMENT_INVALID in codes:
        debtor_fix = guarded(f"fix for {POP_SETTLEMENT_INVALID}",
                             lambda: _load_debtor_fix(before, after), None)
        if debtor_fix is not None:
            fixes.append(debtor_fix)
    to_load_payer = (debtor_fix is not None
                     and debtor_fix["fix_id"] == f"{POP_SETTLEMENT_INVALID}:{LOAD_PAYER_ROLE}")
    fixes.extend(guarded("offer", lambda: _load_fee_offers(before, after, renames, to_load_payer), []))
    return fixes, withheld


def _withheld(code: str, sides: list[str]) -> dict[str, Any]:
    """The entry of `withheld_fixes[]` for the sides the chain rule kept a
    fix from."""
    those = "that side" if len(sides) == 1 else "those sides"
    return {
        "code": code,
        "reason": WOULD_ADD_PRODUCT_TO_SETTLEMENT_CHAIN,
        "text": (
            f"No fix is offered for {'; '.join(sides)}: the role a fix would bind on an instrument "
            "would name a product that instrument does not name yet, and the items a paid "
            "settlement demand triggers run at every product the instrument names by product_id, "
            "so the new role would add that product to the settlement chain of the instrument. "
            f"{code} stands for {those} until the side names its product another way."),
    }


def _reported_codes(validation: Any) -> set[str]:
    errors = validation.get("errors") if isinstance(validation, dict) else None
    if not isinstance(errors, list):
        return set()
    return {e["code"] for e in errors if isinstance(e, dict) and isinstance(e.get("code"), str)}


def _op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def _text_id(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and value else None


# --------------------------------------------------------------- the world


class _World:
    """Who owns which product in a draft, by the ids the draft authors."""

    def __init__(self, doc: Any) -> None:
        self.products: list[tuple[str, dict[str, Any]]] = []
        self.owned: dict[str, list[str]] = {}
        if not isinstance(doc, dict):
            return
        for vendor in d.vendors(doc):
            vendor_id = _text_id(vendor.get("vendor_id")) if isinstance(vendor, dict) else None
            if vendor_id is None:
                continue
            owned = self.owned.setdefault(vendor_id, [])
            for product in d.products_of(vendor):
                product_id = _text_id(product.get("product_id")) if isinstance(product, dict) else None
                if product_id is None:
                    continue
                owned.append(product_id)
                self.products.append((vendor_id, product))

    def owners_of(self, product_id: str, agent_id: Optional[str] = None) -> list[str]:
        return [vendor_id for vendor_id, product in self.products
                if product.get("product_id") == product_id
                and (agent_id is None or vendor_id == agent_id)]

    def binding(self, profile_id: str) -> list[tuple[str, dict[str, Any]]]:
        """The products that bind a profile, in authored order."""
        return [(vendor_id, product) for vendor_id, product in self.products
                if product.get("pipeline_profile_id") == profile_id]


def _selector(product: dict[str, Any], role: Any) -> Any:
    return d.entity_roles(product).get(role) if isinstance(role, str) else None


def _selector_parts(selector: Any) -> Optional[tuple[Optional[str], Optional[str], bool]]:
    """`(agent_id, product_id, local)` of an `entity_roles` entry in a form
    chapter 40 allows, else None."""
    if not isinstance(selector, dict):
        return None
    agent_id, product_id, local = selector.get("agent_id"), selector.get("product_id"), selector.get("local")
    if agent_id is not None and not _text_id(agent_id):
        return None
    if product_id is not None and not _text_id(product_id):
        return None
    if local is not None and not isinstance(local, bool):
        return None
    if local:
        return None if (agent_id or product_id) else (None, None, True)
    if not agent_id and not product_id:
        return None
    return agent_id, product_id, False


# ------------------------------------------------- E_INVOICE_PARTY_PRODUCT_MISSING


class _Side:
    """One side of a fee or a settlement demand of a profile."""

    def __init__(self, profile_id: str, kind: str, contract_id: str, field: str, role: str,
                 product_field_role: Optional[str] = None) -> None:
        self.profile_id = profile_id
        self.kind = kind                    # "fee" | "settlement_demand"
        self.contract_id = contract_id
        self.field = field                  # the field that authors the role
        self.role = role
        # A fee's `beneficiary_product_role`, the field that names the
        # beneficiary's product when the beneficiary role does not.
        self.product_field_role = product_field_role
        self.is_beneficiary = field == "beneficiary_role"

    @property
    def written_field(self) -> str:
        """The field the fix writes: the beneficiary of a fee keeps its role
        and names its product through `beneficiary_product_role`."""
        return "beneficiary_product_role" if self.is_beneficiary else self.field

    def label(self) -> str:
        noun = "fee" if self.kind == "fee" else "settlement demand"
        return f"{noun} '{self.contract_id}' {self.field}"


def _sides(profile: dict[str, Any], profile_id: str) -> Iterator[_Side]:
    for _, fee in d.iter_fees(profile):
        fee_id = _text_id(fee.get("fee_id"))
        if fee_id is None:
            continue
        beneficiary, product_field_role = fee.get("beneficiary_role"), fee.get("beneficiary_product_role")
        if _text_id(beneficiary) and (product_field_role is None or _text_id(product_field_role)):
            yield _Side(profile_id, "fee", fee_id, "beneficiary_role", beneficiary, product_field_role)
        payer = fee.get("payer_role")
        if payer is None or _text_id(payer):
            yield _Side(profile_id, "fee", fee_id, "payer_role", payer or _IMPLIED_PAYER_ROLE)
    for _, demand in d.iter_demands(profile):
        demand_id = _text_id(demand.get("settlement_demand_id"))
        if demand_id is None:
            continue
        for field in ("creditor_role", "debtor_role"):
            if _text_id(demand.get(field)):
                yield _Side(profile_id, "settlement_demand", demand_id, field, demand[field])


# How a side's reference is written (spec 40 §Context role references).
_BOUND = "bound"                # a role of the product that binds the profile
_INSTRUMENT_ROLE = "instrument"   # `ctx.instrument.<role>`: a role of the instrument of the intent
_CONTEXT = "context"            # any other context reference: its party is told by the intent


def _reference(ref: str) -> tuple[str, str]:
    """`(how it is written, the role name read)` of a role reference."""
    if not ref.startswith(CONTEXT_REF_PREFIX):
        return _BOUND, ref
    if ref.startswith(_INSTRUMENT_ROLE_PREFIX) and _ROLE_NAME_RE.match(ref[len(_INSTRUMENT_ROLE_PREFIX):]):
        return _INSTRUMENT_ROLE, ref[len(_INSTRUMENT_ROLE_PREFIX):]
    return _CONTEXT, ref


class _Plan:
    """What the fix does with one side that names a grown vendor alone."""

    def __init__(self, vendors: set[str], written: str, where: list[tuple[str, dict[str, Any]]],
                 targets: tuple[str, ...]) -> None:
        self.vendors = vendors
        # How the side is written: `_BOUND` or `_INSTRUMENT_ROLE`.
        self.written = written
        # The products the side's role is read on, and the product the side
        # stands for on each. No target: a product is not known, and the side
        # gets no fix.
        self.where = where
        self.targets = targets

    @property
    def key(self) -> tuple[Any, ...]:
        """Sides with the same key take the same role."""
        return (self.written, tuple((vendor_id, product["product_id"]) for vendor_id, product in self.where),
                self.targets)

    def reference(self, role: str) -> str:
        """The reference the side is set to for a role of `where`."""
        return _INSTRUMENT_ROLE_PREFIX + role if self.written == _INSTRUMENT_ROLE else role


class _PartyProducts:
    """The sides a grown vendor leaves without a product, and the role that
    names the product on each."""

    def __init__(self, before: Any, after: dict[str, Any], renames: Any) -> None:
        self.after = _World(after)
        # Vendors that owned one product before the batch and own more after
        # it, with that product, both by the id they have after the batch.
        self.grown: dict[str, str] = {}
        for vendor_id, was in _World(before).owned.items():
            if len(was) != 1:
                continue
            now_vendor, now_product = renames.product(was[0], vendor_id)
            owned = self.after.owned.get(now_vendor) if _text_id(now_vendor) else None
            if owned is not None and len(owned) > 1 and owned.count(now_product) == 1:
                self.grown[now_vendor] = now_product
        # The products an intent can carry as its instrument: those of an
        # instrument class, and those a Pop links.
        linked = [(link.get("vendor_id"), link.get("product_id"))
                  for pop in d.pops(after) for link in d.rows(pop, "product_links")]
        self.instruments = [
            (vendor_id, product) for vendor_id, product in self.after.products
            if product.get("product_class") in INSTRUMENT_PRODUCT_CLASSES
            or (vendor_id, product["product_id"]) in linked]

    def _read_on(self, written: str, role: str, profile_id: str) -> list[tuple[str, dict[str, Any]]]:
        """The products a role is read on: every product that binds the
        profile for a bound role, every instrument that binds the role for
        `ctx.instrument.<role>`."""
        if written == _BOUND:
            return self.after.binding(profile_id)
        return [(vendor_id, product) for vendor_id, product in self.instruments
                if role in d.entity_roles(product)]

    # What a role names on one product: ("product", product_id), ("vendor",
    # vendor_id) for a vendor named alone, or None when it cannot be told.

    def _named(self, product: dict[str, Any], role: str, written: str) -> Optional[tuple[str, str]]:
        parts = _selector_parts(_selector(product, role))
        if parts is None:
            return None
        agent_id, product_id, local = parts
        if local:
            # `local` is the product that accrues the item. Read through the
            # instrument, no role of the instrument can name that product.
            return ("product", product["product_id"]) if written == _BOUND else None
        if product_id:
            return ("product", product_id) if len(self.after.owners_of(product_id, agent_id)) == 1 else None
        return ("vendor", agent_id) if agent_id in self.after.owned else None

    def _stands_for(self, named: Optional[tuple[str, str]], vendor_id: str,
                    product: dict[str, Any]) -> Optional[str]:
        """The product a side stands for on one product its role is read on."""
        if named is None:
            return None
        what, party = named
        if what == "product":
            target = party
        else:
            owned = self.after.owned.get(party) or []
            original = self.grown.get(party)
            if len(owned) == 1:
                target = owned[0]
            elif original is None:
                return None
            elif vendor_id == party and product["product_id"] != original:
                target = product["product_id"]
            else:
                target = original
        # A role names it by `product_id`, so the id is one product's.
        return target if len(self.after.owners_of(target)) == 1 else None

    def _names_grown(self, named: Optional[tuple[str, str]]) -> bool:
        return named is not None and named[0] == "vendor" and named[1] in self.grown

    def plan(self, side: _Side) -> Optional[_Plan]:
        """For a side that names a grown vendor alone on some product its
        role is read on: those vendors, and the product the side stands for
        on every such product. None when the side is not such a side."""
        written, role = _reference(side.role)
        through_written, through_role = written, None
        if side.is_beneficiary and side.product_field_role is not None:
            through_written, through_role = _reference(side.product_field_role)
        if _CONTEXT in (written, through_written):
            return None
        where = self._read_on(written, role, side.profile_id)
        if through_written != written:
            # A beneficiary whose role is read on the binding product and
            # whose product role on the instrument, or the reverse: no one
            # role names its product, so it is such a side and gets no fix
            # when the loader can meet it with a vendor alone.
            alone = [self._named(product, role, written) for _, product in where]
            through_names = [self._named(product, through_role, through_written) for _, product
                             in self._read_on(through_written, through_role, side.profile_id)]
            vendors = {named[1] for named in alone if self._names_grown(named)}
            unnamed = any(named is None or named[0] != "product" for named in through_names)
            return _Plan(vendors, written, [], ()) if vendors and unnamed else None
        vendors = set()
        targets: list[str] = []
        for vendor_id, product in where:
            named = self._named(product, role, written)
            if through_role is not None:
                # The product role names the beneficiary's product when it
                # names one; a product role that names a vendor alone names
                # none.
                through = self._named(product, through_role, written)
                if through is None or named is None:
                    named = None
                elif through[0] == "product":
                    named = through
            if self._names_grown(named):
                vendors.add(named[1])
            target = self._stands_for(named, vendor_id, product)
            if target is not None:
                targets.append(target)
        if not vendors:
            return None
        return _Plan(vendors, written, where, tuple(targets) if len(targets) == len(where) else ())

    def names_product(self, product: dict[str, Any], role: str, target: str, written: str) -> bool:
        parts = _selector_parts(_selector(product, role))
        if parts is None:
            return False
        agent_id, product_id, local = parts
        if local:
            return written == _BOUND and product["product_id"] == target
        return product_id == target and len(self.after.owners_of(product_id, agent_id)) == 1

    def new_role_joins_a_chain(self, plan: _Plan) -> bool:
        """Whether a role bound new on the products of the plan would give
        an instrument a product it does not name yet. The items a paid
        demand triggers run at every product the instrument of its chain
        names by `product_id`, so that product's profile would run for the
        instrument's demands too."""
        for (_, product), target in zip(plan.where, plan.targets):
            if target == product["product_id"]:
                continue
            if not any(product is instrument for _, instrument in self.instruments):
                continue
            if not any(self._names_by_product_id(selector, target)
                       for selector in d.entity_roles(product).values()):
                return True
        return False

    def _names_by_product_id(self, selector: Any, target: str) -> bool:
        parts = _selector_parts(selector)
        if parts is None or parts[2]:
            return False
        agent_id, product_id, _ = parts
        return product_id == target and len(self.after.owners_of(product_id, agent_id)) == 1

    def role_that_names(self, plan: _Plan) -> Optional[str]:
        """A role every product of the plan already binds to its product,
        under a name the side can be set to."""
        usable = ((lambda name: _ROLE_NAME_RE.match(name)) if plan.written == _INSTRUMENT_ROLE
                  else (lambda name: not name.startswith(CONTEXT_REF_PREFIX)))
        return next(
            (name for name in d.entity_roles(plan.where[0][1])
             if isinstance(name, str) and usable(name)
             and all(self.names_product(product, name, target, plan.written)
                     for (_, product), target in zip(plan.where, plan.targets))),
            None)


def _new_role_name(role: str, taken: set[str]) -> str:
    """A role name that is not taken, after the role it stands in for."""
    base = _NOT_A_ROLE_CHAR_RE.sub("_", role)
    if not _ROLE_NAME_RE.match(base):
        base = "role_" + base
    base += "_product"
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}_{n}"
    return name


def _party_product_fix(before: Any, after: dict[str, Any], renames: Any) -> Optional[dict[str, Any]]:
    """The fix for `E_INVOICE_PARTY_PRODUCT_MISSING`, or None."""
    return _party_product_findings(before, after, renames)[0]


def _party_product_findings(before: Any, after: dict[str, Any],
                            renames: Any) -> tuple[Optional[dict[str, Any]], list[str]]:
    """`(the fix or None, the sides kept off by the chain rule)`. The sides
    are named whether or not the fix repairs another side."""
    parties = _PartyProducts(before, after, renames)
    if not parties.grown:
        return None, []

    bindings: list[dict[str, Any]] = []
    party_ops: dict[tuple[str, str, str], dict[str, Any]] = {}
    repaired: list[str] = []
    left: list[str] = []
    # Sides a new role would repair only by adding a product to the chain of
    # an instrument.
    kept_off: list[str] = []
    vendors: set[str] = set()
    references_used: list[str] = []
    # One role per distinct set of products the sides stand for.
    chosen: dict[tuple[Any, ...], str] = {}
    # The new role names this fix binds, per product, and the role bound for
    # each set of products and what the sides stand for on them.
    new_names: dict[tuple[str, str], set[str]] = {}
    created: dict[tuple[Any, ...], str] = {}
    new_on_instruments = False
    for profile in d.profiles(after):
        profile_id = _text_id(profile.get("pipeline_profile_id")) if isinstance(profile, dict) else None
        if profile_id is None:
            continue
        for side in _sides(profile, profile_id):
            plan = parties.plan(side)
            if plan is None:
                continue
            where = f"{side.label()} of profile '{profile_id}'"
            if not plan.targets:
                left.append(where)
                continue
            role = chosen.get(plan.key)
            if role is None:
                role = parties.role_that_names(plan) or created.get(plan.key[1:])
                if role is None and parties.new_role_joins_a_chain(plan):
                    kept_off.append(where)
                    continue
                if role is None:
                    taken = {name for _, product in plan.where for name in d.entity_roles(product)
                             if isinstance(name, str)}
                    for vendor_id, product in plan.where:
                        taken |= new_names.get((vendor_id, product["product_id"]), set())
                    role = created[plan.key[1:]] = _new_role_name(_reference(side.role)[1], taken)
                    new_on_instruments |= plan.written == _INSTRUMENT_ROLE
                    for (vendor_id, product), target in zip(plan.where, plan.targets):
                        new_names.setdefault((vendor_id, product["product_id"]), set()).add(role)
                        bindings.append(_op(
                            "set_role_binding", vendor_id=vendor_id,
                            product_id=product["product_id"], role=role,
                            selector={"product_id": target}))
                chosen[plan.key] = role
            reference = plan.reference(role)
            id_field = "fee_id" if side.kind == "fee" else "settlement_demand_id"
            op_name = "set_fee_parties" if side.kind == "fee" else "set_demand_parties"
            call = party_ops.setdefault(
                (profile_id, side.kind, side.contract_id),
                _op(op_name, pipeline_profile_id=profile_id, **{id_field: side.contract_id}))
            call["args"][side.written_field] = reference
            repaired.append(where)
            vendors |= plan.vendors
            if reference not in references_used:
                references_used.append(reference)
    if not party_ops:
        return None, kept_off

    named = sorted(vendors)
    originals = ", ".join(f"'{parties.grown[v]}' of vendor '{v}'" for v in named)
    roles = ", ".join(f"'{r}'" for r in references_used)
    sides = ("1 contract side that names" if len(repaired) == 1
             else f"{len(repaired)} contract sides that name")
    at = (f"role {roles}, which names" if len(references_used) == 1
          else f"roles {roles}, which name")
    text = (
        f"Point {sides} a vendor alone ({'; '.join(repaired)}) at {at} "
        f"the product, so product {originals} pays and receives as before the batch"
    )
    if bindings:
        text += ("; a role that is new is bound with set_role_binding on every product that "
                 "binds the profile")
        if new_on_instruments:
            text += ", or on every instrument that binds the role a ctx.instrument side reads"
    if left:
        text += ("; no fix is offered where the product cannot be told on every product that "
                 "binds the profile, or on every instrument that binds the role a ctx.instrument "
                 f"side reads ({'; '.join(left)})")
    if kept_off:
        text += ("; no fix is offered where a new role on an instrument would name a product "
                 "that instrument does not name yet, because the items a paid settlement demand "
                 "triggers run at every product the instrument names by product_id, and that "
                 f"product would then settle the instrument's demands too ({'; '.join(kept_off)})")
    text += "."
    return {
        "fix_id": f"{PARTY_PRODUCT_MISSING}:{','.join(named)}",
        "kind": KIND_FIX,
        "code": PARTY_PRODUCT_MISSING,
        "text": text,
        "operations": [*bindings, *party_ops.values()],
    }, kept_off


# ------------------------------------------------------- E_POP_SETTLEMENT_INVALID


def _load_demands(doc: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    """`(profile_id, profile, demand)` of every profile that declares
    `sd_load_pop_to_rail`, in authored order."""
    out = []
    for profile in d.profiles(doc):
        profile_id = _text_id(profile.get("pipeline_profile_id")) if isinstance(profile, dict) else None
        if profile_id is None:
            continue
        found = d.find_demand(profile, SD_LOAD_POP_TO_RAIL)
        if found is not None:
            out.append((profile_id, profile, found[1]))
    return out


def _judged_rail_profiles(doc: dict[str, Any]) -> set[str]:
    """The profiles whose load demand the loader judges: the profile of the
    funding rail of every instrument that holds balances."""
    world = _World(doc)
    profile_ids = {_text_id(p.get("pipeline_profile_id")) for p in d.profiles(doc)
                   if isinstance(p, dict)} - {None}
    judged: set[str] = set()
    for _, product in world.products:
        if (product.get("product_class") not in INSTRUMENT_PRODUCT_CLASSES
                or product.get("balance_container_ref") is None
                or _text_id(product.get("pipeline_profile_id")) not in profile_ids):
            continue
        selector = _selector(product, FUNDING_RAIL_ROLE)
        rail_id = selector.get("product_id") if isinstance(selector, dict) else None
        rail = next((p for _, p in world.products if p.get("product_id") == rail_id), None) \
            if _text_id(rail_id) else None
        rail_profile = rail.get("pipeline_profile_id") if rail is not None else None
        if _text_id(rail_profile):
            judged.add(rail_profile)
    return judged


def _any_pop_banked(doc: dict[str, Any]) -> bool:
    return any(d.mapping(pop, "own_funds").get("custodian_product") is not None
               for pop in d.pops(doc) if isinstance(pop, dict))


def _triggers(contract: dict[str, Any]) -> Optional[list[Any]]:
    """`trigger_ids` of a contract; None when the draft holds no list there."""
    value = contract.get("trigger_ids")
    if value is None:
        return []
    return value if isinstance(value, list) else None


def _load_debtor_fix(before: Any, after: dict[str, Any]) -> Optional[dict[str, Any]]:
    banked = _any_pop_banked(after)
    stale, wanted = ((CTX_POP_PLACEHOLDER, LOAD_PAYER_ROLE) if banked
                     else (LOAD_PAYER_ROLE, CTX_POP_PLACEHOLDER))
    demands = _load_demands(after)
    judged = _judged_rail_profiles(after)
    if not any(profile_id in judged and demand.get("debtor_role") == stale
               for profile_id, _, demand in demands):
        return None

    operations: list[dict[str, Any]] = []
    switched: list[str] = []
    triggered: list[str] = []
    for profile_id, profile, demand in demands:
        if demand.get("debtor_role") == stale:
            operations.append(_op(
                "set_demand_parties", pipeline_profile_id=profile_id,
                settlement_demand_id=SD_LOAD_POP_TO_RAIL, debtor_role=wanted))
            switched.append(f"'{profile_id}'")
        if not banked:
            continue
        # A rail a banked Load reaches triggers on the forwarded intent
        # (`E_LOAD_FUNDING_UNTRIGGERED`), as `kit_bank_pop` writes it.
        triggers = _triggers(demand)
        if triggers is not None and LOAD_FUNDING_INTENT_ID not in triggers:
            operations.append(_op(
                "update_settlement_demand", pipeline_profile_id=profile_id,
                settlement_demand_id=SD_LOAD_POP_TO_RAIL,
                trigger_ids=[*triggers, LOAD_FUNDING_INTENT_ID]))
            triggered.append(f"{SD_LOAD_POP_TO_RAIL} of '{profile_id}'")
        fee = d.find_fee(profile, FEE_FUNDING_RAIL_LOAD)
        fee_triggers = _triggers(fee[1]) if fee is not None else None
        if fee_triggers is not None and LOAD_FUNDING_INTENT_ID not in fee_triggers:
            operations.append(_op(
                "update_fee", pipeline_profile_id=profile_id, fee_id=FEE_FUNDING_RAIL_LOAD,
                trigger_ids=[*fee_triggers, LOAD_FUNDING_INTENT_ID]))
            triggered.append(f"{FEE_FUNDING_RAIL_LOAD} of '{profile_id}'")

    profiles = ", ".join(switched)
    if banked:
        text = (
            f"A Pop binds a custodian: set the debtor of {SD_LOAD_POP_TO_RAIL} in profile "
            f"{profiles} to '{LOAD_PAYER_ROLE}', so a banked Load is paid by the Pop's custodian "
            f"from the Pop's claim, then cash, and an unbanked Load by the Pop's cash"
        )
        if triggered:
            text += (f"; {', '.join(triggered)} also trigger(s) on '{LOAD_FUNDING_INTENT_ID}', "
                     "the intent a custodian forwards a banked Load under")
        text += "."
    else:
        text = (
            f"No Pop binds a custodian: set the debtor of {SD_LOAD_POP_TO_RAIL} in profile "
            f"{profiles} to '{CTX_POP_PLACEHOLDER}', so a Load is paid by the Pop's cash; the "
            f"'{LOAD_FUNDING_INTENT_ID}' triggers stay."
        )
    return {
        "fix_id": f"{POP_SETTLEMENT_INVALID}:{wanted}",
        "kind": KIND_FIX,
        "code": POP_SETTLEMENT_INVALID,
        "text": text,
        "operations": operations,
    }


# ------------------------------------------- the Load-Funding offer (decision 34)


def _profile_before(before: Any, profile_id: str, renames: Any) -> Optional[dict[str, Any]]:
    """The profile of `before` that is profile `profile_id` of the document
    the batch leaves: the one of that id, or the one the batch renamed to it."""
    if not isinstance(before, dict):
        return None
    for profile in d.profiles(before):
        was = _text_id(profile.get("pipeline_profile_id")) if isinstance(profile, dict) else None
        if was is None:
            continue
        try:
            now = renames.of("profile", was)
        except Exception:  # noqa: BLE001 - a record that cannot be read renamed nothing
            now = was
        if now == profile_id:
            return profile
    return None


def _profile_changed(before: Any, profile_id: str, profile: dict[str, Any], renames: Any) -> bool:
    """Whether the batch created the profile or changed anything in it. Its
    own id is not counted: a renamed profile is the same profile."""
    was = _profile_before(before, profile_id, renames)
    if was is None:
        return True
    strip = lambda p: {key: value for key, value in p.items() if key != "pipeline_profile_id"}  # noqa: E731
    return strip(was) != strip(profile)


def _load_fee_offers(before: Any, after: dict[str, Any], renames: Any,
                     with_debtor_fix: bool) -> list[dict[str, Any]]:
    """One offer per fee of a rail profile that triggers on `Load` and not on
    `Load-Funding`, other than the fee the loader requires the trigger on.
    `with_debtor_fix`: the debtor fix to `load_payer` is offered beside."""
    if not _any_pop_banked(after):
        return []
    newly_banked = not (isinstance(before, dict) and _any_pop_banked(before))
    offers: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for profile_id, profile, _ in _load_demands(after):
        if not (newly_banked or with_debtor_fix or _profile_changed(before, profile_id, profile, renames)):
            continue
        for _, fee in d.iter_fees(profile):
            fee_id = _text_id(fee.get("fee_id"))
            triggers = _triggers(fee)
            if (fee_id is None or fee_id == FEE_FUNDING_RAIL_LOAD or (profile_id, fee_id) in seen
                    or triggers is None or not all(_text_id(t) for t in triggers)
                    or _LOAD_ROOT not in triggers or LOAD_FUNDING_INTENT_ID in triggers):
                continue
            seen.add((profile_id, fee_id))
            listed = ", ".join(f"'{t}'" for t in triggers)
            offers.append({
                "fix_id": f"{_LOAD_FUNDING_OFFER}:{profile_id}/{fee_id}",
                "kind": KIND_OFFER,
                "code": None,
                "text": (
                    f"Optional: fee '{fee_id}' of rail profile '{profile_id}' triggers on {listed} "
                    f"and not on '{LOAD_FUNDING_INTENT_ID}', the intent a custodian forwards a banked "
                    f"Load under, so it does not accrue on a banked load until '{LOAD_FUNDING_INTENT_ID}' "
                    "is added to its triggers. Accept to add it. Left as it is, the fee stays as "
                    "written: it keeps its triggers and does not accrue on a banked load. The "
                    "change opens no money and changes no payment source."),
                "operations": [_op(
                    "update_fee", pipeline_profile_id=profile_id, fee_id=fee_id,
                    trigger_ids=[*triggers, LOAD_FUNDING_INTENT_ID])],
            })
    return offers
