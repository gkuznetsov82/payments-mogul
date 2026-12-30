"""Where every id of the draft document is referenced (spec 97 §Rename, §Delete).

One place knows which fields of the parsed document name a vendor, a product,
a Pop, a calendar, a region, a pipeline profile, an intent, a ledger, a
container, a fee or a settlement demand. Rename rewrites those fields; a
guided delete lists them, rebinds them or removes the rows that hold them
(ADR-0012 decisions 8, 9 and 22). The list follows what the loader resolves
(`engine/config/loader.py`); it is not a second validator, it only finds.

Entities are addressed the way the operations address them:

| kind              | key                                             |
|-------------------|-------------------------------------------------|
| `calendar`        | `calendar_id`                                   |
| `region`          | `region_id`                                     |
| `vendor`          | `vendor_id`                                     |
| `product`         | `product_id`, optional `vendor_id`              |
| `pop`             | `pop_id`                                        |
| `profile`         | `pipeline_profile_id`                           |
| `intent`          | `pipeline_profile_id`, `intent_id`              |
| `ledger`          | `pipeline_profile_id`, `ledger_ref`             |
| `container`       | `pipeline_profile_id`, `container_ref`          |
| `fee`             | `pipeline_profile_id`, `fee_id`                 |
| `demand`          | `pipeline_profile_id`, `settlement_demand_id`   |
| `fee_sequence`    | `pipeline_profile_id`, `sequence_id`            |
| `demand_sequence` | `pipeline_profile_id`, `sequence_id`            |

How trigger ids are scoped. A `trigger_ids` entry or a `trigger_id` is a
string; the loader matches it against intent ids, outgoing intent ids, fee
ids and settlement demand ids. This module reads a trigger as a reference to:

- a **fee** when it stands in the same profile and names that id. A fee id
  triggers later fees, demands, postings and transfers of its own profile
  only.
- an **intent** when it names, in any profile, the `intent_id` of that entry
  or the `outgoing_intent_id` of one of its destinations. The loader knows a
  trigger id through any profile's intent or outgoing intent, and a rule of
  a downstream profile is triggered by the intent this entry forwards to it.
  No rename rewrites these (there is no `rename_intent`); only a delete
  reads them.
- a **settlement demand** when it stands in the same profile and names that
  id, or in another profile while no other profile declares a demand of that
  id. A demand id may trigger a later demand, a posting or a transfer in any
  profile (spec 40 §Stage 5), and two profiles may each declare the same
  contract demand id, so a trigger elsewhere is this demand's only while this
  profile is the one that declares it.

One trigger has one reading. A trigger is the fee's or the demand's only
when nothing else it could name carries the id:

- while an intent entry of any profile declares or forwards the id
  (`intent_id_known`), a trigger on it is the intent's and never a fee's or a
  demand's. The loader accepts a fee or a demand whose id is also an intent
  id; rename refuses to make one (`id_in_use`).
- a trigger in a profile that declares a fee of the id is that fee's, and not
  a demand's of another profile.

A rename leaves the triggers it does not read as its own where they are and
says so (`triggers_left_alone`).

A delete counts such a trigger as a remaining reference only when the id
would be unknown to the loader once the delete is done
(`trigger_stays_known`): a trigger on an intent that still arrives from
another profile's destination keeps standing.

Nothing here looks for a party, a role or a container by a known name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from engine.config.models import CUSTODIAN_PRODUCT_CLASS, DEFAULT_POP_CLAIM_REF
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError


#: The id field (or fields) that address an entity of each kind.
ID_FIELDS: dict[str, tuple[str, ...]] = {
    "calendar": ("calendar_id",),
    "region": ("region_id",),
    "vendor": ("vendor_id",),
    "product": ("vendor_id", "product_id"),
    "pop": ("pop_id",),
    "profile": ("pipeline_profile_id",),
    "intent": ("pipeline_profile_id", "intent_id"),
    "ledger": ("pipeline_profile_id", "ledger_ref"),
    "container": ("pipeline_profile_id", "container_ref"),
    "fee": ("pipeline_profile_id", "fee_id"),
    "demand": ("pipeline_profile_id", "settlement_demand_id"),
    "fee_sequence": ("pipeline_profile_id", "sequence_id"),
    "demand_sequence": ("pipeline_profile_id", "sequence_id"),
}

#: The one field of a key that is the entity's own id (what a rename changes
#: and what a rebind target names).
OWN_ID_FIELD: dict[str, str] = {kind: fields[-1] for kind, fields in ID_FIELDS.items()}

#: Reference kinds that are a trigger entry (see the module text on scoping).
TRIGGER_KINDS = ("fee_trigger", "demand_trigger", "posting_rule_trigger", "asset_transfer_trigger")


# ------------------------------------------------------------------- entities


@dataclass
class Entity:
    """One addressable entity of the document, found by its key."""

    kind: str
    #: The full key: every field of `ID_FIELDS[kind]`.
    key: dict[str, Any]
    obj: dict[str, Any]
    #: The list of the document that holds `obj`.
    container: list[Any]
    path: str
    vendor: Optional[dict[str, Any]] = None
    profile: Optional[dict[str, Any]] = None
    sequence: Optional[dict[str, Any]] = None

    @property
    def own_id(self) -> Any:
        return self.key[OWN_ID_FIELD[self.kind]]

    @property
    def label(self) -> str:
        """The id as a preview shows it: `vendor/product` for a product,
        `profile/id` for an entity of a profile."""
        fields = ID_FIELDS[self.kind]
        return "/".join(str(self.key[f]) for f in fields)

    def remove(self) -> bool:
        return drop(self.container, self.obj)


def drop(rows: list[Any], row: Any) -> bool:
    """Remove `row` from `rows` by identity (two equal rows are two rows)."""
    for i, item in enumerate(rows):
        if item is row:
            del rows[i]
            return True
    return False


def _rows(holder: Any, key: str) -> list[Any]:
    rows = holder.get(key) if isinstance(holder, dict) else None
    return rows if isinstance(rows, list) else []


def _row_with(rows: list[Any], field_name: str, value: Any) -> Optional[dict[str, Any]]:
    return next((r for r in rows if isinstance(r, dict) and r.get(field_name) == value), None)


def vendor_path(vendor_id: Any) -> str:
    return f"world.vendor_agents[{vendor_id}]"


def product_path(vendor_id: Any, product_id: Any) -> str:
    return f"world.vendor_agents[{vendor_id}].products[{product_id}]"


def pop_path(pop_id: Any) -> str:
    return f"world.pops[{pop_id}]"


def profile_path(profile_id: Any) -> str:
    return f"pipeline.pipeline_profiles[{profile_id}]"


_PROFILE_LISTS: dict[str, tuple[str, str, str]] = {
    # kind -> (list key, id field, what not_found calls it)
    "intent": ("transaction_intents", "intent_id", "intent"),
    "ledger": ("ledger_construction", "ledger_ref", "ledger"),
    "container": ("value_container_construction", "container_ref", "container"),
    "fee_sequence": ("fee_sequences", "sequence_id", "fee sequence"),
    "demand_sequence": ("settlement_demand_sequences", "sequence_id", "settlement demand sequence"),
}


def locate(doc: dict[str, Any], kind: str, key: dict[str, Any]) -> Entity:
    """The entity `key` addresses. Raises `not_found` when it is not there."""
    if kind not in ID_FIELDS:
        raise OperationError("invalid_argument", f"'{kind}' is not a kind of entity that is referenced")
    if kind in ("calendar", "region"):
        id_field = OWN_ID_FIELD[kind]
        rows = _rows(doc, "calendars" if kind == "calendar" else "regions")
        row = _row_with(rows, id_field, key[id_field])
        if row is None:
            raise d.not_found(kind, key[id_field])
        section = "calendars" if kind == "calendar" else "regions"
        return Entity(kind, {id_field: key[id_field]}, row, rows, f"{section}[{key[id_field]}]")
    if kind == "vendor":
        vendor = d.require_vendor(doc, key["vendor_id"])
        return Entity(kind, {"vendor_id": key["vendor_id"]}, vendor, d.vendors(doc),
                      vendor_path(key["vendor_id"]), vendor=vendor)
    if kind == "product":
        vendor, product = d.require_product(doc, key["product_id"], key.get("vendor_id"))
        vendor_id = vendor.get("vendor_id")
        return Entity(kind, {"vendor_id": vendor_id, "product_id": key["product_id"]}, product,
                      d.products_of(vendor), product_path(vendor_id, key["product_id"]), vendor=vendor)
    if kind == "pop":
        pop = d.require_pop(doc, key["pop_id"])
        return Entity(kind, {"pop_id": key["pop_id"]}, pop, d.pops(doc), pop_path(key["pop_id"]))
    profile_id = key["pipeline_profile_id"]
    profile = d.require_profile(doc, profile_id)
    base = profile_path(profile_id)
    if kind == "profile":
        return Entity(kind, {"pipeline_profile_id": profile_id}, profile, d.profiles(doc), base,
                      profile=profile)
    if kind == "fee":
        found = d.find_fee(profile, key["fee_id"])
        if found is None:
            raise d.not_found("fee", key["fee_id"], pipeline_profile_id=profile_id)
        seq, fee = found
        return Entity(kind, {"pipeline_profile_id": profile_id, "fee_id": key["fee_id"]}, fee,
                      seq["fees"], f"{base}.fee_sequences[{seq.get('sequence_id')}].fees[{key['fee_id']}]",
                      profile=profile, sequence=seq)
    if kind == "demand":
        demand_id = key["settlement_demand_id"]
        found = d.find_demand(profile, demand_id)
        if found is None:
            raise d.not_found("settlement demand", demand_id, pipeline_profile_id=profile_id)
        seq, demand = found
        return Entity(kind, {"pipeline_profile_id": profile_id, "settlement_demand_id": demand_id},
                      demand, seq["settlement_demands"],
                      f"{base}.settlement_demand_sequences[{seq.get('sequence_id')}]"
                      f".settlement_demands[{demand_id}]",
                      profile=profile, sequence=seq)
    list_key, id_field, noun = _PROFILE_LISTS[kind]
    rows = d.profile_list(profile, list_key)
    row = _row_with(rows, id_field, key[id_field])
    if row is None:
        raise d.not_found(noun, key[id_field], pipeline_profile_id=profile_id)
    return Entity(kind, {"pipeline_profile_id": profile_id, id_field: key[id_field]}, row, rows,
                  f"{base}.{list_key}[{key[id_field]}]", profile=profile,
                  sequence=row if kind in ("fee_sequence", "demand_sequence") else None)


# ----------------------------------------------------------------- references


@dataclass
class Reference:
    """One field of the document that names an entity."""

    #: Kind of the entity named (a key of `ID_FIELDS`).
    target_kind: str
    #: What kind of reference it is: `product_link`, `channel_link`,
    #: `role_selector`, `pop_custodian`, `deposit_opening_holder`,
    #: `region_calendar`, `vendor_region`, `pop_region`, `profile_binding`,
    #: `fee_trigger`, `demand_trigger`, `posting_rule_trigger`,
    #: `asset_transfer_trigger`, `posting_rule_ledger`, `ledger_map_ledger`,
    #: `asset_transfer_container`, `payment_policy_source`,
    #: `ledger_map_container`, `container_opening`, `balance_container`.
    kind: str
    #: Human document path, unique among the references of one document.
    path: str
    #: The entity that holds the reference: `{"kind", "id"}`.
    owner: dict[str, Any]
    description: str
    #: The id the field holds now (`vendor/product` for a pair).
    current: Any
    #: Objects whose removal removes this reference too, innermost first
    #: (the row, the entity that holds it, that entity's parents).
    holders: tuple[Any, ...] = ()
    #: The field (or row) the reference occupies. Two references with the same
    #: slot are the same field seen from two targets (a link names a vendor
    #: and a product).
    slot: tuple[Any, ...] = ()
    #: The entity that holds the reference, when it cannot stand without the
    #: target and a cascade deletes it: `(kind, key)`.
    dependent: Optional[tuple[str, dict[str, Any]]] = None
    #: When the dependent falls: `always`, or `last_trigger` (only when every
    #: trigger it has is cut).
    dependent_when: Optional[str] = None
    #: False when the row cannot be removed and leave its owner standing (a
    #: region needs its calendar): the reference is rebound or its owner is
    #: deleted by a cascade.
    removable: bool = True
    #: Reference-kind specifics a caller may need (`role`, `trigger_list`).
    extra: dict[str, Any] = field(default_factory=dict)
    #: The key of the entity named (set by `references_to`).
    target_key: dict[str, Any] = field(default_factory=dict)
    _rewrite: Optional[Callable[[dict[str, Any]], None]] = field(default=None, repr=False)
    _remove: Optional[Callable[[], list[tuple[str, str, str]]]] = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "description": self.description,
            "owner": dict(self.owner),
            "target_kind": self.target_kind,
            "target": dict(self.target_key),
            "current": self.current,
        }

    def held_by(self, removed: set[int]) -> bool:
        """Whether one of the objects that hold the reference is in `removed`
        (a set of `id()`): the reference goes with it."""
        return any(id(h) in removed for h in self.holders)

    def rewrite(self, key: dict[str, Any]) -> None:
        """Point the reference at the entity `key` addresses (same kind)."""
        assert self._rewrite is not None
        self._rewrite(key)

    def remove(self) -> list[tuple[str, str, str]]:
        """Remove the dependent row that holds the reference. Returns what was
        removed as `(kind, id, path)`; empty when it was already gone."""
        assert self._remove is not None
        return self._remove()


def _pair(vendor_id: Any, product_id: Any) -> str:
    return f"{vendor_id}/{product_id}"


def _unique_seg(rows: list[Any], row: Any, key_field: str) -> str:
    """A path segment for `row`: its key when that is unique in `rows`, else
    its zero-based index."""
    value = row.get(key_field) if isinstance(row, dict) else None
    if value is not None and sum(1 for r in rows if isinstance(r, dict) and r.get(key_field) == value) == 1:
        return str(value)
    return str(next(i for i, r in enumerate(rows) if r is row))


# ------------------------------------------------------------ world references


def selector_names_product(doc: dict[str, Any], selector: Any, vendor: dict[str, Any],
                           product: dict[str, Any]) -> bool:
    """Whether a role selector resolves to `product` of `vendor`: by
    `product_id`, narrowed by `agent_id` when the selector gives one, else the
    first product of that id in the document (as the loader resolves it)."""
    if not isinstance(selector, dict) or selector.get("product_id") != product.get("product_id"):
        return False
    if selector.get("agent_id"):
        return selector["agent_id"] == vendor.get("vendor_id")
    found = d.find_product(doc, product.get("product_id"))
    return found is not None and found[1] is product


def _pop_claim_ref(pop: dict[str, Any]) -> Any:
    own = pop.get("own_funds")
    ref = own.get("claim_ref") if isinstance(own, dict) else None
    return DEFAULT_POP_CLAIM_REF if ref is None else ref


def _pop_custodian_is(pop: dict[str, Any], vendor: dict[str, Any], product: dict[str, Any]) -> bool:
    own = pop.get("own_funds")
    ref = own.get("custodian_product") if isinstance(own, dict) else None
    return (isinstance(ref, dict) and ref.get("vendor_id") == vendor.get("vendor_id")
            and ref.get("product_id") == product.get("product_id"))


def claim_declared(doc: dict[str, Any], custodian_vendor: dict[str, Any], custodian: dict[str, Any],
                   holder_kind: str, holder: dict[str, Any], claim_ref: Any) -> bool:
    """Whether `holder` (a `product` or a `pop`) declares claim `claim_ref` at
    `custodian`, as the loader reads it: a product through an entry of its
    `claims[]` whose `custodian_role` it binds to that custodian, a Pop
    through its `own_funds` (`custodian_product` and `claim_ref`)."""
    if holder_kind == "pop":
        return _pop_custodian_is(holder, custodian_vendor, custodian) and _pop_claim_ref(holder) == claim_ref
    for claim in _rows(holder, "claims"):
        if not isinstance(claim, dict) or claim.get("claim_ref") != claim_ref:
            continue
        target = d.resolve_role_product(doc, holder, claim.get("custodian_role"))
        if target is not None and target[1] is custodian:
            return True
    return False


def deposit_row_holder(
    doc: dict[str, Any], custodian_vendor: dict[str, Any], custodian: dict[str, Any], row: dict[str, Any],
) -> Optional[tuple[str, dict[str, Any]]]:
    """Who a `deposit_opening_balances[]` row of `custodian` names:
    `("product", product)` or `("pop", pop)`. `holder_id` is a bare id, so the
    holder is the one that declares that claim at this custodian
    (`claim_declared`); a row no holder declares goes by the id alone, a
    product before a Pop."""
    holder_id, claim_ref = row.get("holder_id"), row.get("claim_ref")
    products = [p for _v, p in d.iter_products(doc) if p.get("product_id") == holder_id]
    for product in products:
        if claim_declared(doc, custodian_vendor, custodian, "product", product, claim_ref):
            return "product", product
    pops = [p for p in d.pops(doc) if isinstance(p, dict) and p.get("pop_id") == holder_id]
    for pop in pops:
        if claim_declared(doc, custodian_vendor, custodian, "pop", pop, claim_ref):
            return "pop", pop
    if products:
        return "product", products[0]
    if pops:
        return "pop", pops[0]
    return None


def _deposit_rows(doc: dict[str, Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any], list[Any], dict[str, Any]]]:
    """Every `(vendor, product, rows, row)` of every `deposit_opening_balances`."""
    for vendor, product in d.iter_products(doc):
        rows = _rows(product, "deposit_opening_balances")
        for row in list(rows):
            if isinstance(row, dict):
                yield vendor, product, rows, row


def _holder_row_reference(target_kind: str, vendor: dict[str, Any], product: dict[str, Any],
                          rows: list[Any], row: dict[str, Any]) -> Reference:
    vid, pid = vendor.get("vendor_id"), product.get("product_id")
    holder_id, claim_ref = row.get("holder_id"), row.get("claim_ref")
    path = f"{product_path(vid, pid)}.deposit_opening_balances[{holder_id}/{claim_ref}]"
    id_field = OWN_ID_FIELD[target_kind]

    def rewrite(key: dict[str, Any]) -> None:
        row["holder_id"] = key[id_field]

    def remove() -> list[tuple[str, str, str]]:
        return [("deposit_opening", f"{holder_id}/{claim_ref}", path)] if drop(rows, row) else []

    return Reference(
        target_kind, "deposit_opening_holder", path,
        {"kind": "product", "id": _pair(vid, pid)},
        f"custodian {_pair(vid, pid)} opens claim '{claim_ref}' of holder '{holder_id}' "
        f"at {row.get('opening_amount')}",
        holder_id, holders=(row, product, vendor), slot=(id(row), "holder"),
        _rewrite=rewrite, _remove=remove)


def _link_reference(target_kind: str, pop: dict[str, Any], list_key: str, link: dict[str, Any]) -> Reference:
    pop_id = pop.get("pop_id")
    kind = "product_link" if list_key == "product_links" else "channel_link"
    noun = "instrument" if kind == "product_link" else "channel"
    rows = pop[list_key]
    pair = _pair(link.get("vendor_id"), link.get("product_id"))
    path = f"{pop_path(pop_id)}.{list_key}[{pair}]"

    def rewrite(key: dict[str, Any]) -> None:
        if key.get("vendor_id") is not None:
            link["vendor_id"] = key["vendor_id"]
        if target_kind == "product":
            link["product_id"] = key["product_id"]

    def remove() -> list[tuple[str, str, str]]:
        return [(kind, f"{pop_id} -> {pair}", path)] if drop(rows, link) else []

    return Reference(
        target_kind, kind, path if target_kind == "product" else path + ".vendor_id",
        {"kind": "pop", "id": pop_id},
        f"Pop '{pop_id}' links to {noun} {pair}",
        pair if target_kind == "product" else link.get("vendor_id"),
        holders=(link, pop), slot=(id(link), "link"), _rewrite=rewrite, _remove=remove)


def _custodian_reference(target_kind: str, pop: dict[str, Any]) -> Reference:
    pop_id = pop.get("pop_id")
    own = pop["own_funds"]
    ref = own["custodian_product"]
    pair = _pair(ref.get("vendor_id"), ref.get("product_id"))
    path = f"{pop_path(pop_id)}.own_funds.custodian_product"

    def rewrite(key: dict[str, Any]) -> None:
        if key.get("vendor_id") is not None:
            ref["vendor_id"] = key["vendor_id"]
        if target_kind == "product":
            ref["product_id"] = key["product_id"]

    def remove() -> list[tuple[str, str, str]]:
        # As `unbind_pop_custodian` leaves the Pop (spec 97 §Pops): no
        # custodian, everything cash. The Pop's opening row is a row of the
        # custodian and goes with it.
        if own.get("custodian_product") is not ref:
            return []
        del own["custodian_product"]
        own["cash_share"] = 1.0
        return [("pop_custodian", f"{pop_id} -> {pair}", path)]

    return Reference(
        target_kind, "pop_custodian", path if target_kind == "product" else path + ".vendor_id",
        {"kind": "pop", "id": pop_id},
        f"Pop '{pop_id}' keeps its claim at custodian {pair} (cash_share {own.get('cash_share')})",
        pair if target_kind == "product" else ref.get("vendor_id"),
        holders=(pop,), slot=(id(ref), "custodian"), _rewrite=rewrite, _remove=remove)


def _selector_reference(target_kind: str, vendor: dict[str, Any], product: dict[str, Any],
                        role: str, selector: dict[str, Any]) -> Reference:
    vid, pid = vendor.get("vendor_id"), product.get("product_id")
    roles = d.entity_roles(product)
    path = f"{product_path(vid, pid)}.pipeline_role_bindings.entity_roles.{role}"
    shown = ", ".join(f"{k}: {selector[k]}" for k in ("agent_id", "product_id") if selector.get(k))

    def rewrite(key: dict[str, Any]) -> None:
        if target_kind == "vendor":
            selector["agent_id"] = key["vendor_id"]
            return
        selector["product_id"] = key["product_id"]
        if selector.get("agent_id") and key.get("vendor_id") is not None:
            selector["agent_id"] = key["vendor_id"]

    def remove() -> list[tuple[str, str, str]]:
        if roles.get(role) is not selector:
            return []
        del roles[role]
        return [("role_binding", f"{_pair(vid, pid)}.{role}", path)]

    return Reference(
        target_kind, "role_selector", path if target_kind == "product" else path + ".agent_id",
        {"kind": "product", "id": _pair(vid, pid)},
        f"product {_pair(vid, pid)} binds role '{role}' to {{{shown}}}",
        selector.get("product_id") if target_kind == "product" else selector.get("agent_id"),
        holders=(product, vendor), slot=(id(selector), "selector"),
        extra={"role": role, "product": product},
        _rewrite=rewrite, _remove=remove)


def _vendor_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Every field that holds the `vendor_id`: Pop links, role selector
    `agent_id`, a Pop's `custodian_product.vendor_id`."""
    vendor_id = entity.key["vendor_id"]
    refs: list[Reference] = []
    for pop in d.pops(doc):
        if not isinstance(pop, dict):
            continue
        for list_key in ("product_links", "channel_links"):
            for link in _rows(pop, list_key):
                if isinstance(link, dict) and link.get("vendor_id") == vendor_id:
                    refs.append(_link_reference("vendor", pop, list_key, link))
        own = pop.get("own_funds")
        ref = own.get("custodian_product") if isinstance(own, dict) else None
        if isinstance(ref, dict) and ref.get("vendor_id") == vendor_id:
            refs.append(_custodian_reference("vendor", pop))
    for vendor, product in d.iter_products(doc):
        for role, selector in d.entity_roles(product).items():
            if isinstance(selector, dict) and selector.get("agent_id") == vendor_id:
                refs.append(_selector_reference("vendor", vendor, product, role, selector))
    return refs


def _product_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Every field that names the product: Pop links, role selectors (its own
    included), a Pop's `custodian_product`, and custodian opening rows whose
    holder is the product."""
    vendor, product = entity.vendor, entity.obj
    assert vendor is not None
    vendor_id, product_id = entity.key["vendor_id"], entity.key["product_id"]
    refs: list[Reference] = []
    for pop in d.pops(doc):
        if not isinstance(pop, dict):
            continue
        for list_key in ("product_links", "channel_links"):
            for link in _rows(pop, list_key):
                if (isinstance(link, dict) and link.get("vendor_id") == vendor_id
                        and link.get("product_id") == product_id):
                    refs.append(_link_reference("product", pop, list_key, link))
        if _pop_custodian_is(pop, vendor, product):
            refs.append(_custodian_reference("product", pop))
    for owner_vendor, owner in d.iter_products(doc):
        for role, selector in d.entity_roles(owner).items():
            if selector_names_product(doc, selector, vendor, product):
                refs.append(_selector_reference("product", owner_vendor, owner, role, selector))
    for cust_vendor, custodian, rows, row in _deposit_rows(doc):
        if row.get("holder_id") != product_id:
            continue
        holder = deposit_row_holder(doc, cust_vendor, custodian, row)
        if holder is not None and holder[0] == "product" and holder[1] is product:
            refs.append(_holder_row_reference("product", cust_vendor, custodian, rows, row))
    return refs


def _pop_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Custodian opening rows whose holder is the Pop."""
    refs: list[Reference] = []
    for cust_vendor, custodian, rows, row in _deposit_rows(doc):
        if row.get("holder_id") != entity.key["pop_id"]:
            continue
        holder = deposit_row_holder(doc, cust_vendor, custodian, row)
        if holder is not None and holder[0] == "pop" and holder[1] is entity.obj:
            refs.append(_holder_row_reference("pop", cust_vendor, custodian, rows, row))
    return refs


def _calendar_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    refs: list[Reference] = []
    for region in _rows(doc, "regions"):
        if not isinstance(region, dict) or region.get("calendar_id") != entity.key["calendar_id"]:
            continue
        region_id = region.get("region_id")

        def rewrite(key: dict[str, Any], region: dict[str, Any] = region) -> None:
            region["calendar_id"] = key["calendar_id"]

        refs.append(Reference(
            "calendar", "region_calendar", f"regions[{region_id}].calendar_id",
            {"kind": "region", "id": region_id},
            f"region '{region_id}' uses calendar '{entity.key['calendar_id']}'",
            entity.key["calendar_id"], holders=(region,), slot=(id(region), "calendar_id"),
            dependent=("region", {"region_id": region_id}), dependent_when="always",
            removable=False, _rewrite=rewrite))
    return refs


def _region_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    region_id = entity.key["region_id"]
    refs: list[Reference] = []
    holders: list[tuple[str, str, str, dict[str, Any]]] = []
    for vendor in d.vendors(doc):
        if isinstance(vendor, dict) and vendor.get("region_id") == region_id:
            holders.append(("vendor", "vendor_region", vendor_path(vendor.get("vendor_id")), vendor))
    for pop in d.pops(doc):
        if isinstance(pop, dict) and pop.get("region_id") == region_id:
            holders.append(("pop", "pop_region", pop_path(pop.get("pop_id")), pop))
    for owner_kind, kind, base, holder in holders:
        owner_id = holder.get("vendor_id" if owner_kind == "vendor" else "pop_id")
        path = f"{base}.region_id"

        def rewrite(key: dict[str, Any], holder: dict[str, Any] = holder) -> None:
            holder["region_id"] = key["region_id"]

        def remove(holder: dict[str, Any] = holder, kind: str = kind, owner_id: Any = owner_id,
                   path: str = path) -> list[tuple[str, str, str]]:
            if "region_id" not in holder:
                return []
            del holder["region_id"]
            return [(kind, f"{owner_id} -> {region_id}", path)]

        refs.append(Reference(
            "region", kind, path, {"kind": owner_kind, "id": owner_id},
            f"{owner_kind} '{owner_id}' is in region '{region_id}'",
            region_id, holders=(holder,), slot=(id(holder), "region_id"),
            _rewrite=rewrite, _remove=remove))
    return refs


def products_bound_to(doc: dict[str, Any], profile_id: Any) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Every `(vendor, product)` whose `pipeline_profile_id` is that profile."""
    return [(v, p) for v, p in d.iter_products(doc) if p.get("pipeline_profile_id") == profile_id]


def _profile_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Every product `pipeline_profile_id` that binds the profile."""
    profile_id = entity.key["pipeline_profile_id"]
    refs: list[Reference] = []
    for vendor, product in products_bound_to(doc, profile_id):
        vid, pid = vendor.get("vendor_id"), product.get("product_id")
        base = product_path(vid, pid)

        def rewrite(key: dict[str, Any], product: dict[str, Any] = product) -> None:
            product["pipeline_profile_id"] = key["pipeline_profile_id"]

        def remove(product: dict[str, Any] = product, base: str = base, vid: Any = vid,
                   pid: Any = pid) -> list[tuple[str, str, str]]:
            # The binding, and with it what resolves in the bound profile only:
            # the container opening rows and the balance container ref.
            if product.get("pipeline_profile_id") != profile_id:
                return []
            del product["pipeline_profile_id"]
            removed = [("profile_binding", f"{_pair(vid, pid)} -> {profile_id}", f"{base}.pipeline_profile_id")]
            bindings = d.bindings(product)
            rows = bindings.get("value_container_balances")
            if isinstance(rows, list):
                for row in list(rows):
                    ref = row.get("container_ref") if isinstance(row, dict) else None
                    removed.append((
                        "container_opening", f"{_pair(vid, pid)}.{ref}",
                        f"{base}.pipeline_role_bindings.value_container_balances[{ref}]"))
                del bindings["value_container_balances"]
            if product.get("balance_container_ref") is not None:
                removed.append((
                    "balance_container", f"{_pair(vid, pid)}.{product['balance_container_ref']}",
                    f"{base}.balance_container_ref"))
                del product["balance_container_ref"]
            return removed

        refs.append(Reference(
            "profile", "profile_binding", f"{base}.pipeline_profile_id",
            {"kind": "product", "id": _pair(vid, pid)},
            f"product {_pair(vid, pid)} binds pipeline profile '{profile_id}'",
            profile_id, holders=(product, vendor), slot=(id(product), "pipeline_profile_id"),
            dependent=("product", {"vendor_id": vid, "product_id": pid}), dependent_when="always",
            _rewrite=rewrite, _remove=remove))
    return refs


# ---------------------------------------------------------- profile references


def _rewrite_in_list(values: list[Any], old: Any, new: Any) -> None:
    """Replace `old` by `new` in a trigger list, keeping order and no duplicate."""
    out: list[Any] = []
    for value in values:
        value = new if value == old else value
        if value not in out:
            out.append(value)
    values[:] = out


def _trigger_references(target_kind: str, profile: dict[str, Any], trigger_id: Any,
                        skip: Optional[dict[str, Any]] = None) -> list[Reference]:
    """Every trigger entry of `profile` that names `trigger_id`: fee and
    demand `trigger_ids`, posting-rule and asset-transfer `trigger_id`.
    `skip` is the fee or demand that carries the id itself."""
    profile_id = profile.get("pipeline_profile_id")
    base = profile_path(profile_id)
    id_field = OWN_ID_FIELD[target_kind]
    refs: list[Reference] = []

    contracts: list[tuple[str, str, str, str, dict[str, Any], dict[str, Any]]] = []
    for seq, fee in d.iter_fees(profile):
        contracts.append(("fee", "fee_trigger", "fee_id", "fee_sequences", seq, fee))
    for seq, demand in d.iter_demands(profile):
        contracts.append(("demand", "demand_trigger", "settlement_demand_id",
                          "settlement_demand_sequences", seq, demand))
    for owner_kind, kind, owner_field, seq_key, seq, contract in contracts:
        triggers = contract.get("trigger_ids")
        if contract is skip or not isinstance(triggers, list) or trigger_id not in triggers:
            continue
        owner_id = contract.get(owner_field)
        inner = "fees" if owner_kind == "fee" else "settlement_demands"
        path = f"{base}.{seq_key}[{seq.get('sequence_id')}].{inner}[{owner_id}].trigger_ids[{trigger_id}]"
        noun = "fee" if owner_kind == "fee" else "settlement demand"

        def rewrite(key: dict[str, Any], triggers: list[Any] = triggers) -> None:
            _rewrite_in_list(triggers, trigger_id, key[id_field])

        def remove(triggers: list[Any] = triggers, kind: str = kind, owner_id: Any = owner_id,
                   path: str = path) -> list[tuple[str, str, str]]:
            if trigger_id not in triggers:
                return []
            triggers[:] = [t for t in triggers if t != trigger_id]
            return [(kind, f"{profile_id}/{owner_id} <- {trigger_id}", path)]

        refs.append(Reference(
            target_kind, kind, path, {"kind": owner_kind, "id": f"{profile_id}/{owner_id}"},
            f"{noun} '{owner_id}' of profile '{profile_id}' is triggered by '{trigger_id}'",
            trigger_id, holders=(contract, seq, profile), slot=(id(triggers), trigger_id),
            dependent=(owner_kind, {"pipeline_profile_id": profile_id, owner_field: owner_id}),
            dependent_when="last_trigger", extra={"trigger_list": triggers},
            _rewrite=rewrite, _remove=remove))

    for list_key, kind, noun in (("posting_rules", "posting_rule_trigger", "posting rule"),
                                 ("asset_transfer_rules", "asset_transfer_trigger", "asset transfer")):
        removed_kind = noun.replace(" ", "_")
        rules = d.profile_list(profile, list_key)
        for index, rule in enumerate(list(rules)):
            if not isinstance(rule, dict) or rule.get("trigger_id") != trigger_id:
                continue
            path = f"{base}.{list_key}[{index}].trigger_id"

            def rewrite(key: dict[str, Any], rule: dict[str, Any] = rule) -> None:
                rule["trigger_id"] = key[id_field]

            def remove(rules: list[Any] = rules, rule: dict[str, Any] = rule, list_key: str = list_key,
                       index: int = index, removed_kind: str = removed_kind) -> list[tuple[str, str, str]]:
                # A rule has one trigger and no id of its own: it cannot exist
                # without what triggers it.
                if not drop(rules, rule):
                    return []
                return [(removed_kind, f"{profile_id}/{list_key}[{index}] <- {trigger_id}",
                         f"{base}.{list_key}[{index}]")]

            refs.append(Reference(
                target_kind, kind, path, {"kind": "profile", "id": profile_id},
                f"{noun} {index} of profile '{profile_id}' is triggered by '{trigger_id}'"
                f" ({_rule_ends(rule)})",
                trigger_id, holders=(rule, profile), slot=(id(rule), "trigger_id"),
                _rewrite=rewrite, _remove=remove))
    return refs


def _rule_ends(rule: dict[str, Any]) -> str:
    """The two ends of a posting rule or an asset transfer, in words."""
    def end(side: str) -> str:
        for key in (f"{side}_ledger_ref", f"{side}_container_ref"):
            if rule.get(key) is not None:
                return str(rule[key])
        claim = rule.get(f"{side}_claim")
        if isinstance(claim, dict):
            return f"claim {claim.get('custodian_role')}/{claim.get('claim_ref')}"
        return "?"
    return f"{end('source')} -> {end('destination')}"


def demand_declared_elsewhere(doc: dict[str, Any], profile: dict[str, Any], demand_id: Any,
                              removed: Optional[set[int]] = None) -> bool:
    """Whether a profile other than `profile` declares a settlement demand of
    that id (objects in `removed` do not count)."""
    removed = removed or set()
    for other in d.profiles(doc):
        if not isinstance(other, dict) or other is profile or id(other) in removed:
            continue
        for seq, demand in d.iter_demands(other):
            if id(seq) in removed or id(demand) in removed:
                continue
            if demand.get("settlement_demand_id") == demand_id:
                return True
    return False


def intent_id_known(doc: dict[str, Any], trigger_id: Any, removed: Optional[set[int]] = None) -> bool:
    """Whether an intent entry of any profile declares `trigger_id` as its
    `intent_id` or forwards it as an `outgoing_intent_id` (objects in
    `removed`, a set of `id()`, do not count)."""
    removed = removed or set()
    for profile in d.profiles(doc):
        if not isinstance(profile, dict) or id(profile) in removed:
            continue
        for intent in d.profile_list(profile, "transaction_intents"):
            if not isinstance(intent, dict) or id(intent) in removed:
                continue
            if trigger_id in intent_trigger_ids(intent):
                return True
    return False


def triggers_left_alone(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Triggers that name the id of a fee or a settlement demand, where one of
    that kind could stand (the fee's own profile; any profile for a demand),
    and are not read as its own: an intent carries the id, another profile
    declares a demand of that id, or the trigger's profile declares a fee of
    that id (see the module text)."""
    assert entity.profile is not None
    own = {ref.slot for ref in references_to(doc, entity)}
    profiles = ([entity.profile] if entity.kind == "fee"
                else [p for p in d.profiles(doc) if isinstance(p, dict)])
    out: list[Reference] = []
    for profile in profiles:
        for ref in _trigger_references(entity.kind, profile, entity.own_id, skip=entity.obj):
            if ref.slot not in own:
                out.append(ref)
    return out


def intent_trigger_ids(intent: dict[str, Any]) -> list[Any]:
    """The trigger ids one `transaction_intents[]` entry makes known to the
    loader: its `intent_id` and the `outgoing_intent_id` of each destination."""
    ids = [intent.get("intent_id")]
    for destination in _rows(intent, "destinations"):
        if isinstance(destination, dict) and destination.get("outgoing_intent_id") not in ids:
            ids.append(destination.get("outgoing_intent_id"))
    return [i for i in ids if i is not None]


def _intent_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Triggers, in any profile, on the intent id or on an intent id the
    entry forwards: the loader knows both through this entry."""
    refs: list[Reference] = []
    for trigger_id in intent_trigger_ids(entity.obj):
        for profile in d.profiles(doc):
            if isinstance(profile, dict):
                refs.extend(_trigger_references("intent", profile, trigger_id))
    return refs


def _fee_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    assert entity.profile is not None
    fee_id = entity.key["fee_id"]
    if intent_id_known(doc, fee_id):
        return []  # a trigger on that id is the intent's
    return _trigger_references("fee", entity.profile, fee_id, skip=entity.obj)


def _demand_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    assert entity.profile is not None
    demand_id = entity.key["settlement_demand_id"]
    if intent_id_known(doc, demand_id):
        return []  # a trigger on that id is the intent's
    refs = _trigger_references("demand", entity.profile, demand_id, skip=entity.obj)
    if not demand_declared_elsewhere(doc, entity.profile, demand_id):
        for other in d.profiles(doc):
            if (isinstance(other, dict) and other is not entity.profile
                    and d.find_fee(other, demand_id) is None):
                refs.extend(_trigger_references("demand", other, demand_id))
    return refs


def _rule_field_references(
    target_kind: str, kind: str, profile: dict[str, Any], list_key: str, fields: tuple[str, ...],
    value: Any, noun: str, seg_field: Optional[str] = None,
) -> list[Reference]:
    """References held by the rows of one rule list of a profile: every row
    whose `fields` name `value`. The row has no id of its own and cannot exist
    without what it names, so removing the dependent removes the row."""
    profile_id = profile.get("pipeline_profile_id")
    base = profile_path(profile_id)
    id_field = OWN_ID_FIELD[target_kind]
    rules = d.profile_list(profile, list_key)
    refs: list[Reference] = []
    for index, rule in enumerate(list(rules)):
        if not isinstance(rule, dict):
            continue
        seg = _unique_seg(rules, rule, seg_field) if seg_field else str(index)
        for field_name in fields:
            if rule.get(field_name) != value:
                continue
            path = f"{base}.{list_key}[{seg}].{field_name}"

            def rewrite(key: dict[str, Any], rule: dict[str, Any] = rule,
                        field_name: str = field_name) -> None:
                rule[field_name] = key[id_field]

            def remove(rule: dict[str, Any] = rule, seg: str = seg) -> list[tuple[str, str, str]]:
                if not drop(rules, rule):
                    return []
                return [(noun.replace(" ", "_"), f"{profile_id}/{list_key}[{seg}]",
                         f"{base}.{list_key}[{seg}]")]

            refs.append(Reference(
                target_kind, kind, path, {"kind": "profile", "id": profile_id},
                f"{noun} {seg} of profile '{profile_id}' names {target_kind} '{value}' as {field_name}",
                value, holders=(rule, profile), slot=(id(rule), field_name),
                _rewrite=rewrite, _remove=remove))
    return refs


def _ledger_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Posting-rule ends and ledger maps of the same profile."""
    assert entity.profile is not None
    ledger_ref = entity.key["ledger_ref"]
    return (
        _rule_field_references("ledger", "posting_rule_ledger", entity.profile, "posting_rules",
                               ("source_ledger_ref", "destination_ledger_ref"), ledger_ref, "posting rule")
        + _rule_field_references("ledger", "ledger_map_ledger", entity.profile,
                                 "ledger_value_container_map", ("ledger_ref",), ledger_ref,
                                 "ledger map", seg_field="ledger_ref")
    )


def _container_references(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Asset-transfer ends, payment-policy sources and ledger maps of the same
    profile, and the opening rows and `balance_container_ref` of every
    product bound to it."""
    assert entity.profile is not None
    container_ref = entity.key["container_ref"]
    profile_id = entity.key["pipeline_profile_id"]
    refs = (
        _rule_field_references("container", "asset_transfer_container", entity.profile,
                               "asset_transfer_rules",
                               ("source_container_ref", "destination_container_ref"),
                               container_ref, "asset transfer")
        + _rule_field_references("container", "payment_policy_source", entity.profile,
                                 "settlement_payment_policies", ("source_container_ref",),
                                 container_ref, "payment policy", seg_field="applies_to_category")
        + _rule_field_references("container", "ledger_map_container", entity.profile,
                                 "ledger_value_container_map", ("container_ref",), container_ref,
                                 "ledger map", seg_field="ledger_ref")
    )
    for vendor, product in products_bound_to(doc, profile_id):
        vid, pid = vendor.get("vendor_id"), product.get("product_id")
        base = product_path(vid, pid)
        rows = d.container_openings(product)
        for row in list(rows):
            if not isinstance(row, dict) or row.get("container_ref") != container_ref:
                continue
            path = f"{base}.pipeline_role_bindings.value_container_balances[{container_ref}]"

            def rewrite(key: dict[str, Any], row: dict[str, Any] = row) -> None:
                row["container_ref"] = key["container_ref"]

            def remove(rows: list[Any] = rows, row: dict[str, Any] = row, path: str = path,
                       vid: Any = vid, pid: Any = pid) -> list[tuple[str, str, str]]:
                if not drop(rows, row):
                    return []
                return [("container_opening", f"{_pair(vid, pid)}.{container_ref}", path)]

            refs.append(Reference(
                "container", "container_opening", path, {"kind": "product", "id": _pair(vid, pid)},
                f"product {_pair(vid, pid)} opens container '{container_ref}' at "
                f"{row.get('opening_amount')}",
                container_ref, holders=(row, product, vendor), slot=(id(row), "container_ref"),
                _rewrite=rewrite, _remove=remove))
        if product.get("balance_container_ref") == container_ref:
            path = f"{base}.balance_container_ref"

            def rewrite_balance(key: dict[str, Any], product: dict[str, Any] = product) -> None:
                product["balance_container_ref"] = key["container_ref"]

            def remove_balance(product: dict[str, Any] = product, path: str = path, vid: Any = vid,
                               pid: Any = pid) -> list[tuple[str, str, str]]:
                if product.get("balance_container_ref") != container_ref:
                    return []
                del product["balance_container_ref"]
                return [("balance_container", f"{_pair(vid, pid)}.{container_ref}", path)]

            refs.append(Reference(
                "container", "balance_container", path, {"kind": "product", "id": _pair(vid, pid)},
                f"product {_pair(vid, pid)} keeps its instrument balance in container '{container_ref}'",
                container_ref, holders=(product, vendor), slot=(id(product), "balance_container_ref"),
                _rewrite=rewrite_balance, _remove=remove_balance))
    return refs


# --------------------------------------------------------------------- lookup


_FINDERS: dict[str, Callable[[dict[str, Any], Entity], list[Reference]]] = {
    "calendar": _calendar_references,
    "region": _region_references,
    "vendor": _vendor_references,
    "product": _product_references,
    "pop": _pop_references,
    "profile": _profile_references,
    "intent": _intent_references,
    "ledger": _ledger_references,
    "container": _container_references,
    "fee": _fee_references,
    "demand": _demand_references,
}


def contained(doc: dict[str, Any], entity: Entity) -> list[Entity]:
    """The entities that go with `entity` and can themselves be referenced
    from outside it: a vendor's products, the fees or demands of a sequence,
    the intents and settlement demands of a profile (an intent id it declares
    or forwards, or a demand id, may trigger rules of another profile). What
    only the same profile can name (its ledgers, containers and fees) goes
    with the profile and needs no listing."""
    out: list[Entity] = []
    if entity.kind == "vendor":
        vendor_id = entity.key["vendor_id"]
        for product in d.products_of(entity.obj):
            if isinstance(product, dict):
                pid = product.get("product_id")
                out.append(Entity("product", {"vendor_id": vendor_id, "product_id": pid}, product,
                                  d.products_of(entity.obj), product_path(vendor_id, pid),
                                  vendor=entity.obj))
    elif entity.kind == "fee_sequence":
        profile_id = entity.key["pipeline_profile_id"]
        for fee in _rows(entity.obj, "fees"):
            if isinstance(fee, dict):
                out.append(Entity("fee", {"pipeline_profile_id": profile_id, "fee_id": fee.get("fee_id")},
                                  fee, entity.obj["fees"], f"{entity.path}.fees[{fee.get('fee_id')}]",
                                  profile=entity.profile, sequence=entity.obj))
    elif entity.kind in ("demand_sequence", "profile"):
        profile_id = entity.key["pipeline_profile_id"]
        if entity.kind == "profile":
            intents = d.profile_list(entity.obj, "transaction_intents")
            for intent in intents:
                if isinstance(intent, dict):
                    intent_id = intent.get("intent_id")
                    out.append(Entity(
                        "intent", {"pipeline_profile_id": profile_id, "intent_id": intent_id},
                        intent, intents,
                        f"{profile_path(profile_id)}.transaction_intents[{intent_id}]",
                        profile=entity.obj))
        sequences = ([entity.obj] if entity.kind == "demand_sequence"
                     else [s for s in d.profile_list(entity.obj, "settlement_demand_sequences")
                           if isinstance(s, dict)])
        for seq in sequences:
            for demand in _rows(seq, "settlement_demands"):
                if isinstance(demand, dict):
                    demand_id = demand.get("settlement_demand_id")
                    out.append(Entity(
                        "demand", {"pipeline_profile_id": profile_id, "settlement_demand_id": demand_id},
                        demand, seq["settlement_demands"],
                        f"{profile_path(profile_id)}.settlement_demand_sequences"
                        f"[{seq.get('sequence_id')}].settlement_demands[{demand_id}]",
                        profile=entity.profile, sequence=seq))
    return out


def references_to(doc: dict[str, Any], entity: Entity) -> list[Reference]:
    """Every field of the document that names `entity` itself (not what it
    contains). The entity's own id field is not a reference; a field the
    entity holds that names itself (a `self_product` role) is, and carries the
    entity among its `holders`."""
    finder = _FINDERS.get(entity.kind)
    found = finder(doc, entity) if finder is not None else []
    for ref in found:
        ref.target_key = dict(entity.key)
    return found


def find_references(doc: dict[str, Any], kind: str, key: dict[str, Any]) -> list[Reference]:
    """Every reference to the entity `key` addresses and to what goes with it
    (see `contained`), held outside it. This is what a delete of that entity
    would leave dangling or would have to settle; a trigger whose id stays
    known to the loader after the delete is not in it."""
    entity = locate(doc, kind, key)
    return external_references(doc, [entity] + contained(doc, entity))


def external_references(doc: dict[str, Any], entities: list[Entity]) -> list[Reference]:
    """The references to `entities` held outside all of them, one per field,
    in document order of the entities given. A trigger whose id stays known
    once the entities are gone is left out."""
    removed = {id(e.obj) for e in entities}
    seen: set[tuple[Any, ...]] = set()
    out: list[Reference] = []
    # A link names a vendor and a product: read it as a reference to the
    # product when both go, which is the more exact of the two.
    for entity in sorted(entities, key=lambda e: e.kind == "vendor"):
        for ref in references_to(doc, entity):
            if ref.held_by(removed) or ref.slot in seen:
                continue
            if ref.kind in TRIGGER_KINDS and trigger_stays_known(
                    doc, ref.holders[-1], ref.current, removed):
                continue
            seen.add(ref.slot)
            out.append(ref)
    return out


def trigger_stays_known(doc: dict[str, Any], profile: dict[str, Any], trigger_id: Any,
                        removed: set[int]) -> bool:
    """Whether the loader would still know `trigger_id`, read in `profile`,
    once the objects in `removed` (a set of `id()`) are gone: an intent id or
    an outgoing intent id of any profile, a settlement demand id of any
    profile, or a fee id of that profile."""
    if intent_id_known(doc, trigger_id, removed):
        return True
    for other in d.profiles(doc):
        if not isinstance(other, dict) or id(other) in removed:
            continue
        for seq, demand in d.iter_demands(other):
            if id(seq) in removed or id(demand) in removed:
                continue
            if demand.get("settlement_demand_id") == trigger_id:
                return True
        if other is profile:
            for seq, fee in d.iter_fees(other):
                if id(seq) in removed or id(fee) in removed:
                    continue
                if fee.get("fee_id") == trigger_id:
                    return True
    return False


def contract_ids(profile: dict[str, Any]) -> set[Any]:
    """The ids fee and demand contracts of a profile already use: every
    `fee_id`, `settlement_demand_id` and `penalty_fee_id` (the loader keeps
    the three distinct within a profile)."""
    taken: set[Any] = set()
    contracts = [f for _s, f in d.iter_fees(profile)] + [x for _s, x in d.iter_demands(profile)]
    for contract in contracts:
        for key in ("fee_id", "settlement_demand_id"):
            if contract.get(key) is not None:
                taken.add(contract[key])
        for step in _rows(contract, "non_payment_sequence"):
            if isinstance(step, dict) and step.get("penalty_fee_id") is not None:
                taken.add(step["penalty_fee_id"])
    return taken


def is_custodian(product: dict[str, Any]) -> bool:
    return product.get("product_class") == CUSTODIAN_PRODUCT_CLASS
