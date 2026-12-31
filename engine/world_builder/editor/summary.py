"""Read tools over a session: world summary, one entity in full, and the
explanation of a diagnostic code (spec 97 §Design assistant, spec 101 §Tools).

The summary is what the assistant and an MCP host read instead of the whole
YAML: ids, classes, links, profiles, fees, demands, opening amounts and
diagnostics.

CONTRACT (the REST routes, the MCP server and the assistant call these):

    world_summary(session) -> dict
    get_entity(session, kind, entity_id, profile_id=None) -> dict
    explain_diagnostic(session, code) -> dict
    ENTITY_KINDS: tuple[str, ...]

`session` is an `EditorSession`; `session.doc` may be None when the text does
not parse. A lookup that finds nothing raises `EditorError(404, ...)`.

Everything here reads the authored document. Nothing validates: the
diagnostics are the ones the session already holds from the loader, and the
explanation of a code is the condition text of spec 50
(`diagnostic_help.CONDITIONS`). Paths use the form of the preview diff:
`world.vendor_agents[<vendor_id>].products[<product_id>]`.
"""

from __future__ import annotations

import copy
from typing import Any, Iterator, Optional

from engine.config import models as m
from engine.world_builder.editor import diagnostic_help
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor.errors import EditorError

#: Top-level sections `get_entity` returns as one entity (the id is ignored).
_SECTION_KINDS: tuple[str, ...] = (
    "scenario", "simulation", "money", "control_defaults", "fx", "currency_catalog",
)
#: Kinds that live inside a pipeline profile; `profile_id` narrows the lookup.
_PROFILE_SCOPED_KINDS: tuple[str, ...] = ("fee", "demand", "intent", "ledger", "container")

ENTITY_KINDS: tuple[str, ...] = _SECTION_KINDS + (
    "mal", "vendor", "product", "pop", "profile",
) + _PROFILE_SCOPED_KINDS + ("calendar", "region")

_DRIVERS = ("count_cost", "amount_percentage", "formula_ref")
_NETTING_DEFAULT = m.SettlementDemandConfig.model_fields["netting"].default


# -------------------------------------------------------------------- helpers


def _pick(source: Any, names: Any) -> dict[str, Any]:
    """The authored values of `names` (absent and null keys left out)."""
    if not isinstance(source, dict):
        return {}
    return {n: copy.deepcopy(source[n]) for n in names if source.get(n) is not None}


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _diagnostic(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        return {"code": None, "message": str(entry), "path": None}
    return {"code": entry.get("code"), "message": entry.get("message"), "path": entry.get("path")}


def _diagnostics(session: Any) -> dict[str, list[dict[str, Any]]]:
    """The session's current diagnostics: the loader's errors and warnings, and
    the references the analysis could not resolve (the loader stops at its
    first error; the analysis lists every dangling reference it sees)."""
    validation = session.validation if isinstance(session.validation, dict) else {}
    analysis = session.analysis if isinstance(session.analysis, dict) else {}
    errors = [_diagnostic(e) for e in validation.get("errors") or []]
    seen = {(e["code"], e["message"]) for e in errors}
    unresolved = [
        entry for entry in (_diagnostic(e) for e in analysis.get("unresolved_refs") or [])
        if (entry["code"], entry["message"]) not in seen
    ]
    return {
        "errors": errors,
        "warnings": [_diagnostic(w) for w in validation.get("warnings") or []],
        "unresolved_refs": unresolved,
    }


def _session_fields(session: Any) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "label": session.label,
        "revision": session.revision,
        "dirty": bool(session.dirty),
        "valid": bool(session.valid),
    }


# -------------------------------------------------------------------- summary


def _product_summary(product: dict[str, Any]) -> dict[str, Any]:
    out = _pick(product, (
        "product_id", "product_label", "product_class", "pipeline_profile_id",
        "balance_container_ref", "onboarding_friction", "transaction_friction",
    ))
    roles = d.entity_roles(product)
    if roles:
        out["roles"] = copy.deepcopy(roles)
    default_role = d.bindings(product).get("default_product_role")
    if default_role is not None:
        out["default_product_role"] = default_role
    openings = _rows(d.container_openings(product))
    if openings:
        out["container_openings"] = [
            _pick(row, ("container_ref", "opening_amount", "currency")) for row in openings]
    claims = _rows(product.get("claims"))
    if claims:
        out["claims"] = [_pick(row, ("claim_ref", "custodian_role")) for row in claims]
    out.update(_pick(product, ("settlement_claim_ref", "fee_claim_ref")))
    deposits = _rows(product.get("deposit_opening_balances"))
    if deposits:
        out["deposit_openings"] = [
            _pick(row, ("holder_id", "claim_ref", "opening_amount", "currency")) for row in deposits]
    channel = _pick(product, (
        "accepted_instrument_classes", "message_pattern", "capture_delay_days", "capture_rate"))
    if isinstance(product.get("served_needs"), list):
        channel["served_needs_count"] = len(product["served_needs"])
    if isinstance(product.get("coding_table"), dict):
        channel["coding_categories"] = list(product["coding_table"])
    if channel:
        out["channel"] = channel
    return out


def _vendor_summary(vendor: dict[str, Any]) -> dict[str, Any]:
    out = _pick(vendor, ("vendor_id", "vendor_label", "operational", "region_id"))
    out["products"] = [_product_summary(p) for p in _rows(d.products_of(vendor))]
    return out


def _pop_summary(pop: dict[str, Any]) -> dict[str, Any]:
    out = _pick(pop, (
        "pop_id", "pop_label", "pop_count", "daily_onboard", "daily_active",
        "daily_transact_amount", "refund_to_purchase_ratio", "region_id", "own_funds",
    ))
    out["spending_needs"] = [
        _pick(need, ("geography", "category", "presence", "share", "avg_ticket"))
        for need in _rows(pop.get("spending_needs"))]
    out["product_links"] = [
        _pick(link, (
            "vendor_id", "product_id", "known", "onboarded_count", "load_target_amount",
            "loads_per_month", "withdraws_per_month", "opening_balance", "daily_attrition"))
        for link in _rows(pop.get("product_links"))]
    out["channel_links"] = [
        _pick(link, ("vendor_id", "product_id", "known", "spend_share"))
        for link in _rows(pop.get("channel_links"))]
    return out


def _context_scoped(row: dict[str, Any]) -> bool:
    pattern = row.get("path_pattern")
    return isinstance(pattern, str) and m.is_holder_scoped_pattern(pattern)


def _fee_summary(sequence: dict[str, Any], fee: dict[str, Any]) -> dict[str, Any]:
    out = _pick(fee, ("fee_id",))
    out["sequence_id"] = sequence.get("sequence_id")
    out.update(_pick(fee, (
        "trigger_ids", "beneficiary_role", "payer_role", "beneficiary_product_role",
        "non_payable_statement") + _DRIVERS))
    out["has_non_payment_sequence"] = bool(fee.get("non_payment_sequence"))
    return out


def _demand_summary(sequence: dict[str, Any], demand: dict[str, Any]) -> dict[str, Any]:
    out = _pick(demand, ("settlement_demand_id",))
    out["sequence_id"] = sequence.get("sequence_id")
    out.update(_pick(demand, ("trigger_ids", "creditor_role", "debtor_role")))
    # The authored value; when the key is absent, the schema default.
    out["netting"] = demand["netting"] if "netting" in demand else _NETTING_DEFAULT
    out.update(_pick(demand, _DRIVERS))
    out["has_non_payment_sequence"] = bool(demand.get("non_payment_sequence"))
    return out


def _profile_summary(doc: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    profile_id = profile.get("pipeline_profile_id")
    return {
        "pipeline_profile_id": profile_id,
        "bound_by": [
            {"vendor_id": vendor.get("vendor_id"), "product_id": product.get("product_id")}
            for vendor, product in d.iter_products(doc)
            if profile_id is not None and product.get("pipeline_profile_id") == profile_id],
        "intents": [
            {"intent_id": intent.get("intent_id"),
             "destinations": [
                 _pick(dest, ("destination_role", "outgoing_intent_id", "routing_completion_mode"))
                 for dest in _rows(intent.get("destinations"))]}
            for intent in _rows(d.profile_list(profile, "transaction_intents"))],
        "ledgers": [
            {**_pick(row, ("ledger_ref", "path_pattern", "normal_side")),
             "context_scoped": _context_scoped(row)}
            for row in _rows(d.profile_list(profile, "ledger_construction"))],
        "containers": [
            {**_pick(row, ("container_ref", "path_pattern")),
             "context_scoped": _context_scoped(row)}
            for row in _rows(d.profile_list(profile, "value_container_construction"))],
        "posting_rule_count": len(d.profile_list(profile, "posting_rules")),
        "asset_transfer_count": len(d.profile_list(profile, "asset_transfer_rules")),
        "ledger_map_count": len(d.profile_list(profile, "ledger_value_container_map")),
        "fees": [_fee_summary(seq, fee) for seq, fee in d.iter_fees(profile)],
        "demands": [_demand_summary(seq, demand) for seq, demand in d.iter_demands(profile)],
        "payment_policies": [
            _pick(policy, (
                "applies_to_category", "source_container_ref", "source_claim",
                "auto_pay_enabled", "hold_default", "grace_ticks", "non_payable_statement"))
            for policy in _rows(d.profile_list(profile, "settlement_payment_policies"))],
    }


def _opening_amounts(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Every opening amount the document authors, as one flat list (the rows
    of the money table of spec 97 that carry an authored opening). Authored
    values only: nothing is derived or checked here."""
    out: list[dict[str, Any]] = []
    for vendor, product in d.iter_products(doc):
        owner = {"vendor_id": vendor.get("vendor_id"), "product_id": product.get("product_id")}
        for row in _rows(d.container_openings(product)):
            out.append({
                "kind": "container_opening", **owner,
                "field": "pipeline_role_bindings.value_container_balances[]",
                **_pick(row, ("container_ref", "opening_amount", "currency"))})
        for row in _rows(product.get("deposit_opening_balances")):
            out.append({
                "kind": "deposit_opening", **owner,
                "field": "deposit_opening_balances[]",
                **_pick(row, ("holder_id", "claim_ref", "opening_amount", "currency"))})
    for pop in _rows(d.pops(doc)):
        own = pop.get("own_funds")
        if isinstance(own, dict):
            out.append({
                "kind": "pop_own_funds", "pop_id": pop.get("pop_id"),
                "field": "own_funds.opening_amount",
                "per_unit_of_pop_count": True, "pop_count": pop.get("pop_count"),
                **_pick(own, ("opening_amount", "cash_share", "custodian_product", "claim_ref"))})
        for link in _rows(pop.get("product_links")):
            if link.get("opening_balance") is None:
                continue
            out.append({
                "kind": "link_opening_balance", "pop_id": pop.get("pop_id"),
                "field": "product_links[].opening_balance",
                **_pick(link, ("vendor_id", "product_id", "opening_balance"))})
    return out


def world_summary(session: Any) -> dict[str, Any]:
    """A compact structured summary of the open draft.

    Ids, classes, links, profiles, fees, demands, opening amounts and the
    current diagnostics. No analysis graph and no YAML text. When the draft
    text does not parse, `parses` is false, the entity lists are empty and the
    diagnostics say why.
    """
    doc = session.doc if isinstance(session.doc, dict) else None
    diagnostics = _diagnostics(session)
    out: dict[str, Any] = {"ok": True, **_session_fields(session), "parses": doc is not None}
    doc = doc or {}
    pipeline = d.pipeline(doc)
    mal = d.world(doc).get("mal")
    vendors = [_vendor_summary(v) for v in _rows(d.vendors(doc))]
    pops = [_pop_summary(p) for p in _rows(d.pops(doc))]
    profiles = [_profile_summary(doc, p) for p in _rows(d.profiles(doc))]
    calendars = [
        {**_pick(c, ("calendar_id", "weekend_profile", "holiday_source_policy")),
         "non_working_override_count": len(c.get("non_working_overrides") or [])}
        for c in _rows(doc.get("calendars"))]
    regions = [_pick(r, ("region_id", "calendar_id", "label")) for r in _rows(doc.get("regions"))]
    out.update({
        "config_version": doc.get("config_version"),
        "scenario": copy.deepcopy(doc["scenario"]) if isinstance(doc.get("scenario"), dict) else None,
        "money": {"default_currency": d.default_currency(doc)},
        "mal": {
            "mal_id": d.mal_id(doc),
            "mal_label": (mal.get("mal_label") if isinstance(mal, dict) else None)
            or m.MAL_DEFAULT_LABEL,
            "authored": isinstance(mal, dict),
        },
        "pipeline_schema_version": pipeline.get("pipeline_schema_version") if pipeline else None,
        "vendors": vendors,
        "pops": pops,
        "profiles": profiles,
        "calendars": calendars,
        "regions": regions,
        "opening_amounts": _opening_amounts(doc),
        "counts": {
            "vendors": len(vendors),
            "products": sum(len(v["products"]) for v in vendors),
            "pops": len(pops),
            "product_links": sum(len(p["product_links"]) for p in pops),
            "channel_links": sum(len(p["channel_links"]) for p in pops),
            "profiles": len(profiles),
            "fees": sum(len(p["fees"]) for p in profiles),
            "demands": sum(len(p["demands"]) for p in profiles),
            "calendars": len(calendars),
            "regions": len(regions),
            "errors": len(diagnostics["errors"]),
            "warnings": len(diagnostics["warnings"]),
            "unresolved_refs": len(diagnostics["unresolved_refs"]),
        },
        "diagnostics": diagnostics,
    })
    return out


# ----------------------------------------------------------------- one entity


def _not_found(kind: str, entity_id: Any, **extra: Any) -> EditorError:
    return EditorError(
        404, "entity_not_found", f"{kind} '{entity_id}' is not in the document",
        kind=kind, id=entity_id, **extra)


def _profile_scoped(profile: dict[str, Any], kind: str) -> Iterator[tuple[Any, str, dict[str, Any], dict[str, Any]]]:
    """Every `(id, path inside the profile, entity, extra result keys)` of one
    profile-scoped kind."""
    if kind == "fee":
        for seq, fee in d.iter_fees(profile):
            yield (fee.get("fee_id"),
                   f"fee_sequences[{seq.get('sequence_id')}].fees[{fee.get('fee_id')}]",
                   fee, {"sequence_id": seq.get("sequence_id")})
    elif kind == "demand":
        for seq, demand in d.iter_demands(profile):
            demand_id = demand.get("settlement_demand_id")
            yield (demand_id,
                   f"settlement_demand_sequences[{seq.get('sequence_id')}]"
                   f".settlement_demands[{demand_id}]",
                   demand, {"sequence_id": seq.get("sequence_id")})
    else:
        list_key, id_key = {
            "intent": ("transaction_intents", "intent_id"),
            "ledger": ("ledger_construction", "ledger_ref"),
            "container": ("value_container_construction", "container_ref"),
        }[kind]
        for row in _rows(d.profile_list(profile, list_key)):
            yield row.get(id_key), f"{list_key}[{row.get(id_key)}]", row, {}


def _entity(kind: str, entity_id: Any, path: str, entity: Any, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "kind": kind, "id": entity_id, "path": path,
            "entity": copy.deepcopy(entity), **extra}


def get_entity(session: Any, kind: str, entity_id: str,
               profile_id: Optional[str] = None) -> dict[str, Any]:
    """One entity of the draft, in full: the authored mapping.

    `kind` is one of `ENTITY_KINDS`. For a section kind (`scenario`,
    `simulation`, `money`, `control_defaults`, `fx`, `currency_catalog`) and
    for `mal` the id is not used. A product is addressed by `product_id`, or
    by `vendor_id/product_id` when two vendors own a product of that id. A
    fee, demand, intent, ledger or container is looked up in `profile_id`
    when given, else in every profile.
    """
    if kind not in ENTITY_KINDS:
        raise EditorError(
            400, "unknown_kind", f"'{kind}' is not an entity kind; the kinds are {list(ENTITY_KINDS)}",
            kind=kind, kinds=list(ENTITY_KINDS))
    doc = session.doc if isinstance(session.doc, dict) else None
    if doc is None:
        raise EditorError(
            409, "document_unparsed",
            "the draft text does not parse as a YAML mapping, so it has no entity to read",
            session_id=session.session_id)

    if kind in _SECTION_KINDS:
        section = doc.get(kind)
        if not isinstance(section, dict):
            raise EditorError(
                404, "entity_not_found", f"the document has no '{kind}' section",
                kind=kind, id=kind)
        return _entity(kind, kind, kind, section)

    if kind == "mal":
        # MAL exists in every world; `world.mal` only names it.
        authored = d.world(doc).get("mal")
        entity = {
            "mal_id": d.mal_id(doc),
            "mal_label": (authored.get("mal_label") if isinstance(authored, dict) else None)
            or m.MAL_DEFAULT_LABEL,
        }
        return _entity("mal", entity["mal_id"], "world.mal", entity,
                       authored=isinstance(authored, dict))

    if kind == "vendor":
        vendor = d.find_vendor(doc, entity_id)
        if vendor is None:
            raise _not_found("vendor", entity_id)
        return _entity("vendor", entity_id, f"world.vendor_agents[{entity_id}]", vendor)

    if kind == "product":
        matches = [(v, p) for v, p in d.iter_products(doc) if p.get("product_id") == entity_id]
        if not matches and isinstance(entity_id, str) and "/" in entity_id:
            vendor_id, _, product_id = entity_id.partition("/")
            matches = [(v, p) for v, p in d.iter_products(doc)
                       if v.get("vendor_id") == vendor_id and p.get("product_id") == product_id]
        if not matches:
            raise _not_found("product", entity_id)
        if len(matches) > 1:
            candidates = [{"vendor_id": v.get("vendor_id"), "product_id": p.get("product_id")}
                          for v, p in matches]
            raise EditorError(
                409, "ambiguous_entity",
                f"product '{entity_id}' is owned by more than one vendor; address it as "
                "vendor_id/product_id",
                kind="product", id=entity_id, candidates=candidates)
        vendor, product = matches[0]
        vendor_id = vendor.get("vendor_id")
        product_id = product.get("product_id")
        return _entity(
            "product", product_id,
            f"world.vendor_agents[{vendor_id}].products[{product_id}]", product,
            vendor_id=vendor_id)

    if kind == "pop":
        pop = d.find_pop(doc, entity_id)
        if pop is None:
            raise _not_found("pop", entity_id)
        return _entity("pop", entity_id, f"world.pops[{entity_id}]", pop)

    if kind == "profile":
        profile = d.find_profile(doc, entity_id)
        if profile is None:
            raise _not_found("profile", entity_id)
        return _entity("profile", entity_id, f"pipeline.pipeline_profiles[{entity_id}]", profile,
                       pipeline_profile_id=entity_id)

    if kind in _PROFILE_SCOPED_KINDS:
        if profile_id is not None:
            profile = d.find_profile(doc, profile_id)
            if profile is None:
                raise _not_found("profile", profile_id, wanted_kind=kind, wanted_id=entity_id)
            searched = [profile]
        else:
            searched = _rows(d.profiles(doc))
        found = [
            (profile.get("pipeline_profile_id"), path, entity, extra)
            for profile in searched
            for found_id, path, entity, extra in _profile_scoped(profile, kind)
            if found_id == entity_id
        ]
        if not found:
            extra = {"pipeline_profile_id": profile_id} if profile_id is not None else {}
            raise _not_found(kind, entity_id, **extra)
        if len(found) > 1:
            candidates = [{"pipeline_profile_id": pid, "path": f"pipeline.pipeline_profiles[{pid}].{path}"}
                          for pid, path, _, _ in found]
            raise EditorError(
                409, "ambiguous_entity",
                f"{kind} '{entity_id}' is in more than one place "
                f"({[c['pipeline_profile_id'] for c in candidates]}); give profile_id",
                kind=kind, id=entity_id, candidates=candidates)
        owner_id, path, entity, extra = found[0]
        return _entity(kind, entity_id, f"pipeline.pipeline_profiles[{owner_id}].{path}", entity,
                       pipeline_profile_id=owner_id, **extra)

    # calendar | region
    list_key, id_key = {"calendar": ("calendars", "calendar_id"),
                        "region": ("regions", "region_id")}[kind]
    row = next((r for r in _rows(doc.get(list_key)) if r.get(id_key) == entity_id), None)
    if row is None:
        raise _not_found(kind, entity_id)
    return _entity(kind, entity_id, f"{list_key}[{entity_id}]", row)


# ----------------------------------------------------------- explain one code


def explain_diagnostic(session: Any, code: str) -> dict[str, Any]:
    """What a validation code means, where the open draft has it, and which
    catalog operations are written to satisfy it.

    This explains; it never validates. `condition` is the text of spec 50,
    `occurrences` are diagnostics the session already holds from the loader
    (and the analysis), and `known` is false for a code the table does not
    have.
    """
    code = str(code or "").strip()
    text = diagnostic_help.condition(code)
    diagnostics = _diagnostics(session)
    validation = session.validation if isinstance(session.validation, dict) else {}
    analysis = session.analysis if isinstance(session.analysis, dict) else {}
    occurrences: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for severity, entries in (
        ("error", validation.get("errors") or []),
        ("warning", validation.get("warnings") or []),
        ("error", analysis.get("unresolved_refs") or []),
    ):
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("code") != code:
                continue
            key = (entry.get("code"), entry.get("message"), entry.get("path"))
            if key in seen:
                continue
            seen.add(key)
            occurrences.append({
                "code": code, "severity": entry.get("severity") or severity,
                "message": entry.get("message"), "path": entry.get("path"),
                "node_id": entry.get("node_id"),
            })
    return {
        "ok": True,
        "session_id": session.session_id,
        "code": code,
        "severity": diagnostic_help.severity(code),
        "known": text is not None,
        "condition": text,
        "occurrences": occurrences,
        "operations": [spec.name for spec in registry.all_specs() if code in spec.codes],
        "valid": bool(session.valid),
        "error_count": len(diagnostics["errors"]),
    }
