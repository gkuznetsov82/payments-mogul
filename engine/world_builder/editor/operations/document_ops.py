"""Document and scenario operations (spec 97 §Document and scenario).

`set_scenario`, `set_simulation`, `set_control_defaults`, `set_money`,
`set_currency_catalog`, `set_fx`, `set_mal`.

Each writes fields chapter 40 defines. A value the loader would reject is
still written (a draft may be invalid) unless the spec fixes it: `scenario.id`,
`agent_method_order` and `agent_iteration_policy` are not arguments at all.

A section the draft holds as something other than a mapping is never
overwritten: the operation is refused and names the section. `remove` on the
optional sections (`money`, `currency_catalog`, `fx`) takes such a section out.
`remove` is given alone: with another argument the call is refused, so no
value is dropped without a word.

Every nested object an operation takes has the fixed key set of its config
model (`engine/config/models.py`): a key the model does not define is refused
(`unknown_argument`), never written. The one free-form mapping is
`country_provider_map` of a Frankfurter source, a country-to-provider map.
"""

from __future__ import annotations

from typing import Any

from engine.world_builder.editor import document as d
from engine.world_builder.editor.errors import OperationError
from engine.world_builder.editor.registry import (
    BOOLEAN, INTEGER, STRING, OpContext, any_of, array_of, choice, described, enum, mapping_of,
    operation, option,
)

_ROUNDING_MODES = ("half_up", "half_even", "down", "up", "floor", "ceiling")
_SCENARIO_ID = "prototype_vendor_pop_v1"
#: Optional scenario fields `set_scenario` can take out again (spec 40).
_SCENARIO_CLEARABLE = ("start_date",)


def _clear_list(args: dict[str, Any], op: str) -> list[str]:
    """The `clear` argument; a field is not both set and cleared in one call."""
    clear = list(args.get("clear") or [])
    both = [name for name in clear if args.get(name) is not None]
    if both:
        raise OperationError(
            "invalid_argument", f"{op}: {both} cannot be both set and cleared",
            details={"argument": "clear", "fields": both})
    return clear


def _remove_alone(args: dict[str, Any], op: str) -> bool:
    """Whether the call removes the section. `remove` takes no other argument:
    a value given beside it would be ignored, so the call is refused."""
    if not args.get("remove"):
        return False
    others = sorted(name for name, value in args.items() if name != "remove" and value is not None)
    if others:
        raise OperationError(
            "invalid_argument",
            f"{op}: remove takes no other argument, got {others}; the section is removed whole",
            details={"argument": "remove", "fields": others})
    return True


def _deposit_opening_rows(doc: dict[str, Any]) -> list[str]:
    """Paths of the `deposit_opening_balances[]` rows the document authors, on
    whichever product authors them."""
    found: list[str] = []
    for vendor, product in d.iter_products(doc):
        rows = product.get("deposit_opening_balances")
        where = (f"world.vendor_agents[{vendor.get('vendor_id')}].products[{product.get('product_id')}]"
                 ".deposit_opening_balances")
        found += [f"{where}[{index}]" for index, row in enumerate(rows if isinstance(rows, list) else [])
                  if isinstance(row, dict)]
    return found


def _pop_money_objects(doc: dict[str, Any]) -> list[str]:
    """Paths of the Pop money fields the document authors as money objects."""
    found: list[str] = []
    for pop in d.pops(doc):
        if not isinstance(pop, dict):
            continue
        where = f"world.pops[{pop.get('pop_id')}]"
        if isinstance(pop.get("daily_transact_amount"), dict):
            found.append(f"{where}.daily_transact_amount")
        own = pop.get("own_funds")
        if isinstance(own, dict):
            found += [f"{where}.own_funds.{key}" for key in ("opening_amount", "daily_income")
                      if isinstance(own.get(key), dict)]
        for list_key, keys in (("product_links", ("load_target_amount", "opening_balance")),
                               ("spending_needs", ("avg_ticket",))):
            rows = pop.get(list_key)
            for index, row in enumerate(rows if isinstance(rows, list) else []):
                if isinstance(row, dict):
                    found += [f"{where}.{list_key}[{index}].{key}" for key in keys
                              if isinstance(row.get(key), dict)]
    return found


@operation(
    "set_scenario",
    group="document",
    summary="Set scenario seed, market_id and start_date. scenario.id stays prototype_vendor_pop_v1.",
    params={
        "seed": described(INTEGER, "scenario.seed"),
        "market_id": described(STRING, "scenario.market_id"),
        "start_date": described(STRING, "scenario.start_date: 'today' or YYYY-MM-DD"),
        "clear": array_of(
            enum(_SCENARIO_CLEARABLE), "Optional fields to remove from the scenario: start_date"),
    },
    codes=("E_SCENARIO_ID_UNSUPPORTED", "E_START_DATE_INVALID"),
)
def set_scenario(ctx: OpContext, args: dict[str, Any]) -> None:
    fields = ("seed", "market_id", "start_date")
    clear = _clear_list(args, "set_scenario")
    if not clear:
        d.require_any(args, fields, "set_scenario")
    scenario = d.section(ctx.doc, "scenario", create=True)
    # The only scenario the loader supports; the editor always writes it.
    scenario["id"] = _SCENARIO_ID
    d.set_fields(scenario, args, fields)
    for name in clear:
        scenario.pop(name, None)
    ctx.doc.setdefault("config_version", "v0")


@operation(
    "set_simulation",
    group="document",
    summary=(
        "Set tick pacing, intake window, history depths, rounding and amount_scale_dp. "
        "agent_method_order stays [Onboard, Transact]; agent_iteration_policy stays stable_sorted_ids."
    ),
    params={
        "tick_wall_clock_base_ms": described(INTEGER, "Total wall-clock duration of one tick at 1x; 0 disables pacing"),
        "intake_window_ms": described(INTEGER, "Command intake window at the start of the tick (>= 1, <= the tick total)"),
        "debug_history_max_ticks": described(INTEGER, "Committed ticks of stream events the server retains"),
        "debug_history_default_ticks": described(INTEGER, "History depth a client uses by default (<= max)"),
        "count_rounding_mode": enum(_ROUNDING_MODES, "simulation.count_rounding_mode"),
        "amount_rounding_mode": enum(_ROUNDING_MODES, "simulation.amount_rounding_mode"),
        "amount_scale_dp": described(INTEGER, "Decimal places of emitted amounts (>= 0)"),
    },
    codes=(
        "E_METHOD_ORDER_INVALID", "E_DEBUG_WINDOW_INVALID", "E_INTAKE_WINDOW_INVALID",
        "E_TICK_WALL_CLOCK_INVALID", "E_INTAKE_EXCEEDS_TICK", "E_ROUNDING_MODE_INVALID",
        "E_AMOUNT_SCALE_INVALID",
    ),
)
def set_simulation(ctx: OpContext, args: dict[str, Any]) -> None:
    fields = (
        "tick_wall_clock_base_ms", "intake_window_ms", "debug_history_max_ticks",
        "debug_history_default_ticks", "count_rounding_mode", "amount_rounding_mode",
        "amount_scale_dp",
    )
    d.require_any(args, fields, "set_simulation")
    simulation = d.section(ctx.doc, "simulation", create=True)
    d.set_fields(simulation, args, fields)
    simulation["agent_method_order"] = ["Onboard", "Transact"]
    simulation["agent_iteration_policy"] = "stable_sorted_ids"


@operation(
    "set_control_defaults",
    group="document",
    summary="Set control_defaults.accepting_onboard and accepting_transact.",
    params={
        "accepting_onboard": described(BOOLEAN, "control_defaults.accepting_onboard"),
        "accepting_transact": described(BOOLEAN, "control_defaults.accepting_transact"),
    },
)
def set_control_defaults(ctx: OpContext, args: dict[str, Any]) -> None:
    fields = ("accepting_onboard", "accepting_transact")
    d.require_any(args, fields, "set_control_defaults")
    d.set_fields(d.section(ctx.doc, "control_defaults", create=True), args, fields)


@operation(
    "set_money",
    group="document",
    summary="Set money.default_currency, amount_rounding_mode and enforce_money_object.",
    params={
        "default_currency": described(
            STRING,
            "money.default_currency: ISO 4217 alpha-3 code. Required while the document has no "
            "money section yet"),
        "amount_rounding_mode": enum(_ROUNDING_MODES, "money.amount_rounding_mode"),
        "enforce_money_object": described(BOOLEAN, "money.enforce_money_object"),
        "remove": described(BOOLEAN, "true removes the money section"),
    },
    companions=(
        "money.default_currency is required once the money section exists; a first "
        "set_money must give it",
        "remove is given alone, and is refused while a Pop money field is authored as a money "
        "object {amount, currency} or a product authors a deposit_opening_balances[] row: "
        "both need money.default_currency",
    ),
    codes=(
        "E_DEFAULT_CURRENCY_INVALID", "E_ROUNDING_MODE_INVALID",
        "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
        "E_CLAIM_OPENING_CURRENCY_INVALID",
    ),
)
def set_money(ctx: OpContext, args: dict[str, Any]) -> None:
    if _remove_alone(args, "set_money"):
        if "money" in ctx.doc:
            del ctx.doc["money"]
            ctx.defer(_check_money_not_needed)
        return
    fields = ("default_currency", "amount_rounding_mode", "enforce_money_object")
    d.require_any(args, fields, "set_money")
    if ctx.doc.get("money") is None and args.get("default_currency") is None:
        raise OperationError(
            "missing_companion",
            "set_money: the document has no money section yet, and money.default_currency "
            "is required in it; give default_currency",
            details={"missing": ["default_currency"]})
    d.set_fields(d.section(ctx.doc, "money", create=True), args, fields)


def _check_money_not_needed(doc: dict[str, Any]) -> None:
    """After the batch: a document left with no money section authors no Pop
    money field as a money object (spec 50 `E_AMOUNT_CURRENCY_WITHOUT_MONEY`)
    and no custodian opening row, which carries a currency (spec 50
    `E_CLAIM_OPENING_CURRENCY_INVALID`)."""
    if doc.get("money") is not None:
        return  # a later operation of the batch added the section again
    fields = _pop_money_objects(doc)
    rows = _deposit_opening_rows(doc)
    rows_text = (f"{len(rows)} deposit_opening_balances[] row(s) are authored (first: {rows[0]}); "
                 "an opening claim row needs money.default_currency") if rows else ""
    if fields:
        details: dict[str, Any] = {"fields": fields, "codes": ["E_AMOUNT_CURRENCY_WITHOUT_MONEY"]}
        if rows:
            details["deposit_opening_rows"] = rows
        raise OperationError(
            "not_allowed",
            f"set_money: the money section cannot be removed while {len(fields)} Pop money "
            f"field(s) are authored as money objects {{amount, currency}} (first: {fields[0]}); "
            "a money object needs money.default_currency"
            + (f". Also {rows_text}" if rows else ""),
            details=details)
    if rows:
        raise OperationError(
            "not_allowed",
            f"set_money: the money section cannot be removed while {rows_text}",
            details={"fields": rows, "codes": ["E_CLAIM_OPENING_CURRENCY_INVALID"]})


@operation(
    "set_currency_catalog",
    group="document",
    summary="Set the currency catalog source: local file path and format, and the local-overrides flag.",
    params={
        "path": described(
            STRING,
            "currency_catalog.local_file.path. Required while the document has no "
            "currency_catalog section yet"),
        "format": enum(("yaml", "json"), "currency_catalog.local_file.format"),
        "allow_local_overrides": described(BOOLEAN, "currency_catalog.allow_local_overrides"),
        "remove": described(BOOLEAN, "true removes the currency_catalog section"),
    },
    companions=("a first set_currency_catalog must give path", "remove is given alone"),
    codes=("E_CURRENCY_CATALOG_FORMAT_INVALID",),
)
def set_currency_catalog(ctx: OpContext, args: dict[str, Any]) -> None:
    if _remove_alone(args, "set_currency_catalog"):
        ctx.doc.pop("currency_catalog", None)
        return
    d.require_any(args, ("path", "format", "allow_local_overrides"), "set_currency_catalog")
    if ctx.doc.get("currency_catalog") is None and args.get("path") is None:
        raise OperationError(
            "missing_companion",
            "set_currency_catalog: the document has no currency_catalog yet; give path",
            details={"missing": ["path"]})
    catalog = d.section(ctx.doc, "currency_catalog", create=True)
    catalog["source_type"] = "local_file"
    local = d.child(catalog, "local_file", path="currency_catalog.local_file", create=True)
    d.set_fields(local, args, ("path", "format"))
    d.set_fields(catalog, args, ("allow_local_overrides",))


#: `fx.sources.local_file` (config model `FXLocalFileSource`).
_FX_LOCAL_FILE = {
    "type": "object",
    "properties": {
        "enabled": described(BOOLEAN, "fx.sources.local_file.enabled"),
        "path": described(STRING, "fx.sources.local_file.path"),
        "format": enum(("yaml", "json", "csv"), "fx.sources.local_file.format"),
    },
    "required": ["path"],
    "additionalProperties": False,
}
#: One `fx.frankfurter_sources[]` entry (config model `FrankfurterSourceConfig`).
_FRANKFURTER_SOURCE = {
    "type": "object",
    "description": "One Frankfurter source",
    "properties": {
        "source_id": described(STRING, "The id fx.source_refs names the source by"),
        "enabled": described(BOOLEAN, "fx.frankfurter_sources[].enabled"),
        "base_url": described(STRING, "fx.frankfurter_sources[].base_url"),
        "base_country": described(STRING, "ISO 3166-1 alpha-2"),
        # A map whose keys are country codes the author chooses.
        "country_provider_map": mapping_of(
            described(STRING, "The provider name for that country"),
            "country code -> provider name",
            key=described(STRING, "ISO 3166-1 alpha-2 country code")),
        "default_provider": described(STRING, "The provider of a country the map does not name"),
    },
    "required": ["source_id", "base_country"],
    "additionalProperties": False,
    # The loader reports a source with neither (E_FRANKFURTER_PROVIDER_UNRESOLVED).
    "x-any-of": [any_of(
        "country_provider_map", "default_provider",
        text="A Frankfurter source needs a country_provider_map or a default_provider")],
}


@operation(
    "set_fx",
    group="document",
    summary="Set fx: source_policy, the local file source, Frankfurter sources and source_refs.",
    params={
        "source_policy": enum(
            ("local_only", "frankfurter_only", "local_override_then_frankfurter"),
            "fx.source_policy. Required while the document has no fx section yet"),
        "local_file": described(_FX_LOCAL_FILE, "fx.sources.local_file (replaces the current one)"),
        "clear_local_file": described(BOOLEAN, "true removes fx.sources.local_file"),
        "frankfurter_sources": array_of(
            _FRANKFURTER_SOURCE, "fx.frankfurter_sources (replaces the whole list)"),
        "source_refs": array_of(
            described(STRING, "source_id of one Frankfurter source"),
            "fx.source_refs (replaces the whole list; [] removes it)"),
        "remove": described(BOOLEAN, "true removes the fx section"),
    },
    choices=(choice(option("set", "local_file"), option("remove", "clear_local_file")),),
    companions=(
        "a first set_fx must give source_policy",
        "remove is given alone; local_file and clear_local_file are not given together",
    ),
    codes=(
        "E_FX_POLICY_INVALID", "E_FX_LOCAL_FORMAT_INVALID", "E_FX_SOURCE_DUPLICATE",
        "E_FX_SOURCE_REF_NOT_FOUND", "E_FX_POLICY_SOURCE_MISMATCH",
        "E_FRANKFURTER_PROVIDER_UNRESOLVED", "E_COUNTRY_CODE_INVALID",
    ),
)
def set_fx(ctx: OpContext, args: dict[str, Any]) -> None:
    if _remove_alone(args, "set_fx"):
        ctx.doc.pop("fx", None)
        return
    if args.get("clear_local_file") and args.get("local_file") is not None:
        raise OperationError(
            "invalid_argument", "set_fx: ['local_file'] cannot be both set and cleared",
            details={"argument": "clear_local_file", "fields": ["local_file"]})
    d.require_any(
        args,
        ("source_policy", "local_file", "clear_local_file", "frankfurter_sources", "source_refs"),
        "set_fx")
    if ctx.doc.get("fx") is None and args.get("source_policy") is None:
        raise OperationError(
            "missing_companion",
            "set_fx: the document has no fx section yet, and fx.source_policy is required "
            "in it; give source_policy",
            details={"missing": ["source_policy"]})
    fx = d.section(ctx.doc, "fx", create=True)
    d.set_fields(fx, args, ("source_policy", "frankfurter_sources"))
    if args.get("local_file") is not None:
        sources = d.child(fx, "sources", path="fx.sources", create=True)
        sources["local_file"] = dict(args["local_file"])
    if args.get("clear_local_file"):
        sources = fx.get("sources")
        if isinstance(sources, dict):
            sources.pop("local_file", None)
            if not sources:
                fx.pop("sources", None)
    if args.get("source_refs") is not None:
        if args["source_refs"]:
            fx["source_refs"] = list(args["source_refs"])
        else:
            fx.pop("source_refs", None)


@operation(
    "set_mal",
    group="document",
    summary="Rename MAL (Market At Large): world.mal.mal_id and mal_label. MAL is never created or removed.",
    params={
        "mal_id": described(STRING, "world.mal.mal_id; must differ from every vendor_id"),
        "mal_label": described(STRING, "world.mal.mal_label"),
    },
    codes=("E_MAL_ID_INVALID",),
)
def set_mal(ctx: OpContext, args: dict[str, Any]) -> None:
    d.require_any(args, ("mal_id", "mal_label"), "set_mal")
    new_id = args.get("mal_id")
    if new_id is not None:
        if not new_id.strip():
            raise OperationError(
                "invalid_argument", "set_mal: mal_id must not be empty",
                details={"argument": "mal_id", "codes": ["E_MAL_ID_INVALID"]})
        if d.find_vendor(ctx.doc, new_id) is not None:
            raise OperationError(
                "id_in_use", f"set_mal: '{new_id}' is a vendor_id; MAL is not a vendor",
                details={"kind": "vendor", "id": new_id, "codes": ["E_MAL_ID_INVALID"]})
    mal = d.child(d.world(ctx.doc, create=True), "mal", path="world.mal", create=True)
    d.set_fields(mal, args, ("mal_id", "mal_label"))
