"""The entries of a draft that an operation argument may name (spec 97
§Editor UI: pickers of the parties already in the draft).

`reference_index(doc)` is published with the catalog as `helpers.references`:
one list per reference kind of `registry.REF_KINDS`, plus `context_role`.
An argument whose schema carries `x-ref: {kind, ...}` offers the entries of
its kind. Every entry holds

- `id`: the value the argument takes,
- `label`: text to show,
- the scope fields an `x-ref` may filter on (`vendor`, `product`, `profile`,
  `pop`, `intent`, `holder`, `opening_products`): an id, or the list of ids
  the entry belongs to (an entity of a profile lists the products that bind
  the profile),

and what else a picker of that kind shows.

Three fields narrow a picker to the entries that can work where the
argument is used (spec 97 §Companion fixes, ADR-0012 decision 38); an
`x-ref` names them in `where`, and the author may still type another id:

- `profile` entries: `posts_customer_funds`, whether the profile has a
  posting rule that debits or credits the `customer_funds` ledger (an issuer
  profile);
- `product` entries: `declares_load`, whether the profile the product binds
  declares the incoming intent `Load` (a funding rail);
- `role` entries: `resolves_to_class`, the `product_class` of the product
  the role's selector names by `product_id`, else null (a custodian role
  resolves to `CustodianProduct`).

A draft may hold anything. The index reads what has the shape it expects and
skips the rest; it never raises.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterator, Optional

from engine.config.models import (
    DEFAULT_POP_CLAIM_REF,
    INSTRUMENT_PRODUCT_CLASSES,
    is_holder_scoped_pattern,
)
from engine.pipeline.postings import CUSTOMER_FUNDS_LEDGER_REF
from engine.pipeline.role_resolver import CTX_INSTRUMENT, CTX_ORIGIN, CTX_POP, CTX_UPSTREAM
from engine.world_builder.editor import routes
from engine.world_builder.editor.registry import REF_KINDS

logger = logging.getLogger(__name__)

#: The list of `ctx.` references a role argument marked `context` also takes.
CONTEXT_ROLE = "context_role"

# The root a Pop emits to fund an instrument (spec 40). A rail is a product
# whose profile declares it as an incoming intent.
_LOAD_ROOT = "Load"


# ------------------------------------------------------------- guarded reads


def _text(value: Any) -> Optional[str]:
    """`value` when it is a non-empty string, else None."""
    return value if isinstance(value, str) and value.strip() else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _rows(holder: Any, key: str) -> list[dict[str, Any]]:
    """The mappings of the list `holder[key]`; nothing when it is not a list."""
    value = holder.get(key) if isinstance(holder, dict) else None
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _label(row: dict[str, Any], key: str, fallback: str) -> str:
    return _text(row.get(key)) or fallback


def _vendors(doc: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for vendor in _rows(_dict(doc.get("world")), "vendor_agents"):
        vendor_id = _text(vendor.get("vendor_id"))
        if vendor_id is not None:
            yield vendor_id, vendor


def _products(doc: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """`(vendor_id, product_id, product)` of every product with a text id."""
    for vendor_id, vendor in _vendors(doc):
        for product in _rows(vendor, "products"):
            product_id = _text(product.get("product_id"))
            if product_id is not None:
                yield vendor_id, product_id, product


def _pops(doc: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for pop in _rows(_dict(doc.get("world")), "pops"):
        pop_id = _text(pop.get("pop_id"))
        if pop_id is not None:
            yield pop_id, pop


def _profiles(doc: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for profile in _rows(_dict(doc.get("pipeline")), "pipeline_profiles"):
        profile_id = _text(profile.get("pipeline_profile_id"))
        if profile_id is not None:
            yield profile_id, profile


def _roles(product: dict[str, Any]) -> dict[str, Any]:
    """The `entity_roles` of a product whose names are text."""
    roles = _dict(_dict(product.get("pipeline_role_bindings")).get("entity_roles"))
    return {name: selector for name, selector in roles.items() if _text(name) is not None}


def _selector(raw: Any) -> dict[str, Any]:
    """A role selector reduced to the keys chapter 40 gives it."""
    raw = _dict(raw)
    out: dict[str, Any] = {}
    for key in ("agent_id", "product_id"):
        if _text(raw.get(key)) is not None:
            out[key] = raw[key]
    if raw.get("local") is True:
        out["local"] = True
    return out


def _selector_text(selector: dict[str, Any]) -> str:
    if selector.get("local"):
        return "local sink"
    parts = [selector[key] for key in ("agent_id", "product_id") if key in selector]
    return " / ".join(parts) if parts else "unbound"


def _product_ref(raw: Any) -> Optional[dict[str, Any]]:
    """`{vendor, product}` of a `{vendor_id, product_id}` reference, else None."""
    raw = _dict(raw)
    product_id = _text(raw.get("product_id"))
    if product_id is None:
        return None
    return {"vendor": _text(raw.get("vendor_id")), "product": product_id}


class _Draft:
    """What several kinds read from one draft: who binds each profile and
    where each product lives."""

    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc
        self.products = list(_products(doc))
        #: product_id -> vendor_id (the first product of that id).
        self.owner: dict[str, str] = {}
        #: profile id -> the products that bind it, in document order.
        self.bound_by: dict[str, list[tuple[str, str]]] = {}
        for vendor_id, product_id, product in self.products:
            self.owner.setdefault(product_id, vendor_id)
            profile_id = _text(product.get("pipeline_profile_id"))
            if profile_id is not None:
                self.bound_by.setdefault(profile_id, []).append((vendor_id, product_id))
        #: profile id -> the ids of the incoming intents the profile declares
        #: (the first profile of that id).
        self.declared: dict[str, set[str]] = {}
        for profile_id, profile in _profiles(doc):
            self.declared.setdefault(profile_id, {intent_id for intent_id, _ in _intents(profile)})

    def declares(self, profile_id: Optional[str], intent_id: str) -> bool:
        """Whether the profile of that id declares the incoming intent."""
        return profile_id is not None and intent_id in self.declared.get(profile_id, ())

    def class_named_by(self, selector: dict[str, Any]) -> Optional[str]:
        """The `product_class` of the product a role selector names by
        `product_id` (of the vendor it names, when it names one), else None."""
        wanted = selector.get("product_id")
        if wanted is None:
            return None
        agent_id = selector.get("agent_id")
        for vendor_id, product_id, product in self.products:
            if product_id == wanted and (agent_id is None or vendor_id == agent_id):
                return _text(product.get("product_class"))
        return None

    def in_profile(self, profile_id: str) -> dict[str, Any]:
        """The scope fields of an entity of a profile."""
        bound = self.bound_by.get(profile_id, [])
        return {
            "profile": profile_id,
            "vendor": sorted({vendor_id for vendor_id, _ in bound}),
            "product": [product_id for _, product_id in bound],
        }

    def located(self, target: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """A `{vendor, product}` reference with its vendor filled in."""
        if target is None:
            return None
        return {"vendor": target["vendor"] or self.owner.get(target["product"]), "product": target["product"]}


# ------------------------------------------------------------------ the kinds


def _vendor_entries(draft: _Draft) -> list[dict[str, Any]]:
    return [{
        "id": vendor_id,
        "label": _label(vendor, "vendor_label", vendor_id),
        "region": _text(vendor.get("region_id")),
        "products": [p for p in (_text(row.get("product_id")) for row in _rows(vendor, "products")) if p],
    } for vendor_id, vendor in _vendors(draft.doc)]


def _product_entries(draft: _Draft) -> list[dict[str, Any]]:
    return [{
        "id": product_id,
        "label": _label(product, "product_label", product_id),
        "vendor": vendor_id,
        "product_class": _text(product.get("product_class")),
        "profile": _text(product.get("pipeline_profile_id")),
        "instrument": _text(product.get("balance_container_ref")) is not None,
        "balance_container_ref": _text(product.get("balance_container_ref")),
        "roles": sorted(_roles(product)),
        "default_product_role": _text(
            _dict(product.get("pipeline_role_bindings")).get("default_product_role")),
        "declares_load": draft.declares(_text(product.get("pipeline_profile_id")), _LOAD_ROOT),
    } for vendor_id, product_id, product in draft.products]


def _pop_entries(draft: _Draft) -> list[dict[str, Any]]:
    return [{
        "id": pop_id,
        "label": _label(pop, "pop_label", pop_id),
        "region": _text(pop.get("region_id")),
        "custodian": draft.located(_product_ref(_dict(pop.get("own_funds")).get("custodian_product"))),
    } for pop_id, pop in _pops(draft.doc)]


def _profile_entries(draft: _Draft) -> list[dict[str, Any]]:
    out = []
    for profile_id, profile in _profiles(draft.doc):
        scope = draft.in_profile(profile_id)
        out.append({"id": profile_id, "label": profile_id,
                    "vendor": scope["vendor"], "product": scope["product"],
                    "posts_customer_funds": _posts_customer_funds(profile)})
    return out


def _posts_customer_funds(profile: dict[str, Any]) -> bool:
    """Whether a posting rule of the profile debits or credits the
    `customer_funds` ledger."""
    return any(CUSTOMER_FUNDS_LEDGER_REF in (rule.get("source_ledger_ref"), rule.get("destination_ledger_ref"))
               for rule in _rows(profile, "posting_rules"))


def _calendar_entries(draft: _Draft) -> list[dict[str, Any]]:
    return [{"id": cid, "label": cid}
            for cid in (_text(row.get("calendar_id")) for row in _rows(draft.doc, "calendars")) if cid]


def _region_entries(draft: _Draft) -> list[dict[str, Any]]:
    return [{
        "id": row["region_id"],
        "label": _label(row, "label", row["region_id"]),
        "calendar": _text(row.get("calendar_id")),
    } for row in _rows(draft.doc, "regions") if _text(row.get("region_id")) is not None]


def _role_entries(draft: _Draft) -> list[dict[str, Any]]:
    """One entry per role a product binds."""
    out = []
    for vendor_id, product_id, product in draft.products:
        for name, raw in _roles(product).items():
            selector = _selector(raw)
            out.append({
                "id": name,
                "label": f"{name} ({_selector_text(selector)})",
                "vendor": vendor_id,
                "product": product_id,
                "profile": _text(product.get("pipeline_profile_id")),
                "selector": selector,
                "resolves_to_class": draft.class_named_by(selector),
            })
    return out


def _context_role_entries(draft: _Draft) -> list[dict[str, Any]]:
    """The context references a rule may name in place of a bound role, and
    one `ctx.instrument.<role>` per role an instrument of the draft binds."""
    out = [
        {"id": CTX_INSTRUMENT, "label": f"{CTX_INSTRUMENT} (the instrument of the intent)"},
        {"id": CTX_UPSTREAM, "label": f"{CTX_UPSTREAM} (the product the intent came from)"},
        {"id": CTX_ORIGIN, "label": f"{CTX_ORIGIN} (the product the root was addressed to)"},
        {"id": CTX_POP, "label": f"{CTX_POP} (the Pop of the intent)"},
    ]
    seen: set[str] = set()
    for _, product_id, product in draft.products:
        if product.get("product_class") not in INSTRUMENT_PRODUCT_CLASSES:
            continue
        for name in sorted(_roles(product)):
            if name not in seen:
                seen.add(name)
                reference = f"{CTX_INSTRUMENT}.{name}"
                out.append({"id": reference, "label": f"{reference} (role {name} of the instrument)"})
    return out


def _intents(profile: dict[str, Any]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    for intent in _rows(profile, "transaction_intents"):
        intent_id = _text(intent.get("intent_id"))
        if intent_id is not None:
            yield intent_id, _rows(intent, "destinations")


def _intent_entries(draft: _Draft) -> list[dict[str, Any]]:
    out = []
    for profile_id, profile in _profiles(draft.doc):
        for intent_id, legs in _intents(profile):
            outgoing = [o for o in (_text(leg.get("outgoing_intent_id")) for leg in legs) if o]
            out.append({"id": intent_id, "label": intent_id, **draft.in_profile(profile_id),
                        "terminal": not legs, "outgoing": outgoing})
    return out


def _outgoing_intent_entries(draft: _Draft) -> list[dict[str, Any]]:
    """One entry per destination of an intent. `delivers_purchase` /
    `delivers_refund`: a money-moving purchase / refund of some channel
    reaches an instrument that channel accepts over this destination, under
    this id (spec 97 §Fitting kits to existing routes)."""
    out = []
    delivered = routes.World(draft.doc).money_moving_deliveries()
    for profile_id, profile in _profiles(draft.doc):
        for intent_id, legs in _intents(profile):
            for leg in legs:
                outgoing = _text(leg.get("outgoing_intent_id"))
                if outgoing is None:
                    continue
                role = _text(leg.get("destination_role"))
                directions = delivered.get((profile_id, intent_id, role, outgoing), ())
                out.append({"id": outgoing, "label": f"{outgoing} (to {role or 'no role'})",
                            **draft.in_profile(profile_id), "intent": intent_id,
                            "destination_role": role,
                            "delivers_purchase": routes.PURCHASE in directions,
                            "delivers_refund": routes.REFUND in directions})
    return out


def _sequences(profile: dict[str, Any], sequences_key: str, rows_key: str, id_key: str,
               ) -> Iterator[tuple[Optional[str], list[str]]]:
    """`(sequence_id, ids of its rows)` of each sequence of a profile."""
    for sequence in _rows(profile, sequences_key):
        ids = [i for i in (_text(row.get(id_key)) for row in _rows(sequence, rows_key)) if i]
        yield _text(sequence.get("sequence_id")), ids


_FEES = ("fee_sequences", "fees", "fee_id")
_DEMANDS = ("settlement_demand_sequences", "settlement_demands", "settlement_demand_id")


def _contract_entries(draft: _Draft, keys: tuple[str, str, str]) -> list[dict[str, Any]]:
    out = []
    for profile_id, profile in _profiles(draft.doc):
        for sequence_id, ids in _sequences(profile, *keys):
            out.extend({"id": i, "label": i, **draft.in_profile(profile_id), "sequence": sequence_id}
                       for i in ids)
    return out


def _sequence_entries(draft: _Draft, keys: tuple[str, str, str]) -> list[dict[str, Any]]:
    out = []
    for profile_id, profile in _profiles(draft.doc):
        for sequence_id, ids in _sequences(profile, *keys):
            if sequence_id is not None:
                out.append({"id": sequence_id, "label": sequence_id, **draft.in_profile(profile_id),
                            "count": len(ids)})
    return out


def _path_entries(draft: _Draft, list_key: str, ref_key: str) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Containers or ledgers, each with its profile: a ref and a path,
    context-scoped when the path has `{ctx.holder}`."""
    for profile_id, profile in _profiles(draft.doc):
        for row in _rows(profile, list_key):
            ref_id = _text(row.get(ref_key))
            if ref_id is None:
                continue
            path = _text(row.get("path_pattern"))
            yield profile, {"id": ref_id, "label": ref_id, **draft.in_profile(profile_id),
                            "path_pattern": path,
                            "context_scoped": path is not None and is_holder_scoped_pattern(path)}


def _container_entries(draft: _Draft) -> list[dict[str, Any]]:
    """Containers, with the products that author an opening row for each
    (`value_container_balances`), among the products that bind the profile."""
    openings: dict[str, list[str]] = {}
    for _, product_id, product in draft.products:
        for row in _rows(_dict(product.get("pipeline_role_bindings")), "value_container_balances"):
            container_ref = _text(row.get("container_ref"))
            if container_ref is not None:
                openings.setdefault(container_ref, []).append(product_id)
    out = []
    for _, entry in _path_entries(draft, "value_container_construction", "container_ref"):
        opened_by = [p for p in entry["product"] if p in openings.get(entry["id"], [])]
        out.append({**entry, "has_opening": bool(opened_by), "opening_products": opened_by})
    return out


def _ledger_entries(draft: _Draft) -> list[dict[str, Any]]:
    """Ledgers, with whether the profile maps the ledger to a container or a
    claim (`ledger_value_container_map`)."""
    out = []
    for profile, entry in _path_entries(draft, "ledger_construction", "ledger_ref"):
        mapped = any(row.get("ledger_ref") == entry["id"]
                     for row in _rows(profile, "ledger_value_container_map"))
        out.append({**entry, "mapped": mapped})
    return out


def _end_text(rule: dict[str, Any], side: str, ref_key: str) -> str:
    """One end of a rule, for a label: a ref, or a claim end."""
    ref_id = _text(rule.get(f"{side}_{ref_key}"))
    if ref_id is not None:
        return ref_id
    claim = _dict(rule.get(f"{side}_claim"))
    claim_ref = _text(claim.get("claim_ref"))
    if claim_ref is not None:
        return f"claim {claim_ref} at {_text(claim.get('custodian_role')) or 'no custodian role'}"
    return "?"


def _rule_entries(draft: _Draft, list_key: str, ref_key: str, *, posts: bool = False) -> list[dict[str, Any]]:
    """The rules of one list of each profile that have no id of their own
    (posting rules, asset transfers): one entry per rule, named by its
    trigger. `index` is the rule's position in the list; `occurrence` its
    position among the rules of the profile with the same trigger, of which
    there are `count`. With `posts`, each entry says whether the rule is a
    purchase posting or a refund posting of an issuer profile (`posts`:
    `purchase`, `refund` or null; spec 97 §Fitting kits to existing routes)."""
    out = []
    world = routes.World(draft.doc) if posts else None
    for profile_id, profile in _profiles(draft.doc):
        value = profile.get(list_key)
        rules = value if isinstance(value, list) else []
        seen: dict[str, int] = {}
        entries = []
        for index, rule in enumerate(rules):
            trigger = _text(rule.get("trigger_id")) if isinstance(rule, dict) else None
            if trigger is None:
                continue
            occurrence = seen.get(trigger, 0)
            seen[trigger] = occurrence + 1
            entries.append({
                "id": trigger,
                "label": f"{trigger}: {_end_text(rule, 'source', ref_key)} -> "
                         f"{_end_text(rule, 'destination', ref_key)}",
                **draft.in_profile(profile_id),
                "index": index, "occurrence": occurrence,
                **({"posts": world.posting_direction(rule)} if world is not None else {}),
            })
        for entry in entries:
            entry["count"] = seen[entry["id"]]
        out.extend(entries)
    return out


def _trigger_entries(draft: _Draft) -> list[dict[str, Any]]:
    """Every id a rule may be triggered by, of any profile: intent ids,
    outgoing intent ids, fee ids and settlement demand ids. One entry per id."""
    found: dict[str, dict[str, Any]] = {}
    sources: tuple[tuple[str, Callable[[_Draft], list[dict[str, Any]]]], ...] = (
        ("intent", _intent_entries),
        ("outgoing_intent", _outgoing_intent_entries),
        ("fee", lambda dr: _contract_entries(dr, _FEES)),
        ("demand", lambda dr: _contract_entries(dr, _DEMANDS)),
    )
    for kind, entries in sources:
        for entry in entries(draft):
            row = found.setdefault(entry["id"], {"id": entry["id"], "kinds": [], "profiles": []})
            if kind not in row["kinds"]:
                row["kinds"].append(kind)
            if entry["profile"] not in row["profiles"]:
                row["profiles"].append(entry["profile"])
    for row in found.values():
        row["label"] = f"{row['id']} ({', '.join(row['kinds']).replace('_', ' ')})"
    return list(found.values())


def _pop_claim_ref(pop: dict[str, Any]) -> str:
    return _text(_dict(pop.get("own_funds")).get("claim_ref")) or DEFAULT_POP_CLAIM_REF


def _opening_rows(draft: _Draft) -> list[tuple[str, Any, Any]]:
    """`(custodian product_id, holder_id, claim_ref)` of every opening claim
    row a product authors (`deposit_opening_balances`)."""
    return [(product_id, row.get("holder_id"), row.get("claim_ref"))
            for _, product_id, product in draft.products
            for row in _rows(product, "deposit_opening_balances")]


def _claim_entries(draft: _Draft) -> list[dict[str, Any]]:
    """The claims holders declare: each `claims[]` entry of a product, and the
    claim of each Pop (at its custodian when it binds one). `has_opening`:
    the custodian authors an opening row for the claim."""
    opened = _opening_rows(draft)

    def has_opening(custodian: Optional[dict[str, Any]], holder_id: str, claim_ref: str) -> bool:
        return custodian is not None and (custodian["product"], holder_id, claim_ref) in opened

    out = []
    for vendor_id, product_id, product in draft.products:
        roles = _roles(product)
        for claim in _rows(product, "claims"):
            claim_ref = _text(claim.get("claim_ref"))
            if claim_ref is None:
                continue
            role = _text(claim.get("custodian_role"))
            target = _text(_dict(roles.get(role)).get("product_id")) if role is not None else None
            out.append({
                "id": claim_ref,
                "label": f"{claim_ref} (at {role or 'no custodian role'})",
                "holder": product_id, "holder_kind": "product",
                "vendor": vendor_id, "product": product_id,
                "profile": _text(product.get("pipeline_profile_id")),
                "custodian_role": role,
                "custodian": draft.located({"vendor": None, "product": target}) if target else None,
            })
            out[-1]["has_opening"] = has_opening(out[-1]["custodian"], product_id, claim_ref)
    for pop_id, pop in _pops(draft.doc):
        claim_ref = _pop_claim_ref(pop)
        out.append({
            "id": claim_ref,
            "label": f"{claim_ref} (of Pop {pop_id})",
            "holder": pop_id, "holder_kind": "pop", "pop": pop_id,
            "custodian": draft.located(_product_ref(_dict(pop.get("own_funds")).get("custodian_product"))),
        })
        out[-1]["has_opening"] = has_opening(out[-1]["custodian"], pop_id, claim_ref)
    return out


def _holder_entries(draft: _Draft) -> list[dict[str, Any]]:
    """Who may hold a claim at a custodian: every Pop, and every product that
    declares a claim."""
    out = [{"id": pop_id, "label": _label(pop, "pop_label", pop_id), "holder_kind": "pop",
            "claims": [_pop_claim_ref(pop)]}
           for pop_id, pop in _pops(draft.doc)]
    for vendor_id, product_id, product in draft.products:
        claims = [c for c in (_text(row.get("claim_ref")) for row in _rows(product, "claims")) if c]
        if claims:
            out.append({"id": product_id, "label": _label(product, "product_label", product_id),
                        "holder_kind": "product", "vendor": vendor_id, "claims": claims})
    return out


def _link_entries(draft: _Draft, list_key: str) -> list[dict[str, Any]]:
    """The products one list of links of each Pop names."""
    out = []
    for pop_id, pop in _pops(draft.doc):
        for link in _rows(pop, list_key):
            product_id = _text(link.get("product_id"))
            if product_id is None:
                continue
            vendor_id = _text(link.get("vendor_id")) or draft.owner.get(product_id)
            out.append({"id": product_id, "label": product_id, "pop": pop_id, "vendor": vendor_id})
    return out


_BUILDERS: dict[str, Callable[[_Draft], list[dict[str, Any]]]] = {
    "vendor": _vendor_entries,
    "product": _product_entries,
    "pop": _pop_entries,
    "profile": _profile_entries,
    "calendar": _calendar_entries,
    "region": _region_entries,
    "role": _role_entries,
    "intent": _intent_entries,
    "outgoing_intent": _outgoing_intent_entries,
    "trigger": _trigger_entries,
    "fee": lambda draft: _contract_entries(draft, _FEES),
    "demand": lambda draft: _contract_entries(draft, _DEMANDS),
    "fee_sequence": lambda draft: _sequence_entries(draft, _FEES),
    "demand_sequence": lambda draft: _sequence_entries(draft, _DEMANDS),
    "container": _container_entries,
    "ledger": _ledger_entries,
    "claim": _claim_entries,
    "holder": _holder_entries,
    "product_link": lambda draft: _link_entries(draft, "product_links"),
    "channel_link": lambda draft: _link_entries(draft, "channel_links"),
    "posting_rule": lambda draft: _rule_entries(draft, "posting_rules", "ledger_ref", posts=True),
    "asset_transfer": lambda draft: _rule_entries(draft, "asset_transfer_rules", "container_ref"),
    CONTEXT_ROLE: _context_role_entries,
}
assert set(_BUILDERS) == set(REF_KINDS) | {CONTEXT_ROLE}


def reference_index(doc: Any) -> dict[str, list[dict[str, Any]]]:
    """What the pickers of a form offer, by reference kind.

    Every kind is present, with an empty list when the draft holds none. A
    kind whose entries cannot be read from this draft is empty."""
    try:
        draft = _Draft(doc if isinstance(doc, dict) else {})
    except Exception as exc:  # noqa: BLE001 - a draft may hold anything
        logger.warning("reference index: the draft could not be read (%s: %s)", type(exc).__name__, exc)
        draft = _Draft({})
    index: dict[str, list[dict[str, Any]]] = {}
    for kind, build in _BUILDERS.items():
        try:
            index[kind] = build(draft)
        except Exception as exc:  # noqa: BLE001 - one unreadable kind does not empty the others
            logger.warning("reference index: kind '%s' could not be read (%s: %s)",
                           kind, type(exc).__name__, exc)
            index[kind] = []
    return index
