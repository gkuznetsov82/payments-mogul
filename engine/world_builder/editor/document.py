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


def not_found(kind: str, entity_id: Any, **details: Any) -> OperationError:
    return OperationError("not_found", f"{kind} '{entity_id}' is not in the document",
                          details={"kind": kind, "id": entity_id, **details})


def in_use(kind: str, entity_id: Any) -> OperationError:
    return OperationError("id_in_use", f"{kind} id '{entity_id}' is already used in the document",
                          details={"kind": kind, "id": entity_id})


def section(doc: dict[str, Any], key: str, *, create: bool = False, kind: type = dict) -> Any:
    """A top-level section; created empty when `create` is set."""
    value = doc.get(key)
    if value is None and create:
        value = kind()
        doc[key] = value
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
    w = doc.get("world")
    if not isinstance(w, dict):
        if not create:
            return {}
        w = {}
        doc["world"] = w
    return w


def vendors(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    w = world(doc, create=create)
    v = w.get("vendor_agents")
    if not isinstance(v, list):
        if not create:
            return []
        v = []
        w["vendor_agents"] = v
    return v


def pops(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    w = world(doc, create=create)
    p = w.get("pops")
    if not isinstance(p, list):
        if not create:
            return []
        p = []
        w["pops"] = p
    return p


def find_vendor(doc: dict[str, Any], vendor_id: str) -> Optional[dict[str, Any]]:
    return next((v for v in vendors(doc) if isinstance(v, dict) and v.get("vendor_id") == vendor_id), None)


def require_vendor(doc: dict[str, Any], vendor_id: str) -> dict[str, Any]:
    vendor = find_vendor(doc, vendor_id)
    if vendor is None:
        raise not_found("vendor", vendor_id)
    return vendor


def products_of(vendor: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    p = vendor.get("products")
    if not isinstance(p, list):
        if not create:
            return []
        p = []
        vendor["products"] = p
    return p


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
    b = product.get("pipeline_role_bindings")
    if not isinstance(b, dict):
        if not create:
            return {}
        b = {}
        product["pipeline_role_bindings"] = b
    return b


def entity_roles(product: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
    b = bindings(product, create=create)
    roles = b.get("entity_roles")
    if not isinstance(roles, dict):
        if not create:
            return {}
        roles = {}
        b["entity_roles"] = roles
    return roles


def container_openings(product: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    """`pipeline_role_bindings.value_container_balances` of a product."""
    b = bindings(product, create=create)
    rows = b.get("value_container_balances")
    if not isinstance(rows, list):
        if not create:
            return []
        rows = []
        b["value_container_balances"] = rows
    return rows


def resolve_role_product(
    doc: dict[str, Any], product: dict[str, Any], role: str,
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """The `(vendor, product)` a bound role of `product` names, when the
    selector names a product."""
    selector = entity_roles(product).get(role)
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
    p = pipeline(doc)
    if p is None:
        raise OperationError(
            "missing_companion",
            "the document has no pipeline section; add it first with create_pipeline",
            details={"companion": "create_pipeline"})
    if not isinstance(p.get("pipeline_profiles"), list):
        p["pipeline_profiles"] = []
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
    rows = profile.get(key)
    if not isinstance(rows, list):
        if not create:
            return []
        rows = []
        profile[key] = rows
    return rows


def iter_fees(profile: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(fee_sequence, fee)` of a profile."""
    for seq in profile_list(profile, "fee_sequences"):
        if not isinstance(seq, dict):
            continue
        for fee in seq.get("fees") or []:
            if isinstance(fee, dict):
                yield seq, fee


def iter_demands(profile: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(settlement_demand_sequence, settlement_demand)` of a profile."""
    for seq in profile_list(profile, "settlement_demand_sequences"):
        if not isinstance(seq, dict):
            continue
        for demand in seq.get("settlement_demands") or []:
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


def _doc_uses_money_objects(doc: dict[str, Any]) -> bool:
    """Whether the document authors Pop money fields as money objects."""
    for pop in pops(doc):
        if not isinstance(pop, dict):
            continue
        candidates: list[Any] = [pop.get("daily_transact_amount")]
        own = pop.get("own_funds")
        if isinstance(own, dict):
            candidates += [own.get("opening_amount"), own.get("daily_income")]
        for link in pop.get("product_links") or []:
            if isinstance(link, dict):
                candidates += [link.get("load_target_amount"), link.get("opening_balance")]
        for need in pop.get("spending_needs") or []:
            if isinstance(need, dict):
                candidates.append(need.get("avg_ticket"))
        if any(isinstance(c, dict) for c in candidates):
            return True
    return False


def money_value(doc: dict[str, Any], value: Any, existing: Any = None) -> Any:
    """A money-typed Pop field in the form the document already uses (spec 97
    §Operation catalog): the form of the value being replaced when there is
    one, else the form other Pop money fields of the document use. A money
    object the caller gives is kept as given when the document uses objects.
    """
    if value is None:
        return None
    use_object = isinstance(existing, dict) if existing is not None else _doc_uses_money_objects(doc)
    if isinstance(value, dict):
        if use_object or default_currency(doc) is None:
            return {"amount": value.get("amount"), "currency": value.get("currency")}
        if value.get("currency") == default_currency(doc):
            return value.get("amount")
        return {"amount": value.get("amount"), "currency": value.get("currency")}
    if use_object:
        currency = (existing or {}).get("currency") if isinstance(existing, dict) else None
        currency = currency or default_currency(doc)
        if currency is not None:
            return {"amount": value, "currency": currency}
    return value
