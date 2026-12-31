"""Deletes of entities that can be referenced (spec 97 §Delete, ADR-0012
decisions 9, 22, 27 and 29).

`delete_calendar`, `delete_region`, `delete_vendor`, `delete_product`,
`delete_pop`, `delete_profile`, `delete_intent`, `delete_ledger`,
`delete_container`, `delete_fee`, `delete_settlement_demand`,
`delete_fee_sequence`, `delete_settlement_demand_sequence`.

Every one of them runs the same guided delete. `engine/world_builder/editor/
references.py` finds the fields that still name the entity (and what goes
with it: a vendor's products, the fees of a sequence). `on_reference` says
what happens to them:

- `refuse` (default): the operation fails with `references_remain` and lists
  every reference. Nothing is removed. The refusal names the paths that can
  be used (`choices`), gives the reason for each path that cannot
  (`unavailable`), and lists what a cascade deletes beyond the entity
  (`also_deletes`).
- `rebind`: every reference is pointed at the target `rebind_map` gives for
  it. The map has one shape per operation: the path of a reference, or `*`
  for every reference the map does not name, to a closed group that carries
  the id of the new target. A missing target, one that does not exist, one
  of the wrong class, or one this delete removes fails with
  `rebind_target_invalid`. So does a target the reference cannot name: an
  opening claim row handed to a holder that declares no such claim at that
  custodian or already has a row for it, and an opening row or a
  payment-policy source pointed at a context-scoped container.
- `remove_dependents`: the rows that hold the references are removed (links,
  opening rows, role bindings, a Pop's custodian binding, trigger entries,
  and rules that have no id of their own and name the entity), then the
  entity. A reference whose owner cannot stand without it and that has no
  row to remove (a region and its calendar) blocks this path: the refusal
  names it and offers the paths that are left.
- `cascade`: also deletes the owners that cannot stand without the entity: a
  product bound to a deleted profile, a fee or a demand whose every trigger
  is cut, a region of a deleted calendar, and a vendor the delete leaves with
  no product. Their own references are settled the same way.

The last product of a vendor. A vendor keeps at least one product, so
`delete_product` of a vendor's last product deletes the vendor too on
`cascade`, whether or not anything references the product. On every other
path it is refused with `would_leave_vendor_without_product`, unless the
batch leaves the vendor with a product or without the vendor; the refusal
offers `cascade`. A rebind asked there is refused the same way whatever its
map. A product is a mapping entry of the vendor's `products`; an entry of a
malformed draft that is not one counts as no product, for the refusal and
for the cascade alike.

The paths of a refusal are true for the batch it is raised in. The delete
judges them on the document as it stands when it runs. When the batch holds
other operations the batch runner tries each path in the batch
(`registry.run_batch`) and the refusal is restated: a later operation may
add the product that lets the vendor stand, or fail once a cascade has
removed what it addresses.

The last-product refusal is raised after the batch, by a check the delete
defers. When several deletes of the batch each removed the last product the
vendor had at that moment, the one that answers is the last of them: an
earlier one was followed by an operation that added a product, which is what
the rule asks of it. So the refusal names the operation that left the vendor
empty, and `cascade` is judged for that operation.

A later operation of the batch may have renamed the vendor by then.
The refusal then names the vendor by the id it has at the end of the batch
(`details.target`, `details.vendor_id`, `details.also_deletes`), keeps the
key the delete ran with in `details.target_when_run`, and its text gives
both ids. The ids come from the batch's rename record (`ctx.ids`).
`details.references` stay as the delete listed them when it ran.

`delete_pop` offers no `rebind`: the opening row of a Pop's claim follows
from that Pop's own funds. A call that asks for it is refused with
`rebind_not_offered`.

Whatever the path, the preview lists every entity and every row removed
(`removed`) and every reference rewritten (`rebound`). Nothing is deleted
silently. When no reference remains, every `on_reference` value does the
same thing: it deletes the entity (a vendor's last product apart).

A delete never judges the world. A document it leaves invalid (the last Pop
gone, an issuer without its correspondent) is reported by the loader.

A delete opens no money. Where one of its paths writes an amount field it
names the amount as a money fact: a Pop unbound from a deleted custodian
(`cash_share` becomes 1), and an opening row a rebind hands to another holder
or another container.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Optional

from engine.config.models import (
    CUSTODIAN_PRODUCT_CLASS, POP_CASH_CONTAINER_REF, is_holder_scoped_pattern,
)
from engine.world_builder.editor import document as d
from engine.world_builder.editor import references as refs
from engine.world_builder.editor.errors import OperationError, PathTrial
from engine.world_builder.editor.registry import (
    ON_REFERENCE, STRING, FinalIds, OpContext, any_of, argument_guard, described, mapping_of,
    operation, ref, required_when, when,
)

#: The class a channel link names (spec 50 `E_CHANNEL_LINK_CLASS_INVALID`).
_CHANNEL_PRODUCT_CLASS = "SinkChannelProduct"

#: The paths that settle references, in the order a refusal offers them.
_PATHS = ("rebind", "remove_dependents", "cascade")

_NOUNS = {
    "calendar": "calendar", "region": "region", "vendor": "vendor", "product": "product",
    "pop": "Pop", "profile": "pipeline profile", "intent": "intent", "ledger": "ledger",
    "container": "container", "fee": "fee", "demand": "settlement demand",
    "fee_sequence": "fee sequence", "demand_sequence": "settlement demand sequence",
}


# ------------------------------------------------------------- guided delete


class _PathQuestion(OperationError):
    """A refusal that asks the author to choose a path. `head` is what it
    says before the paths; `tell` writes the message from `head` and from
    the paths `details` holds at that moment."""

    def __init__(self, reason: str, head: str, details: dict[str, Any]) -> None:
        super().__init__(reason, head, details=details)
        self.head = head
        self.tell()

    def tell(self) -> None:
        details = self.details
        self.retell(self.head + _how_to_go_on(
            details["choices"], details["unavailable"], details["also_deletes"]))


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

    def __init__(self, ctx: OpContext, op: str, primary: refs.Entity, *,
                 offers_rebind: bool = True) -> None:
        self.ctx = ctx
        self.doc = ctx.doc
        self.op = op
        self.primary = primary
        #: False for a delete whose references no other entity can take.
        self.offers_rebind = offers_rebind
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

    def last_product_vendor(self) -> Optional[dict[str, Any]]:
        """The vendor this delete leaves with no product: the entity is a
        product and its vendor has no other."""
        if self.primary.kind != "product" or self.primary.vendor is None:
            return None
        vendor = self.primary.vendor
        if all(id(p) in self._ids for p in d.rows(vendor, "products")):
            return vendor
        return None

    def paths(self, remaining: list[refs.Reference]) -> tuple[list[str], dict[str, str]]:
        """The paths that can settle `remaining` (`cancel` first), and for
        each path that cannot, the reason. Judged on the document as it
        stands now."""
        offered = [p for p in _PATHS if p != "rebind" or self.offers_rebind]
        vendor = self.last_product_vendor()
        if vendor is not None:
            why = _last_product_reason(self.primary.own_id, vendor.get("vendor_id"))
            unavailable = {p: why for p in offered if p != "cascade"}
        else:
            unavailable = self.unsettled_by(remaining)
        return ["cancel"] + [p for p in offered if p not in unavailable], unavailable

    def unsettled_by(self, remaining: list[refs.Reference]) -> dict[str, str]:
        """The paths that cannot settle `remaining` because of what the
        references are, each with the reason."""
        unavailable: dict[str, str] = {}
        if self.offers_rebind:
            stuck = [r for r in remaining if not self._rebind_possible(r, remaining)]
            if stuck:
                unavailable["rebind"] = (
                    "a rebind points every reference at another valid target, and the document "
                    "holds none for " + "; ".join(r.path for r in stuck))
        blocking = [r for r in remaining if not r.removable]
        if blocking:
            unavailable["remove_dependents"] = (
                f"the owner cannot stand without the {_NOUNS[self.primary.kind]} and there "
                "is no dependent row to remove: " + "; ".join(r.path for r in blocking))
        return unavailable

    def cascade_also_deletes(self) -> list[dict[str, Any]]:
        """The entities a cascade deletes beyond the entity and what goes
        with it. Read on a plan of its own: nothing is changed."""
        trial = _Plan(self.ctx, self.op, self.primary, offers_rebind=self.offers_rebind)
        trial.cascade()
        return [{"kind": item.entity.kind, **item.entity.key}
                for item in trial.items if item.cascaded and item.listed]

    def refusal(self, listed: list[refs.Reference], message: str, *,
                remaining: Optional[list[refs.Reference]] = None) -> _PathQuestion:
        """A `references_remain` refusal that lists `listed`. The paths are
        judged on every remaining reference (`remaining`, default `listed`)."""
        return self.question("references_remain", message, listed, remaining=remaining)

    def question(self, reason: str, head: str, listed: list[refs.Reference], *,
                 remaining: Optional[list[refs.Reference]] = None,
                 otherwise: Optional[OperationError] = None, **extra: Any) -> _PathQuestion:
        """A refusal that asks the author to choose a path: `head`, then the
        paths that can be used, why the others cannot, and what a cascade
        deletes beyond the entity. Built before the delete changes anything.

        `otherwise`: the refusal that holds instead when the batch turns out
        to leave the vendor of a last product standing.
        """
        remaining = listed if remaining is None else remaining
        choices, unavailable = self.paths(remaining)
        also_deletes = self.cascade_also_deletes()
        error = _PathQuestion(reason, head, {
            "target": {"kind": self.primary.kind, **self.primary.key},
            "references": [r.to_dict() for r in listed],
            "choices": choices,
            "unavailable": unavailable,
            "also_deletes": also_deletes,
            **extra,
        })
        # On a last product the paths are refused for the vendor's sake. What
        # the references allow is kept for a batch that lets the vendor stand.
        last_product = self.last_product_vendor() is not None
        by_references = self.unsettled_by(remaining) if last_product else {}
        offers_rebind = self.offers_rebind

        def in_batch(trials: dict[str, PathTrial]) -> Optional[OperationError]:
            details = error.details
            probe = trials.get("remove_dependents")
            if last_product and probe is not None and probe.usable:
                # The batch stands with the product removed on a path other
                # than cascade, so it leaves the vendor standing and the
                # last-product reason does not hold in it.
                if otherwise is not None:
                    return otherwise
                if offers_rebind:
                    reasons = {p: why for p, why in details["unavailable"].items() if p != "rebind"}
                    if "rebind" in by_references:
                        reasons["rebind"] = by_references["rebind"]
                    usable = [p for p in details["choices"] if p != "cancel"] + ["rebind"]
                    details["unavailable"] = {p: reasons[p] for p in _PATHS if p in reasons}
                    details["choices"] = ["cancel"] + [p for p in _PATHS if p in usable and p not in reasons]
            error.tell()
            return None

        error.in_batch = in_batch
        return error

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

        if not isinstance(target, dict) or not isinstance(target.get(id_field), str) or not target[id_field]:
            raise bad(f"the target of a reference to a {noun} carries its {id_field}")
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
        custodian, once (the loader's `E_CLAIM_REF_INVALID`). The amount is
        not judged: the preview names it and the loader checks it."""
        row, custodian, custodian_vendor = ref.holders[0], ref.holders[1], ref.holders[2]
        claim_ref = row.get("claim_ref")
        noun = _NOUNS[entity.kind]
        at = f"custodian '{custodian_vendor.get('vendor_id')}/{custodian.get('product_id')}'"
        if not refs.claim_declared(self.doc, custodian_vendor, custodian, entity.kind, entity.obj, claim_ref):
            raise bad(f"{noun} '{entity.label}' declares no claim '{claim_ref}' at {at}, so the "
                      "opening row would open a claim no holder declares",
                      codes=["E_CLAIM_REF_INVALID"])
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

    def _rebind_candidates(self, ref: refs.Reference) -> list[Any]:
        """Every entity of the kind `ref` names that the document holds, as a
        rebind target. Which of them the reference may name is
        `_rebind_key`'s answer."""
        kind, doc = ref.target_kind, self.doc
        if kind == "product":
            return [{"vendor_id": v.get("vendor_id"), "product_id": p.get("product_id")}
                    for v, p in d.iter_products(doc)]
        return [{refs.OWN_ID_FIELD[kind]: own_id} for own_id in self._candidate_ids(ref)]

    def _candidate_ids(self, ref: refs.Reference) -> list[Any]:
        kind, doc = ref.target_kind, self.doc
        if kind == "calendar":
            return [row.get("calendar_id") for row in d.rows(doc, "calendars")]
        if kind == "region":
            return [row.get("region_id") for row in d.rows(doc, "regions")]
        if kind == "vendor":
            return [v.get("vendor_id") for v in d.vendors(doc) if isinstance(v, dict)]
        profiles = [p for p in d.profiles(doc) if isinstance(p, dict)]
        if kind == "profile":
            return [p.get("pipeline_profile_id") for p in profiles]
        if kind == "intent":
            return [trigger_id for p in profiles for intent in d.rows(p, "transaction_intents")
                    for trigger_id in refs.intent_trigger_ids(intent)]
        if kind == "demand":
            return [demand.get("settlement_demand_id") for p in profiles
                    for _seq, demand in d.iter_demands(p)]
        profile = d.find_profile(doc, ref.target_key.get("pipeline_profile_id"))
        if profile is None:
            return []
        if kind == "fee":
            return [fee.get("fee_id") for _seq, fee in d.iter_fees(profile)]
        if kind == "ledger":
            return [row.get("ledger_ref") for row in d.rows(profile, "ledger_construction")]
        if kind == "container":
            return [row.get("container_ref")
                    for row in d.rows(profile, "value_container_construction")]
        return []

    def _rebind_possible(self, ref: refs.Reference, remaining: list[refs.Reference]) -> bool:
        """Whether the document holds a target a rebind could point `ref` at."""
        for target in self._rebind_candidates(ref):
            try:
                self._rebind_key(ref, target, remaining)
            except OperationError:
                continue
            finally:
                self._rebound_rows.clear()
            return True
        return False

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

    def require_removable(self, remaining: list[refs.Reference]) -> None:
        """Refuse `remove_dependents` while a reference has no row to remove."""
        blocking = [r for r in remaining if not r.removable]
        if blocking:
            raise self.refusal(
                blocking,
                f"{self.op}: on_reference=remove_dependents cannot settle {len(blocking)} "
                "reference(s): the owner cannot stand without the "
                f"{_NOUNS[self.primary.kind]} and there is no dependent row to remove: "
                + "; ".join(r.path for r in blocking) + ".",
                remaining=remaining)

    def remove_dependents(self, remaining: list[refs.Reference]) -> None:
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
            for vendor in d.vendors(self.doc):
                products = d.rows(vendor, "products")
                if not products or id(vendor) in self._ids:
                    continue
                if all(id(p) in self._ids for p in products):
                    entity = refs.locate(self.doc, "vendor", {"vendor_id": vendor.get("vendor_id")})
                    grew = self.add(entity, "the delete leaves it with no product", cascaded=True) or grew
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


def _vendor_named(vendor_id: Any, when_run: Any = None) -> str:
    """A vendor by its id; by both ids when a later operation of the batch
    renamed it after the delete ran (`when_run`: the id the delete ran with)."""
    if when_run is None or when_run == vendor_id:
        return f"vendor '{vendor_id}'"
    return f"vendor '{vendor_id}' (vendor '{when_run}' when the operation ran)"


def _last_product_reason(product_id: Any, vendor_id: Any, when_run: Any = None) -> str:
    return (f"'{product_id}' is the last product of {_vendor_named(vendor_id, when_run)} and a "
            "vendor keeps at least one product, so this path is refused unless the same batch "
            "adds another product to the vendor or deletes the vendor")


def _no_product_head(op: str, mode: str, vendor_id: Any, when_run: Any = None) -> str:
    return f"{op}: on_reference={mode} would leave {_vendor_named(vendor_id, when_run)} with no product."


def _how_to_go_on(choices: list[str], unavailable: dict[str, str],
                  also_deletes: list[dict[str, Any]]) -> str:
    """The end of a refusal message: the paths that can be used, why the
    others cannot, and what a cascade deletes beyond the entity."""
    named = ["rebind (with rebind_map)" if c == "rebind" else c for c in choices if c != "cancel"]
    if named:
        text = " Choose on_reference: " + " or ".join(
            ([", ".join(named[:-1])] if len(named) > 1 else []) + named[-1:]) + "."
    else:
        text = " No on_reference path can be used as the batch stands."
    reasons: dict[str, list[str]] = {}
    for path, why in unavailable.items():
        reasons.setdefault(why, []).append(path)
    for why, paths in reasons.items():
        text += f" {' and '.join(paths)} cannot be used: {why}."
    if also_deletes and "cascade" in choices:
        text += " cascade also deletes " + ", ".join(
            f"{_NOUNS[e['kind']]} '" + "/".join(str(e[f]) for f in refs.ID_FIELDS[e["kind"]]) + "'"
            for e in also_deletes) + "."
    return text


def _rebind_not_offered(op: str, noun: str) -> OperationError:
    return OperationError(
        "rebind_not_offered",
        f"{op}: on_reference=rebind is not offered. The opening row of a {noun}'s claim follows "
        f"from that {noun}'s own funds, so no other holder can take it. "
        f"on_reference=remove_dependents removes the {noun}'s opening row.",
        details={"argument": "on_reference", "choices": ["cancel", "remove_dependents", "cascade"]})


def _guided_delete(ctx: OpContext, op: str, kind: str, key: dict[str, Any], args: dict[str, Any], *,
                   offers_rebind: bool = True) -> _Plan:
    """The one routine every delete runs (spec 97 §Delete)."""
    entity = refs.locate(ctx.doc, kind, key)
    mode = args.get("on_reference") or "refuse"
    noun = _NOUNS[kind]
    if mode == "rebind" and not offers_rebind:
        raise _rebind_not_offered(op, noun)
    plan = _Plan(ctx, op, entity, offers_rebind=offers_rebind)
    remaining = plan.references()
    if remaining and mode == "refuse":
        raise plan.refusal(
            remaining,
            f"{op}: {noun} '{entity.label}' is still referenced in {len(remaining)} place(s): "
            + "; ".join(r.path for r in remaining) + ".")
    last_product = mode != "cascade" and _keep_a_product(ctx, plan, mode, remaining)
    if remaining:
        if mode == "rebind":
            try:
                plan.rebind(remaining, args.get("rebind_map"))
            except OperationError as exc:
                if not last_product:
                    raise
                # No map makes a rebind stand while the vendor is left with
                # no product, so the refusal is that one, whatever the map.
                raise _leaves_no_product(plan, mode, remaining, otherwise=exc) from None
        elif mode == "remove_dependents":
            plan.require_removable(remaining)
    if mode == "cascade":
        plan.cascade()
    plan.announce()
    if mode in ("remove_dependents", "cascade"):
        plan.remove_dependents(plan.references())
    plan.delete()
    return plan


def _leaves_no_product(plan: _Plan, mode: str, remaining: list[refs.Reference], *,
                       otherwise: Optional[OperationError] = None) -> _PathQuestion:
    """The refusal of a path other than `cascade` on a vendor's last product."""
    vendor_id, product_id = plan.primary.key["vendor_id"], plan.primary.own_id
    return plan.question(
        "would_leave_vendor_without_product", _no_product_head(plan.op, mode, vendor_id),
        remaining, otherwise=otherwise,
        vendor_id=vendor_id, product_id=product_id,
        companion="create_product | delete_vendor", codes=["E_WORLD_MISSING_VENDOR"])


def _key_at_end(ids: FinalIds, kind: str, key: dict[str, Any]) -> dict[str, Any]:
    """The key of an entity with the ids of the end of the batch."""
    fields = refs.ID_FIELDS[kind]
    if len(fields) == 1:
        return {fields[0]: ids.of(kind, key[fields[0]])}
    parent_id, own_id = ids.pair(kind, key[fields[1]], key[fields[0]])
    return {fields[0]: parent_id, fields[1]: own_id}


def _named_at_end_of_batch(refused: _PathQuestion, plan: _Plan, mode: str, ids: FinalIds) -> _PathQuestion:
    """The last-product refusal as it is raised after the batch.

    The delete built it with the ids it ran with. Where a later operation of
    the batch renamed the vendor, `details.target` and `details.vendor_id`
    name it by the id it has now, `details.target_when_run` keeps the key the
    delete ran with, and the message and the last-product reason give both
    ids. `details.also_deletes` names each entity by its id of now. The
    deleted product keeps its id: nothing can rename it. `details.references`
    stay as the delete listed them: what they were when it ran.
    """
    details = refused.details
    details["also_deletes"] = [
        {"kind": entry["kind"], **_key_at_end(ids, entry["kind"], entry)}
        for entry in details["also_deletes"]]
    when_run, product_id = plan.primary.key["vendor_id"], plan.primary.own_id
    vendor_id = ids.of("vendor", when_run)
    if vendor_id != when_run:
        said = _last_product_reason(product_id, when_run)
        says = _last_product_reason(product_id, vendor_id, when_run)
        details["unavailable"] = {
            path: says if why == said else why for path, why in details["unavailable"].items()}
        details["target_when_run"] = dict(details["target"])
        details["target"] = {**details["target"], "vendor_id": vendor_id}
        details["vendor_id"] = vendor_id
        refused.head = _no_product_head(plan.op, mode, vendor_id, when_run)
    refused.tell()
    return refused


#: Key of `OpContext.kept`: per vendor mapping of the working document, the
#: last-product refusal of the delete that answers for it.
_ANSWERS_FOR_VENDOR = "delete_product: the delete that answers for a vendor's last product"


def _keep_a_product(ctx: OpContext, plan: _Plan, mode: str, remaining: list[refs.Reference]) -> bool:
    """On a path other than `cascade`, a delete of a vendor's last product
    stands only when the batch leaves the vendor with a product or without
    the vendor. Judged on the document the whole batch leaves. Returns
    whether the product is a last one."""
    vendor = plan.last_product_vendor()
    if vendor is None:
        return False
    # Built now: the refusal lists the references and the cascade as they
    # are before the delete changes the document.
    refused = _leaves_no_product(plan, mode, remaining)
    # The last delete that found the vendor at its last product answers for
    # it. A product was added between an earlier such delete and this one.
    answers = ctx.kept.setdefault(_ANSWERS_FOR_VENDOR, {})
    answers[id(vendor)] = (vendor, refused)

    def vendor_keeps_a_product(doc: dict[str, Any]) -> None:
        if answers[id(vendor)][1] is not refused:
            return
        if not any(v is vendor for v in d.vendors(doc)) or d.rows(vendor, "products"):
            return
        raise _named_at_end_of_batch(refused, plan, mode, ctx.ids)

    ctx.defer(vendor_keeps_a_product)
    return True


_REBIND_COMPANION = "rebind_map, when on_reference is rebind and references remain"
_PROFILE_ID = ref("profile", "pipeline_profile_id of the profile that holds the entity")


def _rebind_map(what: str, fields: dict[str, dict[str, Any]], *, required: tuple[str, ...] = (),
                one_of: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """The `rebind_map` of one delete: a map from the path of a remaining
    reference, as the refusal lists it, to the new target of that reference.
    The fixed key `*` gives the target of every reference the map does not
    name. A target is one closed group of pickers, `fields`; `what` says in
    words what it names. It applies while `on_reference` is `rebind`."""

    def target(description: str) -> dict[str, Any]:
        group: dict[str, Any] = {
            "type": "object",
            "description": description,
            "properties": copy.deepcopy(fields),
            "additionalProperties": False,
        }
        if required:
            group["required"] = list(required)
        if one_of is not None:
            group["x-any-of"] = [copy.deepcopy(one_of)]
        return group

    return when(required_when(
        mapping_of(
            target(f"The new target of that reference: {what}"),
            ("For on_reference=rebind: the new target of each remaining reference, by the path "
             "the refusal lists it under (details.references[].path). The key * gives one target "
             f"to every reference the map does not name. A target is {what}."),
            key=described(STRING, "The path of a remaining reference, as the refusal lists it"),
            fixed={"*": target(
                f"The new target of every reference the map does not name by its path: {what}")},
        ),
        on_reference="rebind"), on_reference="rebind")


# ------------------------------------------------------ calendars and regions


@operation(
    "delete_calendar",
    group="calendars_regions",
    summary="Delete a calendar. Follows the guided delete while a region uses it.",
    params={
        "calendar_id": ref("calendar", "calendars[].calendar_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another calendar",
            {"calendar_id": ref("calendar", "calendar_id of the calendar the region uses instead")},
            required=("calendar_id",)),
    },
    required=("calendar_id",),
    companions=(
        _REBIND_COMPANION,
        ("a region cannot stand without a calendar: remove_dependents is refused while a region "
         "uses the calendar; rebind the region (when the document holds another calendar) or "
         "cascade (which deletes it)"),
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
        "region_id": ref("region", "regions[].region_id to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another region",
            {"region_id": ref("region", "region_id of the region the vendor or the Pop is in instead")},
            required=("region_id",)),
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
        "vendor_id": ref("vendor", "vendor_id of the vendor to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            ("another product for a reference to one of the vendor's products (product_id; "
             "vendor_id narrows the lookup), another vendor for a role that names the vendor by "
             "agent_id (vendor_id); one target may carry both"),
            {
                "product_id": ref(
                    "product", "product_id of the product a reference to a product names instead",
                    vendor="vendor_id"),
                "vendor_id": ref(
                    "vendor",
                    ("vendor_id of the vendor a role that named the deleted vendor names instead; "
                     "with product_id, the vendor that owns that product")),
            },
            one_of=any_of("product_id", "vendor_id",
                          text="A target names a product, a vendor, or both")),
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
        "opening row or a custodian reference names it. When it is the vendor's last product, "
        "cascade also deletes the vendor and every other path is refused."
    ),
    params={
        "product_id": ref("product", "product_id of the product to delete", vendor="vendor_id"),
        "vendor_id": ref("vendor", "vendor_id that owns it; narrows the lookup", of="product_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another product",
            {
                "product_id": ref(
                    "product", "product_id of the product the reference names instead",
                    vendor="vendor_id"),
                "vendor_id": ref(
                    "vendor", "vendor_id that owns that product; narrows the lookup",
                    of="product_id"),
            },
            required=("product_id",)),
    },
    required=("product_id",),
    companions=(
        _REBIND_COMPANION,
        ("when it is the vendor's last product: on_reference cascade, which also deletes the "
         "vendor; or create_product on the same vendor, or delete_vendor, in the same batch"),
    ),
    codes=_PARTY_CODES + ("E_WORLD_MISSING_VENDOR",),
)
def delete_product(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(
        ctx, "delete_product", "product",
        {"product_id": args["product_id"], "vendor_id": args.get("vendor_id")}, args)


# ----------------------------------------------------------------------- pops


def _on_reference_without_rebind() -> dict[str, Any]:
    schema = copy.deepcopy(ON_REFERENCE)
    schema["enum"] = [value for value in schema["enum"] if value != "rebind"]
    schema["description"] = (
        "What to do while references remain: refuse (default, lists them), remove_dependents "
        "(removes the Pop's opening claim row), or cascade. rebind is not offered."
    )
    return schema


@argument_guard("delete_pop")
def _delete_pop_takes_no_rebind(args: dict[str, Any]) -> None:
    if args.get("on_reference") == "rebind":
        raise _rebind_not_offered("delete_pop", _NOUNS["pop"])


@operation(
    "delete_pop",
    group="pops",
    summary=(
        "Delete a Pop. Follows the guided delete while a custodian opening row names the Pop. "
        "rebind is not offered: remove_dependents removes the row."
    ),
    params={
        "pop_id": ref("pop", "pop_id of the Pop to delete"),
        "on_reference": _on_reference_without_rebind(),
    },
    required=("pop_id",),
    companions=(
        ("remove_dependents, while a custodian opening row names the Pop: the row follows from "
         "the Pop's own funds and no other holder can take it"),
    ),
    codes=("E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID", "E_WORLD_MISSING_POP"),
)
def delete_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    _guided_delete(ctx, "delete_pop", "pop", {"pop_id": args["pop_id"]}, args, offers_rebind=False)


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
        "pipeline_profile_id": ref("profile", "pipeline_profile_id of the profile to delete"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            ("another profile for a product that binds the deleted one (pipeline_profile_id), "
             "another settlement demand for a trigger on one of its demands "
             "(settlement_demand_id), another intent for a trigger on one of its intents "
             "(intent_id); one target may carry all three"),
            {
                "pipeline_profile_id": ref(
                    "profile", "pipeline_profile_id of the profile the product binds instead"),
                "settlement_demand_id": ref(
                    "demand", "settlement_demand_id some other profile declares, for the trigger"),
                "intent_id": ref(
                    "intent", "An intent id some other profile declares or forwards, for the trigger"),
            },
            one_of=any_of("pipeline_profile_id", "settlement_demand_id", "intent_id",
                          text="A target names a profile, a settlement demand, an intent, or several")),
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
        "intent_id": ref("intent", "transaction_intents[].intent_id to delete",
                         profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another intent",
            {"intent_id": ref(
                "intent", "An intent id some profile declares or forwards, for the trigger")},
            required=("intent_id",)),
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
        "ledger_ref": ref("ledger", "ledger_construction[].ledger_ref to delete",
                          profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another ledger of the same profile",
            {"ledger_ref": ref("ledger", "ledger_ref of the ledger the rule or the map names instead",
                               profile="pipeline_profile_id")},
            required=("ledger_ref",)),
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
        "container_ref": ref("container", "value_container_construction[].container_ref to delete",
                             profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another container of the same profile",
            {"container_ref": ref(
                "container", "container_ref of the container the rule, map or row names instead",
                profile="pipeline_profile_id")},
            required=("container_ref",)),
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
        "fee_id": ref("fee", "fee_id of the fee to delete", profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another fee of the same profile",
            {"fee_id": ref("fee", "fee_id of the fee that triggers the rule instead",
                           profile="pipeline_profile_id")},
            required=("fee_id",)),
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
        "settlement_demand_id": ref("demand", "settlement_demand_id of the demand to delete",
                                    profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "another settlement demand",
            {"settlement_demand_id": ref(
                "demand", "settlement_demand_id some profile declares, which triggers the rule instead")},
            required=("settlement_demand_id",)),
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
        "sequence_id": ref("fee_sequence", "fee_sequences[].sequence_id to delete",
                           profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "a fee of the same profile, outside the sequence",
            {"fee_id": ref("fee", "fee_id of the fee that triggers the rule instead",
                           profile="pipeline_profile_id")},
            required=("fee_id",)),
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
        "sequence_id": ref("demand_sequence", "settlement_demand_sequences[].sequence_id to delete",
                           profile="pipeline_profile_id"),
        "on_reference": ON_REFERENCE,
        "rebind_map": _rebind_map(
            "a settlement demand some profile declares, outside the sequence",
            {"settlement_demand_id": ref(
                "demand", "settlement_demand_id some profile declares, which triggers the rule instead")},
            required=("settlement_demand_id",)),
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
