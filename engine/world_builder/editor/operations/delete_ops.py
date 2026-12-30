"""Deletes of entities that can be referenced (spec 97 §Delete, ADR-0012
decisions 9 and 22).

`delete_calendar`, `delete_region`, `delete_vendor`, `delete_product`,
`delete_pop`, `delete_profile`, `delete_intent`, `delete_ledger`,
`delete_container`, `delete_fee`, `delete_settlement_demand`,
`delete_fee_sequence`, `delete_settlement_demand_sequence`.

Every one of them runs the same guided delete. `engine/world_builder/editor/
references.py` finds the fields that still name the entity (and what goes
with it: a vendor's products, the fees of a sequence). `on_reference` says
what happens to them:

- `refuse` (default): the operation fails with `references_remain` and lists
  every reference. Nothing is removed.
- `rebind`: every reference is pointed at the target `rebind_map` gives for
  it. A missing target, one that does not exist, one of the wrong class, or
  one this delete removes fails with `rebind_target_invalid`. So does a
  target the reference cannot name: an opening claim row handed to a holder
  that declares no such claim at that custodian, already has a row for it,
  or is a Pop that opens with no claim (`cash_share` 1), and an opening row
  or a payment-policy source pointed at a context-scoped container.
- `remove_dependents`: the rows that hold the references are removed (links,
  opening rows, role bindings, a Pop's custodian binding, trigger entries,
  and rules that have no id of their own and name the entity), then the
  entity. A reference whose owner cannot stand without it and that has no
  row to remove (a region and its calendar) blocks this path: the refusal
  names it and offers `rebind` or `cascade`.
- `cascade`: also deletes the owners that cannot stand without the entity: a
  product bound to a deleted profile, a fee or a demand whose every trigger
  is cut, a region of a deleted calendar, and a vendor a cascade leaves with
  no product. Their own references are settled the same way.

Whatever the path, the preview lists every entity and every row removed
(`removed`) and every reference rewritten (`rebound`). Nothing is deleted
silently. When no reference remains, every `on_reference` value does the
same thing: it deletes the entity.

A delete never judges the world. A document it leaves invalid (the last Pop
gone, an issuer without its correspondent) is reported by the loader.

A delete opens no money. Where one of its paths writes an amount field it
names the amount as a money fact: a Pop unbound from a deleted custodian
(`cash_share` becomes 1), and an opening row a rebind hands to another holder
or another container.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from engine.config.models import (
    CUSTODIAN_PRODUCT_CLASS, POP_CASH_CONTAINER_REF, is_holder_scoped_pattern,
)
from engine.world_builder.editor import document as d
from engine.world_builder.editor import references as refs
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    ON_REFERENCE, REBIND_MAP, STRING, FinalIds, OpContext, described, operation,
)

#: The class a channel link names (spec 50 `E_CHANNEL_LINK_CLASS_INVALID`).
_CHANNEL_PRODUCT_CLASS = "SinkChannelProduct"

_CHOICES = ("cancel", "rebind", "remove_dependents", "cascade")

_NOUNS = {
    "calendar": "calendar", "region": "region", "vendor": "vendor", "product": "product",
    "pop": "Pop", "profile": "pipeline profile", "intent": "intent", "ledger": "ledger",
    "container": "container", "fee": "fee", "demand": "settlement demand",
    "fee_sequence": "fee sequence", "demand_sequence": "settlement demand sequence",
}


# ------------------------------------------------------------- guided delete


@dataclass
class _Item:
    entity: refs.Entity
    why: str
    #: Removed from its own list (false: it goes with the entity that holds it).
    top: bool
    #: Named in the preview's `removed` list.
    listed: bool
    cascaded: bool = False


class _Plan:
    """What one guided delete removes: the entity, what goes with it, and,
    on a cascade, the owners that cannot stand without it."""

    def __init__(self, ctx: OpContext, op: str, primary: refs.Entity) -> None:
        self.ctx = ctx
        self.doc = ctx.doc
        self.op = op
        self.primary = primary
        self.items: list[_Item] = []
        self._ids: set[int] = set()
        #: Opening claim rows a rebind has handed over so far:
        #: `(id(custodian), holder_id, claim_ref)`.
        self._rebound_rows: set[tuple[int, Any, Any]] = set()
        self.add(primary, f"deleted by {op}")

    # -- what is deleted ------------------------------------------------------

    def add(self, entity: refs.Entity, why: str, *, cascaded: bool = False) -> bool:
        if id(entity.obj) in self._ids:
            # Already going with its parent; a later request to delete it on
            # its own changes nothing.
            return False
        self._ids.add(id(entity.obj))
        self.items.append(_Item(entity, why, top=True, listed=True, cascaded=cascaded))
        noun = _NOUNS[entity.kind]
        for inner in refs.contained(self.doc, entity):
            if id(inner.obj) in self._ids:
                continue
            self._ids.add(id(inner.obj))
            # A profile's content is the profile; a vendor's products and the
            # members of a sequence are entities the author knows by id.
            self.items.append(_Item(
                inner, f"goes with {noun} '{entity.label}'", top=False,
                listed=entity.kind != "profile", cascaded=cascaded))
        return True

    def references(self) -> list[refs.Reference]:
        return refs.external_references(self.doc, [item.entity for item in self.items])

    # -- refusal --------------------------------------------------------------

    def refusal(self, remaining: list[refs.Reference], message: str, *,
                choices: tuple[str, ...] = _CHOICES, **extra: Any) -> OperationError:
        return OperationError(
            "references_remain", message,
            details={
                "target": {"kind": self.primary.kind, **self.primary.key},
                "references": [r.to_dict() for r in remaining],
                "choices": list(choices),
                **extra,
            })

    # -- rebind ---------------------------------------------------------------

    def rebind(self, remaining: list[refs.Reference], rebind_map: Any) -> None:
        if not rebind_map:
            raise OperationError(
                "missing_argument",
                f"{self.op}: on_reference=rebind needs rebind_map while "
                f"{len(remaining)} reference(s) remain",
                details={"missing": ["rebind_map"],
                         "references": [r.to_dict() for r in remaining]})
        paths = {r.path for r in remaining}
        unknown = sorted(k for k in rebind_map if k != "*" and k not in paths)
        if unknown:
            raise self._bad_target(
                f"{self.op}: rebind_map names {unknown}, which is not the path of a remaining "
                "reference", remaining, unknown_paths=unknown)
        resolved: list[tuple[refs.Reference, dict[str, Any], str]] = []
        self._rebound_rows.clear()
        for ref in remaining:
            target = rebind_map.get(ref.path, rebind_map.get("*"))
            if target is None:
                raise self._bad_target(
                    f"{self.op}: rebind_map gives no target for {ref.path}", remaining, path=ref.path)
            key, shown = self._rebind_key(ref, target, remaining)
            resolved.append((ref, key, shown))
        for ref, key, shown in resolved:
            ref.rewrite(key)
            self.ctx.will_rebind(ref.path, ref.current, shown)
            _name_rebound_amount(self.ctx, ref)
            if ref.kind in ("pop_custodian", "role_selector") and self._was_custodian(ref):
                self.ctx.note(
                    "rebind",
                    f"{ref.path} now names {shown}. The opening claim rows at the deleted custodian "
                    "go with it; author the rows the holder needs at the new one with "
                    "set_deposit_opening.",
                    path=ref.path, companion="set_deposit_opening")

    def _was_custodian(self, ref: refs.Reference) -> bool:
        return any(item.entity.kind == "product" and refs.is_custodian(item.entity.obj)
                   and item.entity.key == ref.target_key for item in self.items)

    def _bad_target(self, message: str, remaining: list[refs.Reference], **extra: Any) -> OperationError:
        return OperationError(
            "rebind_target_invalid", message,
            details={"references": [r.to_dict() for r in remaining], **extra})

    def _rebind_key(self, ref: refs.Reference, target: Any,
                    remaining: list[refs.Reference]) -> tuple[dict[str, Any], str]:
        """The key `target` addresses, checked as a valid target for `ref`."""
        kind = ref.target_kind
        id_field = refs.OWN_ID_FIELD[kind]
        noun = _NOUNS[kind]

        def bad(why: str, **extra: Any) -> OperationError:
            return self._bad_target(
                f"{self.op}: cannot rebind {ref.path} to {target!r}: {why}", remaining,
                path=ref.path, target=target, **extra)

        if isinstance(target, str):
            target = {id_field: target}
        if not isinstance(target, dict) or not isinstance(target.get(id_field), str) or not target[id_field]:
            raise bad(f"a {noun} target is its {id_field} (a string, or an object that carries it)")
        new_id = target[id_field]

        if kind == "intent":
            # An intent id a trigger may name: one the loader still knows.
            if not self._intent_known(new_id):
                raise bad(f"no profile declares or forwards an intent '{new_id}' once this delete "
                          "is applied", codes=["E_FEE_TRIGGER_UNKNOWN"])
            return {id_field: new_id}, new_id
        if kind == "demand":
            found = self._demand_anywhere(new_id)
            if found is None:
                raise bad(f"no settlement demand '{new_id}' is left in the document",
                          codes=["E_FEE_TRIGGER_UNKNOWN"])
            if found is ref.holders[0]:
                raise bad(f"settlement demand '{new_id}' would trigger itself")
            return {id_field: new_id}, new_id

        key: dict[str, Any] = {id_field: new_id}
        if kind == "product" and target.get("vendor_id") is not None:
            key["vendor_id"] = target["vendor_id"]
        if kind in ("ledger", "container", "fee"):
            # A ref inside a profile is rebound inside that profile.
            key["pipeline_profile_id"] = ref.target_key["pipeline_profile_id"]
        try:
            entity = refs.locate(self.doc, kind, key)
        except OperationError:
            raise bad(f"{noun} '{new_id}' is not in the document") from None
        if id(entity.obj) in self._ids:
            raise bad(f"{noun} '{entity.label}' is removed by this delete")
        if kind == "fee" and entity.obj is ref.holders[0]:
            raise bad(f"fee '{new_id}' would trigger itself")
        if kind == "product":
            self._check_product_target(ref, entity, bad)
        if ref.kind == "deposit_opening_holder":
            self._check_holder_target(ref, entity, bad)
        if (ref.kind in ("container_opening", "payment_policy_source")
                and is_holder_scoped_pattern(str(entity.obj.get("path_pattern") or ""))):
            what = ("takes no product opening" if ref.kind == "container_opening"
                    else "is not the source of a payment policy")
            codes = ["E_CONTEXT_CONTAINER_MISUSE"]
            if ref.kind == "payment_policy_source":
                codes.append("E_CUSTODIAN_CASH_MISSING")  # the loader's code on a custodian profile
            raise bad(f"container '{new_id}' is context-scoped (its path has {{ctx.holder}}): it "
                      f"holds one row per holder and {what}", codes=codes)
        return entity.key, entity.label if kind == "product" else new_id

    def _check_holder_target(self, ref: refs.Reference, entity: refs.Entity, bad: Any) -> None:
        """An opening claim row opens a claim its holder declares at that
        custodian, once (the loader's `E_CLAIM_REF_INVALID`), and none for a
        Pop that keeps everything as cash (`E_POP_CLAIM_OPENING_INVALID`).
        The amount is not judged: the preview names it and the loader checks
        it."""
        row, custodian, custodian_vendor = ref.holders[0], ref.holders[1], ref.holders[2]
        claim_ref = row.get("claim_ref")
        noun = _NOUNS[entity.kind]
        at = f"custodian '{custodian_vendor.get('vendor_id')}/{custodian.get('product_id')}'"
        if not refs.claim_declared(self.doc, custodian_vendor, custodian, entity.kind, entity.obj, claim_ref):
            raise bad(f"{noun} '{entity.label}' declares no claim '{claim_ref}' at {at}, so the "
                      "opening row would open a claim no holder declares",
                      codes=["E_CLAIM_REF_INVALID"])
        if entity.kind == "pop":
            own = entity.obj.get("own_funds")
            share = own.get("cash_share") if isinstance(own, dict) else None
            if not isinstance(share, (int, float)) or isinstance(share, bool) or share >= 1:
                # As the loader reads `cash_share`: absent counts as 1.
                raise bad(f"Pop '{entity.label}' keeps everything as cash (cash_share 1) and opens "
                          f"with no claim, so {at} authors no opening row for it",
                          codes=["E_POP_CLAIM_OPENING_INVALID"])
        holder_id = entity.own_id
        key = (id(custodian), holder_id, claim_ref)
        has_row = any(
            other is not row
            and other.get("holder_id") == holder_id and other.get("claim_ref") == claim_ref
            for other in d.rows(custodian, "deposit_opening_balances"))
        if has_row or key in self._rebound_rows:
            raise bad(f"{at} already has an opening row for claim '{claim_ref}' of {noun} "
                      f"'{entity.label}'; remove this row with remove_dependents and change the "
                      "other with set_deposit_opening", codes=["E_CLAIM_REF_INVALID"])
        self._rebound_rows.add(key)

    def _check_product_target(self, ref: refs.Reference, entity: refs.Entity, bad: Any) -> None:
        """Class rules the loader has for what a reference may name, and no
        second link of one Pop to the same product."""
        product_class = entity.obj.get("product_class")
        if ref.kind == "channel_link" and product_class != _CHANNEL_PRODUCT_CLASS:
            raise bad(f"a channel link names a {_CHANNEL_PRODUCT_CLASS}; '{entity.label}' is a "
                      f"'{product_class}'", codes=["E_CHANNEL_LINK_CLASS_INVALID"])
        if ref.kind == "pop_custodian" and product_class != CUSTODIAN_PRODUCT_CLASS:
            raise bad(f"a Pop's custodian is a {CUSTODIAN_PRODUCT_CLASS}; '{entity.label}' is a "
                      f"'{product_class}'", codes=["E_CUSTODIAN_INVALID"])
        if (ref.kind == "role_selector" and self._was_custodian(ref)
                and product_class != CUSTODIAN_PRODUCT_CLASS):
            raise bad(f"role '{ref.extra.get('role')}' named a {CUSTODIAN_PRODUCT_CLASS}; "
                      f"'{entity.label}' is a '{product_class}'",
                      codes=["E_CUSTODIAN_INVALID", "E_CLAIM_CUSTODIAN_INVALID"])
        if ref.kind in ("product_link", "channel_link"):
            link, pop = ref.holders[0], ref.holders[1]
            list_key = "product_links" if ref.kind == "product_link" else "channel_links"
            for other in d.rows(pop, list_key):
                if (other is not link
                        and other.get("vendor_id") == entity.key["vendor_id"]
                        and other.get("product_id") == entity.key["product_id"]):
                    raise bad(
                        f"Pop '{pop.get('pop_id')}' already links to '{entity.label}'",
                        codes=["E_CHANNEL_LINK_DUPLICATE"] if ref.kind == "channel_link" else [])

    def _intent_known(self, intent_id: str) -> bool:
        return refs.intent_id_known(self.doc, intent_id, self._ids)

    def _demand_anywhere(self, demand_id: str) -> Optional[dict[str, Any]]:
        for profile in d.profiles(self.doc):
            if not isinstance(profile, dict) or id(profile) in self._ids:
                continue
            for seq, demand in d.iter_demands(profile):
                if id(seq) in self._ids or id(demand) in self._ids:
                    continue
                if demand.get("settlement_demand_id") == demand_id:
                    return demand
        return None

    # -- remove dependents and cascade ---------------------------------------

    def remove_dependents(self, remaining: list[refs.Reference]) -> None:
        blocking = [r for r in remaining if not r.removable]
        if blocking:
            raise self.refusal(
                blocking,
                f"{self.op}: on_reference=remove_dependents cannot settle {len(blocking)} "
                "reference(s): the owner cannot stand without the "
                f"{_NOUNS[self.primary.kind]} and there is no dependent row to remove. "
                "Rebind them, or cascade to delete the owners: "
                + "; ".join(r.path for r in blocking),
                choices=("cancel", "rebind", "cascade"), blocked="remove_dependents")
        for ref in remaining:
            for kind, row_id, path in ref.remove():
                self.ctx.will_remove(kind, row_id, path, _why_removed(ref))
                if kind == "pop_custodian":
                    _name_pop_cash(self.ctx, ref.holders[0])

    def cascade(self) -> None:
        """Add every owner that cannot stand without what is deleted, until
        nothing more falls."""
        while True:
            grew = False
            current = self.references()
            cut = {r.slot for r in current}
            for ref in current:
                if ref.dependent is None:
                    continue
                if ref.dependent_when == "last_trigger":
                    triggers = ref.extra["trigger_list"]
                    if not all((id(triggers), t) in cut for t in triggers):
                        continue  # another trigger still fires it
                kind, key = ref.dependent
                owner = refs.locate(self.doc, kind, key)
                why = (f"cannot stand without {_target(ref)}"
                       if ref.dependent_when == "always"
                       else f"no trigger is left to it: '{ref.current}' goes with {_target(ref)}")
                grew = self.add(owner, why, cascaded=True) or grew
            cascaded_products = {id(i.entity.obj) for i in self.items
                                 if i.cascaded and i.entity.kind == "product"}
            for vendor in d.vendors(self.doc):
                products = d.products_of(vendor) if isinstance(vendor, dict) else []
                if not products or id(vendor) in self._ids:
                    continue
                if (all(id(p) in self._ids for p in products)
                        and any(id(p) in cascaded_products for p in products)):
                    entity = refs.locate(self.doc, "vendor", {"vendor_id": vendor.get("vendor_id")})
                    grew = self.add(entity, "the cascade leaves it with no product", cascaded=True) or grew
            if not grew:
                return

    # -- the delete itself ----------------------------------------------------

    def announce(self) -> None:
        """Name every entity the delete removes, the primary one first."""
        for item in self.items:
            entity = item.entity
            if item.listed:
                self.ctx.will_remove(entity.kind, entity.label, entity.path, item.why)
            if entity.kind == "product" and refs.is_custodian(entity.obj):
                # Other parties' opening claims are rows of the custodian.
                for row in d.rows(entity.obj, "deposit_opening_balances"):
                    row_id = f"{row.get('holder_id')}/{row.get('claim_ref')}"
                    self.ctx.will_remove(
                        "deposit_opening", row_id,
                        f"{entity.path}.deposit_opening_balances[{row_id}]",
                        f"opening claim row of the deleted custodian '{entity.label}' "
                        f"(opening_amount {row.get('opening_amount')})")

    def delete(self) -> None:
        for item in self.items:
            if item.top:
                item.entity.remove()


def _target(ref: refs.Reference) -> str:
    """The deleted entity a reference names, in words."""
    label = "/".join(str(ref.target_key[f]) for f in refs.ID_FIELDS[ref.target_kind])
    return f"the deleted {_NOUNS[ref.target_kind]} '{label}'"


def _why_removed(ref: refs.Reference) -> str:
    if ref.kind in refs.TRIGGER_KINDS:
        return f"triggered by '{ref.current}', which goes with {_target(ref)}"
    return f"names {_target(ref)}"


# A delete opens no money. Two of its paths still write an amount field, and
# name it (spec 97 §Money facts the editor must be able to name): unbinding a
# Pop from a deleted custodian sets `cash_share` to 1, and a rebind hands an
# opening row to another holder or another container.


def _amount_scale(doc: dict[str, Any]) -> int:
    simulation = doc.get("simulation")
    scale = simulation.get("amount_scale_dp") if isinstance(simulation, dict) else None
    return scale if isinstance(scale, int) and not isinstance(scale, bool) and scale >= 0 else 2


def _name_pop_cash(ctx: OpContext, pop: dict[str, Any]) -> None:
    # The amounts are those of this moment. The ids are asked from `ids`, so
    # a party a later operation of the batch renames is named by its final id.
    own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}
    operated_pop_id, count = pop.get("pop_id"), pop.get("pop_count")
    per_unit = d.money_amount(own.get("opening_amount"))
    counted = isinstance(count, (int, float)) and not isinstance(count, bool)
    opening = round(per_unit * count, _amount_scale(ctx.doc)) if counted else None

    def fact(ids: FinalIds) -> dict[str, Any]:
        pop_id = ids.of("pop", operated_pop_id)
        return dict(
            amount="Pop cash",
            profile_and_field=(f"built-in container '{POP_CASH_CONTAINER_REF}' (not authored); "
                               "world.pops[].own_funds.opening_amount and cash_share, which is now 1"),
            holder=f"Pop '{pop_id}'",
            opening_amount=opening,
            payment_source="the Pop's cash in hand",
            runtime_resolution=("with no custodian the whole opening amount and all income are cash; "
                                "cash pays a Load and MAL absorption"),
            pop_id=pop_id, cash_share=1.0, opening_amount_per_unit=per_unit, pop_count=count,
        )

    ctx.money_fact_by(fact)


def _name_rebound_amount(ctx: OpContext, ref: refs.Reference) -> None:
    if ref.kind not in ("deposit_opening_holder", "container_opening"):
        return
    row, product, vendor = ref.holders[0], ref.holders[1], ref.holders[2]
    operated = (vendor.get("vendor_id"), product.get("product_id"))
    opening_amount, currency, rebound_from = row.get("opening_amount"), row.get("currency"), ref.current

    def owner(ids: FinalIds) -> str:
        vendor_id, product_id = ids.product(operated[1], operated[0])
        return f"({vendor_id}, {product_id})"

    if ref.kind == "deposit_opening_holder":
        operated_holder_id, claim_ref = row.get("holder_id"), row.get("claim_ref")
        ctx.money_fact_by(lambda ids: dict(
            amount="Opening claim at a custodian",
            profile_and_field=f"deposit_opening_balances[] on custodian product {owner(ids)}",
            holder=(f"holder_id '{ids.of(('pop', 'product'), operated_holder_id)}', "
                    f"claim_ref '{claim_ref}'"),
            opening_amount=opening_amount,
            payment_source="the custodian's cash behind that row",
            runtime_resolution=("claim first, then cash (ADR-0008); the row must name a claim the "
                                "holder declares at this custodian (E_CLAIM_REF_INVALID)"),
            currency=currency, rebound_from=rebound_from,
        ))
        return
    operated_profile_id, operated_ref = product.get("pipeline_profile_id"), row.get("container_ref")

    def container(ids: FinalIds) -> dict[str, Any]:
        container_ref = (ids.of("container", operated_ref, operated_profile_id)
                         if operated_profile_id else operated_ref)
        return dict(
            amount="Container opening balance",
            profile_and_field=(f"pipeline_role_bindings.value_container_balances[] of product "
                               f"{owner(ids)}, container '{container_ref}' of profile "
                               f"'{ids.of('profile', operated_profile_id)}'"),
            holder=f"product {owner(ids)}",
            opening_amount=opening_amount,
            payment_source=f"container '{container_ref}' of that product",
            runtime_resolution=("the container opens at that amount; the payment policies and "
                                "asset-transfer rules of the profile that name the container draw on it"),
            currency=currency, rebound_from=rebound_from,
        )

    ctx.money_fact_by(container)


def _guided_delete(ctx: OpContext, op: str, kind: str, key: dict[str, Any], args: dict[str, Any]) -> _Plan:
    """The one routine every delete runs (spec 97 §Delete)."""
    entity = refs.locate(ctx.doc, kind, key)
    mode = args.get("on_reference") or "refuse"
    plan = _Plan(ctx, op, entity)
    remaining = plan.references()
    if remaining:
        if mode == "refuse":
            noun = _NOUNS[kind]
            raise plan.refusal(
                remaining,
                f"{op}: {noun} '{entity.label}' is still referenced in {len(remaining)} place(s): "
                + "; ".join(r.path for r in remaining)
                + ". Choose on_reference: rebind (with rebind_map), remove_dependents or cascade.")
        if mode == "rebind":
            plan.rebind(remaining, args.get("rebind_map"))
        elif mode == "cascade":
            plan.cascade()
    plan.announce()
    if remaining and mode in ("remove_dependents", "cascade"):
        plan.remove_dependents(plan.references())
    plan.delete()
    return plan


_REBIND_COMPANION = "rebind_map, when on_reference is rebind and references remain"
_PROFILE_ID = described(STRING, "pipeline_profile_id of the profile that holds the entity")


def _rebind_map(target: str) -> dict[str, Any]:
    return described(
        REBIND_MAP,
        REBIND_MAP["description"] + f" Here a target is {target}.")


# ------------------------------------------------------ calendars and regions


@operation(
    "delete_calendar",
    group="calendars_regions",
    summary="Delete a calendar. Follows the guided delete while a region uses it.",
    params={
        "calendar_id": described(STRING, "calendars[].calendar_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a calendar_id"),
    },
    required=("calendar_id",),
    companions=(
        _REBIND_COMPANION,
        ("a region cannot stand without a calendar: remove_dependents is refused while a region "
         "uses the calendar; rebind the region or cascade (which deletes it)"),
    ),
    codes=("E_CALENDAR_NOT_FOUND",),
)
def delete_calendar(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_calendar", "calendar", {"calendar_id": args["calendar_id"]}, args)
    if not ctx.doc.get("calendars"):
        ctx.doc.pop("calendars", None)


@operation(
    "delete_region",
    group="calendars_regions",
    summary="Delete a region. Follows the guided delete while a vendor or a Pop is in it.",
    params={
        "region_id": described(STRING, "regions[].region_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a region_id"),
    },
    required=("region_id",),
    companions=(_REBIND_COMPANION,),
    codes=("E_REGION_NOT_FOUND",),
)
def delete_region(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_region", "region", {"region_id": args["region_id"]}, args)
    if not ctx.doc.get("regions"):
        ctx.doc.pop("regions", None)


# -------------------------------------------------------- vendors and products


_PARTY_CODES = (
    "E_LINK_TARGET_MISSING", "E_CHANNEL_LINK_TARGET_MISSING", "E_CHANNEL_LINK_CLASS_INVALID",
    "E_PIPELINE_ROLE_UNRESOLVED", "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_CUSTODIAN_INVALID",
    "E_CLAIM_CUSTODIAN_INVALID", "E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID",
)


@operation(
    "delete_vendor",
    group="vendors_products",
    summary=(
        "Delete a vendor and its products. Follows the guided delete while a Pop link, a role "
        "binding, a custodian reference or a deposit opening row names the vendor or one of "
        "its products."
    ),
    params={
        "vendor_id": described(STRING, "vendor_id of the vendor to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "{product_id, optional vendor_id} for a reference to one of its products and "
            "{vendor_id} for a role that names the vendor by agent_id; one object may carry both"),
    },
    required=("vendor_id",),
    companions=(_REBIND_COMPANION,),
    codes=_PARTY_CODES + ("E_WORLD_MISSING_VENDOR",),
)
def delete_vendor(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_vendor", "vendor", {"vendor_id": args["vendor_id"]}, args)


@operation(
    "delete_product",
    group="vendors_products",
    summary=(
        "Delete a product. Follows the guided delete while a link, a role binding, a claim "
        "opening row or a custodian reference names it. Refused when it would leave its vendor "
        "with no product."
    ),
    params={
        "product_id": described(STRING, "product_id of the product to delete"),
        "vendor_id": described(STRING, "vendor_id that owns it; narrows the lookup"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a product_id, or {product_id, vendor_id}"),
    },
    required=("product_id",),
    companions=(
        _REBIND_COMPANION,
        ("when it is the vendor's last product: create_product on the same vendor, or "
         "delete_vendor, in the same batch"),
    ),
    codes=_PARTY_CODES + ("E_WORLD_MISSING_VENDOR",),
)
def delete_product(ctx: OpContext, args: dict[str, Any]) -> None:
    plan = _guided_delete(
        ctx, "delete_product", "product",
        {"product_id": args["product_id"], "vendor_id": args.get("vendor_id")}, args)
    vendor = plan.primary.vendor
    product_id = args["product_id"]

    def vendor_keeps_a_product(doc: dict[str, Any]) -> None:
        # Judged on the document the whole batch leaves: another operation may
        # add a product to the vendor or delete the vendor.
        if not any(v is vendor for v in d.vendors(doc)) or d.products_of(vendor):
            return
        vendor_id = vendor.get("vendor_id")
        raise OperationError(
            "would_leave_vendor_without_product",
            f"delete_product: '{product_id}' is the last product of vendor '{vendor_id}', and a "
            "vendor keeps at least one product. Add another product to it or delete the vendor "
            "in the same batch.",
            details={"vendor_id": vendor_id, "product_id": product_id,
                     "companion": "create_product | delete_vendor",
                     "codes": ["E_WORLD_MISSING_VENDOR"]})

    ctx.defer(vendor_keeps_a_product)


# ----------------------------------------------------------------------- pops


@operation(
    "delete_pop",
    group="pops",
    summary="Delete a Pop. Follows the guided delete while a custodian opening row names the Pop.",
    params={
        "pop_id": described(STRING, "pop_id of the Pop to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a pop_id (the opening row then opens that Pop's claim)"),
    },
    required=("pop_id",),
    companions=(_REBIND_COMPANION,),
    codes=("E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID", "E_WORLD_MISSING_POP"),
)
def delete_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_pop", "pop", {"pop_id": args["pop_id"]}, args)


# ------------------------------------------------------------------- pipeline


@operation(
    "delete_profile",
    group="pipeline",
    summary=(
        "Delete a pipeline profile and its rules. Follows the guided delete while a product "
        "binds it, or a rule of another profile is triggered by one of its settlement demands "
        "or by an intent only this profile declares or forwards."
    ),
    params={
        "pipeline_profile_id": described(STRING, "pipeline_profile_id of the profile to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "{pipeline_profile_id} for a product that binds the profile, {settlement_demand_id} "
            "for a trigger on one of its demands and {intent_id} for a trigger on one of its "
            "intents; one object may carry all three"),
    },
    required=("pipeline_profile_id",),
    companions=(
        _REBIND_COMPANION,
        ("remove_dependents unbinds each product (its pipeline_profile_id, container opening rows "
         "and balance_container_ref); cascade deletes each product that binds the profile"),
    ),
    codes=("E_PIPELINE_PROFILE_NOT_FOUND", "E_CONTAINER_REF_NOT_FOUND",
           "E_BALANCE_CONTAINER_INVALID", "E_FEE_TRIGGER_UNKNOWN"),
)
def delete_profile(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_profile", "profile",
                   {"pipeline_profile_id": args["pipeline_profile_id"]}, args)


_TRIGGER_COMPANION = (
    "remove_dependents removes the trigger entries and the posting rules and asset transfers "
    "the id triggers; cascade also deletes a fee or a demand whose every trigger is cut"
)


@operation(
    "delete_intent",
    group="pipeline",
    summary=(
        "Delete one transaction intent of a profile, with its destinations. Follows the guided "
        "delete while a fee, a demand, a posting rule or an asset transfer, in any profile, is "
        "triggered by the intent id or by an intent id it forwards, and no other intent entry "
        "declares or forwards that id."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "intent_id": described(STRING, "transaction_intents[].intent_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("an intent_id some profile declares or forwards"),
    },
    required=("pipeline_profile_id", "intent_id"),
    companions=(_REBIND_COMPANION, _TRIGGER_COMPANION),
    codes=("E_FEE_TRIGGER_UNKNOWN",),
)
def delete_intent(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_intent", "intent", _profile_key(args, "intent_id"), args)


@operation(
    "delete_ledger",
    group="pipeline",
    summary=(
        "Delete one ledger of a profile. Follows the guided delete while a posting rule or a "
        "ledger map of that profile names it."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(STRING, "ledger_construction[].ledger_ref to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a ledger_ref of the same profile"),
    },
    required=("pipeline_profile_id", "ledger_ref"),
    companions=(
        _REBIND_COMPANION,
        "remove_dependents removes the posting rules and ledger maps that name the ledger",
    ),
    codes=("E_LEDGER_REF_NOT_FOUND",),
)
def delete_ledger(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_ledger", "ledger", _profile_key(args, "ledger_ref"), args)


@operation(
    "delete_container",
    group="pipeline",
    summary=(
        "Delete one value container of a profile. Follows the guided delete while an asset "
        "transfer, a payment policy or a ledger map of that profile names it, or a product "
        "bound to the profile opens it or keeps its instrument balance in it."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "container_ref": described(STRING, "value_container_construction[].container_ref to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a container_ref of the same profile"),
    },
    required=("pipeline_profile_id", "container_ref"),
    companions=(
        _REBIND_COMPANION,
        ("remove_dependents removes the asset transfers, payment policies, ledger maps and opening "
         "rows that name the container, and the balance_container_ref of a product that names it"),
    ),
    codes=("E_CONTAINER_REF_NOT_FOUND", "E_BALANCE_CONTAINER_INVALID"),
)
def delete_container(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_container", "container", _profile_key(args, "container_ref"), args)


@operation(
    "delete_fee",
    group="pipeline",
    summary=(
        "Delete one fee of a profile. Follows the guided delete while a later fee, a demand, a "
        "posting rule or an asset transfer of that profile is triggered by the fee id."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": described(STRING, "fee_id of the fee to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a fee_id of the same profile"),
    },
    required=("pipeline_profile_id", "fee_id"),
    companions=(_REBIND_COMPANION, _TRIGGER_COMPANION),
    codes=("E_FEE_TRIGGER_UNKNOWN",),
)
def delete_fee(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_fee", "fee", _profile_key(args, "fee_id"), args)


@operation(
    "delete_settlement_demand",
    group="pipeline",
    summary=(
        "Delete one settlement demand of a profile. Follows the guided delete while a later "
        "demand, a posting rule or an asset transfer, in any profile, is triggered by the "
        "demand id and no other profile declares a demand of that id."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "settlement_demand_id": described(STRING, "settlement_demand_id of the demand to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a settlement_demand_id some profile declares"),
    },
    required=("pipeline_profile_id", "settlement_demand_id"),
    companions=(_REBIND_COMPANION, _TRIGGER_COMPANION),
    codes=("E_FEE_TRIGGER_UNKNOWN", "E_POP_SETTLEMENT_INVALID"),
)
def delete_settlement_demand(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_settlement_demand", "demand",
                   _profile_key(args, "settlement_demand_id"), args)


@operation(
    "delete_fee_sequence",
    group="pipeline",
    summary=(
        "Delete one fee sequence of a profile and the fees in it. Follows the guided delete "
        "while a rule outside the sequence is triggered by one of those fees."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(STRING, "fee_sequences[].sequence_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a fee_id of the same profile, outside the sequence"),
    },
    required=("pipeline_profile_id", "sequence_id"),
    companions=(_REBIND_COMPANION, _TRIGGER_COMPANION),
    codes=("E_FEE_TRIGGER_UNKNOWN",),
)
def delete_fee_sequence(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_fee_sequence", "fee_sequence", _profile_key(args, "sequence_id"), args)


@operation(
    "delete_settlement_demand_sequence",
    group="pipeline",
    summary=(
        "Delete one settlement demand sequence of a profile and the demands in it. Follows the "
        "guided delete while a rule outside the sequence, in any profile, is triggered by one "
        "of those demands."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "sequence_id": described(STRING, "settlement_demand_sequences[].sequence_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map("a settlement_demand_id some profile declares, outside the sequence"),
    },
    required=("pipeline_profile_id", "sequence_id"),
    companions=(_REBIND_COMPANION, _TRIGGER_COMPANION),
    codes=("E_FEE_TRIGGER_UNKNOWN", "E_POP_SETTLEMENT_INVALID"),
)
def delete_settlement_demand_sequence(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_settlement_demand_sequence", "demand_sequence",
                   _profile_key(args, "sequence_id"), args)


def _profile_key(args: dict[str, Any], id_field: str) -> dict[str, Any]:
    return {"pipeline_profile_id": args["pipeline_profile_id"], id_field: args[id_field]}
