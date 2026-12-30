"""Companion fixes a preview offers (spec 97 §Companion fixes, ADR-0012
decision 28).

`companion_fixes(before, after, validation)` is computed on the document the
whole batch leaves. A fix is a list of catalog operations the author may add
to the same batch; the editor never applies one unasked. A fix changes who is
named on a contract and opens no money.

There is one entry per loader code, and only for a code the validation of the
previewed document reports:

`E_INVOICE_PARTY_PRODUCT_MISSING` (ADR-0008 decision 86)
    A vendor owned one product before the batch and owns more after it, and
    a fee or settlement-demand side names that vendor through a role bound
    with `agent_id` alone. Each such side is pointed at a role that names a
    product. On a product that binds the profile, the product such a side
    stands for is:

    - the side already names a product there (a `product_id` selector,
      `local`, or the fee's `beneficiary_product_role`): that product;
    - the side names a vendor alone that owns one product: that product,
      which is where the payment lands at run time;
    - the side names alone a vendor the batch gave more products: the
      product the vendor owned before the batch. On a product the batch
      added to that same vendor it is that product itself, the one that
      accrues the item: nothing paid or was received for it before;
    - anything else (an unbound role, a vendor that already owned several
      products, an agent that is no vendor): not known, and the side gets
      no fix.

    The role is one every binding product already binds to its product, or a
    new name bound on each of them with `set_role_binding`. The original
    role is left as it was. The beneficiary of a fee keeps its role and is
    given `beneficiary_product_role`. A side that is a context reference
    names its party for an intent, not through a role of the product that
    binds the profile, and gets no fix.

`E_POP_SETTLEMENT_INVALID`
    The debtor of a rail's `sd_load_pop_to_rail` is out of step with whether
    any Pop binds a custodian. The fix is the switch `kit_bank_pop` makes
    itself: `load_payer` and the `Load-Funding` triggers once a Pop is
    banked, `ctx.pop` when none is.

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
_NOT_A_ROLE_CHAR_RE = re.compile(r"[^a-zA-Z0-9_]")


def companion_fixes(before: Optional[dict[str, Any]], after: dict[str, Any],
                    validation: dict[str, Any]) -> list[dict[str, Any]]:
    """The fixes offered for the document a batch leaves: `before` is the
    session document, `after` the document of the preview, `validation` the
    loader's answer on `after`. Empty when no rule of spec 97 §Companion
    fixes applies. Never raises on a malformed draft."""
    if not isinstance(after, dict):
        return []
    codes = _reported_codes(validation)
    fixes: list[dict[str, Any]] = []
    for code, rule in ((PARTY_PRODUCT_MISSING, _party_product_fix),
                       (POP_SETTLEMENT_INVALID, _load_debtor_fix)):
        if code not in codes:
            continue
        try:
            fix = rule(before, after)
        except Exception as exc:  # noqa: BLE001 - a draft may hold anything; no fix is offered
            logger.warning("no companion fix for %s: the draft could not be read (%s: %s)",
                           code, type(exc).__name__, exc)
            fix = None
        if fix is not None:
            fixes.append(fix)
    return fixes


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


class _PartyProducts:
    """The sides a grown vendor leaves without a product, and the role that
    names the product on each."""

    def __init__(self, before: Any, after: dict[str, Any]) -> None:
        self.after = _World(after)
        owned_before = _World(before).owned
        # Vendors that owned one product before the batch and own more after
        # it, with that product.
        self.grown: dict[str, str] = {}
        for vendor_id, owned in self.after.owned.items():
            was = owned_before.get(vendor_id) or []
            if len(was) == 1 and len(owned) > 1 and owned.count(was[0]) == 1:
                self.grown[vendor_id] = was[0]

    # What a side names on one product that binds the profile: ("product",
    # product_id), ("vendor", vendor_id) for a vendor named alone, or None
    # when it cannot be told.

    def _named(self, product: dict[str, Any], role: Any) -> Optional[tuple[str, str]]:
        if not isinstance(role, str) or role.startswith(CONTEXT_REF_PREFIX):
            return None
        parts = _selector_parts(_selector(product, role))
        if parts is None:
            return None
        agent_id, product_id, local = parts
        if local:
            return "product", product["product_id"]
        if product_id:
            return ("product", product_id) if len(self.after.owners_of(product_id, agent_id)) == 1 else None
        return ("vendor", agent_id) if agent_id in self.after.owned else None

    def _side_named(self, side: _Side, product: dict[str, Any]) -> Optional[tuple[str, str]]:
        named = self._named(product, side.role)
        if side.is_beneficiary and side.product_field_role is not None:
            # The product role names the beneficiary's product when it names
            # one; a product role that names a vendor alone names none.
            through = self._named(product, side.product_field_role)
            if through is None or named is None:
                return None
            if through[0] == "product":
                return through
        return named

    def _stands_for(self, named: Optional[tuple[str, str]], vendor_id: str,
                    product: dict[str, Any]) -> Optional[str]:
        """The product a side stands for on one binding product."""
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

    def plan(self, side: _Side) -> Optional[tuple[set[str], tuple[str, ...]]]:
        """For a side that names a grown vendor alone on some product that
        binds its profile: those vendors, and the product the side stands
        for on every binding product, in binding order. None when the side
        is not such a side, or a product it stands for is not known."""
        vendors: set[str] = set()
        targets: list[str] = []
        known = True
        for vendor_id, product in self.after.binding(side.profile_id):
            named = self._side_named(side, product)
            if named is not None and named[0] == "vendor" and named[1] in self.grown:
                vendors.add(named[1])
            target = self._stands_for(named, vendor_id, product)
            if target is None:
                known = False
            else:
                targets.append(target)
        if not vendors:
            return None
        return vendors, tuple(targets) if known else ()

    def names_product(self, product: dict[str, Any], role: str, target: str) -> bool:
        parts = _selector_parts(_selector(product, role))
        if parts is None:
            return False
        agent_id, product_id, local = parts
        if local:
            return product["product_id"] == target
        return product_id == target and len(self.after.owners_of(product_id, agent_id)) == 1


def _new_role_name(role: str, taken: set[str]) -> str:
    """A role name no binding product binds, after the role it stands in for."""
    base = _NOT_A_ROLE_CHAR_RE.sub("_", role)
    if not _ROLE_NAME_RE.match(base):
        base = "role_" + base
    base += "_product"
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}_{n}"
    return name


def _party_product_fix(before: Any, after: dict[str, Any]) -> Optional[dict[str, Any]]:
    parties = _PartyProducts(before, after)
    if not parties.grown:
        return None

    bindings: list[dict[str, Any]] = []
    party_ops: dict[tuple[str, str, str], dict[str, Any]] = {}
    repaired: list[str] = []
    left: list[str] = []
    vendors: set[str] = set()
    roles_used: list[str] = []
    for profile in d.profiles(after):
        profile_id = _text_id(profile.get("pipeline_profile_id")) if isinstance(profile, dict) else None
        if profile_id is None:
            continue
        binding = parties.after.binding(profile_id)
        bound_names = {name for _, product in binding for name in d.entity_roles(product)
                       if isinstance(name, str)}
        # One role per distinct set of products the sides stand for.
        chosen: dict[tuple[str, ...], str] = {}
        for side in _sides(profile, profile_id):
            plan = parties.plan(side)
            if plan is None:
                continue
            side_vendors, targets = plan
            where = f"{side.label()} of profile '{profile_id}'"
            if not targets:
                left.append(where)
                continue
            role = chosen.get(targets)
            if role is None:
                # A role every binding product already binds to its product.
                role = next(
                    (name for name in d.entity_roles(binding[0][1])
                     if isinstance(name, str) and not name.startswith(CONTEXT_REF_PREFIX)
                     and all(parties.names_product(product, name, target)
                             for (_, product), target in zip(binding, targets))),
                    None)
                if role is None:
                    role = _new_role_name(side.role, bound_names)
                    bound_names.add(role)
                    for (vendor_id, product), target in zip(binding, targets):
                        bindings.append(_op(
                            "set_role_binding", vendor_id=vendor_id,
                            product_id=product["product_id"], role=role,
                            selector={"product_id": target}))
                chosen[targets] = role
            id_field = "fee_id" if side.kind == "fee" else "settlement_demand_id"
            op_name = "set_fee_parties" if side.kind == "fee" else "set_demand_parties"
            call = party_ops.setdefault(
                (profile_id, side.kind, side.contract_id),
                _op(op_name, pipeline_profile_id=profile_id, **{id_field: side.contract_id}))
            call["args"][side.written_field] = role
            repaired.append(where)
            vendors |= side_vendors
            if role not in roles_used:
                roles_used.append(role)
    if not party_ops:
        return None

    named = sorted(vendors)
    originals = ", ".join(f"'{parties.grown[v]}' of vendor '{v}'" for v in named)
    roles = ", ".join(f"'{r}'" for r in roles_used)
    sides = ("1 contract side that names" if len(repaired) == 1
             else f"{len(repaired)} contract sides that name")
    text = (
        f"Point {sides} a vendor alone ({'; '.join(repaired)}) at role {roles}, which names "
        f"the product, so product {originals} pays and receives as before the batch"
    )
    if bindings:
        text += ("; a role that is new is bound with set_role_binding on every product that "
                 "binds the profile")
    if left:
        text += ("; no fix is offered where the product cannot be told on every product that "
                 f"binds the profile ({'; '.join(left)})")
    text += "."
    return {
        "fix_id": f"{PARTY_PRODUCT_MISSING}:{','.join(named)}",
        "code": PARTY_PRODUCT_MISSING,
        "text": text,
        "operations": [*bindings, *party_ops.values()],
    }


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
        "code": POP_SETTLEMENT_INVALID,
        "text": text,
        "operations": operations,
    }
