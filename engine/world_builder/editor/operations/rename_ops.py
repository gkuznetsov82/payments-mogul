"""Renames that rewrite references (spec 97 §Rename, ADR-0012 decision 8).

`rename_vendor`, `rename_product`, `rename_pop`, `rename_profile`,
`rename_fee`, `rename_demand`, `rename_ledger`, `rename_container`.

Each changes the id on the entity and on every field that named it, so the
loader does not report the old id as missing. Where those fields are is the
knowledge of `engine/world_builder/editor/references.py`, which the guided
delete shares. The preview lists every rewritten field (`rebound`).

Refused here: an entity that does not exist, a new id equal to the current
one, and a new id that is already taken (`id_in_use`). `rename_vendor` to the
id of MAL is refused the same way, and so is `rename_fee` or `rename_demand`
to an id an intent carries: a trigger names fee, demand and intent ids alike.
An `id_in_use` raised here carries the details the operation that adds an
entity of that kind gives for the same id: `kind`, `id`, the
`pipeline_profile_id` the entity is in and, for a fee or a demand, `used_by`
(what holds the id) with `used_in_profile` when an intent holds it.
Nothing else is judged: renaming a demand
whose id the contract fixes (a funding demand, for one) is written, and the
loader reports what the world then lacks.
"""

from __future__ import annotations

from typing import Any, Optional

from engine.world_builder.editor import document as d
from engine.world_builder.editor import references as refs
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import STRING, OpContext, described, operation


def _require_change(op: str, old: Any, new: str, argument: str) -> None:
    if not new.strip():
        raise OperationError(
            "invalid_argument", f"{op}: {argument} must not be empty", details={"argument": argument})
    if new == old:
        raise OperationError(
            "nothing_to_change", f"{op}: '{old}' already has that id", details={"accepted": [argument]})


def _taken(kind: str, new_id: str, message: Optional[str] = None, *,
           codes: tuple[str, ...] = (), **details: Any) -> OperationError:
    """The `id_in_use` refusal of a rename onto an id that is taken. `details`
    say where the id is held; `codes` are what the loader would report."""
    error = d.in_use(kind, new_id)
    if message is not None:
        error = OperationError(error.reason, message, details=error.details)
    error.details.update(details)
    if codes:
        error.details["codes"] = list(codes)
    return error


def _rewrite(ctx: OpContext, entity: refs.Entity, new_key: dict[str, Any], shown: str) -> None:
    """Rewrite every field that names `entity`, then its own id."""
    seen: set[tuple[Any, ...]] = set()
    for ref in refs.references_to(ctx.doc, entity):
        if ref.slot in seen:
            continue
        seen.add(ref.slot)
        ref.rewrite(new_key)
        ctx.will_rebind(ref.path, ref.current, shown)
    id_field = refs.OWN_ID_FIELD[entity.kind]
    entity.obj[id_field] = new_key[id_field]
    ctx.will_rebind(f"{entity.path}.{id_field}", entity.own_id, new_key[id_field])


# -------------------------------------------------------------- world parties


@operation(
    "rename_vendor",
    group="rename",
    summary=(
        "Change a vendor_id and rewrite every Pop product link and channel link, every role "
        "selector agent_id and every Pop custodian_product.vendor_id that named it."
    ),
    params={
        "vendor_id": described(STRING, "Current vendor_id"),
        "new_vendor_id": described(
            STRING, "New vendor_id; unused by any vendor and different from world.mal.mal_id"),
    },
    required=("vendor_id", "new_vendor_id"),
    codes=(
        "E_LINK_TARGET_MISSING", "E_CHANNEL_LINK_TARGET_MISSING", "E_CUSTODIAN_INVALID",
        "E_INVOICE_PARTY_PRODUCT_INVALID", "E_MAL_ID_INVALID",
    ),
)
def rename_vendor(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "vendor", {"vendor_id": args["vendor_id"]})
    new_id = args["new_vendor_id"]
    _require_change("rename_vendor", entity.own_id, new_id, "new_vendor_id")
    # A vendor id that is the id of MAL is a collision too (E_MAL_ID_INVALID).
    d.require_unused_vendor_id(ctx.doc, new_id)
    _rewrite(ctx, entity, {"vendor_id": new_id}, new_id)


@operation(
    "rename_product",
    group="rename",
    summary=(
        "Change a product_id and rewrite every Pop link, every role selector (its own "
        "included), every Pop custodian_product and every custodian opening row whose holder "
        "is that product."
    ),
    params={
        "product_id": described(STRING, "Current product_id"),
        "vendor_id": described(STRING, "vendor_id that owns it; narrows the lookup"),
        "new_product_id": described(STRING, "New product_id; unused by any product of the document"),
    },
    required=("product_id", "new_product_id"),
    codes=(
        "E_LINK_TARGET_MISSING", "E_CHANNEL_LINK_TARGET_MISSING", "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
        "E_CUSTODIAN_INVALID", "E_CLAIM_CUSTODIAN_INVALID", "E_CLAIM_REF_INVALID",
        "E_INVOICE_PARTY_PRODUCT_INVALID",
    ),
)
def rename_product(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(
        ctx.doc, "product", {"product_id": args["product_id"], "vendor_id": args.get("vendor_id")})
    new_id = args["new_product_id"]
    _require_change("rename_product", entity.own_id, new_id, "new_product_id")
    d.require_unused_product_id(ctx.doc, new_id)
    vendor_id = entity.key["vendor_id"]
    _rewrite(ctx, entity, {"vendor_id": vendor_id, "product_id": new_id}, f"{vendor_id}/{new_id}")


@operation(
    "rename_pop",
    group="rename",
    summary="Change a pop_id and rewrite every custodian opening row whose holder is that Pop.",
    params={
        "pop_id": described(STRING, "Current pop_id"),
        "new_pop_id": described(STRING, "New pop_id; unused by any Pop of the document"),
    },
    required=("pop_id", "new_pop_id"),
    codes=("E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID"),
)
def rename_pop(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "pop", {"pop_id": args["pop_id"]})
    new_id = args["new_pop_id"]
    _require_change("rename_pop", entity.own_id, new_id, "new_pop_id")
    d.require_unused_pop_id(ctx.doc, new_id)
    _rewrite(ctx, entity, {"pop_id": new_id}, new_id)


# ------------------------------------------------------------------- pipeline


_PROFILE_ID = described(STRING, "pipeline_profile_id of the profile that holds the entity")


@operation(
    "rename_profile",
    group="rename",
    summary="Change a pipeline_profile_id and rewrite every product pipeline_profile_id that bound it.",
    params={
        "pipeline_profile_id": described(STRING, "Current pipeline_profile_id"),
        "new_pipeline_profile_id": described(
            STRING, "New pipeline_profile_id; unused by any profile of the document"),
    },
    required=("pipeline_profile_id", "new_pipeline_profile_id"),
    codes=("E_PIPELINE_PROFILE_NOT_FOUND", "E_PIPELINE_PROFILE_DUPLICATE"),
)
def rename_profile(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "profile", {"pipeline_profile_id": args["pipeline_profile_id"]})
    new_id = args["new_pipeline_profile_id"]
    _require_change("rename_profile", entity.own_id, new_id, "new_pipeline_profile_id")
    if d.find_profile(ctx.doc, new_id) is not None:
        raise _taken("pipeline profile", new_id, codes=("E_PIPELINE_PROFILE_DUPLICATE",))
    _rewrite(ctx, entity, {"pipeline_profile_id": new_id}, new_id)


def _contract_id_holder(profile: dict[str, Any], entity_id: str) -> Optional[str]:
    """What holds an id among the contract ids of a profile: a fee, a
    settlement demand or the `penalty_fee_id` of a non-payment step."""
    if any(fee.get("fee_id") == entity_id for _seq, fee in d.iter_fees(profile)):
        return "fee"
    if any(demand.get("settlement_demand_id") == entity_id for _seq, demand in d.iter_demands(profile)):
        return "settlement demand"
    if entity_id in refs.contract_ids(profile):
        return "penalty_fee_id"
    return None


def _intent_id_holder(doc: dict[str, Any], entity_id: str) -> Optional[tuple[str, Any]]:
    """Where an id is known as an intent: `(field, pipeline_profile_id)` of the
    first profile that declares it as an `intent_id`, else of the first whose
    destination relabels into it as an `outgoing_intent_id`."""
    intents = [(profile, intent) for profile in d.profiles(doc) if isinstance(profile, dict)
               for intent in d.profile_list(profile, "transaction_intents") if isinstance(intent, dict)]
    for profile, intent in intents:
        if intent.get("intent_id") == entity_id:
            return "intent_id", profile.get("pipeline_profile_id")
    for profile, intent in intents:
        if entity_id in refs.intent_trigger_ids(intent):
            return "outgoing_intent_id", profile.get("pipeline_profile_id")
    return None


def _require_unused_contract_id(doc: dict[str, Any], profile: dict[str, Any], kind: str, new_id: str) -> None:
    """A fee id, a settlement demand id and a penalty fee id of one profile
    share the ids a trigger may name; the loader keeps them distinct. A
    trigger names an intent id the same way, in any profile, so an id an
    intent entry declares or forwards is taken too: a fee or a demand of that
    id would make every trigger on it read two ways.

    The refusal has the details `add_fee` and `add_settlement_demand` give for
    a taken id: `used_by` names what holds it, `used_in_profile` the profile
    of the intent that does."""
    profile_id = profile.get("pipeline_profile_id")
    held_by = _contract_id_holder(profile, new_id)
    if held_by is not None:
        raise _taken(
            kind, new_id,
            f"{kind} id '{new_id}' is already a {held_by} of profile '{profile_id}'",
            codes=("E_NON_PAYMENT_PENALTY_ID_INVALID",) if held_by == "penalty_fee_id" else (),
            pipeline_profile_id=profile_id, used_by=held_by)
    intent = _intent_id_holder(doc, new_id)
    if intent is not None:
        field_name, holder_id = intent
        raise _taken(
            kind, new_id,
            f"{kind} id '{new_id}' is already an {field_name} of profile '{holder_id}'; a "
            "trigger names a fee, a settlement demand or an intent by id alone, so one id is "
            "not both",
            pipeline_profile_id=profile_id, used_by=field_name, used_in_profile=holder_id)


def _note_triggers_left_alone(ctx: OpContext, op: str, entity: refs.Entity, noun: str) -> None:
    """Say which triggers on the old id the rename does not rewrite, and why."""
    left_alone = refs.triggers_left_alone(ctx.doc, entity)
    if not left_alone:
        return
    if refs.intent_id_known(ctx.doc, entity.own_id):
        why = f"an intent also carries the id '{entity.own_id}'"
    elif entity.kind == "demand" and refs.demand_declared_elsewhere(ctx.doc, entity.profile, entity.own_id):
        why = f"another profile also declares settlement demand '{entity.own_id}'"
    else:
        why = f"their profile declares a fee '{entity.own_id}' of its own"
    ctx.note(
        "rename",
        f"{op}: {why}, so {len(left_alone)} trigger(s) on that id are not read as this {noun}'s "
        "and are left as they are: " + "; ".join(r.path for r in left_alone),
        paths=[r.path for r in left_alone])


@operation(
    "rename_fee",
    group="rename",
    summary=(
        "Change a fee_id and rewrite every trigger of the same profile that named it: later "
        "fees, settlement demands, posting rules and asset transfers. While an intent carries "
        "the same id, a trigger on it is the intent's and is left as it is."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "fee_id": described(STRING, "Current fee_id"),
        "new_fee_id": described(
            STRING,
            "New fee_id; not a fee_id, settlement_demand_id or penalty_fee_id of the profile, and "
            "not an intent_id or outgoing_intent_id of any profile"),
    },
    required=("pipeline_profile_id", "fee_id", "new_fee_id"),
    codes=("E_FEE_TRIGGER_UNKNOWN", "E_NON_PAYMENT_PENALTY_ID_INVALID"),
)
def rename_fee(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(
        ctx.doc, "fee", {"pipeline_profile_id": args["pipeline_profile_id"], "fee_id": args["fee_id"]})
    new_id = args["new_fee_id"]
    _require_change("rename_fee", entity.own_id, new_id, "new_fee_id")
    _require_unused_contract_id(ctx.doc, entity.profile, "fee", new_id)
    _note_triggers_left_alone(ctx, "rename_fee", entity, "fee")
    _rewrite(ctx, entity, {**entity.key, "fee_id": new_id}, new_id)


@operation(
    "rename_demand",
    group="rename",
    summary=(
        "Change a settlement_demand_id and rewrite every trigger that named it: a later demand, "
        "a posting rule or an asset transfer, in the same profile and, while no other profile "
        "declares a demand of that id, in every other profile that declares no fee of that id. "
        "While an intent carries the same id, a trigger on it is the intent's and is left as "
        "it is."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "settlement_demand_id": described(STRING, "Current settlement_demand_id"),
        "new_settlement_demand_id": described(
            STRING,
            "New settlement_demand_id; not a fee_id, settlement_demand_id or penalty_fee_id of "
            "the profile, and not an intent_id or outgoing_intent_id of any profile"),
    },
    required=("pipeline_profile_id", "settlement_demand_id", "new_settlement_demand_id"),
    codes=("E_FEE_TRIGGER_UNKNOWN", "E_NON_PAYMENT_PENALTY_ID_INVALID", "E_POP_SETTLEMENT_INVALID"),
)
def rename_demand(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "demand", {
        "pipeline_profile_id": args["pipeline_profile_id"],
        "settlement_demand_id": args["settlement_demand_id"]})
    new_id = args["new_settlement_demand_id"]
    _require_change("rename_demand", entity.own_id, new_id, "new_settlement_demand_id")
    _require_unused_contract_id(ctx.doc, entity.profile, "settlement demand", new_id)
    _note_triggers_left_alone(ctx, "rename_demand", entity, "settlement demand")
    _rewrite(ctx, entity, {**entity.key, "settlement_demand_id": new_id}, new_id)


@operation(
    "rename_ledger",
    group="rename",
    summary=(
        "Change a ledger_ref and rewrite every posting rule and ledger map of the same profile "
        "that named it."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "ledger_ref": described(STRING, "Current ledger_ref"),
        "new_ledger_ref": described(STRING, "New ledger_ref; unused by any ledger of the profile"),
    },
    required=("pipeline_profile_id", "ledger_ref", "new_ledger_ref"),
    codes=("E_LEDGER_REF_NOT_FOUND",),
)
def rename_ledger(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "ledger", {
        "pipeline_profile_id": args["pipeline_profile_id"], "ledger_ref": args["ledger_ref"]})
    new_ref = args["new_ledger_ref"]
    _require_change("rename_ledger", entity.own_id, new_ref, "new_ledger_ref")
    if any(isinstance(row, dict) and row.get("ledger_ref") == new_ref for row in entity.container):
        raise _taken("ledger", new_ref, pipeline_profile_id=entity.key["pipeline_profile_id"])
    _rewrite(ctx, entity, {**entity.key, "ledger_ref": new_ref}, new_ref)


@operation(
    "rename_container",
    group="rename",
    summary=(
        "Change a container_ref and rewrite every asset transfer, payment policy and ledger map "
        "of the same profile that named it, and every opening row and balance_container_ref of "
        "the products bound to that profile."
    ),
    params={
        "pipeline_profile_id": _PROFILE_ID,
        "container_ref": described(STRING, "Current container_ref"),
        "new_container_ref": described(STRING, "New container_ref; unused by any container of the profile"),
    },
    required=("pipeline_profile_id", "container_ref", "new_container_ref"),
    codes=("E_CONTAINER_REF_NOT_FOUND", "E_BALANCE_CONTAINER_INVALID"),
)
def rename_container(ctx: OpContext, args: dict[str, Any]) -> None:
    entity = refs.locate(ctx.doc, "container", {
        "pipeline_profile_id": args["pipeline_profile_id"], "container_ref": args["container_ref"]})
    new_ref = args["new_container_ref"]
    _require_change("rename_container", entity.own_id, new_ref, "new_container_ref")
    if any(isinstance(row, dict) and row.get("container_ref") == new_ref for row in entity.container):
        raise _taken("container", new_ref, pipeline_profile_id=entity.key["pipeline_profile_id"])
    _rewrite(ctx, entity, {**entity.key, "container_ref": new_ref}, new_ref)
