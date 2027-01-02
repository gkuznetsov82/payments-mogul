"""Calendars, regions, vendors and products (spec 97 §Calendars and regions,
§Vendors and products).

Calendars and regions: `create_calendar`, `update_calendar`, `create_region`,
`update_region`, `set_vendor_region`, `set_pop_region`.

Vendors and products: `create_vendor`, `update_vendor`, `clone_vendor`,
`create_product`, `update_product`, `clone_product`, `bind_pipeline_profile`,
`set_role_binding`, `clear_role_binding`, `set_default_product_role`,
`set_container_opening`, `clear_container_opening`, `set_product_claim`,
`clear_product_claim`, `set_settlement_claim_ref`, `set_fee_claim_ref`,
`set_deposit_opening`, `clear_deposit_opening`.

The deletes of a calendar, a region, a vendor and a product, and every rename,
live in `delete_ops` and `rename_ops`.

What is refused here, and when:

- At once: an addressed entity that is not in the document, a new id that is
  taken, a reserved role name, a selector that is not one selector, a key the
  class table forbids on that class.
- After the whole batch (`ctx.defer`), so that another operation of the same
  batch may supply it in any order: a referenced region, calendar or profile
  that does not exist; a field the class table of spec 97 requires; the
  `claims[]` entry a settlement or fee claim ref names; the bound role a claim
  names; the holder that declares an opening claim row; the profile container
  an opening row names.

Everything else is written as given and the loader reports it: a draft may be
invalid. No rule here looks for a party, a product or a container by a known
name; the only names used are contract tokens of chapter 40.
"""

from __future__ import annotations

import copy
from typing import Any, Optional

from engine.config.models import (
    CHANNEL_MESSAGE_PATTERNS,
    CONTEXT_REF_PREFIX,
    CORRESPONDENT_ROLE,
    CUSTODIAN_PRODUCT_CLASS,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    DEFAULT_POP_CLAIM_REF,
    FUNDING_RAIL_ROLE,
    INSTRUMENT_PRODUCT_CLASSES,
    NEED_GEOGRAPHIES,
    NEED_PRESENCES,
    SINK_PRODUCT_CLASSES,
    is_holder_scoped_pattern,
)
from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    BOOLEAN, CUSTODIAN_ROLE_WHERE, GIVEN, INTEGER, NUMBER, STRING, OpContext, array_of, check_arguments,
    choice, described,
    enum, get_spec, mapping_of, new_id, operation, option, ref, required_when, role_selector, text,
    when,
)

# Product classes (spec 31 §Product classes): contract tokens of chapter 40.
_GENERIC_CLASS = "GenericProduct"
_SINK_CLASS = "SinkProduct"
_CHANNEL_CLASS = "SinkChannelProduct"
_PRODUCT_CLASSES = INSTRUMENT_PRODUCT_CLASSES + SINK_PRODUCT_CLASSES + (CUSTODIAN_PRODUCT_CLASS,)
# Spec 97 class table: the classes that need a pipeline binding when the
# document has a pipeline section. A custodian needs one in every world.
_PROFILE_WHEN_PIPELINE = (_GENERIC_CLASS, _SINK_CLASS)
# Channel product config (spec 40): required on a channel, forbidden elsewhere.
_CHANNEL_ONLY_KEYS = (
    "accepted_instrument_classes", "message_pattern", "capture_delay_days", "capture_rate",
    "served_needs", "coding_table",
)
_CHANNEL_KEY_CODES = {
    "accepted_instrument_classes": "E_CHANNEL_ACCEPTANCE_INVALID",
    "message_pattern": "E_CHANNEL_MESSAGE_PATTERN_INVALID",
    "capture_delay_days": "E_CHANNEL_CAPTURE_PARAM_INVALID",
    "capture_rate": "E_CHANNEL_CAPTURE_PARAM_INVALID",
    "served_needs": "E_CHANNEL_NEEDS_INVALID",
    "coding_table": "E_CHANNEL_NEEDS_INVALID",
}
_WEEKEND_PROFILES = ("sat_sun", "fri_sat")
_HOLIDAY_SOURCE_POLICIES = ("local_only", "nager_only", "local_override_then_nager")


# ============================================================ calendars, regions


def _calendars(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    rows = d.section(doc, "calendars", create=create, kind=list)
    return rows if isinstance(rows, list) else []


def _regions(doc: dict[str, Any], *, create: bool = False) -> list[dict[str, Any]]:
    rows = d.section(doc, "regions", create=create, kind=list)
    return rows if isinstance(rows, list) else []


def _find_calendar(doc: dict[str, Any], calendar_id: str) -> Optional[dict[str, Any]]:
    return next((c for c in _calendars(doc)
                 if isinstance(c, dict) and c.get("calendar_id") == calendar_id), None)


def _find_region(doc: dict[str, Any], region_id: str) -> Optional[dict[str, Any]]:
    return next((r for r in _regions(doc)
                 if isinstance(r, dict) and r.get("region_id") == region_id), None)


def _is_row_of(rows: list[Any], row: dict[str, Any]) -> bool:
    return any(r is row for r in rows)


def _clear_fields(target: dict[str, Any], args: dict[str, Any], op: str) -> list[str]:
    """Remove the keys named by the `clear` argument. A key that the same call
    also sets is a contradiction."""
    names = list(args.get("clear") or [])
    both = sorted(n for n in names if args.get(n) is not None)
    if both:
        raise OperationError(
            "invalid_argument", f"{op}: {both} cannot be set and cleared in one call",
            details={"argument": "clear", "fields": both})
    for name in names:
        target.pop(name, None)
    return names


def _defer_calendar_check(ctx: OpContext, region: dict[str, Any]) -> None:
    """After the batch, the calendar the region names exists (`E_CALENDAR_NOT_FOUND`)."""

    def check(doc: dict[str, Any]) -> None:
        calendar_id = region.get("calendar_id")
        if calendar_id is None or not _is_row_of(_regions(doc), region):
            return
        if _find_calendar(doc, calendar_id) is None:
            raise d.not_found("calendar", calendar_id, region_id=region.get("region_id"),
                              companion="create_calendar", codes=["E_CALENDAR_NOT_FOUND"])

    ctx.defer(check)


def _defer_region_check(ctx: OpContext, entity: dict[str, Any], kind: str) -> None:
    """After the batch, the region a vendor or a Pop names exists (`E_REGION_NOT_FOUND`)."""

    def check(doc: dict[str, Any]) -> None:
        region_id = entity.get("region_id")
        rows = d.vendors(doc) if kind == "vendor" else d.pops(doc)
        if region_id is None or not _is_row_of(rows, entity):
            return
        if _find_region(doc, region_id) is None:
            raise d.not_found("region", region_id, companion="create_region",
                              codes=["E_REGION_NOT_FOUND"],
                              **{f"{kind}_id": entity.get(f"{kind}_id")})

    ctx.defer(check)


_HOLIDAY_SOURCES = {
    "type": "object",
    "properties": {
        "local_file": {
            "type": "object",
            "description": "Holidays read from a local file",
            "properties": {
                "enabled": described(BOOLEAN, "Whether the source is read"),
                "path": described(STRING, "Path of the holiday file"),
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "nager_date": {
            "type": "object",
            "description": "Holidays read from the Nager.Date service",
            "properties": {
                "enabled": described(BOOLEAN, "Whether the source is read"),
                "base_url": described(STRING, "Base URL of the service"),
                "country_code": described(STRING, "ISO 3166-1 alpha-2"),
                "types": array_of(described(STRING, "A holiday type of the service"), "Holiday types to read"),
            },
            "additionalProperties": False,
        },
    },
    "additionalProperties": False,
}
_CALENDAR_FIELDS = ("weekend_profile", "holiday_source_policy", "non_working_overrides", "holiday_sources")
_CALENDAR_PARAMS = {
    "weekend_profile": enum(_WEEKEND_PROFILES, "calendars[].weekend_profile (loader default sat_sun)"),
    "holiday_source_policy": enum(
        _HOLIDAY_SOURCE_POLICIES, "calendars[].holiday_source_policy (loader default local_only)"),
    "non_working_overrides": array_of(
        {"type": "string", "format": "date", "description": "A YYYY-MM-DD date that is not a working day"},
        "calendars[].non_working_overrides: YYYY-MM-DD dates (replaces the whole list)"),
    "holiday_sources": described(
        _HOLIDAY_SOURCES, "calendars[].holiday_sources: local_file and/or nager_date (replaces the object)"),
}
_CALENDAR_CODES = (
    "E_CALENDAR_DUPLICATE", "E_WEEKEND_PROFILE_INVALID", "E_HOLIDAY_POLICY_INVALID",
    "E_NON_WORKING_DATE_INVALID", "E_COUNTRY_CODE_INVALID",
)


@operation(
    "create_calendar",
    group="calendars_regions",
    summary=(
        "Add a calendar: calendar_id, weekend profile, holiday source policy and sources, "
        "non-working overrides. Calendar runtime is deferred; the loader validates the fields."
    ),
    params={
        "calendar_id": new_id("calendar", "calendars[].calendar_id; must be unused"),
        **_CALENDAR_PARAMS,
    },
    required=("calendar_id",),
    codes=_CALENDAR_CODES,
)
def create_calendar(ctx: OpContext, args: dict[str, Any]) -> None:
    calendar_id = args["calendar_id"]
    d.require_id(calendar_id, "create_calendar: calendar_id")
    if _find_calendar(ctx.doc, calendar_id) is not None:
        raise d.in_use("calendar", calendar_id)
    calendar: dict[str, Any] = {"calendar_id": calendar_id}
    d.set_fields(calendar, args, _CALENDAR_FIELDS)
    _calendars(ctx.doc, create=True).append(calendar)


@operation(
    "update_calendar",
    group="calendars_regions",
    summary="Change a calendar's weekend profile, holiday source policy and sources, or non-working overrides.",
    params={
        "calendar_id": ref("calendar", "The calendar to change"),
        **_CALENDAR_PARAMS,
        "clear": array_of(
            enum(_CALENDAR_FIELDS), "Fields to remove from the calendar (the loader default then applies)"),
    },
    required=("calendar_id",),
    codes=_CALENDAR_CODES,
)
def update_calendar(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, _CALENDAR_FIELDS + ("clear",), "update_calendar")
    calendar = _find_calendar(ctx.doc, args["calendar_id"])
    if calendar is None:
        raise d.not_found("calendar", args["calendar_id"])
    _clear_fields(calendar, args, "update_calendar")
    d.set_fields(calendar, args, _CALENDAR_FIELDS)


@operation(
    "create_region",
    group="calendars_regions",
    summary="Add a region: region_id, the calendar it uses, and a label.",
    params={
        "region_id": new_id("region", "regions[].region_id; must be unused"),
        "calendar_id": ref("calendar", "regions[].calendar_id; a calendar of the document"),
        "label": described(STRING, "regions[].label"),
    },
    required=("region_id", "calendar_id"),
    companions=("create_calendar: the calendar the region names must exist after the batch",),
    codes=("E_REGION_DUPLICATE", "E_CALENDAR_NOT_FOUND"),
)
def create_region(ctx: OpContext, args: dict[str, Any]) -> None:
    region_id = args["region_id"]
    d.require_id(region_id, "create_region: region_id")
    if _find_region(ctx.doc, region_id) is not None:
        raise d.in_use("region", region_id)
    region: dict[str, Any] = {"region_id": region_id}
    d.set_fields(region, args, ("calendar_id", "label"))
    _regions(ctx.doc, create=True).append(region)
    _defer_calendar_check(ctx, region)


@operation(
    "update_region",
    group="calendars_regions",
    summary="Change a region's calendar or label.",
    params={
        "region_id": ref("region", "The region to change"),
        "calendar_id": ref("calendar", "regions[].calendar_id; a calendar of the document"),
        "label": described(STRING, "regions[].label"),
        "clear": array_of(enum(("label",)), "Fields to remove from the region"),
    },
    required=("region_id",),
    companions=("create_calendar: the calendar the region names must exist after the batch",),
    codes=("E_CALENDAR_NOT_FOUND",),
)
def update_region(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, ("calendar_id", "label", "clear"), "update_region")
    region = _find_region(ctx.doc, args["region_id"])
    if region is None:
        raise d.not_found("region", args["region_id"])
    _clear_fields(region, args, "update_region")
    d.set_fields(region, args, ("calendar_id", "label"))
    _defer_calendar_check(ctx, region)


_SET_OR_CLEAR_REGION = choice(option("set", "region_id"), option("remove", "clear"), required=True)


def _set_region(ctx: OpContext, entity: dict[str, Any], kind: str, args: dict[str, Any], op: str) -> None:
    region_id, clear = args.get("region_id"), bool(args.get("clear"))
    if region_id is None and not clear:
        raise OperationError(
            "nothing_to_change", f"{op}: give region_id, or clear: true to remove it",
            details={"accepted": ["region_id", "clear"]})
    if region_id is not None and clear:
        raise OperationError(
            "invalid_argument", f"{op}: region_id cannot be set and cleared in one call",
            details={"argument": "clear"})
    if clear:
        if "region_id" not in entity:
            raise OperationError(
                "nothing_to_change", f"{op}: the {kind} has no region_id", details={"field": "region_id"})
        del entity["region_id"]
        return
    entity["region_id"] = region_id
    _defer_region_check(ctx, entity, kind)


@operation(
    "set_vendor_region",
    group="calendars_regions",
    summary="Set or remove region_id on a vendor.",
    params={
        "vendor_id": ref("vendor", "The vendor"),
        "region_id": ref("region", "world.vendor_agents[].region_id; a region of the document"),
        "clear": described(BOOLEAN, "true removes region_id from the vendor"),
    },
    required=("vendor_id",),
    choices=(_SET_OR_CLEAR_REGION,),
    companions=("create_region: the region must exist after the batch",),
    codes=("E_REGION_NOT_FOUND",),
)
def set_vendor_region(ctx: OpContext, args: dict[str, Any]) -> None:
    vendor = d.require_vendor(ctx.doc, args["vendor_id"])
    _set_region(ctx, vendor, "vendor", args, "set_vendor_region")


@operation(
    "set_pop_region",
    group="calendars_regions",
    summary="Set or remove region_id on a Pop.",
    params={
        "pop_id": ref("pop", "The Pop"),
        "region_id": ref("region", "world.pops[].region_id; a region of the document"),
        "clear": described(BOOLEAN, "true removes region_id from the Pop"),
    },
    required=("pop_id",),
    choices=(_SET_OR_CLEAR_REGION,),
    companions=("create_region: the region must exist after the batch",),
    codes=("E_REGION_NOT_FOUND",),
)
def set_pop_region(ctx: OpContext, args: dict[str, Any]) -> None:
    pop = d.require_pop(ctx.doc, args["pop_id"])
    _set_region(ctx, pop, "pop", args, "set_pop_region")


# ================================================================ product lookups


def _owner_of(doc: dict[str, Any], product: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The vendor that holds this very product object, or None when the batch
    has since removed the product."""
    return next((v for v, p in d.iter_products(doc) if p is product), None)


def _product_path(vendor: Optional[dict[str, Any]], product: dict[str, Any]) -> str:
    vendor_id = vendor.get("vendor_id") if vendor is not None else "?"
    return f"world.vendor_agents[{vendor_id}].products[{product.get('product_id')}]"


def _profile_of(doc: dict[str, Any], product: dict[str, Any]) -> Optional[dict[str, Any]]:
    profile_id = product.get("pipeline_profile_id")
    return d.find_profile(doc, profile_id) if profile_id else None


def _containers(profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in d.profile_list(profile, "value_container_construction") if isinstance(c, dict)]


def _container_pattern(profile: dict[str, Any], container_ref: Any) -> Optional[str]:
    return next((str(c.get("path_pattern") or "") for c in _containers(profile)
                 if c.get("container_ref") == container_ref), None)


def _holder_scoped_refs(profile: dict[str, Any]) -> list[Any]:
    """Context-scoped containers of a profile: the path has `{ctx.holder}`."""
    return [c.get("container_ref") for c in _containers(profile)
            if is_holder_scoped_pattern(str(c.get("path_pattern") or ""))]


def _policies(profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [p for p in d.profile_list(profile, "settlement_payment_policies") if isinstance(p, dict)]


def _cash_container_ref(profile: dict[str, Any]) -> Any:
    """The cash container of a custodian profile, as chapter 40 defines it: the
    container its payment policies are sourced from (the `settlement_demand`
    policy first), else its first container that is not context-scoped. The
    custodian names its own containers, so no name is looked for."""
    for policy in sorted(_policies(profile),
                         key=lambda p: p.get("applies_to_category") != "settlement_demand"):
        if policy.get("source_container_ref") is not None:
            return policy["source_container_ref"]
    scoped = _holder_scoped_refs(profile)
    return next((c.get("container_ref") for c in _containers(profile)
                 if c.get("container_ref") not in scoped), None)


def _claims(product: dict[str, Any]) -> list[dict[str, Any]]:
    return d.rows(product, "claims")


def _has_claim(product: dict[str, Any], custodian_role: Any, claim_ref: Any) -> bool:
    return any(c.get("custodian_role") == custodian_role and c.get("claim_ref") == claim_ref
               for c in _claims(product))


def _deposit_rows(product: dict[str, Any]) -> list[dict[str, Any]]:
    return d.rows(product, "deposit_opening_balances")


def _find_deposit_row(product: dict[str, Any], holder_id: Any, claim_ref: Any) -> Optional[dict[str, Any]]:
    return next((r for r in _deposit_rows(product)
                 if r.get("holder_id") == holder_id and r.get("claim_ref") == claim_ref), None)


def _find_container_opening(product: dict[str, Any], container_ref: Any) -> Optional[dict[str, Any]]:
    return next((r for r in d.container_openings(product)
                 if isinstance(r, dict) and r.get("container_ref") == container_ref), None)


def _declared_at(doc: dict[str, Any], custodian: dict[str, Any]) -> list[tuple[Any, Any]]:
    """Every `(holder_id, claim_ref)` a holder declares at this custodian
    product: a product through `claims[]` and the role it binds to the
    custodian, a Pop through `own_funds.custodian_product` (spec 40 §Money
    storage). A list, compared by equality: an id or a reference of a draft
    may be a value that cannot be a member of a set."""
    owner = _owner_of(doc, custodian)
    declared: list[tuple[Any, Any]] = []
    for _, product in d.iter_products(doc):
        for claim in _claims(product):
            target = d.resolve_role_product(doc, product, claim.get("custodian_role"))
            if target is not None and target[1] is custodian:
                declared.append((product.get("product_id"), claim.get("claim_ref")))
    for pop in d.pops(doc):
        ref = d.mapping(d.mapping(pop, "own_funds"), "custodian_product")
        if (ref and owner is not None
                and ref.get("vendor_id") == owner.get("vendor_id")
                and ref.get("product_id") == custodian.get("product_id")):
            declared.append((pop.get("pop_id"), pop["own_funds"].get("claim_ref", DEFAULT_POP_CLAIM_REF)))
    return declared


# =================================================================== class rules


def _class_gaps(doc: dict[str, Any], product: dict[str, Any]) -> list[dict[str, str]]:
    """What the class table of spec 97 requires on this product and the
    document does not hold. Each gap names the field, the validation code the
    loader would report, and why the field is required."""
    gaps: list[dict[str, str]] = []

    def gap(field: str, code: str, why: str) -> None:
        gaps.append({"field": field, "code": code, "why": why})

    product_class = product.get("product_class")
    profile_id = product.get("pipeline_profile_id")
    roles = d.entity_roles(product)

    if product_class == _CHANNEL_CLASS:
        why = f"required on a {_CHANNEL_CLASS}"
        if not product.get("accepted_instrument_classes"):
            gap("accepted_instrument_classes", "E_CHANNEL_ACCEPTANCE_INVALID", why)
        if product.get("message_pattern") is None:
            gap("message_pattern", "E_CHANNEL_MESSAGE_PATTERN_INVALID", why)
        if product.get("served_needs") is None:
            gap("served_needs", "E_CHANNEL_NEEDS_INVALID", why + " (a list; empty serves no need)")
        table = product.get("coding_table")
        if not isinstance(table, dict) or not table:
            gap("coding_table", "E_CHANNEL_NEEDS_INVALID", why + ", with a 'default' entry")
        elif "default" not in table:
            gap("coding_table.default", "E_CHANNEL_NEEDS_INVALID",
                "a coding_table needs a 'default' entry")
        if product.get("message_pattern") == "dual_message" and product.get("capture_delay_days") is None:
            gap("capture_delay_days", "E_CHANNEL_CAPTURE_PARAM_INVALID",
                "required on a dual_message channel")

    if product_class in _PROFILE_WHEN_PIPELINE and d.pipeline(doc) is not None and not profile_id:
        gap("pipeline_profile_id", "E_PIPELINE_PROFILE_NOT_FOUND",
            f"a {product_class} binds a pipeline profile when the document has a pipeline section")

    if product_class == CUSTODIAN_PRODUCT_CLASS:
        if not profile_id:
            gap("pipeline_profile_id", "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID",
                f"a {CUSTODIAN_PRODUCT_CLASS} binds a pipeline profile")
        else:
            profile = d.find_profile(doc, profile_id)
            if profile is not None:
                scoped = _holder_scoped_refs(profile)
                if len(scoped) != 1:
                    gap("pipeline_profile.value_container_construction[deposit container]",
                        "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID",
                        f"the profile of a {CUSTODIAN_PRODUCT_CLASS} declares exactly one context-scoped "
                        f"deposit container (path with {{ctx.holder}}); profile '{profile_id}' "
                        f"declares {len(scoped)}")
                if _cash_container_ref(profile) is None:
                    gap("pipeline_profile.value_container_construction[cash container]",
                        "E_CUSTODIAN_CASH_MISSING",
                        f"the profile of a {CUSTODIAN_PRODUCT_CLASS} declares a cash container "
                        f"(path without {{ctx.holder}}); profile '{profile_id}' declares none")

    if product_class in INSTRUMENT_PRODUCT_CLASSES and product.get("balance_container_ref") is not None:
        why = "required on an instrument that names a balance_container_ref"
        for role, code in ((FUNDING_RAIL_ROLE, "E_FUNDING_RAIL_UNBOUND"),
                           (CORRESPONDENT_ROLE, "E_CORRESPONDENT_UNBOUND")):
            selector = roles.get(role)
            if not isinstance(selector, dict) or not selector.get("product_id"):
                gap(f"pipeline_role_bindings.entity_roles.{role}", code,
                    f"role '{role}' bound to a product is {why}")
        if not _claims(product):
            gap("claims", "E_CLAIM_REF_INVALID", why + " (ADR-0008)")
        for key in ("settlement_claim_ref", "fee_claim_ref"):
            if product.get(key) is None:
                gap(key, "E_CREDITOR_RECEIPT_MISSING", why + " (ADR-0008)")
    return gaps


def _missing_required(op: str, vendor: Optional[dict[str, Any]], product: dict[str, Any],
                      gaps: list[dict[str, str]]) -> OperationError:
    fields = [g["field"] for g in gaps]
    companion = None
    if any(f.startswith("pipeline_profile.") for f in fields):
        companion = "add_container"
    elif "pipeline_profile_id" in fields:
        companion = "create_profile"
    details: dict[str, Any] = {
        "missing": fields,
        "rules": gaps,
        "codes": sorted({g["code"] for g in gaps}),
        "product_id": product.get("product_id"),
        "vendor_id": vendor.get("vendor_id") if vendor is not None else None,
        "product_class": product.get("product_class"),
    }
    if companion is not None:
        details["companion"] = companion
    return OperationError(
        "missing_required_field",
        f"{op}: product '{product.get('product_id')}' ({product.get('product_class')}) is missing "
        + "; ".join(f"{g['field']} ({g['why']})" for g in gaps),
        details=details)


def _forbidden(op: str, product_class: Any, keys: list[str]) -> OperationError:
    codes = sorted({_CHANNEL_KEY_CODES.get(k, "E_DEPOSIT_OPENING_INVALID") for k in keys})
    only = {k: (CUSTODIAN_PRODUCT_CLASS if k == "deposit_opening_balances" else _CHANNEL_CLASS)
            for k in keys}
    return OperationError(
        "not_allowed",
        f"{op}: " + "; ".join(f"{k} is allowed on a {only[k]} only" for k in keys)
        + f" (this product is a {product_class})",
        details={"fields": keys, "product_class": product_class, "codes": codes})


def _forbidden_keys(product_class: Any, present: Any) -> list[str]:
    """The keys among `present` that the class table forbids on this class."""
    keys: list[str] = []
    if product_class != _CHANNEL_CLASS:
        keys += [k for k in _CHANNEL_ONLY_KEYS if k in present]
    if product_class != CUSTODIAN_PRODUCT_CLASS and "deposit_opening_balances" in present:
        keys.append("deposit_opening_balances")
    return keys


def _defer_class_rules(ctx: OpContext, product: dict[str, Any], op: str,
                       known_gaps: Optional[list[dict[str, str]]] = None) -> None:
    """After the batch, the product holds what its class requires. For an
    edit of an existing product, `known_gaps` are the gaps it already had: an
    update is refused only for a gap it opens, so an invalid draft can still
    be repaired one field at a time."""
    known = {g["field"] for g in (known_gaps or [])}

    def check(doc: dict[str, Any]) -> None:
        vendor = _owner_of(doc, product)
        if vendor is None:
            return
        gaps = [g for g in _class_gaps(doc, product) if g["field"] not in known]
        if gaps:
            raise _missing_required(op, vendor, product, gaps)

    ctx.defer(check)


def _defer_profile_check(ctx: OpContext, product: dict[str, Any]) -> None:
    """After the batch, the profile the product binds exists (spec 97: a
    product either takes an existing `pipeline_profile_id` or is refused
    until the profile exists)."""

    def check(doc: dict[str, Any]) -> None:
        profile_id = product.get("pipeline_profile_id")
        if not profile_id or _owner_of(doc, product) is None:
            return
        if d.find_profile(doc, profile_id) is None:
            raise d.not_found(
                "pipeline profile", profile_id, product_id=product.get("product_id"),
                companion="create_profile" if d.pipeline(doc) is not None else "create_pipeline",
                codes=["E_PIPELINE_PROFILE_NOT_FOUND"])

    ctx.defer(check)


def _defer_claim_role_check(ctx: OpContext, product: dict[str, Any], custodian_role: Any,
                            claim_ref: Any, op: str) -> None:
    """After the batch, the role a claim names is bound on the product. What
    the role resolves to stays the loader's check (`E_CLAIM_CUSTODIAN_INVALID`)."""

    def check(doc: dict[str, Any]) -> None:
        if _owner_of(doc, product) is None or not _has_claim(product, custodian_role, claim_ref):
            return
        if custodian_role not in d.entity_roles(product):
            raise OperationError(
                "missing_companion",
                f"{op}: claim '{claim_ref}' of product '{product.get('product_id')}' names "
                f"custodian_role '{custodian_role}', which the product does not bind; bind it to a "
                f"{CUSTODIAN_PRODUCT_CLASS} with set_role_binding",
                details={"companion": "set_role_binding", "role": custodian_role,
                         "product_id": product.get("product_id"),
                         "codes": ["E_CLAIM_CUSTODIAN_INVALID"]})

    ctx.defer(check)


def _defer_claim_ref_check(ctx: OpContext, product: dict[str, Any], key: str, op: str) -> None:
    """After the batch, `settlement_claim_ref` / `fee_claim_ref` matches an
    entry of the product's `claims[]` (ADR-0008 decision 76)."""

    def check(doc: dict[str, Any]) -> None:
        value = product.get(key)
        if _owner_of(doc, product) is None or not isinstance(value, dict):
            return
        if not _has_claim(product, value.get("custodian_role"), value.get("claim_ref")):
            raise OperationError(
                "missing_companion",
                f"{op}: {key} of product '{product.get('product_id')}' names claim "
                f"'{value.get('claim_ref')}' at '{value.get('custodian_role')}', and the product's "
                "claims[] has no such entry; add it with set_product_claim",
                details={"companion": "set_product_claim", "field": key,
                         "custodian_role": value.get("custodian_role"),
                         "claim_ref": value.get("claim_ref"),
                         "product_id": product.get("product_id"),
                         "codes": ["E_CLAIM_REF_INVALID"]})

    ctx.defer(check)


def _defer_role_target_note(ctx: OpContext, product: dict[str, Any], role: str, op: str) -> None:
    """A selector may name a party that is not in the document; the loader
    judges that where a rule needs the party. The preview says so."""
    kit = ctx.in_kit

    def check(doc: dict[str, Any]) -> None:
        selector = d.entity_roles(product).get(role)
        if _owner_of(doc, product) is None or not isinstance(selector, dict):
            return
        missing: list[str] = []
        agent_id, product_id = selector.get("agent_id"), selector.get("product_id")
        if agent_id and d.find_vendor(doc, agent_id) is None:
            missing.append(f"vendor '{agent_id}'")
        if product_id and d.find_product(doc, product_id, agent_id or None) is None:
            missing.append(f"product '{product_id}'" + (f" of vendor '{agent_id}'" if agent_id else ""))
        if missing:
            ctx.note(
                "role_target_missing",
                f"role '{role}' of product '{product.get('product_id')}' names "
                + " and ".join(missing) + ", not in the document",
                operation=op, from_kit=kit, product_id=product.get("product_id"), role=role)

    ctx.defer(check)


# =================================================================== money facts


def _amount(row: dict[str, Any]) -> dict[str, Any]:
    return {"amount": row.get("opening_amount"), "currency": row.get("currency")}


def _container_fact(ctx: OpContext, doc: dict[str, Any], product: dict[str, Any],
                    row: dict[str, Any], op: str, kit: Optional[str], named: Any = None) -> None:
    """Name one `value_container_balances[]` amount (spec 97 §Money facts:
    issuer customer-funds cash, custodian cash, path-sink or rail vault).
    `named` is what the caller of `ctx.apply` said about the amount: a kit
    that knows which row of the table the opening is says so, and its keys
    replace the ones found here. The row is named once per batch, whatever
    the number of operations that wrote it (`OpContext.opening_fact`)."""
    vendor = _owner_of(doc, product) or {}
    product_id, vendor_id = product.get("product_id"), vendor.get("vendor_id")
    product_class = product.get("product_class")
    container_ref = row.get("container_ref")
    profile = _profile_of(doc, product)
    profile_id = product.get("pipeline_profile_id")
    field = (f"profile '{profile_id}' container '{container_ref}'; product '{product_id}' "
             f"pipeline_role_bindings.value_container_balances[container_ref={container_ref}].opening_amount")
    holder = f"product '{product_id}' of vendor '{vendor_id}'"
    opening = _amount(row)

    if product_class in INSTRUMENT_PRODUCT_CLASSES and container_ref == CUSTOMER_FUNDS_CASH_CONTAINER_REF:
        links_total = sum(
            d.money_amount(link.get("opening_balance"))
            for pop in d.pops(doc)
            for link in d.rows(pop, "product_links")
            if link.get("vendor_id") == vendor_id and link.get("product_id") == product_id)
        opening["at_least"] = links_total
        ctx.opening_fact(
            row, "container", named,
            amount="Issuer customer-funds cash", profile_and_field=field, holder=holder,
            opening_amount=opening,
            payment_source=f"that cash container ('{container_ref}' of product '{product_id}')",
            runtime_resolution=(
                "backs customer-funds claims: it must be at least the sum of "
                f"product_links[].opening_balance on links to this instrument ({d.amount_text(links_total)} "
                "after this batch), else E_OPENING_CASH_SHORT; settled loads add to it"),
            operation=op, from_kit=kit, product_id=product_id, vendor_id=vendor_id,
            container_ref=container_ref)
        return

    if (product_class == CUSTODIAN_PRODUCT_CLASS and profile is not None
            and container_ref == _cash_container_ref(profile)):
        rows_total = sum(d.money_amount(r.get("opening_amount")) for r in _deposit_rows(product))
        opening["at_least"] = rows_total
        ctx.opening_fact(
            row, "container", named,
            amount="Custodian cash", profile_and_field=field, holder=holder, opening_amount=opening,
            payment_source=f"that cash container ('{container_ref}' of product '{product_id}')",
            runtime_resolution=(
                "backs every claim row the custodian holds: it must be at least the sum of its "
                f"deposit_opening_balances[] ({d.amount_text(rows_total)} after this batch), else "
                "E_CUSTODIAN_CASH_SHORT; a payment from a claim draws the claim first, then cash"),
            operation=op, from_kit=kit, product_id=product_id, vendor_id=vendor_id,
            container_ref=container_ref)
        return

    categories = sorted(str(p.get("applies_to_category")) for p in (_policies(profile) if profile else [])
                        if p.get("source_container_ref") == container_ref)
    if categories:
        source = (f"the container named by the product's payment policy: profile '{profile_id}' "
                  f"sources its {' and '.join(categories)} payments from '{container_ref}'")
    else:
        source = (f"no payment policy of profile '{profile_id}' is sourced from '{container_ref}'; "
                  "the amount leaves only through an asset-transfer rule that names the container")
    ctx.opening_fact(
        row, "container", named,
        amount=("Path-sink or rail vault" if product_class in SINK_PRODUCT_CLASSES
                else "Product container opening"),
        profile_and_field=field, holder=holder, opening_amount=opening, payment_source=source,
        runtime_resolution=(
            "existing settlement rules (ADR-0005, ADR-0008): invoices the product owes are paid "
            "from the container its payment policy names; a sink class may go below zero, any "
            "other class may not open below zero"),
        operation=op, from_kit=kit, product_id=product_id, vendor_id=vendor_id,
        container_ref=container_ref)


def _deposit_fact(ctx: OpContext, doc: dict[str, Any], custodian: dict[str, Any],
                  row: dict[str, Any], op: str, kit: Optional[str], named: Any = None) -> None:
    """Name one `deposit_opening_balances[]` amount (spec 97 §Money facts: Pop
    bank claim, issuer settlement claim, issuer fee claim). `named`: as for
    `_container_fact`."""
    vendor = _owner_of(doc, custodian) or {}
    custodian_id, vendor_id = custodian.get("product_id"), vendor.get("vendor_id")
    holder_id, claim_ref = row.get("holder_id"), row.get("claim_ref")
    profile = _profile_of(doc, custodian)
    cash_ref = _cash_container_ref(profile) if profile is not None else None
    scoped = _holder_scoped_refs(profile) if profile is not None else []
    field = (f"custodian product '{custodian_id}' deposit_opening_balances[holder_id={holder_id}, "
             f"claim_ref={claim_ref}].opening_amount"
             + (f"; deposit container '{scoped[0]}' of profile "
                f"'{custodian.get('pipeline_profile_id')}'" if len(scoped) == 1 else ""))
    cash = (f"the custodian cash behind that row (container '{cash_ref}' of product '{custodian_id}')"
            if cash_ref is not None else
            f"the custodian cash behind that row (product '{custodian_id}' declares no cash container yet)")
    opening = _amount(row)
    extra = {"operation": op, "from_kit": kit, "product_id": custodian_id, "vendor_id": vendor_id,
             "holder_id": holder_id, "claim_ref": claim_ref}

    pop = d.find_pop(doc, holder_id) if isinstance(holder_id, str) else None
    if pop is not None:
        own = pop.get("own_funds") if isinstance(pop.get("own_funds"), dict) else {}
        share, count = own.get("cash_share"), pop.get("pop_count")
        if (isinstance(share, (int, float)) and not isinstance(share, bool)
                and isinstance(count, (int, float)) and not isinstance(count, bool)):
            opening["expected"] = (1.0 - float(share)) * d.money_amount(own.get("opening_amount")) * count
        ctx.opening_fact(
            row, "claim", named, amount="Pop bank claim", profile_and_field=field,
            holder=f"Pop '{holder_id}', claim_ref '{claim_ref}' (own_funds.claim_ref)",
            opening_amount=opening, payment_source=cash,
            runtime_resolution=(
                "claim first, then cash (ADR-0008): the amount is (1 - cash_share) x "
                "own_funds.opening_amount x pop_count when cash_share is below 1, else "
                "E_POP_CLAIM_OPENING_INVALID; a Pop with cash_share 1 has no row"),
            **extra)
        return

    found = d.find_product(doc, holder_id) if isinstance(holder_id, str) else None
    if found is None:
        ctx.opening_fact(
            row, "claim", named, amount="Claim opening", profile_and_field=field,
            holder=f"'{holder_id}', claim_ref '{claim_ref}' (no Pop or product of that id is in the document)",
            opening_amount=opening, payment_source=cash,
            runtime_resolution="none until a holder declares the claim (E_CLAIM_REF_INVALID)",
            **extra)
        return

    holder = found[1]
    kinds: list[tuple[str, str, str]] = []
    for key, label, resolution in (
            ("settlement_claim_ref", "Issuer settlement claim",
             "receives and pays settlement payments and backs spend transfers (ADR-0008)"),
            ("fee_claim_ref", "Issuer fee claim", "receives and pays fee payments (ADR-0008)")):
        value = holder.get(key)
        if isinstance(value, dict) and value.get("claim_ref") == claim_ref:
            target = d.resolve_role_product(doc, holder, value.get("custodian_role"))
            if target is not None and target[1] is custodian:
                kinds.append((label, key, resolution))
    if not kinds:
        kinds.append(("Product claim", "claims[]",
                      "moves only through a payment policy or an asset-transfer rule whose claim "
                      "end names it; claim first, then cash (ADR-0008)"))
    for label, key, resolution in kinds:
        ctx.opening_fact(
            row, key, named, amount=label, profile_and_field=f"{field}; holder product {key}",
            holder=f"product '{holder_id}' of vendor '{found[0].get('vendor_id')}', claim_ref '{claim_ref}'",
            opening_amount=opening,
            payment_source=("correspondent cash: " + cash) if key != "claims[]" else cash,
            runtime_resolution=resolution, **extra)


def _defer_copied_fact(ctx: OpContext, name_fact: Any, product: dict[str, Any], row: dict[str, Any],
                       rows_of: Any, op: str, kit: Optional[str]) -> None:
    """Name the opening row a copy carries, on the document the batch leaves:
    a later operation of the batch may rename the copy, its vendor or the
    row's holder, and the fact names each by its final id. The product and
    the row are followed as objects; a row the batch has since removed is not
    named."""

    def name(doc: dict[str, Any]) -> None:
        if _owner_of(doc, product) is not None and _is_row_of(rows_of(product), row):
            name_fact(ctx, doc, product, row, op, kit)

    ctx.defer(name)


def _defer_container_check(ctx: OpContext, product: dict[str, Any], operated_ref: Any, op: str,
                           named: Any = None) -> None:
    """After the batch, the opening row names a container the bound profile
    declares, and that container is not context-scoped. The amount is then
    named in the preview.

    The product is followed as the object the operation wrote into. The
    container is known by the reference it had then: a later `rename_container`
    of the product's profile rewrites the row, so the reference is asked from
    `ctx.ids`. `named`: what the caller of the operation said about the
    amount (`ctx.fact_named_by_caller`)."""
    kit = ctx.in_kit
    operated_profile_id = product.get("pipeline_profile_id")

    def check(doc: dict[str, Any]) -> None:
        # A product that bound its profile later in the batch is followed
        # through the profile it binds now.
        profile_then = operated_profile_id or product.get("pipeline_profile_id")
        container_ref = (ctx.ids.of("container", operated_ref, profile_then)
                         if profile_then else operated_ref)
        row = _find_container_opening(product, container_ref)
        if _owner_of(doc, product) is None or row is None:
            return
        product_id, profile_id = product.get("product_id"), product.get("pipeline_profile_id")
        if not profile_id:
            raise OperationError(
                "missing_companion",
                f"{op}: product '{product_id}' binds no pipeline profile, so it owns no container "
                f"'{container_ref}'; bind one with bind_pipeline_profile",
                details={"companion": "bind_pipeline_profile", "product_id": product_id,
                         "container_ref": container_ref, "codes": ["E_CONTAINER_REF_NOT_FOUND"]})
        profile = d.find_profile(doc, profile_id)
        if profile is None:
            raise d.not_found("pipeline profile", profile_id, product_id=product_id,
                              companion="create_profile", codes=["E_PIPELINE_PROFILE_NOT_FOUND"])
        pattern = _container_pattern(profile, container_ref)
        if pattern is None:
            raise d.not_found("container", container_ref, pipeline_profile_id=profile_id,
                              product_id=product_id, companion="add_container",
                              codes=["E_CONTAINER_REF_NOT_FOUND"])
        if is_holder_scoped_pattern(pattern):
            raise OperationError(
                "not_allowed",
                f"{op}: container '{container_ref}' of profile '{profile_id}' is context-scoped "
                "(its path has {ctx.holder}): it holds one row per holder and takes no product "
                "opening. A Pop's opening balance is product_links[].opening_balance; a claim's "
                "is the custodian's deposit_opening_balances[] row",
                details={"container_ref": container_ref, "pipeline_profile_id": profile_id,
                         "product_id": product_id, "codes": ["E_CONTEXT_CONTAINER_MISUSE"]})
        _container_fact(ctx, doc, product, row, op, kit, named)

    ctx.defer(check)


def _defer_deposit_check(ctx: OpContext, custodian: dict[str, Any], operated_holder_id: Any,
                         claim_ref: Any, op: str, named: Any = None) -> None:
    """After the batch, a holder declares the claim the opening row names at
    this custodian. The amount is then named in the preview.

    The custodian is followed as the object the operation wrote into. The
    holder is known by the id it had then: a later rename of that Pop or
    product rewrites the row, so the id is asked from `ctx.ids`. `named`: as
    for `_defer_container_check`."""
    kit = ctx.in_kit

    def check(doc: dict[str, Any]) -> None:
        holder_id = ctx.ids.of(("pop", "product"), operated_holder_id)
        row = _find_deposit_row(custodian, holder_id, claim_ref)
        if _owner_of(doc, custodian) is None or row is None:
            return
        if (holder_id, claim_ref) not in _declared_at(doc, custodian):
            custodian_id = custodian.get("product_id")
            details = {"holder_id": holder_id, "claim_ref": claim_ref, "product_id": custodian_id,
                       "codes": ["E_CLAIM_REF_INVALID"]}
            if d.find_pop(doc, holder_id) is not None:
                raise OperationError(
                    "missing_companion",
                    f"{op}: Pop '{holder_id}' does not hold claim '{claim_ref}' at custodian "
                    f"'{custodian_id}'; bind the Pop to this custodian with bind_pop_custodian "
                    "(own_funds.custodian_product, claim_ref)",
                    details={**details, "companion": "bind_pop_custodian"})
            if d.find_product(doc, holder_id) is not None:
                raise OperationError(
                    "missing_companion",
                    f"{op}: product '{holder_id}' declares no claim '{claim_ref}' at custodian "
                    f"'{custodian_id}'; add it with set_product_claim, through a role the product "
                    "binds to this custodian",
                    details={**details, "companion": "set_product_claim"})
            raise d.not_found("claim holder", holder_id, **details)
        _deposit_fact(ctx, doc, custodian, row, op, kit, named)

    ctx.defer(check)


# ============================================================== product building


# A nested object whose keys chapter 40 fixes declares `additionalProperties:
# False`: the registry then refuses a misnamed key instead of writing a key the
# loader would ignore.
_FRICTION = {
    "type": "object",
    "properties": {
        "min": described(NUMBER, "Lower bound, in [0, 1]"),
        "max": described(NUMBER, "Upper bound, in [0, 1], not below min"),
    },
    "required": ["min", "max"],
    "additionalProperties": False,
}
_SELECTOR = role_selector("The selector of the role: a vendor, a product, or the local sink")
# A role named inside create_product / create_vendor: the product is new, so
# the roles on offer are the keys the same call gives in entity_roles. The
# scope on the new product id matches no role of the draft.
_NEW_PRODUCT_ROLE = {"keys_of": "entity_roles", "product": "product_id"}
_CLAIM = {
    "type": "object",
    "description": "One claim the product holds at a custodian",
    "properties": {
        "claim_ref": new_id("claim", "The product's own name for the claim"),
        "custodian_role": ref("role", "A role the product binds to a CustodianProduct",
                              where=CUSTODIAN_ROLE_WHERE, **_NEW_PRODUCT_ROLE),
    },
    "required": ["claim_ref", "custodian_role"],
    "additionalProperties": False,
}
_CLAIM_END = {
    "type": "object",
    "properties": {
        "custodian_role": ref("role", "custodian_role of an entry of claims",
                              where=CUSTODIAN_ROLE_WHERE, **_NEW_PRODUCT_ROLE),
        "claim_ref": described(STRING, "claim_ref of that entry of claims"),
    },
    "required": ["custodian_role", "claim_ref"],
    "additionalProperties": False,
}
_CONTAINER_OPENING = {
    "type": "object",
    "description": "One opening row: a container of the bound profile and its opening amount",
    "properties": {
        "container_ref": ref(
            "container", "A container of the bound profile that is not context-scoped",
            profile="pipeline_profile_id", where={"context_scoped": False}),
        "opening_amount": described(NUMBER, "The opening amount; below zero only on a sink class"),
        "currency": described(STRING, "ISO 4217 alpha-3; defaults to money.default_currency"),
    },
    "required": ["container_ref", "opening_amount"],
    "additionalProperties": False,
}
_DEPOSIT_OPENING = {
    "type": "object",
    "description": "One opening claim row: a holder, its claim and the opening amount",
    "properties": {
        "holder_id": ref("holder", "The product_id or pop_id that holds the claim"),
        "claim_ref": ref("claim", "The holder's claim_ref", holder="holder_id"),
        "opening_amount": described(NUMBER, "The opening amount of the claim"),
        "currency": described(STRING, "Defaults to money.default_currency, which it must equal"),
    },
    "required": ["holder_id", "claim_ref", "opening_amount"],
    "additionalProperties": False,
}
_SERVED_NEED = {
    "type": "object",
    "description": "One need the channel serves",
    "properties": {
        "geography": enum(NEED_GEOGRAPHIES, "Where the need is spent"),
        "category": described(STRING, "The need category (free text)"),
        "presence": enum(NEED_PRESENCES, "How the need is spent"),
    },
    "required": ["geography", "category", "presence"],
    "additionalProperties": False,
}
# One `coding_table` entry (spec 40 §Stage 5). The table is a map from a
# category the author names to an entry of this closed shape. `mcc` is text
# that a document may hold unquoted, so the integer form is taken as it is
# and the loader judges the value.
_CODING_ENTRY = {
    "type": "object",
    "description": "The coding of one category: its merchant category code and 3DS rate",
    "properties": {
        "mcc": text("Merchant category code: four digits"),
        "threeds_rate": described(NUMBER, "3DS rate in [0, 1]"),
    },
    "required": ["mcc", "threeds_rate"],
    "additionalProperties": False,
}
_CODING_TABLE = mapping_of(
    _CODING_ENTRY,
    "coding_table: category -> {mcc (four digits), threeds_rate in [0, 1]}; needs a 'default' "
    "entry. SinkChannelProduct only (replaces the whole table)",
    key=described(STRING, "A need category the channel codes on its own"),
    fixed={"default": required_when(described(
        _CODING_ENTRY, "The entry of every category the table does not name"))},
)
_CHANNEL_ONLY = {"product_class": _CHANNEL_CLASS}
_DUAL_MESSAGE_ONLY = {"product_class": _CHANNEL_CLASS, "message_pattern": "dual_message"}
# The class table of spec 97: what an instrument that names a balance
# container must also hold (`_class_gaps` makes the refusal).
_WITH_BALANCE_CONTAINER = {"product_class": INSTRUMENT_PRODUCT_CLASSES, "balance_container_ref": GIVEN}


def _balance_role(role: str, what: str, *, product_where: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """A role an instrument with a balance container binds to a product: a
    key of entity_roles the form shows by name while that holds.
    `product_where`: what a product its picker offers must hold."""
    schema = role_selector(
        f"The {what} of the instrument: a selector that names a product. Required on an "
        "instrument that names a balance_container_ref", product_where=product_where)
    return when(required_when(schema, **_WITH_BALANCE_CONTAINER), **_WITH_BALANCE_CONTAINER)


def _on_channel(schema: dict[str, Any], *, required: bool = True, **conditions: Any) -> dict[str, Any]:
    """A channel-only field of create_product: shown for that class, and
    marked required there when the class table requires it."""
    conditions = conditions or _CHANNEL_ONLY
    marked = required_when(schema, **conditions) if required else schema
    return when(marked, **conditions)

# The fields a product authors beside its ids, label and class (spec 40
# §world.vendor_agents[].products[]). `create_product` takes all of them.
_PRODUCT_OPTIONAL_PARAMS: dict[str, dict[str, Any]] = {
    "onboarding_friction": described(_FRICTION, "onboarding_friction {min, max}, each in [0, 1]"),
    "transaction_friction": described(_FRICTION, "transaction_friction {min, max}, each in [0, 1]"),
    "pipeline_profile_id": required_when(ref(
        "profile",
        "The pipeline profile the product binds; it must exist after the batch. Required for a "
        "CustodianProduct, and for a GenericProduct or SinkProduct when the document has a pipeline section"),
        product_class=(CUSTODIAN_PRODUCT_CLASS,) + _PROFILE_WHEN_PIPELINE),
    "entity_roles": mapping_of(
        _SELECTOR,
        "pipeline_role_bindings.entity_roles: role name -> selector {agent_id} | {product_id} | "
        "{agent_id, product_id} | {local: true}. A role name may not begin with 'ctx.'",
        key=new_id("role", "The role name; it may not begin with 'ctx.'"),
        fixed={
            # On offer: the products whose profile declares `Load`, which a
            # funding rail receives (ADR-0012 decision 38).
            FUNDING_RAIL_ROLE: _balance_role(FUNDING_RAIL_ROLE, "funding rail",
                                             product_where={"declares_load": True}),
            CORRESPONDENT_ROLE: _balance_role(CORRESPONDENT_ROLE, "correspondent custodian"),
        }),
    "default_product_role": ref(
        "role", "pipeline_role_bindings.default_product_role", **_NEW_PRODUCT_ROLE),
    "value_container_balances": array_of(
        _CONTAINER_OPENING,
        "pipeline_role_bindings.value_container_balances: opening amounts of containers the bound "
        "profile declares"),
    "accepted_instrument_classes": _on_channel(array_of(
        enum(_PRODUCT_CLASSES), "Instrument classes the channel accepts. SinkChannelProduct only, required there")),
    "message_pattern": _on_channel(enum(
        CHANNEL_MESSAGE_PATTERNS, "SinkChannelProduct only, required there; there is no default pattern")),
    "capture_delay_days": _on_channel(
        described(INTEGER, "Integer >= 1. dual_message channel only, required there"), **_DUAL_MESSAGE_ONLY),
    "capture_rate": _on_channel(
        described(NUMBER, "In [0, 1]; loader default 1. dual_message channel only"),
        required=False, **_DUAL_MESSAGE_ONLY),
    "balance_container_ref": when(ref(
        "container",
        "The context-scoped container of the bound profile that holds Pop balances. Instrument "
        f"classes only. It needs the roles {FUNDING_RAIL_ROLE} and {CORRESPONDENT_ROLE}, claims, "
        "settlement_claim_ref and fee_claim_ref",
        profile="pipeline_profile_id", where={"context_scoped": True}),
        product_class=INSTRUMENT_PRODUCT_CLASSES),
    "served_needs": _on_channel(array_of(
        _SERVED_NEED, "Needs the channel serves. SinkChannelProduct only, required there (may be empty)")),
    "coding_table": _on_channel(_CODING_TABLE),
    "claims": required_when(array_of(
        _CLAIM,
        "claims[]: the claims the product holds at custodians. Required (not empty) on an "
        "instrument that names a balance_container_ref"), **_WITH_BALANCE_CONTAINER),
    "settlement_claim_ref": required_when(described(
        _CLAIM_END,
        "{custodian_role, claim_ref}: the claims[] entry that receives settlement payments. "
        "Required on an instrument that names a balance_container_ref"), **_WITH_BALANCE_CONTAINER),
    "fee_claim_ref": required_when(described(
        _CLAIM_END,
        "{custodian_role, claim_ref}: the claims[] entry that receives and pays fees. Required on "
        "an instrument that names a balance_container_ref"), **_WITH_BALANCE_CONTAINER),
    "deposit_opening_balances": when(array_of(
        _DEPOSIT_OPENING, "Opening claim rows. CustodianProduct only"),
        product_class=CUSTODIAN_PRODUCT_CLASS),
}
_PRODUCT_ID_PARAMS: dict[str, dict[str, Any]] = {
    "product_id": new_id("product", "products[].product_id; must be unused in the document"),
    "product_label": described(STRING, "products[].product_label"),
    "product_class": enum(_PRODUCT_CLASSES, "products[].product_class"),
}
_PRODUCT_CODES = (
    "E_WORLD_MISSING_VENDOR", "E_INVALID_PRODUCT_CLASS", "E_FRICTION_RANGE_INVALID",
    "E_PIPELINE_PROFILE_NOT_FOUND", "E_PIPELINE_ROLE_SELECTOR_INVALID",
    "E_PIPELINE_ROLE_NAME_RESERVED", "E_CHANNEL_ACCEPTANCE_INVALID",
    "E_CHANNEL_MESSAGE_PATTERN_INVALID", "E_CHANNEL_CAPTURE_PARAM_INVALID",
    "E_CHANNEL_NEEDS_INVALID", "E_BALANCE_CONTAINER_INVALID", "E_FUNDING_RAIL_UNBOUND",
    "E_CORRESPONDENT_UNBOUND", "E_CLAIM_REF_INVALID", "E_CLAIM_CUSTODIAN_INVALID",
    "E_CREDITOR_RECEIPT_MISSING", "E_DEPOSIT_OPENING_INVALID",
    "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING",
    "E_CONTAINER_REF_NOT_FOUND", "E_CONTEXT_CONTAINER_MISUSE", "E_CLAIM_OPENING_CURRENCY_INVALID",
)
_PRODUCT_COMPANIONS = (
    "create_profile: a pipeline_profile_id must name a profile that exists after the batch",
    "add_container: an opening row names a container of the bound profile; a CustodianProduct "
    "profile declares one {ctx.holder} deposit container and a cash container",
    "set_role_binding / set_product_claim / set_settlement_claim_ref / set_fee_claim_ref: "
    f"balance_container_ref needs {FUNDING_RAIL_ROLE}, {CORRESPONDENT_ROLE}, claims and both claim refs",
)


def _selector(role: Any, raw: Any, op: str) -> dict[str, Any]:
    """One `entity_roles` entry in the form chapter 40 allows: `{agent_id}`,
    `{product_id}`, `{agent_id, product_id}` or `{local: true}`."""
    if not isinstance(role, str) or not role.strip():
        raise OperationError("invalid_argument", f"{op}: a role needs a name",
                             details={"argument": "role"})
    if role.startswith(CONTEXT_REF_PREFIX):
        raise OperationError(
            "reserved_id",
            f"{op}: role name '{role}' begins with '{CONTEXT_REF_PREFIX}'; context references "
            "resolve from the intent and are not bound",
            details={"role": role, "codes": ["E_PIPELINE_ROLE_NAME_RESERVED"]})
    invalid = {"argument": "selector", "role": role, "codes": ["E_PIPELINE_ROLE_SELECTOR_INVALID"]}
    if not isinstance(raw, dict):
        raise OperationError(
            "invalid_argument", f"{op}: the selector of role '{role}' must be a mapping", details=invalid)
    unknown = sorted(str(k) for k in raw if k not in ("agent_id", "product_id", "local"))
    if unknown:
        # The same refusal the registry gives for a selector it checks by schema.
        raise OperationError(
            "unknown_argument",
            f"{op}: the selector of role '{role}' takes agent_id, product_id or local, not {unknown}",
            details={**invalid, "unknown": unknown, "accepted": ["agent_id", "local", "product_id"]})
    agent_id, product_id, local = raw.get("agent_id"), raw.get("product_id"), raw.get("local")
    for name, value in (("agent_id", agent_id), ("product_id", product_id)):
        if value is not None and not isinstance(value, str):
            raise OperationError(
                "invalid_argument", f"{op}: {name} of role '{role}' must be a string", details=invalid)
    if local is not None and not isinstance(local, bool):
        raise OperationError(
            "invalid_argument", f"{op}: local of role '{role}' must be true or false", details=invalid)
    if local:
        if agent_id or product_id:
            raise OperationError(
                "invalid_argument",
                f"{op}: role '{role}': 'local: true' is not combined with agent_id or product_id",
                details=invalid)
        return {"local": True}
    if not agent_id and not product_id:
        raise OperationError(
            "invalid_argument",
            f"{op}: role '{role}' needs exactly one selector: agent_id, product_id (agent_id may "
            "accompany it), or local: true",
            details=invalid)
    selector: dict[str, Any] = {}
    if agent_id:
        selector["agent_id"] = agent_id
    if product_id:
        selector["product_id"] = product_id
    return selector


def _opening_row(doc: dict[str, Any], given: dict[str, Any], keys: tuple[str, ...], what: str) -> dict[str, Any]:
    row = {k: copy.deepcopy(given[k]) for k in keys}
    row["currency"] = d.require_currency(doc, given.get("currency"), what)
    return row


def _add_product(ctx: OpContext, vendor: dict[str, Any], args: dict[str, Any], op: str) -> dict[str, Any]:
    """Build one product from the `create_product` arguments, attach it to
    `vendor`, and register the checks that run after the batch."""
    doc = ctx.doc
    product_id, product_class = args["product_id"], args["product_class"]
    d.require_id(product_id, f"{op}: product_id")
    d.require_unused_product_id(doc, product_id)
    forbidden = _forbidden_keys(product_class, [k for k, v in args.items() if v is not None])
    if forbidden:
        raise _forbidden(op, product_class, forbidden)

    product: dict[str, Any] = {
        "product_id": product_id,
        "product_label": args["product_label"],
        "product_class": product_class,
    }
    d.set_fields(product, args, (
        "onboarding_friction", "transaction_friction", "balance_container_ref",
        "accepted_instrument_classes", "message_pattern", "capture_delay_days", "capture_rate",
        "served_needs", "coding_table", "pipeline_profile_id",
    ))

    roles_given = args.get("entity_roles")
    if roles_given is not None:
        roles = d.entity_roles(product, create=True)
        for role, raw in roles_given.items():
            roles[role] = _selector(role, raw, op)
    if args.get("default_product_role") is not None:
        d.bindings(product, create=True)["default_product_role"] = args["default_product_role"]
    openings = args.get("value_container_balances") or []
    seen_refs: set[Any] = set()
    for given in openings:
        if given["container_ref"] in seen_refs:
            raise OperationError(
                "invalid_argument",
                f"{op}: value_container_balances names container '{given['container_ref']}' twice",
                details={"argument": "value_container_balances"})
        seen_refs.add(given["container_ref"])
        d.container_openings(product, create=True).append(_opening_row(
            doc, given, ("container_ref", "opening_amount"),
            f"{op}: opening of container '{given['container_ref']}'"))

    claims = args.get("claims")
    if claims is not None:
        for claim in claims:
            d.require_id(claim["claim_ref"], f"{op}: claims[].claim_ref")
        product["claims"] = [{"claim_ref": c["claim_ref"], "custodian_role": c["custodian_role"]}
                             for c in claims]
    for key in ("settlement_claim_ref", "fee_claim_ref"):
        if args.get(key) is not None:
            product[key] = {"custodian_role": args[key]["custodian_role"],
                            "claim_ref": args[key]["claim_ref"]}
    rows = args.get("deposit_opening_balances")
    if rows is not None:
        product["deposit_opening_balances"] = [
            _opening_row(doc, given, ("holder_id", "claim_ref", "opening_amount"),
                         f"{op}: opening claim row ({given['holder_id']}, {given['claim_ref']})")
            for given in rows]

    d.products_of(vendor, create=True).append(product)

    _defer_profile_check(ctx, product)
    _defer_class_rules(ctx, product, op)
    for role in d.entity_roles(product):
        _defer_role_target_note(ctx, product, role, op)
    for claim in _claims(product):
        _defer_claim_role_check(ctx, product, claim["custodian_role"], claim["claim_ref"], op)
    for key in ("settlement_claim_ref", "fee_claim_ref"):
        if key in product:
            _defer_claim_ref_check(ctx, product, key, op)
    for row in d.container_openings(product):
        _defer_container_check(ctx, product, row["container_ref"], op)
    for row in _deposit_rows(product):
        _defer_deposit_check(ctx, product, row["holder_id"], row["claim_ref"], op)
    return product


# ======================================================================= vendors


@operation(
    "create_vendor",
    group="vendors_products",
    summary=(
        "Add a vendor with its first product (a vendor keeps at least one product). The product "
        "takes the arguments of create_product, without vendor_id."
    ),
    params={
        "vendor_id": new_id("vendor", "world.vendor_agents[].vendor_id; must be unused and not the id of MAL"),
        "vendor_label": described(STRING, "world.vendor_agents[].vendor_label"),
        "operational": described(BOOLEAN, "world.vendor_agents[].operational; true when omitted", default=True),
        "region_id": ref("region", "Optional region of the document"),
        "product": {
            "type": "object",
            "description": "The vendor's first product: the arguments of create_product, without vendor_id",
            "properties": {**_PRODUCT_ID_PARAMS, **_PRODUCT_OPTIONAL_PARAMS},
            "required": ["product_id", "product_label", "product_class"],
            "additionalProperties": False,
        },
    },
    required=("vendor_id", "vendor_label", "product"),
    companions=_PRODUCT_COMPANIONS + ("create_region: region_id must name a region that exists after the batch",),
    codes=_PRODUCT_CODES + ("E_MAL_ID_INVALID", "E_REGION_NOT_FOUND"),
)
def create_vendor(ctx: OpContext, args: dict[str, Any]) -> None:
    vendor_id = args["vendor_id"]
    d.require_id(vendor_id, "create_vendor: vendor_id")
    d.require_unused_vendor_id(ctx.doc, vendor_id)
    # The first product is checked as create_product checks its arguments. A
    # key the nested object does not have, vendor_id included (the product
    # belongs to the vendor being created), is refused by its closed schema.
    product_args = check_arguments(get_spec("create_product"), {**args["product"], "vendor_id": vendor_id})
    vendor: dict[str, Any] = {
        "vendor_id": vendor_id,
        "vendor_label": args["vendor_label"],
        "operational": True if args.get("operational") is None else args["operational"],
    }
    if args.get("region_id") is not None:
        vendor["region_id"] = args["region_id"]
    vendor["products"] = []
    d.vendors(ctx.doc, create=True).append(vendor)
    _add_product(ctx, vendor, product_args, "create_vendor")
    if "region_id" in vendor:
        _defer_region_check(ctx, vendor, "vendor")


@operation(
    "update_vendor",
    group="vendors_products",
    summary="Change a vendor's label, operational flag or region.",
    params={
        "vendor_id": ref("vendor", "The vendor to change"),
        "vendor_label": described(STRING, "world.vendor_agents[].vendor_label"),
        "operational": described(BOOLEAN, "world.vendor_agents[].operational"),
        "region_id": ref("region", "A region of the document"),
        "clear": array_of(enum(("region_id",)), "Fields to remove from the vendor"),
    },
    required=("vendor_id",),
    companions=("create_region: region_id must name a region that exists after the batch",),
    codes=("E_REGION_NOT_FOUND",),
)
def update_vendor(ctx: OpContext, args: dict[str, Any]) -> None:
    fields = ("vendor_label", "operational", "region_id")
    d.require_any(args, fields + ("clear",), "update_vendor")
    vendor = d.require_vendor(ctx.doc, args["vendor_id"])
    _clear_fields(vendor, args, "update_vendor")
    d.set_fields(vendor, args, fields)
    if args.get("region_id") is not None:
        _defer_region_check(ctx, vendor, "vendor")


def _rewrite_selectors(product: dict[str, Any], id_map: dict[str, str], source_vendor_id: Any,
                       target_vendor_id: Any, *, vendor_alone: bool) -> tuple[list[str], list[str]]:
    """Point the selectors of a copied product at the copies. A selector that
    names a source product (with no vendor, or with the source vendor) names
    its copy; the vendor that accompanies it becomes the copy's vendor. A
    selector that names the source vendor alone is rewritten only when the
    whole vendor is copied (`vendor_alone`). Returns the roles rewritten and
    the roles that still name the source vendor."""
    rewritten: list[str] = []
    still_source: list[str] = []
    for role, selector in d.entity_roles(product).items():
        if not isinstance(selector, dict):
            continue
        agent_id, product_id = selector.get("agent_id"), selector.get("product_id")
        names_product = (isinstance(product_id, str) and product_id in id_map
                         and agent_id in (None, source_vendor_id))
        names_vendor = agent_id is not None and agent_id == source_vendor_id
        if names_product:
            selector["product_id"] = id_map[product_id]
        if names_vendor and (names_product or vendor_alone):
            selector["agent_id"] = target_vendor_id
        if names_product or (names_vendor and vendor_alone):
            rewritten.append(role)
        elif names_vendor and source_vendor_id != target_vendor_id:
            still_source.append(role)
    return rewritten, still_source


def _finish_copy(ctx: OpContext, product: dict[str, Any], id_map: dict[str, str], op: str,
                 source_product_id: Any) -> None:
    """Opening rows of a copied product. Container openings are copied and
    named. Opening claim rows of a copied custodian are kept only for holders
    copied with it: any other holder declares its claim at the source
    custodian, not at the copy."""
    kit = ctx.in_kit
    new_id = product.get("product_id")
    if "deposit_opening_balances" in product:
        kept, dropped = [], []
        for row in _deposit_rows(product):
            holder = row.get("holder_id")
            if isinstance(holder, str) and holder in id_map:
                row["holder_id"] = id_map[holder]
                kept.append(row)
            else:
                dropped.append({"holder_id": row.get("holder_id"), "claim_ref": row.get("claim_ref")})
        product["deposit_opening_balances"] = kept
        if dropped:
            ctx.note(
                "opening_rows_not_copied",
                f"{op}: custodian copy '{new_id}' does not copy the opening claim rows of "
                f"'{source_product_id}' for holders that stay at the source; set each new opening "
                "with set_deposit_opening",
                product_id=new_id, rows=dropped)
        for row in kept:
            _defer_copied_fact(ctx, _deposit_fact, product, row, _deposit_rows, op, kit)
    if _claims(product):
        ctx.note(
            "claim_openings_not_copied",
            f"{op}: copy '{new_id}' declares the claims of '{source_product_id}'; no custodian "
            "opening row is copied for them, so each opens at zero until set_deposit_opening sets it",
            product_id=new_id,
            claims=[{"custodian_role": c.get("custodian_role"), "claim_ref": c.get("claim_ref")}
                    for c in _claims(product)])
    for row in d.container_openings(product):
        if isinstance(row, dict):
            _defer_copied_fact(ctx, _container_fact, product, row, d.container_openings, op, kit)


@operation(
    "clone_vendor",
    group="vendors_products",
    summary=(
        "Copy a vendor and its products under new ids. Role bindings that pointed at the source "
        "vendor or its products point at the copies; bindings that pointed outside stay. Pop links "
        "are not copied."
    ),
    params={
        "vendor_id": ref("vendor", "The vendor to copy"),
        "new_vendor_id": new_id("vendor", "vendor_id of the copy; must be unused"),
        "new_vendor_label": described(STRING, "vendor_label of the copy; the source label when omitted"),
        "product_id_map": mapping_of(
            new_id("product", "product_id of the copy; must be unused"),
            "Source product_id -> product_id of its copy. It covers every product of the "
            "vendor; each new id must be unused",
            key=ref("product", "A product of the vendor that is copied", vendor="vendor_id")),
    },
    required=("vendor_id", "new_vendor_id", "product_id_map"),
    companions=(
        "set_deposit_opening: a copied custodian keeps opening claim rows only for holders "
        "copied with it, and a copied claim holder has no opening row at its custodian",
    ),
    codes=("E_WORLD_MISSING_VENDOR", "E_MAL_ID_INVALID", "E_CLAIM_REF_INVALID"),
)
def clone_vendor(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    source = d.require_vendor(doc, args["vendor_id"])
    source_id, new_id = source.get("vendor_id"), args["new_vendor_id"]
    d.require_id(new_id, "clone_vendor: new_vendor_id")
    d.require_unused_vendor_id(doc, new_id)
    id_map = args["product_id_map"]
    source_ids = [p.get("product_id") for p in d.products_of(source) if isinstance(p, dict)]
    if not source_ids:
        # A copy of it would be a vendor with no product, and no later check
        # of the batch follows the copy (an earlier delete of the batch that
        # emptied the source answers for the source alone).
        raise OperationError(
            "not_allowed",
            f"clone_vendor: vendor '{source_id}' has no product when the operation runs, and a "
            "vendor keeps at least one product; add a product to it before copying it",
            details={"vendor_id": source_id, "codes": ["E_WORLD_MISSING_VENDOR"]})
    unreadable = [pid for pid in source_ids if not isinstance(pid, str)]
    if unreadable:
        raise OperationError(
            "not_allowed",
            f"clone_vendor: vendor '{source_id}' has a product whose product_id is not text; "
            "repair the product ids before copying the vendor",
            details={"vendor_id": source_id})
    missing = [pid for pid in source_ids if pid not in id_map]
    if missing:
        raise OperationError(
            "missing_argument",
            f"clone_vendor: product_id_map has no new id for product(s) {missing} of vendor '{source_id}'",
            details={"missing": [f"product_id_map.{pid}" for pid in missing]})
    extra = sorted(str(k) for k in id_map if k not in source_ids)
    if extra:
        raise OperationError(
            "invalid_argument",
            f"clone_vendor: product_id_map names {extra}, not product(s) of vendor '{source_id}'",
            details={"argument": "product_id_map", "unknown": extra})
    taken: set[str] = set()
    for old, new in id_map.items():
        if not isinstance(new, str) or not new.strip():
            raise OperationError(
                "invalid_argument", f"clone_vendor: product_id_map.{old} must be a product id",
                details={"argument": "product_id_map"})
        if new in taken:
            raise d.in_use("product", new)
        d.require_unused_product_id(doc, new)
        taken.add(new)

    clone = copy.deepcopy(source)
    clone["vendor_id"] = new_id
    if args.get("new_vendor_label") is not None:
        clone["vendor_label"] = args["new_vendor_label"]
    d.vendors(doc).append(clone)
    copies = [p for p in d.products_of(clone) if isinstance(p, dict)]
    old_ids = [p.get("product_id") for p in copies]
    for product, old_id in zip(copies, old_ids):
        product["product_id"] = id_map[old_id]
        _rewrite_selectors(product, id_map, source_id, new_id, vendor_alone=True)
    # Every copy has its new id before any opening row is named.
    for product, old_id in zip(copies, old_ids):
        _finish_copy(ctx, product, id_map, "clone_vendor", old_id)


# ====================================================================== products


@operation(
    "create_product",
    group="vendors_products",
    summary=(
        "Add a product to an existing vendor. What is required depends on product_class: a channel "
        "needs acceptance, message pattern, served needs and a coding table; a custodian needs a "
        "profile with a deposit and a cash container; a balance container needs its rail, "
        "correspondent and claims."
    ),
    params={
        "vendor_id": ref("vendor", "The vendor that will own the product"),
        **_PRODUCT_ID_PARAMS,
        **_PRODUCT_OPTIONAL_PARAMS,
    },
    required=("vendor_id", "product_id", "product_label", "product_class"),
    companions=_PRODUCT_COMPANIONS,
    codes=_PRODUCT_CODES,
)
def create_product(ctx: OpContext, args: dict[str, Any]) -> None:
    vendor = d.require_vendor(ctx.doc, args["vendor_id"])
    _add_product(ctx, vendor, args, "create_product")


_UPDATE_FIELDS = (
    "product_label", "onboarding_friction", "transaction_friction", "accepted_instrument_classes",
    "message_pattern", "capture_delay_days", "capture_rate", "balance_container_ref",
    "served_needs", "coding_table",
)
_UPDATE_CLEARABLE = tuple(f for f in _UPDATE_FIELDS if f != "product_label") + ("deposit_opening_balances",)


def _product_address(extra: dict[str, dict[str, Any]], *, classes: Any = None) -> dict[str, dict[str, Any]]:
    return {
        "product_id": ref("product", "The product", classes=classes, vendor="vendor_id"),
        "vendor_id": ref(
            "vendor", "Optional: the vendor that owns it, to narrow the lookup", of="product_id"),
        **extra,
    }


# A role or a container named on an existing product: those of that product.
_OF_PRODUCT = {"product": "product_id"}


def _update_field(name: str) -> dict[str, Any]:
    """A create_product field as update_product takes it. The class is the
    product's own, not an argument, so the class marks do not apply; the
    balance container is one of the profile the product already binds."""
    schema = copy.deepcopy({**_PRODUCT_ID_PARAMS, **_PRODUCT_OPTIONAL_PARAMS}[name])
    schema.pop("x-when", None)
    schema.pop("x-required", None)
    if name == "balance_container_ref":
        schema = ref("container", schema["description"], where={"context_scoped": True}, **_OF_PRODUCT)
    return schema


def _addressed(ctx: OpContext, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return d.require_product(ctx.doc, args["product_id"], args.get("vendor_id"))


@operation(
    "update_product",
    group="vendors_products",
    summary=(
        "Change a product's label, friction ranges and class-specific fields (channel acceptance, "
        "message pattern, capture, served needs, coding table; balance_container_ref). The class "
        "itself, the profile, roles, claims and openings have their own operations."
    ),
    params=_product_address({
        **{k: _update_field(k) for k in {**_PRODUCT_ID_PARAMS, **_PRODUCT_OPTIONAL_PARAMS}
           if k in _UPDATE_FIELDS},
        "clear": array_of(
            enum(_UPDATE_CLEARABLE),
            "Fields to remove from the product. deposit_opening_balances can be removed whole only "
            "from a product that is not a CustodianProduct (where the key is an error)"),
    }),
    required=("product_id",),
    companions=(
        "set_role_binding / set_product_claim / set_settlement_claim_ref / set_fee_claim_ref: "
        f"balance_container_ref needs {FUNDING_RAIL_ROLE}, {CORRESPONDENT_ROLE}, claims and both claim refs",
    ),
    codes=(
        "E_FRICTION_RANGE_INVALID", "E_CHANNEL_ACCEPTANCE_INVALID",
        "E_CHANNEL_MESSAGE_PATTERN_INVALID", "E_CHANNEL_CAPTURE_PARAM_INVALID",
        "E_CHANNEL_NEEDS_INVALID", "E_BALANCE_CONTAINER_INVALID", "E_FUNDING_RAIL_UNBOUND",
        "E_CORRESPONDENT_UNBOUND", "E_CREDITOR_RECEIPT_MISSING", "E_DEPOSIT_OPENING_INVALID",
    ),
)
def update_product(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, _UPDATE_FIELDS + ("clear",), "update_product")
    _, product = _addressed(ctx, args)
    product_class = product.get("product_class")
    forbidden = _forbidden_keys(product_class, [k for k in _UPDATE_FIELDS if args.get(k) is not None])
    if forbidden:
        raise _forbidden("update_product", product_class, forbidden)
    if ("deposit_opening_balances" in (args.get("clear") or [])
            and product_class == CUSTODIAN_PRODUCT_CLASS):
        raise OperationError(
            "not_allowed",
            "update_product: the opening claim rows of a CustodianProduct are removed one at a "
            "time with clear_deposit_opening",
            details={"fields": ["deposit_opening_balances"], "product_class": product_class})
    known = _class_gaps(ctx.doc, product)
    _clear_fields(product, args, "update_product")
    d.set_fields(product, args, _UPDATE_FIELDS)
    _defer_class_rules(ctx, product, "update_product", known)


@operation(
    "clone_product",
    group="vendors_products",
    summary=(
        "Copy a product onto the same or another vendor under a new product_id. A role of the copy "
        "that named the source product (self_product, for one) names the copy. Pop links are not copied."
    ),
    params={
        "product_id": ref("product", "The product to copy", vendor="vendor_id"),
        "vendor_id": ref(
            "vendor", "Optional: the vendor that owns it, to narrow the lookup", of="product_id"),
        "new_product_id": new_id("product", "product_id of the copy; must be unused in the document"),
        "new_product_label": described(STRING, "product_label of the copy; the source label when omitted"),
        "target_vendor_id": ref("vendor", "The vendor that will own the copy; the source vendor when omitted"),
    },
    required=("product_id", "new_product_id"),
    companions=(
        "set_deposit_opening: a copied custodian has no opening claim rows, and a copied claim "
        "holder has no opening row at its custodian",
        "set_role_binding: on another vendor, a role that named the source vendor alone still names it",
    ),
    codes=("E_CLAIM_REF_INVALID",),
)
def clone_product(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    source_vendor, source = _addressed(ctx, args)
    target_vendor = (d.require_vendor(doc, args["target_vendor_id"])
                     if args.get("target_vendor_id") is not None else source_vendor)
    new_id = args["new_product_id"]
    d.require_id(new_id, "clone_product: new_product_id")
    d.require_unused_product_id(doc, new_id)
    source_id = source.get("product_id")
    source_vendor_id, target_vendor_id = source_vendor.get("vendor_id"), target_vendor.get("vendor_id")

    clone = copy.deepcopy(source)
    clone["product_id"] = new_id
    if args.get("new_product_label") is not None:
        clone["product_label"] = args["new_product_label"]
    d.products_of(target_vendor, create=True).append(clone)
    id_map = {source_id: new_id}
    _, still_source = _rewrite_selectors(
        clone, id_map, source_vendor_id, target_vendor_id, vendor_alone=False)
    if still_source:
        ctx.note(
            "role_names_source_vendor",
            f"clone_product: role(s) {still_source} of copy '{new_id}' still name vendor "
            f"'{source_vendor_id}'; the copy is owned by '{target_vendor_id}'. Rebind them with "
            "set_role_binding where the copy's own vendor is meant",
            product_id=new_id, roles=still_source)
    # No holder is copied with a single product: a copied custodian starts
    # with no opening claim rows.
    _finish_copy(ctx, clone, {}, "clone_product", source_id)


@operation(
    "bind_pipeline_profile",
    group="vendors_products",
    summary="Bind a product to a pipeline profile (pipeline_profile_id), or remove the binding.",
    params=_product_address({
        "pipeline_profile_id": ref("profile", "A profile of the document; it must exist after the batch"),
        "unbind": described(BOOLEAN, "true removes pipeline_profile_id from the product"),
    }),
    required=("product_id",),
    choices=(choice(option("bind", "pipeline_profile_id"), option("remove", "unbind"), required=True),),
    companions=("create_profile: the profile must exist after the batch",),
    codes=(
        "E_PIPELINE_PROFILE_NOT_FOUND", "E_PIPELINE_ROLE_UNRESOLVED", "E_BALANCE_CONTAINER_INVALID",
        "E_CONTAINER_REF_NOT_FOUND", "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", "E_CUSTODIAN_CASH_MISSING",
    ),
)
def bind_pipeline_profile(ctx: OpContext, args: dict[str, Any]) -> None:
    profile_id, unbind = args.get("pipeline_profile_id"), bool(args.get("unbind"))
    if profile_id is None and not unbind:
        raise OperationError(
            "nothing_to_change",
            "bind_pipeline_profile: give pipeline_profile_id, or unbind: true to remove the binding",
            details={"accepted": ["pipeline_profile_id", "unbind"]})
    if profile_id is not None and unbind:
        raise OperationError(
            "invalid_argument",
            "bind_pipeline_profile: pipeline_profile_id cannot be set and removed in one call",
            details={"argument": "unbind"})
    _, product = _addressed(ctx, args)
    known = _class_gaps(ctx.doc, product)
    if unbind:
        if "pipeline_profile_id" not in product:
            raise OperationError(
                "nothing_to_change",
                f"bind_pipeline_profile: product '{product.get('product_id')}' binds no pipeline profile",
                details={"field": "pipeline_profile_id"})
        del product["pipeline_profile_id"]
    else:
        product["pipeline_profile_id"] = profile_id
        _defer_profile_check(ctx, product)
    _defer_class_rules(ctx, product, "bind_pipeline_profile", known)


@operation(
    "set_role_binding",
    group="vendors_products",
    summary=(
        "Bind one role of a product (pipeline_role_bindings.entity_roles): the role name and "
        "exactly one selector."
    ),
    params=_product_address({
        "role": ref(
            "role", "The role name, new or already bound; it may not begin with 'ctx.'", **_OF_PRODUCT),
        "selector": described(
            _SELECTOR,
            "Exactly one of: {agent_id}, {product_id} (agent_id may accompany it), {local: true}"),
    }),
    required=("product_id", "role", "selector"),
    codes=(
        "E_PIPELINE_ROLE_SELECTOR_INVALID", "E_PIPELINE_ROLE_NAME_RESERVED",
        "E_PIPELINE_ROLE_UNRESOLVED", "E_FUNDING_RAIL_UNBOUND", "E_CORRESPONDENT_UNBOUND",
        "E_CUSTODIAN_INVALID", "E_CLAIM_CUSTODIAN_INVALID",
    ),
)
def set_role_binding(ctx: OpContext, args: dict[str, Any]) -> None:
    _, product = _addressed(ctx, args)
    role = args["role"]
    d.entity_roles(product, create=True)[role] = _selector(role, args["selector"], "set_role_binding")
    _defer_role_target_note(ctx, product, role, "set_role_binding")


@operation(
    "clear_role_binding",
    group="vendors_products",
    summary="Remove one role from a product's entity_roles.",
    params=_product_address({"role": ref("role", "The role to remove", **_OF_PRODUCT)}),
    required=("product_id", "role"),
    codes=("E_PIPELINE_ROLE_UNRESOLVED",),
)
def clear_role_binding(ctx: OpContext, args: dict[str, Any]) -> None:
    _, product = _addressed(ctx, args)
    role = args["role"]
    roles = d.entity_roles(product)
    if role not in roles:
        raise d.not_found("role", role, product_id=product.get("product_id"))
    del roles[role]
    uses: list[str] = []
    if d.bindings(product).get("default_product_role") == role:
        uses.append("default_product_role")
    uses += [f"claims[{c.get('claim_ref')}].custodian_role" for c in _claims(product)
             if c.get("custodian_role") == role]
    uses += [f"{key}.custodian_role" for key in ("settlement_claim_ref", "fee_claim_ref")
             if isinstance(product.get(key), dict) and product[key].get("custodian_role") == role]
    if role in (FUNDING_RAIL_ROLE, CORRESPONDENT_ROLE) and product.get("balance_container_ref") is not None:
        uses.append("balance_container_ref (the role is required while it is set)")
    if uses:
        ctx.note(
            "role_still_named",
            f"clear_role_binding: product '{product.get('product_id')}' still names role '{role}' in "
            + ", ".join(uses),
            product_id=product.get("product_id"), role=role, fields=uses)


@operation(
    "set_default_product_role",
    group="vendors_products",
    summary="Set or remove pipeline_role_bindings.default_product_role of a product.",
    params=_product_address({
        "default_product_role": ref(
            "role", "The role a path pattern uses when it asks for the product role", **_OF_PRODUCT),
        "clear": described(BOOLEAN, "true removes default_product_role"),
    }),
    required=("product_id",),
    choices=(choice(option("set", "default_product_role"), option("remove", "clear"), required=True),),
)
def set_default_product_role(ctx: OpContext, args: dict[str, Any]) -> None:
    role, clear = args.get("default_product_role"), bool(args.get("clear"))
    if role is None and not clear:
        raise OperationError(
            "nothing_to_change",
            "set_default_product_role: give default_product_role, or clear: true to remove it",
            details={"accepted": ["default_product_role", "clear"]})
    if role is not None and clear:
        raise OperationError(
            "invalid_argument",
            "set_default_product_role: default_product_role cannot be set and cleared in one call",
            details={"argument": "clear"})
    _, product = _addressed(ctx, args)
    if clear:
        if "default_product_role" not in d.bindings(product):
            raise OperationError(
                "nothing_to_change",
                f"set_default_product_role: product '{product.get('product_id')}' has no default_product_role",
                details={"field": "default_product_role"})
        del d.bindings(product)["default_product_role"]
        return
    d.bindings(product, create=True)["default_product_role"] = role
    if role not in d.entity_roles(product):
        ctx.note(
            "default_role_unbound",
            f"set_default_product_role: product '{product.get('product_id')}' does not bind role "
            f"'{role}' yet; bind it with set_role_binding",
            product_id=product.get("product_id"), role=role)


# ====================================================================== openings


@operation(
    "set_container_opening",
    group="vendors_products",
    summary=(
        "Set the opening amount of one container of a product (one value_container_balances row). "
        "Refused for a context-scoped container and for a container the bound profile does not declare."
    ),
    params=_product_address({
        "container_ref": ref(
            "container", "A container of the product's profile that is not context-scoped",
            where={"context_scoped": False}, **_OF_PRODUCT),
        "opening_amount": described(NUMBER, "The opening amount; below zero only on a sink class"),
        "currency": described(
            STRING, "ISO 4217 alpha-3; the row's current currency or money.default_currency when omitted"),
    }),
    required=("product_id", "container_ref", "opening_amount"),
    companions=(
        "bind_pipeline_profile / add_container: the product's profile must declare the container "
        "after the batch",
    ),
    codes=(
        "E_CONTAINER_REF_NOT_FOUND", "E_CONTEXT_CONTAINER_MISUSE",
        "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK", "E_OPENING_BALANCE_CURRENCY_INVALID",
        "E_OPENING_CASH_SHORT", "E_CUSTODIAN_CASH_SHORT",
    ),
)
def set_container_opening(ctx: OpContext, args: dict[str, Any]) -> None:
    _, product = _addressed(ctx, args)
    container_ref = args["container_ref"]
    row = _find_container_opening(product, container_ref)
    currency = d.require_currency(
        ctx.doc, args.get("currency") or (row or {}).get("currency"),
        f"set_container_opening: opening of container '{container_ref}'")
    if row is None:
        row = {"container_ref": container_ref}
        d.container_openings(product, create=True).append(row)
    row["opening_amount"] = args["opening_amount"]
    row["currency"] = currency
    _defer_container_check(
        ctx, product, container_ref, "set_container_opening", ctx.fact_named_by_caller)


@operation(
    "clear_container_opening",
    group="vendors_products",
    summary="Remove the opening row of one container of a product; the container then opens at zero.",
    params=_product_address({
        "container_ref": ref(
            "container", "The container whose opening row is removed: one the product opens",
            where={"has_opening": True}, opening_products="product_id", **_OF_PRODUCT)}),
    required=("product_id", "container_ref"),
    codes=("E_CONTAINER_REF_NOT_FOUND", "E_CONTEXT_CONTAINER_MISUSE"),
)
def clear_container_opening(ctx: OpContext, args: dict[str, Any]) -> None:
    _, product = _addressed(ctx, args)
    row = _find_container_opening(product, args["container_ref"])
    if row is None:
        raise d.not_found("container opening", args["container_ref"], product_id=product.get("product_id"))
    rows = d.container_openings(product)
    rows[:] = [r for r in rows if r is not row]
    if not rows:
        d.bindings(product).pop("value_container_balances", None)


# ======================================================================== claims


@operation(
    "set_product_claim",
    group="vendors_products",
    summary="Declare one claim a product holds at a custodian (one claims[] entry).",
    params=_product_address({
        "claim_ref": new_id("claim", "The product's own name for the claim; not empty"),
        "custodian_role": ref("role", "A role the product binds to a CustodianProduct",
                              where=CUSTODIAN_ROLE_WHERE, **_OF_PRODUCT),
    }),
    required=("product_id", "claim_ref", "custodian_role"),
    companions=("set_role_binding: the product must bind custodian_role after the batch",),
    codes=("E_CLAIM_REF_INVALID", "E_CLAIM_CUSTODIAN_INVALID", "E_PIPELINE_CONTEXT_REF_INVALID"),
)
def set_product_claim(ctx: OpContext, args: dict[str, Any]) -> None:
    vendor, product = _addressed(ctx, args)
    claim_ref, custodian_role = args["claim_ref"], args["custodian_role"]
    if not claim_ref.strip():
        raise OperationError(
            "invalid_argument", "set_product_claim: claim_ref must not be empty",
            details={"argument": "claim_ref", "codes": ["E_CLAIM_REF_INVALID"]})
    if _has_claim(product, custodian_role, claim_ref):
        raise OperationError(
            "nothing_to_change",
            f"set_product_claim: product '{product.get('product_id')}' already declares claim "
            f"'{claim_ref}' at '{custodian_role}'",
            details={"claim_ref": claim_ref, "custodian_role": custodian_role})
    # Created when absent or null; a value of another type is not replaced.
    claims = d.child(product, "claims", kind=list, create=True,
                     path=f"{_product_path(vendor, product)}.claims")
    claims.append({"claim_ref": claim_ref, "custodian_role": custodian_role})
    _defer_claim_role_check(ctx, product, custodian_role, claim_ref, "set_product_claim")


def _claim_references(doc: dict[str, Any], vendor: dict[str, Any], product: dict[str, Any],
                      custodian_role: Any, claim_ref: Any) -> list[dict[str, Any]]:
    """What still names one claim of a product: its own settlement and fee
    claim refs, and the opening row its custodian holds for it."""
    path = _product_path(vendor, product)
    product_id = product.get("product_id")
    # Each reference is listed as a guided delete lists one (spec 97 §Delete):
    # where it is, who holds it, what it names and its current value.
    named = {"target_kind": "claim", "target": _claim_key(vendor, product, custodian_role, claim_ref)}
    references: list[dict[str, Any]] = []
    for key in ("settlement_claim_ref", "fee_claim_ref"):
        value = product.get(key)
        if (isinstance(value, dict) and value.get("custodian_role") == custodian_role
                and value.get("claim_ref") == claim_ref):
            references.append({
                "kind": key, "id": claim_ref, "path": f"{path}.{key}", "product_id": product_id,
                "description": f"{key} of product '{product_id}' names the claim",
                "owner": {"kind": "product", "vendor_id": vendor.get("vendor_id"), "product_id": product_id},
                "current": copy.deepcopy(value), **named})
    target = d.resolve_role_product(doc, product, custodian_role)
    if target is not None:
        row = _find_deposit_row(target[1], product_id, claim_ref)
        if row is not None:
            custodian_id = target[1].get("product_id")
            references.append({
                "kind": "deposit_opening", "id": claim_ref,
                "path": (f"{_product_path(target[0], target[1])}.deposit_opening_balances"
                         f"[{product_id},{claim_ref}]"),
                "product_id": custodian_id,
                "holder_id": product_id,
                "opening_amount": row.get("opening_amount"),
                "description": (f"custodian '{custodian_id}' opens the claim at "
                                f"{row.get('opening_amount')}"),
                "owner": {"kind": "product", "vendor_id": target[0].get("vendor_id"),
                          "product_id": custodian_id},
                "current": copy.deepcopy(row), **named})
    return references


def _claim_key(vendor: dict[str, Any], product: dict[str, Any], custodian_role: Any,
               claim_ref: Any) -> dict[str, Any]:
    return {"vendor_id": vendor.get("vendor_id"), "product_id": product.get("product_id"),
            "custodian_role": custodian_role, "claim_ref": claim_ref}


# The paths of spec 97 §Delete that clear_product_claim does not have, and why.
_CLAIM_PATHS_UNAVAILABLE = {
    "rebind": (
        "the references name this one claim of the product; point them at another claim with "
        "set_settlement_claim_ref, set_fee_claim_ref or set_deposit_opening before the claim is removed"),
    "cascade": (
        "nothing falls with a claim beyond the rows remove_dependents removes, so there is "
        "nothing more for a cascade to delete"),
}


@operation(
    "clear_product_claim",
    group="vendors_products",
    summary=(
        "Remove one claim from a product's claims[]. Refused while the product's settlement or fee "
        "claim ref, or an opening row at the custodian, still names it, unless on_reference is "
        "remove_dependents."
    ),
    params=_product_address({
        "claim_ref": ref("claim", "claim_ref of the entry to remove", **_OF_PRODUCT),
        "custodian_role": ref("role", "custodian_role of the entry to remove",
                              where=CUSTODIAN_ROLE_WHERE, **_OF_PRODUCT),
        "on_reference": enum(
            ("refuse", "remove_dependents"),
            "While references remain: refuse (default, lists them), or remove_dependents (also "
            "removes the claim refs and the custodian's opening row that name the claim)"),
    }),
    required=("product_id", "claim_ref", "custodian_role"),
    codes=("E_CLAIM_REF_INVALID", "E_CLAIM_SOURCE_INVALID"),
)
def clear_product_claim(ctx: OpContext, args: dict[str, Any]) -> None:
    doc = ctx.doc
    vendor, product = _addressed(ctx, args)
    claim_ref, custodian_role = args["claim_ref"], args["custodian_role"]
    product_id = product.get("product_id")
    if not _has_claim(product, custodian_role, claim_ref):
        raise d.not_found("claim", claim_ref, product_id=product_id, custodian_role=custodian_role)
    references = _claim_references(doc, vendor, product, custodian_role, claim_ref)
    mode = args.get("on_reference") or "refuse"
    if references and mode == "refuse":
        raise OperationError(
            "references_remain",
            f"clear_product_claim: claim '{claim_ref}' of product '{product_id}' is still named by "
            + ", ".join(r["path"] for r in references)
            + "; preview again with on_reference: remove_dependents to remove them with the claim",
            details={
                # The shape of every references_remain refusal (spec 97 §Delete).
                "target": {"kind": "claim", **_claim_key(vendor, product, custodian_role, claim_ref)},
                "references": references,
                "choices": ["cancel", "remove_dependents"],
                "unavailable": dict(_CLAIM_PATHS_UNAVAILABLE),
                "also_deletes": [],
                "kind": "claim", "id": claim_ref, "product_id": product_id,
                "codes": ["E_CLAIM_REF_INVALID"]})
    for reference in references:
        if reference["kind"] == "deposit_opening":
            target = d.resolve_role_product(doc, product, custodian_role)
            rows = target[1].get("deposit_opening_balances")
            rows[:] = [r for r in rows if not (isinstance(r, dict) and r.get("holder_id") == product_id
                                               and r.get("claim_ref") == claim_ref)]
            why = (f"opening row of the removed claim (amount {reference['opening_amount']}); "
                   "the custodian's cash is not changed")
        else:
            product.pop(reference["kind"], None)
            why = "it named the removed claim"
        ctx.will_remove(reference["kind"], claim_ref, reference["path"], why)
    product["claims"] = [c for c in product["claims"]
                         if not (isinstance(c, dict) and c.get("custodian_role") == custodian_role
                                 and c.get("claim_ref") == claim_ref)]
    if not product["claims"]:
        del product["claims"]
        if (product.get("product_class") in INSTRUMENT_PRODUCT_CLASSES
                and product.get("balance_container_ref") is not None):
            ctx.note(
                "claims_required",
                f"clear_product_claim: product '{product_id}' names a balance_container_ref and now "
                "declares no claim; an instrument that holds balances needs claims, "
                "settlement_claim_ref and fee_claim_ref",
                product_id=product_id)


def _set_claim_ref(ctx: OpContext, args: dict[str, Any], key: str, op: str) -> None:
    custodian_role, claim_ref, clear = args.get("custodian_role"), args.get("claim_ref"), bool(args.get("clear"))
    if clear:
        if custodian_role is not None or claim_ref is not None:
            raise OperationError(
                "invalid_argument", f"{op}: {key} cannot be set and cleared in one call",
                details={"argument": "clear"})
    else:
        missing = [n for n, v in (("custodian_role", custodian_role), ("claim_ref", claim_ref)) if v is None]
        if missing:
            raise OperationError(
                "missing_argument",
                f"{op}: give custodian_role and claim_ref, or clear: true to remove {key}",
                details={"missing": missing})
    _, product = _addressed(ctx, args)
    if clear:
        if key not in product:
            raise OperationError(
                "nothing_to_change", f"{op}: product '{product.get('product_id')}' has no {key}",
                details={"field": key})
        del product[key]
        if (product.get("product_class") in INSTRUMENT_PRODUCT_CLASSES
                and product.get("balance_container_ref") is not None):
            ctx.note(
                "claim_ref_required",
                f"{op}: product '{product.get('product_id')}' names a balance_container_ref; an "
                f"instrument that holds balances needs {key}",
                product_id=product.get("product_id"), field=key)
        return
    product[key] = {"custodian_role": custodian_role, "claim_ref": claim_ref}
    _defer_claim_ref_check(ctx, product, key, op)


def _claim_ref_params(key: str) -> dict[str, dict[str, Any]]:
    return _product_address({
        "custodian_role": ref(
            "role", f"{key}.custodian_role: the role of the claims[] entry",
            where=CUSTODIAN_ROLE_WHERE, **_OF_PRODUCT),
        "claim_ref": ref(
            "claim", f"{key}.claim_ref: the claim_ref of the claims[] entry", **_OF_PRODUCT),
        "clear": described(BOOLEAN, f"true removes {key} from the product"),
    })


_SET_OR_CLEAR_CLAIM_REF = choice(
    option("set", "custodian_role", "claim_ref"), option("remove", "clear"), required=True)


@operation(
    "set_settlement_claim_ref",
    group="vendors_products",
    summary=(
        "Name the claim that receives a product's settlement payments: settlement_claim_ref "
        "{custodian_role, claim_ref}, matching an entry of its claims[]."
    ),
    params=_claim_ref_params("settlement_claim_ref"),
    required=("product_id",),
    choices=(_SET_OR_CLEAR_CLAIM_REF,),
    companions=("set_product_claim: claims[] must hold the entry after the batch",),
    codes=("E_CLAIM_REF_INVALID", "E_CREDITOR_RECEIPT_MISSING"),
)
def set_settlement_claim_ref(ctx: OpContext, args: dict[str, Any]) -> None:
    _set_claim_ref(ctx, args, "settlement_claim_ref", "set_settlement_claim_ref")


@operation(
    "set_fee_claim_ref",
    group="vendors_products",
    summary=(
        "Name the claim that receives and pays a product's fees: fee_claim_ref "
        "{custodian_role, claim_ref}, matching an entry of its claims[]."
    ),
    params=_claim_ref_params("fee_claim_ref"),
    required=("product_id",),
    choices=(_SET_OR_CLEAR_CLAIM_REF,),
    companions=("set_product_claim: claims[] must hold the entry after the batch",),
    codes=("E_CLAIM_REF_INVALID", "E_CREDITOR_RECEIPT_MISSING"),
)
def set_fee_claim_ref(ctx: OpContext, args: dict[str, Any]) -> None:
    _set_claim_ref(ctx, args, "fee_claim_ref", "set_fee_claim_ref")


def _require_custodian(product: dict[str, Any], op: str) -> None:
    if product.get("product_class") != CUSTODIAN_PRODUCT_CLASS:
        raise OperationError(
            "not_allowed",
            f"{op}: product '{product.get('product_id')}' is a {product.get('product_class')}; "
            f"deposit_opening_balances is authored on a {CUSTODIAN_PRODUCT_CLASS} only",
            details={"fields": ["deposit_opening_balances"],
                     "product_class": product.get("product_class"),
                     "product_id": product.get("product_id"),
                     "codes": ["E_DEPOSIT_OPENING_INVALID"]})


@operation(
    "set_deposit_opening",
    group="vendors_products",
    summary=(
        "Set the opening amount of one claim row at a CustodianProduct (one "
        "deposit_opening_balances row): the claim a product or a Pop holds there."
    ),
    params=_product_address({
        "holder_id": ref("holder", "The product_id or pop_id that holds the claim"),
        "claim_ref": ref(
            "claim", "The holder's claim_ref (a Pop's is own_funds.claim_ref)", holder="holder_id"),
        "opening_amount": described(
            NUMBER,
            "The opening amount of the claim. For a Pop: (1 - cash_share) x own_funds.opening_amount x pop_count"),
        "currency": described(
            STRING, "The row's current currency or money.default_currency when omitted; it must equal the latter"),
    }, classes=(CUSTODIAN_PRODUCT_CLASS,)),
    required=("product_id", "holder_id", "claim_ref", "opening_amount"),
    companions=(
        "set_product_claim (a product holder) or bind_pop_custodian (a Pop holder): the holder "
        "must declare the claim at this custodian after the batch",
        "set_container_opening: the custodian's cash container must cover the sum of its opening rows",
    ),
    codes=(
        "E_DEPOSIT_OPENING_INVALID", "E_CLAIM_REF_INVALID", "E_CLAIM_OPENING_CURRENCY_INVALID",
        "E_POP_CLAIM_OPENING_INVALID", "E_CUSTODIAN_CASH_SHORT",
    ),
)
def set_deposit_opening(ctx: OpContext, args: dict[str, Any]) -> None:
    vendor, custodian = _addressed(ctx, args)
    _require_custodian(custodian, "set_deposit_opening")
    holder_id, claim_ref = args["holder_id"], args["claim_ref"]
    row = _find_deposit_row(custodian, holder_id, claim_ref)
    currency = d.require_currency(
        ctx.doc, args.get("currency") or (row or {}).get("currency"),
        f"set_deposit_opening: opening claim row ({holder_id}, {claim_ref})")
    if row is None:
        # Created when absent or null; a value of another type is not replaced.
        rows = d.child(
            custodian, "deposit_opening_balances", kind=list, create=True,
            path=f"{_product_path(vendor, custodian)}.deposit_opening_balances")
        row = {"holder_id": holder_id, "claim_ref": claim_ref}
        rows.append(row)
    row["opening_amount"] = args["opening_amount"]
    row["currency"] = currency
    _defer_deposit_check(
        ctx, custodian, holder_id, claim_ref, "set_deposit_opening", ctx.fact_named_by_caller)


@operation(
    "clear_deposit_opening",
    group="vendors_products",
    summary=(
        "Remove one opening claim row from a custodian (deposit_opening_balances); the claim then "
        "opens at zero. The custodian's cash is not changed."
    ),
    params=_product_address({
        "holder_id": ref("holder", "holder_id of the row to remove"),
        "claim_ref": ref(
            "claim", "claim_ref of the row to remove: a claim of the holder that has an opening row",
            where={"has_opening": True}, holder="holder_id"),
    }, classes=(CUSTODIAN_PRODUCT_CLASS,)),
    required=("product_id", "holder_id", "claim_ref"),
    codes=("E_CLAIM_REF_INVALID", "E_POP_CLAIM_OPENING_INVALID", "E_DEPOSIT_OPENING_INVALID"),
)
def clear_deposit_opening(ctx: OpContext, args: dict[str, Any]) -> None:
    _, product = _addressed(ctx, args)
    row = _find_deposit_row(product, args["holder_id"], args["claim_ref"])
    if row is None:
        raise d.not_found("deposit opening", f"{args['holder_id']}/{args['claim_ref']}",
                          product_id=product.get("product_id"), holder_id=args["holder_id"],
                          claim_ref=args["claim_ref"])
    rows = product["deposit_opening_balances"]
    rows[:] = [r for r in rows if r is not row]
    # A custodian keeps the key as a list. On any other class the key itself
    # is the error (E_DEPOSIT_OPENING_INVALID), so the last row takes it away.
    if not rows and product.get("product_class") != CUSTODIAN_PRODUCT_CLASS:
        del product["deposit_opening_balances"]

