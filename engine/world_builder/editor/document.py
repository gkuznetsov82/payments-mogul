"""Helpers over the parsed draft document (spec 97 §Document model).

The draft is the plain mapping PyYAML produces: the same object the loader
validates. These helpers find things in it and write the forms chapter 40
defines. They never validate the world and they never look for a party, a
product or a container by a known name: every lookup takes the id the caller
authored.
"""

from __future__ import annotations

import copy
from typing import Any, Iterator, Optional

from engine import yamlio
from engine.world_builder.editor.errors import OperationError


# ------------------------------------------------------------------ yaml text


def parse_yaml(text: str) -> Any:
    """Parse draft text. Raises `yaml.YAMLError` when it does not parse."""
    return yamlio.load(text)


def dump_yaml(doc: Any) -> str:
    """Serialize the draft in authored key order (the draft serialization;
    the canonical export form stays `normalize`)."""
    return yamlio.dump(doc, sort_keys=False, default_flow_style=False, allow_unicode=True, width=1000)


# -------------------------------------------------------------------- generic


def amount_text(value: Any) -> str:
    """A money amount as a text reads it: plain digits, no exponent and no
    float noise (`21636000`, `1000.5`). `:g` turns to an exponent from a
    million up and keeps six digits only."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, float) and value != value:  # NaN
        return str(value)
    if value in (float("inf"), float("-inf")):
        return str(value)
    text = f"{round(float(value), 6):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def not_found(kind: str, entity_id: Any, **details: Any) -> OperationError:
    return OperationError("not_found", f"{kind} '{entity_id}' is not in the document",
                          details={"kind": kind, "id": entity_id, **details})


def in_use(kind: str, entity_id: Any) -> OperationError:
    return OperationError("id_in_use", f"{kind} id '{entity_id}' is already used in the document",
                          details={"kind": kind, "id": entity_id})


def wrong_type(path: str, expected: type, found: Any) -> OperationError:
    """The refusal of an operation that would write into a place of the draft
    that holds something of another type (a scalar or a list where a mapping
    belongs). An operation never overwrites what is there."""
    word = "mapping" if expected is dict else "list"
    return OperationError(
        "not_allowed",
        f"{path} is not a {word} in the draft; an operation writes into a {word} there and does "
        "not overwrite what the draft holds. Correct that part of the YAML text first",
        details={"path": path, "expected": word, "found": type(found).__name__})


def child(parent: dict[str, Any], key: str, *, path: str, kind: type = dict, create: bool = False) -> Any:
    """The mapping or list at `parent[key]`.

    A reader (`create` unset) gets an empty one when the key is absent or
    holds another type. A writer (`create` set) gets the one in the draft,
    created empty when the key is absent or null, and is refused with
    `wrong_type` when the draft holds another type there.
    """
    value = parent.get(key)
    if isinstance(value, kind):
        return value
    if not create:
        return kind()
    if value is not None:
        raise wrong_type(path, kind, value)
    value = kind()
    parent[key] = value
    return value


def rows(holder: Any, key: str) -> list[dict[str, Any]]:
    """The mapping entries of the list at `holder[key]`, for a reader. A
    draft is whatever its text parses to, so `holder` may not be a mapping,
    the value may not be a list and an entry may not be a mapping: each of
    those reads as nothing there. An operation that only reads a section goes
    through this (or through `child` / `mapping`), never through
    `holder.get(key) or []`."""
    value = holder.get(key) if isinstance(holder, dict) else None
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def mapping(holder: Any, key: str) -> dict[str, Any]:
    """The mapping at `holder[key]`, for a reader: empty when `holder` is not
    a mapping or holds another type there."""
    value = holder.get(key) if isinstance(holder, dict) else None
    return value if isinstance(value, dict) else {}


def section(doc: dict[str, Any], key: str, *, create: bool = False, kind: type = dict) -> Any:
    """A top-level section. A reader gets None when the section is absent or
    is not a `kind`; with `create` it is created empty when absent, and the
    operation is refused when the draft holds another type there."""
    value = doc.get(key)
    if isinstance(value, kind):
        return value
    if not create:
        return None
    return child(doc, key, path=key, kind=kind, create=True)


def require_id(value: Any, what: str, *, argument: Optional[str] = None) -> str:
    """The id of an entity an operation creates: a string an author can
    address, so not empty and not only whitespace (spec 97 §Operation catalog:
    a created entity requires a stable id). `what` names the operation and the
    argument, as in `"create_pop: pop_id"`."""
    if not isinstance(value, str) or not value.strip():
        raise OperationError(
            "invalid_argument", f"{what} must not be empty",
            details={"argument": argument or what.rsplit(": ", 1)[-1]})
    return value


def set_fields(target: dict[str, Any], args: dict[str, Any], names: Any, *, clear_null: bool = False) -> list[str]:
    """Copy the given argument names onto `target`. An argument that is absent
    is left alone. Returns the names written."""
    written: list[str] = []
    for name in names:
        if name not in args:
            continue
        value = args[name]
        if value is None:
            if clear_null and name in target:
                del target[name]
                written.append(name)
            continue
        target[name] = copy.deepcopy(value)
        written.append(name)
    return written


def require_any(args: dict[str, Any], names: Any, op: str) -> None:
    """An update that names no field changes nothing; say so."""
    if not any(args.get(n) is not None for n in names):
        raise OperationError(
            "nothing_to_change", f"{op}: give at least one of {list(names)}",
            details={"accepted": list(names)})


# ---------------------------------------------------------------------- world


def world(doc: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
    return child(doc, "world", path="world", create=create)


def vendors(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    return child(world(doc, create=create), "vendor_agents", path="world.vendor_agents",
                 kind=list, create=create)


def pops(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    return child(world(doc, create=create), "pops", path="world.pops", kind=list, create=create)


def find_vendor(doc: dict[str, Any], vendor_id: str) -> Optional[dict[str, Any]]:
    return next((v for v in vendors(doc) if isinstance(v, dict) and v.get("vendor_id") == vendor_id), None)


def require_vendor(doc: dict[str, Any], vendor_id: str) -> dict[str, Any]:
    vendor = find_vendor(doc, vendor_id)
    if vendor is None:
        raise not_found("vendor", vendor_id)
    return vendor


def products_of(vendor: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    return child(vendor, "products", path=f"world.vendor_agents[{vendor.get('vendor_id')}].products",
                 kind=list, create=create)


def iter_products(doc: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(vendor, product)` of the document, in authored order."""
    for vendor in vendors(doc):
        if not isinstance(vendor, dict):
            continue
        for product in products_of(vendor):
            if isinstance(product, dict):
                yield vendor, product


def find_product(
    doc: dict[str, Any], product_id: str, vendor_id: Optional[str] = None,
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """The `(vendor, product)` with that `product_id`; `vendor_id` narrows it."""
    for vendor, product in iter_products(doc):
        if product.get("product_id") != product_id:
            continue
        if vendor_id is not None and vendor.get("vendor_id") != vendor_id:
            continue
        return vendor, product
    return None


def require_product(
    doc: dict[str, Any], product_id: str, vendor_id: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    found = find_product(doc, product_id, vendor_id)
    if found is None:
        raise not_found("product", product_id, vendor_id=vendor_id)
    return found


def find_pop(doc: dict[str, Any], pop_id: str) -> Optional[dict[str, Any]]:
    return next((p for p in pops(doc) if isinstance(p, dict) and p.get("pop_id") == pop_id), None)


def require_pop(doc: dict[str, Any], pop_id: str) -> dict[str, Any]:
    pop = find_pop(doc, pop_id)
    if pop is None:
        raise not_found("pop", pop_id)
    return pop


def mal_id(doc: dict[str, Any]) -> str:
    from engine.config.models import MAL_DEFAULT_ID
    mal = world(doc).get("mal")
    if isinstance(mal, dict) and mal.get("mal_id"):
        return str(mal["mal_id"])
    return MAL_DEFAULT_ID


def require_unused_vendor_id(doc: dict[str, Any], vendor_id: str) -> None:
    if find_vendor(doc, vendor_id) is not None:
        raise in_use("vendor", vendor_id)
    if vendor_id == mal_id(doc):
        raise OperationError(
            "id_in_use", f"vendor id '{vendor_id}' is the id of MAL (world.mal.mal_id)",
            details={"kind": "vendor", "id": vendor_id, "codes": ["E_MAL_ID_INVALID"]})


def require_unused_product_id(doc: dict[str, Any], product_id: str) -> None:
    """A `product_id` is unused when no vendor owns a product of that id: a
    role selector may name a product by `product_id` alone (spec 40)."""
    if find_product(doc, product_id) is not None:
        raise in_use("product", product_id)


def require_unused_pop_id(doc: dict[str, Any], pop_id: str) -> None:
    if find_pop(doc, pop_id) is not None:
        raise in_use("pop", pop_id)


def bindings(product: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
    """`pipeline_role_bindings` of a product."""
    return child(product, "pipeline_role_bindings", path=_bindings_path(product), create=create)


def _bindings_path(product: dict[str, Any]) -> str:
    return f"product '{product.get('product_id')}' pipeline_role_bindings"


def entity_roles(product: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
    return child(bindings(product, create=create), "entity_roles",
                 path=f"{_bindings_path(product)}.entity_roles", create=create)


def container_openings(product: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    """`pipeline_role_bindings.value_container_balances` of a product."""
    return child(bindings(product, create=create), "value_container_balances",
                 path=f"{_bindings_path(product)}.value_container_balances", kind=list, create=create)


def resolve_role_product(
    doc: dict[str, Any], product: dict[str, Any], role: str,
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """The `(vendor, product)` a bound role of `product` names, when the
    selector names a product."""
    selector = entity_roles(product).get(role) if isinstance(role, str) else None
    if not isinstance(selector, dict) or not selector.get("product_id"):
        return None
    return find_product(doc, selector["product_id"], selector.get("agent_id"))


# ------------------------------------------------------------------- pipeline


def pipeline(doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    p = doc.get("pipeline")
    return p if isinstance(p, dict) else None


def profiles(doc: dict[str, Any]) -> list[dict[str, Any]]:
    p = pipeline(doc)
    if p is None:
        return []
    rows = p.get("pipeline_profiles")
    return rows if isinstance(rows, list) else []


def require_pipeline(doc: dict[str, Any]) -> dict[str, Any]:
    """The pipeline section, for an operation that writes into it; its
    `pipeline_profiles` list is there afterwards."""
    if doc.get("pipeline") is None:
        raise OperationError(
            "missing_companion",
            "the document has no pipeline section; add it first with create_pipeline",
            details={"companion": "create_pipeline"})
    p = child(doc, "pipeline", path="pipeline", create=True)
    child(p, "pipeline_profiles", path="pipeline.pipeline_profiles", kind=list, create=True)
    return p


def find_profile(doc: dict[str, Any], profile_id: str) -> Optional[dict[str, Any]]:
    return next((p for p in profiles(doc)
                 if isinstance(p, dict) and p.get("pipeline_profile_id") == profile_id), None)


def require_profile(doc: dict[str, Any], profile_id: str) -> dict[str, Any]:
    profile = find_profile(doc, profile_id)
    if profile is None:
        raise not_found("pipeline profile", profile_id)
    return profile


def profile_list(profile: dict[str, Any], key: str, *, create: bool = False) -> list[Any]:
    """One rule list of a profile (`transaction_intents`, `posting_rules`, ...)."""
    return child(
        profile, key, kind=list, create=create,
        path=f"pipeline.pipeline_profiles[{profile.get('pipeline_profile_id')}].{key}")


def _sequence_rows(profile: dict[str, Any], sequences_key: str, seq: dict[str, Any], rows_key: str,
                   *, create: bool = False) -> list[Any]:
    """The contract list of one sequence of a profile. A reader gets an empty
    list when the sequence holds no list there (a scalar, a mapping); a writer
    is refused with `wrong_type`, which names the place."""
    return child(
        seq, rows_key, kind=list, create=create,
        path=(f"pipeline.pipeline_profiles[{profile.get('pipeline_profile_id')}]."
              f"{sequences_key}[{seq.get('sequence_id')}].{rows_key}"))


def fees_of(profile: dict[str, Any], seq: dict[str, Any], *, create: bool = False) -> list[Any]:
    """`fees` of one `fee_sequences[]` entry of a profile."""
    return _sequence_rows(profile, "fee_sequences", seq, "fees", create=create)


def demands_of(profile: dict[str, Any], seq: dict[str, Any], *, create: bool = False) -> list[Any]:
    """`settlement_demands` of one `settlement_demand_sequences[]` entry of a profile."""
    return _sequence_rows(profile, "settlement_demand_sequences", seq, "settlement_demands", create=create)


def iter_fees(profile: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(fee_sequence, fee)` of a profile. A sequence list, a sequence
    or a `fees` value of another type is passed over."""
    for seq in profile_list(profile, "fee_sequences"):
        if not isinstance(seq, dict):
            continue
        for fee in fees_of(profile, seq):
            if isinstance(fee, dict):
                yield seq, fee


def iter_demands(profile: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(settlement_demand_sequence, settlement_demand)` of a profile. A
    sequence list, a sequence or a `settlement_demands` value of another type
    is passed over."""
    for seq in profile_list(profile, "settlement_demand_sequences"):
        if not isinstance(seq, dict):
            continue
        for demand in demands_of(profile, seq):
            if isinstance(demand, dict):
                yield seq, demand


def find_fee(profile: dict[str, Any], fee_id: str) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    return next(((s, f) for s, f in iter_fees(profile) if f.get("fee_id") == fee_id), None)


def find_demand(profile: dict[str, Any], demand_id: str) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    return next(((s, d) for s, d in iter_demands(profile)
                 if d.get("settlement_demand_id") == demand_id), None)


def require_fee(profile: dict[str, Any], fee_id: str) -> dict[str, Any]:
    found = find_fee(profile, fee_id)
    if found is None:
        raise not_found("fee", fee_id, pipeline_profile_id=profile.get("pipeline_profile_id"))
    return found[1]


def require_demand(profile: dict[str, Any], demand_id: str) -> dict[str, Any]:
    found = find_demand(profile, demand_id)
    if found is None:
        raise not_found("settlement demand", demand_id,
                        pipeline_profile_id=profile.get("pipeline_profile_id"))
    return found[1]


# ------------------------------------------------------------ ids a trigger names
#
# A trigger names a fee, a settlement demand or an intent by id alone, and the
# loader reads the ids of every profile as one pool: intent ids, outgoing
# intent ids, fee ids and settlement demand ids. One id with two readings
# makes every trigger on it ambiguous, so no operation writes one. The rule
# has one home: the operations that add a contract or an intent and the
# renames all ask `require_unused_trigger_id`.

#: What `require_unused_trigger_id` calls the two kinds of contract.
CONTRACT_KINDS = ("fee", "settlement demand")


def contract_kind_of(profile: dict[str, Any], entity_id: Any) -> Optional[str]:
    """`fee` or `settlement demand` when a contract of the profile has that
    id, else None. Ids are compared, never hashed: a draft may hold any value
    where an id belongs."""
    if any(fee.get("fee_id") == entity_id for _seq, fee in iter_fees(profile)):
        return "fee"
    if any(demand.get("settlement_demand_id") == entity_id for _seq, demand in iter_demands(profile)):
        return "settlement demand"
    return None


def contract_id_holder(profile: dict[str, Any], entity_id: Any) -> Optional[str]:
    """What holds an id among the contract ids of a profile: a `fee`, a
    `settlement demand`, or the `penalty_fee_id` of a non-payment step. The
    loader keeps the three distinct within a profile."""
    kind = contract_kind_of(profile, entity_id)
    if kind is not None:
        return kind
    contracts = [fee for _seq, fee in iter_fees(profile)] + [x for _seq, x in iter_demands(profile)]
    if any(step.get("penalty_fee_id") == entity_id
           for contract in contracts for step in rows(contract, "non_payment_sequence")):
        return "penalty_fee_id"
    return None


def intent_id_holder(doc: dict[str, Any], entity_id: Any) -> Optional[tuple[str, Any]]:
    """Where an id is known as an intent: `(field, pipeline_profile_id)` of the
    first profile that declares it as an `intent_id`, else of the first whose
    destination relabels into it as an `outgoing_intent_id`."""
    intents = [(profile, intent) for profile in profiles(doc) if isinstance(profile, dict)
               for intent in rows(profile, "transaction_intents")]
    for profile, intent in intents:
        if intent.get("intent_id") == entity_id:
            return "intent_id", profile.get("pipeline_profile_id")
    for profile, intent in intents:
        if any(leg.get("outgoing_intent_id") == entity_id for leg in rows(intent, "destinations")):
            return "outgoing_intent_id", profile.get("pipeline_profile_id")
    return None


def require_unused_trigger_id(doc: dict[str, Any], profile: dict[str, Any], kind: str, entity_id: Any) -> None:
    """Refuse (`id_in_use`) an id a trigger would read two ways.

    `kind` says what takes the id in `profile`: a `fee` or a `settlement
    demand` (`CONTRACT_KINDS`), or an `intent` / `outgoing intent`.

    - A new contract id is not a fee id, a settlement demand id or a
      `penalty_fee_id` of its own profile, and not an `intent_id` or an
      `outgoing_intent_id` of any profile.
    - A new intent id or outgoing intent id is not a fee id, a settlement
      demand id or a `penalty_fee_id` of any profile. Another intent of the
      same id is not a collision: intents meet across profiles by id.

    The refusal is the same whichever operation asks. Its details: `kind`,
    `id`, `pipeline_profile_id` (the profile written into), `used_by` (what
    holds the id) and, when the holder is in the trigger pool of every
    profile rather than a contract of the same profile, `used_in_profile`.
    """
    profile_id = profile.get("pipeline_profile_id")
    is_contract = kind in CONTRACT_KINDS

    def refuse(used_by: str, holder_profile_id: Any, *, cross: bool) -> OperationError:
        article = "an" if used_by[:1] in "aeio" else "a"
        details: dict[str, Any] = {
            "kind": kind, "id": entity_id, "pipeline_profile_id": profile_id, "used_by": used_by}
        if cross:
            details["used_in_profile"] = holder_profile_id
        if used_by == "penalty_fee_id" and is_contract:
            details["codes"] = ["E_NON_PAYMENT_PENALTY_ID_INVALID"]
        return OperationError(
            "id_in_use",
            f"{kind} id '{entity_id}' is already {article} {used_by} of profile '{holder_profile_id}'"
            + ("; a trigger names a fee, a settlement demand or an intent by id alone, so one id "
               "is not both" if cross else ""),
            details=details)

    if is_contract:
        held_by = contract_id_holder(profile, entity_id)
        if held_by is not None:
            raise refuse(held_by, profile_id, cross=False)
        intent = intent_id_holder(doc, entity_id)
        if intent is not None:
            raise refuse(intent[0], intent[1], cross=True)
        return
    for other in profiles(doc):
        held_by = contract_id_holder(other, entity_id) if isinstance(other, dict) else None
        if held_by is not None:
            raise refuse(held_by, other.get("pipeline_profile_id"), cross=True)


# ---------------------------------------------------------------------- money


def default_currency(doc: dict[str, Any]) -> Optional[str]:
    money = doc.get("money")
    if isinstance(money, dict) and isinstance(money.get("default_currency"), str):
        return money["default_currency"]
    return None


def require_currency(doc: dict[str, Any], given: Optional[str], what: str) -> str:
    """The currency of an opening row: the one given, else `money.default_currency`.
    Refused when the document names neither, with the fact that is missing."""
    if given:
        return given
    currency = default_currency(doc)
    if currency is None:
        raise OperationError(
            "missing_money_fact",
            f"{what}: no currency was given and the document has no money.default_currency; "
            "set it with set_money or pass currency",
            details={"missing": ["currency"], "companion": "set_money"})
    return currency


def money_amount(value: Any) -> float:
    """The number of a money-typed value, whichever form it is authored in."""
    if isinstance(value, dict):
        value = value.get("amount")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


#: Where each money-typed Pop field is authored on a `world.pops[]` entry:
#: on the Pop itself (None), in its `own_funds` mapping, or in the entries of
#: one of its lists. `money_value` reads the sibling values of a field here.
_POP_MONEY_FIELD_HOME: dict[str, Optional[str]] = {
    "daily_transact_amount": None,
    "opening_amount": "own_funds",
    "daily_income": "own_funds",
    "load_target_amount": "product_links",
    "opening_balance": "product_links",
    "avg_ticket": "spending_needs",
}


def _pop_money_values(doc: dict[str, Any], field: str) -> Iterator[Any]:
    """Every authored value of one money-typed Pop field, over all Pops."""
    home = _POP_MONEY_FIELD_HOME[field]
    for pop in pops(doc):
        if not isinstance(pop, dict):
            continue
        if home is None:
            holders: list[Any] = [pop]
        else:
            held = pop.get(home)
            holders = held if isinstance(held, list) else [held]
        for holder in holders:
            if isinstance(holder, dict) and holder.get(field) is not None:
                yield holder[field]


def _money_object_form(doc: dict[str, Any], field: str, existing: Any) -> Optional[bool]:
    """Whether `field` is written as a money object (True), as a scalar
    (False), or as the caller gave it (None)."""
    if existing is not None:
        return isinstance(existing, dict)
    objects = scalars = 0
    for value in _pop_money_values(doc, field):
        if isinstance(value, dict):
            objects += 1
        else:
            scalars += 1
    if objects != scalars:
        return objects > scalars
    money = doc.get("money")
    if isinstance(money, dict):
        flag = money.get("enforce_money_object")
        if isinstance(flag, bool):
            return flag
        from engine.config.models import MoneyConfig
        return bool(MoneyConfig.model_fields["enforce_money_object"].default)
    return None


def money_value(doc: dict[str, Any], value: Any, existing: Any = None, *, field: str) -> Any:
    """A money-typed Pop field in the form the document already uses (spec 97
    §Operation catalog). `field` is the chapter-40 name of the field written
    (`daily_transact_amount`, `opening_amount`, `daily_income`,
    `load_target_amount`, `opening_balance`, `avg_ticket`). The form is, in
    this order:

    - the form of the value being replaced, when there is one;
    - the form the other values of the same field use in the document (the
      more common one when they differ);
    - `money.enforce_money_object`, when the document has a money section;
    - the form the caller gave.

    A scalar the caller gives is in `money.default_currency`: written as an
    object it takes that currency, never the currency of the value it
    replaces. A money object in another currency is never written as a
    scalar, which would change its meaning; the loader reports the mismatch.
    """
    if value is None:
        return None
    use_object = _money_object_form(doc, field, existing)
    default = default_currency(doc)
    if isinstance(value, dict):
        given = {"amount": value.get("amount"), "currency": value.get("currency")}
        if use_object is False and default is not None and given["currency"] == default:
            return given["amount"]
        return given
    if use_object and default is not None:
        return {"amount": value, "currency": default}
    return value
