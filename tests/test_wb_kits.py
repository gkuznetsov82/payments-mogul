"""World Builder editor: the kits (spec 97 §Kits, §Money facts the editor must
be able to name; ADR-0012 decisions 7 and 13; handoff 98).

A kit is a named batch of primitive operations. These tests hold that:

- acceptance criterion 3: the kits, applied to the blank `v3_runtime`
  skeleton with ids of the test's own choosing, produce a document the loader
  accepts, straight to the instrument and through the four-party card path;
- the kit-built world runs: 40 ticks, loads settle, spend is accepted;
- acceptance criterion 4: a batch that omits a Pop's claim opening is refused
  and the document is unchanged;
- each kit expands to registered primitives only, names its money with the
  five facts of spec 97, refuses a missing money fact by name before anything
  is applied, notes every suggested default, and is refused `id_in_use` when
  applied twice;
- no kit module contains an id of a shipped world;
- acceptance criterion 2: every kit runs on
  `configs/prototype_v3_runtime_example.yaml`, applied and still valid or
  refused with a named reason;
- the catalog marks of a kit are true (spec 97 §Kits, §Editor UI, criterion
  27): every money fact a kit always requires is marked and refused by name
  when omitted, a fact required only sometimes carries its case, every id a
  kit reads from the draft is marked, and every argument has a control at
  every depth; the destination of a channel or a path sink is a choice that
  marks the selector a bound role needs; the pickers of a purchase or refund
  id offer the ids of their own direction;
- a value a kit reads from the draft is noted with where it was read: the
  route, the product or the profile;
- the scheme's container opening is named once, and the `Refund settlement`
  fact says what the engine does on a net-refund day;
- handoff 105 (ADR-0012 decisions 32-38): the purchase and refund ids of an
  issuer profile follow the engine (a debit of `customer_funds` onto any
  ledger, an id the profile forwards), and the mismatch report follows what a
  run posts; an omitted authorization id is chosen from the destination's
  unused incoming ids, asked for when they give no single answer, and the
  kit's suggestion is used and declared only on a destination that declares
  none; the issuer kit binds the roles a fee or a settlement demand on a
  route reads from the instrument, and declares the ids it posts on, so that
  an issuer built before any channel loads; two role arguments of one new
  party that resolve to one name are refused and both are named; the
  issuer-profile, funding-rail and custodian pickers carry the marks that
  narrow them.

The ids of the kit-built worlds below are this file's own. The ids used with
the default config are the ids of that config.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from engine.config import models
from engine.config.loader import load_config_from_string
from engine.simulation.engine import SimulationEngine
from engine.world_builder.editor import catalog_refs
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
from engine.world_builder.editor import routes
from engine.world_builder.editor.errors import EditorError, OperationError
from engine.world_builder.editor.operations import kit_profiles, kits
from engine.world_builder.editor.session import SessionStore
from engine.world_builder.editor.templates import BLANK_V3
from engine.world_builder.validation import validate_yaml_string

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"

KITS = (
    "kit_custodian_bank", "kit_prepaid_issuer", "kit_funding_rail", "kit_path_sink",
    "kit_channel", "kit_four_party_card_path", "kit_bank_pop", "kit_attach_instrument",
    "kit_attach_channel",
)
MONEY_FACT_FIELDS = ("profile_and_field", "holder", "opening_amount", "payment_source",
                     "runtime_resolution")

# ------------------------------------------------- the ids of the kit worlds

BANK_V, BANK = "v_harbor_bank", "p_harbor_deposits"
RAIL_V, RAIL = "v_wire", "p_wire"
ISSUER_V, CARD, CARD_PROFILE = "v_lark", "p_lark_card", "lark_card_profile"
SHOPS_V, SHOPS = "v_shops", "p_shops"
POP = "pop_readers"
PREPAID = "RetailPayment-Card-Prepaid"
NEED = {"geography": "domestic", "category": "books", "presence": "in_person"}
CODING = {"default": {"mcc": "5942", "threeds_rate": 0.0}}


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def run(doc: dict[str, Any], *operations: dict[str, Any]) -> registry.OpContext:
    return registry.run_batch(doc, list(operations))


def refused(doc: dict[str, Any], *operations: dict[str, Any]) -> OperationError:
    """The refusal of a batch; the submitted document is left as it was."""
    before = copy.deepcopy(doc)
    with pytest.raises(OperationError) as caught:
        registry.run_batch(doc, list(operations))
    assert doc == before
    return caught.value


def without(operation: dict[str, Any], *keys: str, **changed: Any) -> dict[str, Any]:
    """A copy of an operation with arguments dropped and others replaced."""
    args = {k: copy.deepcopy(v) for k, v in operation["args"].items() if k not in keys}
    args.update(changed)
    return {"op": operation["op"], "args": args}


def blank() -> dict[str, Any]:
    return d.parse_yaml(BLANK_V3)


def report(doc: dict[str, Any]):
    return validate_yaml_string(d.dump_yaml(doc))


def assert_accepted(doc: dict[str, Any]) -> list[str]:
    """The loader accepts the document. Returns its warning codes."""
    result = report(doc)
    warnings = [(w.code, w.message) for w in result.warnings]
    assert result.valid, {"errors": [(e.code, e.message) for e in result.errors],
                          "warnings": warnings}
    return [code for code, _ in warnings]


# The kit operations of the world that routes a Spend straight to the instrument.

CUSTODIAN_OP = op(
    "kit_custodian_bank", vendor_id=BANK_V, product_id=BANK,
    pipeline_profile_id="harbor_bank_profile", cash_opening_amount=0)
RAIL_OP = op(
    "kit_funding_rail", vendor_id=RAIL_V, product_id=RAIL, pipeline_profile_id="wire_profile",
    settlement_opening_amount=0,
    load_fee={"count_cost": {"amount": 0.05}, "payer_role": "ctx.instrument"},
    withdraw_fee={"amount_percentage": 0.001, "payer_role": "ctx.instrument"})
ISSUER_OP = op(
    "kit_prepaid_issuer", vendor_id=ISSUER_V, product_id=CARD, pipeline_profile_id=CARD_PROFILE,
    funding_rail_product={"product_id": RAIL}, correspondent_product={"product_id": BANK},
    customer_funds_cash_opening_amount=0, settlement_claim_opening_amount=50000,
    fee_claim_opening_amount=1000, top_up_backing_cash=True)
CHANNEL_OP = op(
    "kit_channel", vendor_id=SHOPS_V, product_id=SHOPS, pipeline_profile_id="shops_profile",
    accepted_instrument_classes=[PREPAID], message_pattern="single_message",
    served_needs=[NEED], coding_table=CODING, destination_role="ctx.instrument")
POP_OP = op(
    "create_pop", pop_id=POP, pop_label="Readers", pop_count=1000, daily_onboard=0.1,
    daily_active=0.5, daily_transact_amount=20, refund_to_purchase_ratio=0.02,
    own_funds={"opening_amount": 100, "daily_income": 10},
    spending_needs=[{**NEED, "share": 1.0, "avg_ticket": 10}])
BANK_POP_OP = op(
    "kit_bank_pop", pop_id=POP, custodian_product={"product_id": BANK}, cash_share=0.25,
    top_up_backing_cash=True)
ATTACH_CARD_OP = op(
    "kit_attach_instrument", pop_id=POP, product_id=CARD, load_target_amount=50,
    opening_balance=2000, loads_per_month=4, top_up_backing_cash=True)
ATTACH_SHOPS_OP = op("kit_attach_channel", pop_id=POP, product_id=SHOPS, spend_share=1.0)

DIRECT_WORLD = (CUSTODIAN_OP, RAIL_OP, ISSUER_OP, CHANNEL_OP, POP_OP, BANK_POP_OP,
                ATTACH_CARD_OP, ATTACH_SHOPS_OP)

# The other two kits, each on a document that already has the issuer.

PATH_SINK_OP = op(
    "kit_path_sink", vendor_id="v_switch", product_id="p_switch", pipeline_profile_id="switch_profile",
    forwards=[{"intent_id": "Switch-Purchase", "outgoing_intent_id": "Purchase"},
              {"intent_id": "Switch-Refund", "outgoing_intent_id": "Refund"}],
    destination_role="ctx.instrument",
    fee={"count_cost": {"amount": 0.02}, "payer_role": "ctx.instrument",
         "trigger_ids": ["Switch-Purchase"]},
    receipt_opening_amount=0)
FOUR_PARTY_OP = op(
    "kit_four_party_card_path",
    channel=dict(vendor_id=SHOPS_V, product_id=SHOPS, pipeline_profile_id="shops_profile",
                 accepted_instrument_classes=[PREPAID], message_pattern="dual_message",
                 capture_delay_days=1, served_needs=[NEED], coding_table=CODING),
    acquirer=dict(vendor_id="v_acq", product_id="p_acq", pipeline_profile_id="acq_profile"),
    scheme=dict(vendor_id="v_net", product_id="p_net", pipeline_profile_id="net_profile",
                fee={"amount_percentage": 0.002, "payer_role": "ctx.instrument"},
                settlement_opening_amount=0),
    processor=dict(vendor_id="v_proc", product_id="p_proc", pipeline_profile_id="proc_profile"),
    instrument_profile_id=CARD_PROFILE)

# The second world: a dual-message channel behind acquirer, scheme and processor,
# an issuer that names its own spend and refund ids, and a Pop that also withdraws.
PATH_ISSUER_OP = without(ISSUER_OP, spend_intent_id="Card-Purchase", refund_intent_id="Card-Refund")
PATH_WORLD = (
    without(CUSTODIAN_OP, cash_opening_amount=200000),
    without(RAIL_OP, names={"withdraw_payout_intent_id": "Cash-Out"}),
    without(PATH_ISSUER_OP, "top_up_backing_cash", customer_funds_cash_opening_amount=30000),
    FOUR_PARTY_OP, POP_OP,
    without(BANK_POP_OP, "top_up_backing_cash"),
    without(ATTACH_CARD_OP, "top_up_backing_cash", withdraws_per_month=1),
    ATTACH_SHOPS_OP,
)

# Each kit with the operations that build the document it is applied to.
KIT_CASES: dict[str, tuple[tuple[dict[str, Any], ...], dict[str, Any]]] = {
    "kit_custodian_bank": ((), CUSTODIAN_OP),
    "kit_funding_rail": (DIRECT_WORLD[:1], RAIL_OP),
    "kit_prepaid_issuer": (DIRECT_WORLD[:2], ISSUER_OP),
    "kit_channel": (DIRECT_WORLD[:3], CHANNEL_OP),
    "kit_path_sink": (DIRECT_WORLD[:3], PATH_SINK_OP),
    "kit_four_party_card_path": (DIRECT_WORLD[:3], FOUR_PARTY_OP),
    "kit_bank_pop": (DIRECT_WORLD[:5], BANK_POP_OP),
    "kit_attach_instrument": (DIRECT_WORLD[:6], ATTACH_CARD_OP),
    "kit_attach_channel": (DIRECT_WORLD[:7], ATTACH_SHOPS_OP),
}


def staged(kit: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The document a kit is applied to, and the kit operation."""
    setup, kit_op = KIT_CASES[kit]
    doc = blank()
    if setup:
        doc = run(doc, *setup).doc
    return doc, kit_op


def world(operations: tuple[dict[str, Any], ...]) -> dict[str, Any]:
    return run(blank(), *operations).doc


def notes_of(ctx: registry.OpContext, kind: str) -> list[dict[str, Any]]:
    return [note for note in ctx.notes if note["kind"] == kind]


def suggested_fields(ctx: registry.OpContext) -> dict[str, Any]:
    return {note["field"]: note["value"] for note in notes_of(ctx, "default_applied")
            if note.get("field") is not None}


def fact_amounts(ctx: registry.OpContext) -> set[str]:
    return {fact["amount"] for fact in ctx.money_facts}


def profile(doc: dict[str, Any], profile_id: str) -> dict[str, Any]:
    return d.require_profile(doc, profile_id)


def product(doc: dict[str, Any], product_id: str) -> dict[str, Any]:
    return d.require_product(doc, product_id)[1]


# ==================================================================== catalog


def test_every_kit_is_in_the_catalog_with_its_shape_and_what_it_authors():
    catalog = {entry["name"]: entry for entry in registry.catalog()}
    assert {name for name, entry in catalog.items() if entry["kit"]} == set(KITS)
    for name in KITS:
        entry = catalog[name]
        assert entry["group"] == "kits"
        assert entry["shape"] and entry["authors"] and entry["summary"]
        assert entry["required_companions"] and entry["validation_codes"]
        for key, schema in entry["arguments"]["properties"].items():
            assert schema.get("description"), f"{name}.{key} has no description"


def test_kit_ids_are_required_arguments_and_money_facts_are_not():
    """An id is an argument the author gives. A money fact is checked by the
    kit, so that it is refused as `missing_money_fact`, not `missing_argument`."""
    for name in ("kit_custodian_bank", "kit_prepaid_issuer", "kit_funding_rail", "kit_path_sink",
                 "kit_channel"):
        required = registry.get_spec(name).required
        assert {"vendor_id", "product_id", "pipeline_profile_id"} <= set(required)
    money = {
        "kit_custodian_bank": ("cash_opening_amount", "currency"),
        "kit_funding_rail": ("settlement_opening_amount", "currency", "load_fee", "withdraw_fee"),
        "kit_prepaid_issuer": ("customer_funds_cash_opening_amount", "settlement_claim_opening_amount",
                               "fee_claim_opening_amount", "correspondent_product", "currency",
                               "top_up_backing_cash"),
        "kit_path_sink": ("receipt_opening_amount", "fee", "currency"),
        "kit_bank_pop": ("cash_share", "custodian_product", "top_up_backing_cash"),
        "kit_attach_instrument": ("load_target_amount", "opening_balance", "top_up_backing_cash"),
    }
    for name, arguments in money.items():
        spec = registry.get_spec(name)
        for argument in arguments:
            assert argument in spec.params, (name, argument)
            assert argument not in spec.required, (name, argument)


# ------------------------------------------------ the catalog marks of a kit
#
# Spec 97 §Kits and §Editor UI: a kit form is generated from the catalog, so
# the catalog says which arguments are money facts, which are read from the
# draft when omitted, and what control each argument takes.


def marks(kit: str, key: str) -> dict[str, Any]:
    """Argument path -> the annotation `key`, for every schema of a kit that
    carries it. `*` is a value of a map with authored keys, `[]` a list item."""
    found: dict[str, Any] = {}

    def walk(path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        if key in schema:
            found[path] = schema[key]
        for name, sub in (schema.get("properties") or {}).items():
            walk(f"{path}.{name}", sub)
        if isinstance(schema.get("additionalProperties"), dict):
            walk(f"{path}.*", schema["additionalProperties"])
        walk(f"{path}[]", schema.get("items"))

    for name, schema in registry.get_spec(kit).params.items():
        walk(name, schema)
    return found


def schema_at(kit: str, path: str) -> dict[str, Any]:
    """The schema of an argument of a kit by its dotted path. A key of a map
    with authored keys leads to the map itself: its mark is about every key."""
    names = path.split(".")
    schema = registry.get_spec(kit).params[names[0]]
    for name in names[1:]:
        if name in (schema.get("properties") or {}):
            schema = schema["properties"][name]
        else:
            assert isinstance(schema.get("additionalProperties"), dict), (kit, path)
            return schema
    return schema


# The money facts a kit refuses to go without, whatever else is given. A fact
# inside a fee is required once the fee is given.
ALWAYS_FACTS: dict[str, dict[str, str]] = {
    "kit_custodian_bank": {"cash_opening_amount": "Custodian cash"},
    "kit_funding_rail": {"settlement_opening_amount": "Path-sink or rail vault",
                         "load_fee.payer_role": "Fee", "withdraw_fee.payer_role": "Fee"},
    "kit_prepaid_issuer": {"correspondent_product": "Issuer settlement claim",
                           "customer_funds_cash_opening_amount": "Issuer customer-funds cash",
                           "settlement_claim_opening_amount": "Issuer settlement claim",
                           "fee_claim_opening_amount": "Issuer fee claim"},
    "kit_path_sink": {"fee.payer_role": "Fee"},
    "kit_channel": {},
    "kit_four_party_card_path": {"scheme.settlement_opening_amount": "Scheme settlement container",
                                 "acquirer.fee.payer_role": "Fee", "scheme.fee.payer_role": "Fee",
                                 "processor.fee.payer_role": "Fee"},
    "kit_bank_pop": {"custodian_product": "Pop bank claim", "cash_share": "Pop cash"},
    "kit_attach_instrument": {"load_target_amount": "Load", "opening_balance": "Instrument opening balance"},
    "kit_attach_channel": {},
}
# The money facts required only in some cases, with a word of the case.
CONDITIONAL_FACTS: dict[str, dict[str, str]] = {
    "kit_custodian_bank": {"currency": "no money.default_currency"},
    "kit_funding_rail": {"currency": "no money.default_currency"},
    "kit_prepaid_issuer": {"currency": "no money.default_currency", "top_up_backing_cash": "does not cover"},
    "kit_path_sink": {"receipt_opening_amount": "with a fee", "currency": "with a fee"},
    "kit_channel": {},
    "kit_four_party_card_path": {
        "acquirer.receipt_opening_amount": "with a fee", "acquirer.currency": "with a fee",
        "processor.receipt_opening_amount": "with a fee", "processor.currency": "with a fee",
        "scheme.currency": "no money.default_currency"},
    "kit_bank_pop": {"opening_amount": "has no own_funds.opening_amount",
                     "daily_income": "has no own_funds.daily_income", "top_up_backing_cash": "does not cover"},
    "kit_attach_instrument": {"currency": "no money.default_currency", "top_up_backing_cash": "does not cover"},
    "kit_attach_channel": {},
}
# The price of a fee: one of the two is enough, so each is conditional.
_FEE_PRICE_FACTS = ("count_cost", "amount_percentage", "count_cost.currency")


def _without_path(args: dict[str, Any], path: str) -> dict[str, Any]:
    """The arguments without the one at `path`. A fee on the way that the
    arguments do not give is given, with a price and nothing else."""
    out = copy.deepcopy(args)
    holder = out
    names = path.split(".")
    for name in names[:-1]:
        if name not in holder:
            assert name.endswith("fee"), path
            holder[name] = {"amount_percentage": 0.001}
        holder = holder[name]
    holder.pop(names[-1], None)
    return out


@pytest.mark.parametrize("kit", KITS)
def test_the_catalog_marks_each_money_fact_a_kit_always_requires(kit):
    found = marks(kit, "x-money-fact")
    always = {path: mark["amount"] for path, mark in found.items() if mark["required"] == "always"}
    assert always == ALWAYS_FACTS[kit]
    # The mark is true: without the argument the kit is refused, and names it.
    doc, kit_op = staged(kit)
    for path in always:
        error = refused(doc, {"op": kit, "args": _without_path(kit_op["args"], path)})
        assert error.reason == "missing_money_fact", (path, error.message)
        assert path in error.details["missing"], (path, error.details["missing"])
    # A money fact is never in `required`: the kit names it, not the argument check.
    assert not set(always) & set(registry.get_spec(kit).required)


@pytest.mark.parametrize("kit", KITS)
def test_the_catalog_gives_the_case_of_a_money_fact_required_only_sometimes(kit):
    found = marks(kit, "x-money-fact")
    conditional = {path: mark["condition"] for path, mark in found.items()
                   if mark["required"] == "conditional"
                   and not path.endswith(tuple(f"fee.{name}" for name in _FEE_PRICE_FACTS))}
    assert set(conditional) == set(CONDITIONAL_FACTS[kit])
    for path, word in CONDITIONAL_FACTS[kit].items():
        assert word in conditional[path], (path, conditional[path])
    # Every fee says that it needs a price, and marks both ways to give one.
    for path, schema in ((path, schema_at(kit, path)) for path in registry.get_spec(kit).params
                         if path.endswith("fee")):
        assert schema["x-any-of"] == [{"keys": ["count_cost", "amount_percentage"],
                                       "text": "a fee needs a price: count_cost, amount_percentage, or both"}]
        assert found[f"{path}.count_cost"]["condition"] == "when amount_percentage is not given"
        assert found[f"{path}.amount_percentage"]["condition"] == "when count_cost is not given"


def test_the_receipt_opening_of_a_path_sink_is_shown_and_required_with_a_fee_only():
    for kit, path in (("kit_path_sink", "receipt_opening_amount"),
                      ("kit_four_party_card_path", "acquirer.receipt_opening_amount"),
                      ("kit_four_party_card_path", "processor.receipt_opening_amount")):
        schema = schema_at(kit, path)
        assert schema["x-when"] == {"fee": True} and schema["x-required"] == {"fee": True}
    # The scheme of the four-party kit has no such argument: its container is always there.
    assert "receipt_opening_amount" not in schema_at("kit_four_party_card_path", "scheme")["properties"]
    doc, kit_op = staged("kit_path_sink")
    error = refused(doc, without(kit_op, "fee"))
    assert error.reason == "invalid_argument" and error.details["argument"] == "receipt_opening_amount"


@pytest.mark.parametrize("kit", ["kit_channel", "kit_path_sink"])
def test_the_destination_selector_is_marked_by_the_alternative_that_needs_it(kit):
    """A new channel or path sink forwards to a role it binds, which needs
    `destination_selector`, or to a context reference, which takes none. The
    catalog says so as a required choice among the two, so a form marks the
    selector before submit (spec 97 §Editor UI). Each alternative is what the
    kit takes, and what an alternative leaves out is what the kit refuses."""
    arguments = registry.get_spec(kit).input_schema()
    assert arguments["x-choice"] == [{"required": True, "options": [
        {"label": "bound role", "keys": ["destination_selector"], "with": ["destination_role"]},
        {"label": "context reference", "keys": ["destination_role"]}]}]
    by_label = {option["label"]: option for option in arguments["x-choice"][0]["options"]}
    # The role is given either way; the selector is asked for by its alternative only.
    assert "destination_role" in arguments["required"]
    assert "destination_selector" not in arguments["required"]
    assert "x-required" not in arguments["properties"]["destination_selector"]

    doc, kit_op = staged(kit)
    given = {"destination_role": "next_hop", "destination_selector": {"product_id": CARD}}
    bound = by_label["bound role"]
    assert set(bound["keys"] + bound["with"]) == set(given)
    # The bound role with its selector is taken, and bound.
    taken = run(doc, without(kit_op, **given))
    assert product(taken.doc, kit_op["args"]["product_id"])["pipeline_role_bindings"]["entity_roles"][
        "next_hop"] == {"product_id": CARD}
    # Without the key of the alternative, the kit refuses and names it.
    error = refused(doc, without(kit_op, destination_role="next_hop"))
    assert error.reason == "missing_argument" and error.details["missing"] == bound["keys"]

    context = by_label["context reference"]
    assert context["keys"] == ["destination_role"] and "with" not in context
    run(doc, without(kit_op, destination_role="ctx.instrument"))
    # A key the alternative does not have is refused beside a context reference.
    error = refused(doc, without(kit_op, **{**given, "destination_role": "ctx.instrument"}))
    assert error.reason == "invalid_argument" and error.details["argument"] == "destination_selector"


def _own_role_suggestions() -> dict[str, str]:
    """The names a kit binds to its own vendor and product when none is given,
    as the kit that is refused nothing writes them."""
    doc, kit_op = staged("kit_path_sink")
    own = kit_op["args"]
    roles = product(run(doc, kit_op).doc, own["product_id"])["pipeline_role_bindings"]["entity_roles"]
    by_selector = {tuple(selector.items()): role for role, selector in roles.items()}
    return {"self_agent_role": by_selector[(("agent_id", own["vendor_id"]),)],
            "self_product_role": by_selector[(("product_id", own["product_id"]),)]}


def assert_names_both(error: OperationError, role: str, *arguments: str) -> None:
    """Spec 97 §Fitting kits to existing routes, Shared role names (ADR-0012
    decision 36): the refusal names both arguments and the role name they
    share, in its details and in its message."""
    assert error.reason == "invalid_argument", error.to_dict()
    assert sorted(error.details["arguments"]) == sorted(arguments), error.details
    assert error.details["role"] == role
    # The form marks the fields a refusal lists under `fields`.
    assert sorted(error.details["fields"]) == sorted(arguments)
    for named in (*arguments, f"'{role}'"):
        assert named in error.message, (named, error.message)


@pytest.mark.parametrize("kit", ["kit_channel", "kit_path_sink"])
@pytest.mark.parametrize("own", ["self_agent_role", "self_product_role"])
@pytest.mark.parametrize("named", [False, True], ids=["suggested", "given"])
def test_a_destination_role_is_not_a_role_the_kit_binds_to_the_new_party_itself(kit, own, named):
    """A new channel or path sink binds two roles to its own vendor and
    product. A destination bound under one of those names would replace the
    kit's own binding: the product's own role, its default_product_role and
    every path and fee side that reads it would name the other party, and no
    note of the preview would say so. The kit refuses the name and names
    both arguments, whether its own role is the suggestion or a name the
    author gave."""
    doc, kit_op = staged(kit)
    role = "mine" if named else _own_role_suggestions()[own]
    clash = {"destination_role": role, "destination_selector": {"product_id": CARD}}
    if named:
        clash["names"] = {own: role}
    error = refused(doc, without(kit_op, **clash))
    assert_names_both(error, role, "destination_role", f"names.{own}")
    # The clash is refused before the selector is asked for.
    assert refused(doc, without(kit_op, "destination_selector", **clash)).details == error.details

    # The same destination under another name is bound beside the kit's own two roles.
    taken = run(doc, without(kit_op, **{**clash, "destination_role": "next_hop"}))
    roles = product(taken.doc, kit_op["args"]["product_id"])["pipeline_role_bindings"]["entity_roles"]
    assert roles["next_hop"] == {"product_id": CARD}
    assert roles[role] in ({"agent_id": kit_op["args"]["vendor_id"]},
                           {"product_id": kit_op["args"]["product_id"]})
    # A suggestion the author replaced is a free name again.
    if not named:
        renamed = run(doc, without(kit_op, **clash, names={own: "mine"}))
        roles = product(renamed.doc, kit_op["args"]["product_id"])["pipeline_role_bindings"]["entity_roles"]
        assert roles[role] == {"product_id": CARD} and len(roles) == 3


_PATH_ROLE_BINDERS = {"acquirer_role": "channel", "scheme_role": "acquirer", "processor_role": "scheme"}


@pytest.mark.parametrize("path_role", sorted(_PATH_ROLE_BINDERS))
@pytest.mark.parametrize("own", ["self_agent_role", "self_product_role"])
def test_a_role_of_the_card_path_is_not_a_role_its_binder_binds_to_itself(path_role, own):
    """The four-party kit binds each path role on the party upstream of the
    one it names. The same clash is refused there, and the refusal names
    both arguments by their names in this kit: `names.<role>` and the
    party's own name, whichever of the two the author gave."""
    doc, kit_op = staged("kit_four_party_card_path")
    binder = _PATH_ROLE_BINDERS[path_role]
    both = (f"names.{path_role}", f"{binder}.names.{own}")

    # The path role is given the name the binder's own role is suggested.
    suggested = _own_role_suggestions()[own]
    error = refused(doc, without(kit_op, names={path_role: suggested}))
    assert error.from_kit is None  # refused by the kit the author called, not by a nested one
    assert_names_both(error, suggested, *both)

    # The binder's own role is given the name the path role is suggested.
    plain = run(doc, kit_op)
    path_suggestion = {note["field"]: note["value"] for note in notes_of(plain, "default_applied")
                       if note.get("kit") == "kit_four_party_card_path"}[f"names.{path_role}"]
    party = {**kit_op["args"][binder], "names": {own: path_suggestion}}
    assert_names_both(refused(doc, without(kit_op, **{binder: party})), path_suggestion, *both)

    # Both given, and the same.
    error = refused(doc, without(kit_op, names={path_role: "mine"},
                                 **{binder: {**kit_op["args"][binder], "names": {own: "mine"}}}))
    assert_names_both(error, "mine", *both)
    # Given apart, both stand.
    run(doc, without(kit_op, names={path_role: "next_hop"},
                     **{binder: {**kit_op["args"][binder], "names": {own: "mine"}}}))


# Every pair of role arguments of one party a kit creates. A case is
# `case(suggested)`, with `suggested` the names a kit gives its own two roles
# when the author gives none: the arguments that replace the kit's own, the
# two arguments that then resolve to one name, and that name.
_OWN = ("self_agent_role", "self_product_role")
_OWN_ARGUMENTS = tuple(f"names.{key}" for key in _OWN)
_SAME_ROLE_CASES: dict[str, tuple[str, Any]] = {}
for _kit in ("kit_custodian_bank", "kit_funding_rail", "kit_prepaid_issuer", "kit_path_sink", "kit_channel"):
    # The party's own two roles: both given, and one given the name the
    # other is suggested.
    _SAME_ROLE_CASES[f"{_kit}:own_given"] = (_kit, lambda suggested: (
        {"names": {"self_agent_role": "me", "self_product_role": "me"}}, _OWN_ARGUMENTS, "me"))
    _SAME_ROLE_CASES[f"{_kit}:own_suggested"] = (_kit, lambda suggested: (
        {"names": {"self_product_role": suggested["self_agent_role"]}}, _OWN_ARGUMENTS,
        suggested["self_agent_role"]))
for _fixed in ("funding_rail_product", "correspondent_product"):
    # The two roles the issuer kit binds under a contract token.
    for _key in _OWN:
        _SAME_ROLE_CASES[f"kit_prepaid_issuer:{_fixed}:{_key}"] = ("kit_prepaid_issuer", (
            lambda suggested, fixed=_fixed, key=_key: (
                {"names": {key: fixed}}, (fixed, f"names.{key}"), fixed)))
    _SAME_ROLE_CASES[f"kit_prepaid_issuer:{_fixed}:instrument_roles"] = ("kit_prepaid_issuer", (
        lambda suggested, fixed=_fixed: (
            {"instrument_roles": {fixed: {"local": True}}}, (fixed, f"instrument_roles.{fixed}"), fixed)))
for _key in _OWN:
    # A role the author adds to the instrument under one of the kit's own names.
    _SAME_ROLE_CASES[f"kit_prepaid_issuer:instrument_roles:{_key}:given"] = ("kit_prepaid_issuer", (
        lambda suggested, key=_key: (
            {"names": {key: "mine"}, "instrument_roles": {"mine": {"local": True}}},
            (f"names.{key}", "instrument_roles.mine"), "mine")))
    _SAME_ROLE_CASES[f"kit_prepaid_issuer:instrument_roles:{_key}:suggested"] = ("kit_prepaid_issuer", (
        lambda suggested, key=_key: (
            {"instrument_roles": {suggested[key]: {"local": True}}},
            (f"names.{key}", f"instrument_roles.{suggested[key]}"), suggested[key])))
for _party in ("channel", "acquirer", "scheme", "processor"):
    # Each party of the four-party path: its own two roles.
    _SAME_ROLE_CASES[f"kit_four_party_card_path:{_party}:own"] = ("kit_four_party_card_path", (
        lambda suggested, party=_party: (
            {party: {"names": {"self_agent_role": "me", "self_product_role": "me"}}},
            tuple(f"{party}.{argument}" for argument in _OWN_ARGUMENTS), "me")))


@pytest.mark.parametrize("case", sorted(_SAME_ROLE_CASES))
def test_criterion_35_two_roles_of_one_new_party_with_one_name_are_refused_and_both_are_named(case):
    """Spec 97 criterion 35, ADR-0012 decision 36: "a kit call that gives two
    roles of one new party the same name is refused and names both
    arguments". The kit does not keep one binding and drop the other."""
    kit, build = _SAME_ROLE_CASES[case]
    changed, arguments, role = build(_own_role_suggestions())
    doc, kit_op = staged(kit)
    args = copy.deepcopy(kit_op["args"])
    for key, value in changed.items():
        # A party of the four-party path keeps its ids beside the names.
        args[key] = {**args[key], **value} if key in ("channel", "acquirer", "scheme", "processor") else value
    error = refused(doc, {"op": kit, "args": args})
    assert error.operation == kit
    assert_names_both(error, role, *arguments)


def test_criterion_35_one_name_keeps_no_binding_and_two_names_keep_both():
    """"The kit does not keep one binding and drop the other": the call
    with one name is refused whole, and the same arguments under two names
    give two bindings."""
    doc, kit_op = staged("kit_prepaid_issuer")
    error = refused(doc, without(kit_op, names={"self_agent_role": "issuer_card", "self_product_role": "issuer_card"},
                                 instrument_roles={"loyalty_partner": {"local": True}}))
    assert_names_both(error, "issuer_card", *_OWN_ARGUMENTS)
    ctx = run(doc, without(kit_op, names={"self_agent_role": "issuer_vendor", "self_product_role": "issuer_card"},
                           instrument_roles={"loyalty_partner": {"local": True}}))
    roles = product(ctx.doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    assert roles == {
        "issuer_vendor": {"agent_id": ISSUER_V}, "issuer_card": {"product_id": CARD},
        "funding_rail_product": {"product_id": RAIL}, "correspondent_product": {"product_id": BANK},
        "loyalty_partner": {"local": True}}


# The ids a kit reads from the draft when they are omitted.
FROM_DOCUMENT_IDS: dict[str, set[str]] = {
    "kit_prepaid_issuer": {"spend_intent_id", "refund_intent_id", "instrument_roles",
                           "names.withdraw_payout_intent_id"},
    "kit_channel": {f"outgoing_intent_ids.{message}" for message in (
        "Spend", "Return", "Spend-Authorization", "Spend-Clearing", "Return-Authorization",
        "Return-Clearing")},
    "kit_four_party_card_path": {f"instrument_intents.{key}" for key in (
        "spend", "refund", "spend_authorization", "refund_authorization")},
    "kit_bank_pop": {"claim_ref"},
}


@pytest.mark.parametrize("kit", KITS)
def test_the_catalog_marks_each_id_a_kit_reads_from_the_draft(kit):
    found = marks(kit, "x-from-document")
    assert all(isinstance(text, str) and text for text in found.values())
    ids = {path for path in found
           if not path.endswith("currency") and path not in ("opening_amount", "daily_income")}
    assert ids == FROM_DOCUMENT_IDS.get(kit, set())
    # A currency is read from money.default_currency wherever a kit takes one.
    currencies = {path for path in marks(kit, "type") if path.split(".")[-1] == "currency"}
    assert currencies == {path for path in found if path.endswith("currency")}


def test_every_value_a_kit_says_it_read_from_the_document_is_marked_in_the_catalog(default_doc):
    """The other direction: each `read_from_document` note names an argument
    the catalog marks, on the worlds where the kits do read."""
    runs = [run(default_doc, D_ISSUER_OP), run(default_doc, D_FOUR_PARTY_OP),
            *(run(default_doc, kit_op) for kit_op in D22_KITS.values()),
            run(blank(), *PATH_WORLD), run(blank(), *DIRECT_WORLD[:3], without(CHANNEL_OP))]
    seen: set[tuple[str, str]] = set()
    for ctx in runs:
        for note in notes_of(ctx, "read_from_document"):
            seen.add((note["kit"], note["field"]))
            assert "x-from-document" in schema_at(note["kit"], note["field"]), (note["kit"], note["field"])
    assert {kit for kit, _ in seen} == {"kit_prepaid_issuer", "kit_channel", "kit_four_party_card_path"}
    assert ("kit_prepaid_issuer", "names.withdraw_payout_intent_id") in seen
    assert any(field.startswith("instrument_roles.") for _, field in seen)


def test_criterion_27_the_kit_forms_need_no_json_and_pick_existing_parties():
    """Every argument of every kit, at every depth, has a control. Existing
    parties are pickers, new ids are text, and a map or a group is never raw
    JSON."""
    from tests.test_wb_catalog_shapes import catalog_nodes, control_of

    nodes = [node for node in catalog_nodes() if node.operation in KITS]
    controls = {(node.operation, node.path): control_of(node.schema) for node in nodes
                if node.part not in ("key", "form")}
    assert not [where for where, control in controls.items() if control in ("?", "json")]
    assert all(node.schema.get("description") for node in nodes if node.part != "form"), [
        (node.operation, node.path) for node in nodes if node.part != "form" and not node.schema.get("description")]

    issuer = {path: control for (kit, path), control in controls.items() if kit == "kit_prepaid_issuer"}
    for created in ("vendor_id", "product_id", "pipeline_profile_id"):
        assert issuer[created] == "text" and "x-new-id" in schema_at("kit_prepaid_issuer", created)
    assert issuer["funding_rail_product"] == "group" and issuer["funding_rail_product.product_id"] == "picker"
    assert issuer["correspondent_product.product_id"] == "picker"
    assert schema_at("kit_prepaid_issuer", "correspondent_product.product_id")["x-ref"] == {
        "kind": "product", "classes": ["CustodianProduct"], "vendor": "vendor_id"}
    assert issuer["instrument_roles"] == "map" and issuer["instrument_roles.*"] == "group"
    assert schema_at("kit_prepaid_issuer", "instrument_roles")["additionalProperties"]["x-shape"] == "role_selector"
    assert issuer["instrument_roles.*.product_id"] == "picker"
    assert issuer["spend_intent_id"] == "picker" and issuer["refund_intent_id"] == "picker"
    assert issuer["onboarding_friction"] == "group" and issuer["names"] == "group"

    channel = {path: control for (kit, path), control in controls.items() if kit == "kit_channel"}
    assert channel["accepted_instrument_classes"] == "multi-select"
    assert channel["message_pattern"] == "select" and channel["served_needs"] == "rows"
    assert channel["served_needs[].geography"] == "select"
    assert channel["coding_table"] == "map" and channel["coding_table.default"] == "group"
    assert channel["coding_table.default.mcc"] == "text" and channel["coding_table.*.mcc"] == "text"
    assert schema_at("kit_channel", "coding_table.default")["x-required"] is True
    assert channel["destination_role"] == "picker" and channel["destination_selector"] == "group"
    assert schema_at("kit_channel", "destination_selector")["x-shape"] == "role_selector"
    assert schema_at("kit_channel", "destination_role")["x-ref"] == {
        "kind": "role", "context": True, "product": "product_id"}
    # One field per message id, each under the pattern that has the message.
    assert channel["outgoing_intent_ids"] == "group"
    shown = {message: schema["x-when"] for message, schema in schema_at(
        "kit_channel", "outgoing_intent_ids")["properties"].items()}
    assert shown == {
        "Spend": {"message_pattern": ["single_message"]}, "Return": {"message_pattern": ["single_message"]},
        **{message: {"message_pattern": ["dual_message"]} for message in (
            "Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing")}}
    assert schema_at("kit_channel", "capture_delay_days")["x-required"] == {"message_pattern": ["dual_message"]}

    path = {p: control for (kit, p), control in controls.items() if kit == "kit_four_party_card_path"}
    assert path["channel"] == "group" and path["channel.coding_table"] == "map"
    assert path["instrument_profile_id"] == "picker" and path["instrument_intents.spend"] == "picker"
    assert path["hop_intent_ids"] == "group" and path["hop_intent_ids.scheme"] == "group"
    assert path["hop_intent_ids.scheme.Spend-Clearing"] == "text"
    assert schema_at("kit_four_party_card_path", "hop_intent_ids.scheme.Spend-Clearing")["x-when"] == {
        "channel.message_pattern": ["dual_message"]}
    assert schema_at("kit_four_party_card_path", "instrument_intents.spend_authorization")["x-when"] == {
        "channel.message_pattern": ["dual_message"]}
    assert path["settlement.payment_due_date_policy"] == "select"
    assert schema_at("kit_four_party_card_path", "settlement.payment_due_date_offset_days")["x-required"] == {
        "payment_due_date_policy": ["next_day_plus_x", "next_working_day_plus_x", "next_month_day_plus_x"]}
    assert path["scheme.fee"] == "group" and path["scheme.fee.payer_role"] == "picker"
    assert path["scheme.fee.trigger_ids"] == "rows" and path["scheme.fee.trigger_ids[]"] == "picker"
    assert path["scheme.fee.count_cost"] == "group"

    attach = {p: control for (kit, p), control in controls.items() if kit == "kit_attach_instrument"}
    assert attach["pop_id"] == "picker" and attach["product_id"] == "picker"
    assert attach["load_target_amount"] == "money" and attach["opening_balance"] == "money"
    assert schema_at("kit_attach_instrument", "product_id")["x-ref"]["classes"] == [
        "GenericProduct", "RetailPayment-Card-Prepaid"]
    assert schema_at("kit_attach_channel", "product_id")["x-ref"]["classes"] == ["SinkChannelProduct"]


def test_a_coding_table_read_from_a_document_is_taken_as_it_is():
    """An unquoted `mcc` is an integer in the parsed document. The kit takes
    the table in both forms and hands it on unchanged."""
    doc, kit_op = staged("kit_channel")
    table = {"default": {"mcc": 5942, "threeds_rate": 0.0}, "books": {"mcc": "5942", "threeds_rate": 0.5}}
    ctx = run(doc, without(kit_op, coding_table=table))
    assert product(ctx.doc, SHOPS)["coding_table"] == table
    # The loader is the judge of the value, and takes both.
    whole = [without(o, coding_table=table) if o is CHANNEL_OP else o for o in DIRECT_WORLD]
    assert assert_accepted(run(blank(), *whole).doc) == []
    # The shape is still closed and typed.
    for wrong, reason in (({"default": {"mcc": 59.42, "threeds_rate": 0.0}}, "invalid_argument"),
                          ({"default": {"mcc": "5942"}}, "invalid_argument"),
                          ({"default": "5942"}, "invalid_argument")):
        assert refused(doc, without(kit_op, coding_table=wrong)).reason == reason, wrong


# ================================================== acceptance criterion 3


def test_criterion_3_kits_on_the_blank_skeleton_make_a_world_the_loader_accepts():
    ctx = run(blank(), *DIRECT_WORLD)
    warnings = assert_accepted(ctx.doc)
    assert warnings == [], warnings
    # The world is the kits': every write but the Pop came from a kit.
    assert {e["from_kit"] for e in ctx.expanded} == {None, *(o["op"] for o in DIRECT_WORLD
                                                             if o["op"].startswith("kit_"))}
    assert [e["op"] for e in ctx.expanded if e["from_kit"] is None] == ["create_pop"]


def test_criterion_3_each_kit_applied_as_its_own_confirmed_batch_in_a_session():
    """The same world, one previewed and confirmed batch per kit. A draft may
    be invalid on the way; the last batch makes it loadable."""
    session = SessionStore().open(template="blank_v3")
    assert session.state()["valid"] is False  # no vendor, no Pop
    for operation in DIRECT_WORLD:
        before = session.yaml_text
        body = session.preview([operation])
        assert session.yaml_text == before  # a preview changes nothing
        if operation["op"].startswith("kit_"):
            assert body["expanded_operations"]
            assert {e["from_kit"] for e in body["expanded_operations"]} == {operation["op"]}
        session.apply(body["preview_id"])
    state = session.state()
    assert state["valid"] is True, state["validation"]
    assert state["validation"]["warnings"] == []
    assert load_config_from_string(session.export()["normalized_yaml"])[1] == []


def test_four_party_card_path_world_is_accepted_and_every_route_reaches_the_instrument():
    ctx = run(blank(), *PATH_WORLD)
    warnings = assert_accepted(ctx.doc)
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" not in warnings
    assert "W_CLEARING_ROUTE_MISSES_INSTRUMENT" not in warnings
    assert warnings == [], warnings
    doc = ctx.doc
    # channel -> acquirer -> scheme -> processor -> ctx.instrument, each hop a bound role.
    assert product(doc, SHOPS)["pipeline_role_bindings"]["entity_roles"]["acquirer"] == {
        "agent_id": "v_acq", "product_id": "p_acq"}
    assert product(doc, "p_acq")["pipeline_role_bindings"]["entity_roles"]["scheme"] == {
        "agent_id": "v_net", "product_id": "p_net"}
    assert product(doc, "p_net")["pipeline_role_bindings"]["entity_roles"]["processor"] == {
        "agent_id": "v_proc", "product_id": "p_proc"}
    last_hop = {i["intent_id"]: i["destinations"] for i in profile(doc, "proc_profile")["transaction_intents"]}
    assert {leg["destination_role"] for legs in last_hop.values() for leg in legs} == {"ctx.instrument"}
    # The processor relabels the money-moving messages into the ids the issuer posts on.
    assert last_hop["Processor-Card-Purchase"][0]["outgoing_intent_id"] == "Card-Purchase"
    assert last_hop["Processor-Card-Refund"][0]["outgoing_intent_id"] == "Card-Refund"
    assert {n["field"]: n["value"] for n in notes_of(ctx, "read_from_document")} == {
        "names.withdraw_payout_intent_id": "Cash-Out",
        "instrument_intents.spend": "Card-Purchase",
        "instrument_intents.refund": "Card-Refund",
    }
    channel_intents = [i["intent_id"] for i in profile(doc, "shops_profile")["transaction_intents"]]
    assert channel_intents == ["Spend-Authorization", "Spend-Clearing",
                               "Return-Authorization", "Return-Clearing"]


# ============================================================ the world runs


async def _run_ticks(doc: dict[str, Any], ticks: int) -> tuple[SimulationEngine, list[dict]]:
    cfg, warnings = load_config_from_string(d.dump_yaml(doc))
    assert warnings == []
    engine = SimulationEngine(cfg)
    engine.state_from_idle()
    queue = engine.subscribe()
    for _ in range(ticks):
        await engine._run_one_tick(next_day_mode=True)
    events: list[dict] = []
    while True:
        try:
            events.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return engine, events


def _total(events: list[dict], key: str) -> float:
    return sum(e["data"][key] for e in events if e["event"] == "tick_committed")


def _amount(value: Any) -> float:
    return float(value["amount"]) if isinstance(value, dict) else float(value)


@pytest.mark.parametrize("operations", [DIRECT_WORLD, PATH_WORLD], ids=["direct", "four_party"])
async def test_the_kit_built_world_runs_for_40_ticks_and_money_moves(operations):
    engine, events = await _run_ticks(world(operations), 40)
    store = engine._pipeline_executor.balance_store

    # Loads settled: the Pop paid the rail, the rail paid the issuer, the balance rose.
    assert _total(events, "loaded_count") > 0
    assert sum(_amount(e["data"]["loaded_amount"]) for e in events if e["event"] == "tick_committed") > 0
    balance = store.balance(CARD, "balance_container", holder_id=POP)
    assert balance > 0
    assert engine.model.vendors[ISSUER_V].products[CARD].customer_funds_ledger(POP) == pytest.approx(
        balance, abs=0.01)

    # Spend was accepted at the instrument and moved money out of the balance.
    spends = [e["data"] for e in events if e["event"] == "action_outcome"
              and e["data"]["intent_kind"] == "Spend"]
    assert spends and all(s["status"] == "success" for s in spends)
    assert {s["product_id"] for s in spends} == {SHOPS}
    assert _total(events, "spend_cleared_count") > 0
    assert sum(_amount(e["data"]["spend_cleared_amount"]) for e in events
               if e["event"] == "tick_committed") > 0

    # Every invoice of the run was paid and nothing was reported to the operator.
    assert [e for e in events if e["event"] == "operator_message_event"] == []
    resolutions = [e["data"]["final_status"] for e in events if e["event"] == "settlement_resolution_event"]
    assert resolutions and set(resolutions) == {"paid"}
    # The whole segment onboarded to the card on the way.
    assert _total(events, "onboarded_count") == 1000


async def test_the_four_party_world_also_withdraws_and_charges_its_fees():
    engine, events = await _run_ticks(world(PATH_WORLD), 40)
    assert _total(events, "withdrawn_count") > 0
    assert _total(events, "spend_authorized_count") >= _total(events, "spend_cleared_count") > 0
    fees = {e["data"]["fee_id"] for e in events if e["event"] == "fee_accrual_event"}
    assert fees == {models.FEE_FUNDING_RAIL_LOAD, f"fee_{RAIL}_withdraw", "fee_p_net"}
    store = engine._pipeline_executor.balance_store
    # The scheme and the rail received their fees in the containers their kits created.
    assert store.balance("p_net", "settlement_container") > 0


# ================================================== acceptance criterion 4


def test_criterion_4_a_banked_pop_without_its_claim_opening_is_refused_and_nothing_changes():
    doc = world(DIRECT_WORLD[:5])
    # The primitive alone: the required companion is named.
    error = refused(doc, op("bind_pop_custodian", pop_id=POP,
                            custodian_product={"product_id": BANK}, cash_share=0.25))
    assert error.reason == "missing_companion"
    assert error.details["companion"] == "set_deposit_opening"
    assert error.details["codes"] == ["E_POP_CLAIM_OPENING_INVALID"]
    assert error.details["expected"]["opening_amount"] == 75000.0
    # The kit: what decides the claim opening is a money fact, named when missing.
    error = refused(doc, without(BANK_POP_OP, "cash_share"))
    assert error.reason == "missing_money_fact" and error.details["missing"] == ["cash_share"]
    error = refused(doc, without(BANK_POP_OP, "custodian_product"))
    assert error.reason == "missing_money_fact" and error.details["missing"] == ["custodian_product"]
    # The kit with its facts writes the row the primitive asked for.
    banked = run(doc, BANK_POP_OP).doc
    assert product(banked, BANK)["deposit_opening_balances"][-1] == {
        "holder_id": POP, "claim_ref": "own_funds", "opening_amount": 75000.0, "currency": "USD"}
    assert "E_POP_CLAIM_OPENING_INVALID" not in [e.code for e in report(banked).errors]


def test_criterion_4_the_session_document_is_unchanged_by_the_refused_preview():
    session = SessionStore().open(yaml_text=d.dump_yaml(world(DIRECT_WORLD[:5])))
    before, revision = session.yaml_text, session.revision
    with pytest.raises(EditorError) as caught:
        session.preview([without(BANK_POP_OP, "cash_share", "custodian_product")])
    assert caught.value.status == 422 and caught.value.reason == "operation_refused"
    refusal = caught.value.extra["refusal"]
    assert refusal["reason"] == "missing_money_fact"
    assert refusal["details"]["missing"] == ["cash_share", "custodian_product"]
    assert refusal["operation"] == "kit_bank_pop"
    assert session.yaml_text == before and session.revision == revision


# ===================================================================== each kit


@pytest.mark.parametrize("kit", KITS)
def test_a_kit_expands_to_registered_primitives_only(kit):
    doc, kit_op = staged(kit)
    ctx = run(doc, kit_op)
    assert ctx.expanded, "a kit writes through primitives"
    for entry in ctx.expanded:
        spec = registry.get_spec(entry["op"])
        assert spec is not None and not spec.kit, entry["op"]
        assert entry["from_kit"] in KITS
        # What the preview shows is what the catalog accepts.
        assert registry.check_arguments(spec, entry["args"]) == entry["args"]
    # Replaying the expanded batch writes the same document: the kit wrote
    # nothing but what the preview shows.
    replay = run(doc, *({"op": e["op"], "args": e["args"]} for e in ctx.expanded))
    assert replay.doc == ctx.doc


EXPECTED_FACTS = {
    "kit_custodian_bank": {"Custodian cash"},
    "kit_funding_rail": {"Load", "Withdraw", "Fee", "Path-sink or rail vault"},
    "kit_prepaid_issuer": {"Load", "Withdraw", "Issuer customer-funds cash",
                           "Issuer settlement claim", "Issuer fee claim", "Backing cash top-up",
                           "Custodian cash"},
    "kit_channel": set(),
    "kit_path_sink": {"Fee", "Path-sink or rail vault"},
    "kit_four_party_card_path": {"Fee", "Scheme settlement container", "Purchase settlement",
                                 "Refund settlement"},
    "kit_bank_pop": {"Pop cash", "Pop bank claim", "Backing cash top-up", "Custodian cash"},
    "kit_attach_instrument": {"Instrument opening balance", "Load", "Backing cash top-up",
                              "Issuer customer-funds cash"},
    "kit_attach_channel": set(),
}


@pytest.mark.parametrize("kit", KITS)
def test_a_kit_names_every_amount_with_the_five_money_facts(kit):
    doc, kit_op = staged(kit)
    ctx = run(doc, kit_op)
    assert fact_amounts(ctx) == EXPECTED_FACTS[kit]
    for fact in ctx.money_facts:
        assert fact["from_kit"] in KITS and fact["amount"]
        for field in MONEY_FACT_FIELDS:
            assert field in fact, (fact["amount"], field)
        for field in ("profile_and_field", "holder", "payment_source", "runtime_resolution"):
            assert isinstance(fact[field], str) and fact[field].strip(), (fact["amount"], field)
    # No row is named twice by the kit itself.
    own = [(f["amount"], f["profile_and_field"]) for f in ctx.money_facts if f["operation"] == kit]
    assert len(own) == len(set(own))
    # No container opening is named twice, under one row name or under two.
    openings = [(f["product_id"], f["container_ref"]) for f in ctx.money_facts
                if f.get("container_ref") and f["amount"] != "Backing cash top-up"]
    assert len(openings) == len(set(openings)), openings


def test_the_rail_and_the_issuer_name_the_load_and_withdraw_demands_they_author():
    doc, kit_op = staged("kit_funding_rail")
    facts = {(f["amount"], f["settlement_demand_id"]): f for f in run(doc, kit_op).money_facts
             if f.get("settlement_demand_id")}
    load = facts[("Load", models.SD_LOAD_POP_TO_RAIL)]
    assert "ctx.pop" in load["holder"] and load["payment_source"] == "the Pop's cash"
    assert load["opening_amount"] is None
    assert "settlement_container" in facts[("Withdraw", models.SD_WITHDRAW_RAIL_TO_POP)]["payment_source"]

    doc, kit_op = staged("kit_prepaid_issuer")
    facts = {(f["amount"], f["settlement_demand_id"]): f for f in run(doc, kit_op).money_facts
             if f.get("settlement_demand_id")}
    assert set(facts) == {("Load", models.SD_LOAD_RAIL_TO_ISSUER),
                          ("Withdraw", models.SD_WITHDRAW_ISSUER_TO_RAIL)}
    assert "settlement_claim" in facts[("Withdraw", models.SD_WITHDRAW_ISSUER_TO_RAIL)]["payment_source"]


def test_a_fee_is_named_with_its_price_its_payer_and_its_receipt():
    doc, kit_op = staged("kit_path_sink")
    ctx = run(doc, kit_op)
    fee = next(f for f in ctx.money_facts if f["amount"] == "Fee")
    assert "count_cost 0.02 USD" in fee["profile_and_field"] and "Switch-Purchase" in fee["profile_and_field"]
    assert fee["holder"] == "creditor product 'p_switch' of vendor 'v_switch'"
    assert "ctx.instrument" in fee["payment_source"] and "settlement_container" in fee["payment_source"]
    authored = d.require_fee(profile(ctx.doc, "switch_profile"), "fee_p_switch")
    assert authored["settlement_trigger_event"] == "invoice_transaction_event"
    assert authored["count_cost"] == {"amount": 0.02, "currency": "USD"}
    policies = profile(ctx.doc, "switch_profile")["settlement_payment_policies"]
    assert policies == [{"applies_to_category": "fee", "source_container_ref": "settlement_container"}]


MISSING_FACTS = {
    "kit_custodian_bank": [("cash_opening_amount",)],
    "kit_funding_rail": [("settlement_opening_amount",)],
    "kit_prepaid_issuer": [
        ("customer_funds_cash_opening_amount", "settlement_claim_opening_amount",
         "fee_claim_opening_amount", "correspondent_product"),
        ("fee_claim_opening_amount",),
    ],
    "kit_path_sink": [("receipt_opening_amount",)],
    "kit_bank_pop": [("cash_share", "custodian_product"), ("cash_share",)],
    "kit_attach_instrument": [("load_target_amount", "opening_balance"), ("opening_balance",)],
}


@pytest.mark.parametrize(
    "kit, dropped", [(kit, dropped) for kit, cases in MISSING_FACTS.items() for dropped in cases])
def test_a_missing_money_fact_is_refused_by_name_before_anything_is_applied(kit, dropped):
    doc, kit_op = staged(kit)
    error = refused(doc, without(kit_op, *dropped))
    assert error.reason == "missing_money_fact", error.to_dict()
    assert error.operation == kit and error.from_kit is None
    # Every missing fact is named at once, each with what it is.
    assert error.details["missing"] == list(dropped)
    assert len(error.details["facts"]) == len(dropped)
    assert all(isinstance(fact, str) and fact for fact in error.details["facts"])
    for name in dropped:
        assert name in error.message


def test_a_kit_without_a_currency_names_it_when_the_document_has_no_default_currency():
    doc = blank()
    del doc["money"]
    error = refused(doc, without(CUSTODIAN_OP, "cash_opening_amount"))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["cash_opening_amount", "currency"]
    assert error.details["companion"] == "set_money"
    # Given, the opening is written in that currency.
    ctx = run(doc, without(CUSTODIAN_OP, currency="EUR"))
    assert d.container_openings(product(ctx.doc, BANK)) == [
        {"container_ref": "cash_container", "opening_amount": 0, "currency": "EUR"}]
    # A claim row is in money.default_currency and in nothing else.
    doc = run(blank(), *DIRECT_WORLD[:2]).doc
    del doc["money"]
    error = refused(doc, without(ISSUER_OP, currency="EUR"))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["money.default_currency"]
    assert error.details["codes"] == ["E_CLAIM_OPENING_CURRENCY_INVALID"]


def test_a_fee_without_its_price_or_its_payer_is_a_missing_money_fact():
    doc, _ = staged("kit_funding_rail")
    error = refused(doc, without(RAIL_OP, load_fee={"count_cost": {"amount": 0.05}},
                                 withdraw_fee={"payer_role": "ctx.instrument"}))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["load_fee.payer_role", "withdraw_fee.amount_percentage"]
    # The rail decides what its fees accrue on.
    error = refused(doc, without(RAIL_OP, load_fee={**RAIL_OP["args"]["load_fee"],
                                                    "trigger_ids": ["Load"]}))
    assert error.reason == "unknown_argument" and error.details["unknown"] == ["trigger_ids"]
    # Without a fee argument the rail charges none, and keeps the receipt policy.
    rail = profile(run(doc, without(RAIL_OP, "load_fee", "withdraw_fee")).doc, "wire_profile")
    assert rail["fee_sequences"] == []
    assert {p["applies_to_category"] for p in rail["settlement_payment_policies"]} == {
        "fee", "settlement_demand"}

    doc, _ = staged("kit_four_party_card_path")
    args = copy.deepcopy(FOUR_PARTY_OP["args"])
    del args["scheme"]["settlement_opening_amount"]
    args["processor"]["fee"] = {"amount_percentage": 0.001}
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.reason == "missing_money_fact" and error.operation == "kit_four_party_card_path"
    assert error.details["missing"] == [
        "scheme.settlement_opening_amount", "processor.fee.payer_role",
        "processor.receipt_opening_amount"]
    # On the scheme of this kit the settlement opening replaces the receipt opening.
    args = copy.deepcopy(FOUR_PARTY_OP["args"])
    args["scheme"]["receipt_opening_amount"] = 0
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.reason == "unknown_argument" and error.details["unknown"] == ["receipt_opening_amount"]
    args = copy.deepcopy(FOUR_PARTY_OP["args"])
    args["scheme"]["names"] = {"receipt_container_ref": "till"}
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.reason == "unknown_argument" and error.details["unknown"] == ["receipt_container_ref"]


EXPECTED_SUGGESTIONS = {
    "kit_custodian_bank": {
        "vendor_label": BANK_V, "product_label": BANK, "names.self_agent_role": "self_agent",
        "names.self_product_role": "self_product", "names.cash_container_ref": "cash_container",
        "names.deposits_container_ref": "deposits_container"},
    "kit_funding_rail": {
        "vendor_label": RAIL_V, "product_label": RAIL, "names.self_agent_role": "self_agent",
        "names.self_product_role": "self_product",
        "names.settlement_container_ref": "settlement_container",
        "names.demand_sequence_id": "funding_settlement_demands",
        "names.withdraw_payout_intent_id": "Withdraw-Payout", "names.fee_sequence_id": "rail_fees",
        "names.withdraw_fee_id": f"fee_{RAIL}_withdraw",
        "load_fee.invoice_issue_date_policy": "same_day",
        "load_fee.payment_due_date_policy": "same_day",
        "load_fee.settlement_value_date_policy": "same_day",
        "withdraw_fee.invoice_issue_date_policy": "same_day",
        "withdraw_fee.payment_due_date_policy": "same_day",
        "withdraw_fee.settlement_value_date_policy": "same_day"},
    "kit_prepaid_issuer": {
        "vendor_label": ISSUER_V, "product_label": CARD, "names.self_agent_role": "self_agent",
        "names.self_product_role": "self_product",
        "names.balance_container_ref": "balance_container",
        "names.settlement_claim_ref": "settlement_claim", "names.fee_claim_ref": "fee_claim",
        "names.demand_sequence_id": "funding_settlement_demands",
        "spend_intent_id": "Purchase", "refund_intent_id": "Refund"},
    # The channel is staged on a document that has the issuer: the ids it
    # forwards under are read from that issuer's profile, not suggested.
    "kit_channel": {
        "vendor_label": SHOPS_V, "product_label": SHOPS, "names.self_agent_role": "self_agent",
        "names.self_product_role": "self_product"},
    "kit_path_sink": {
        "vendor_label": "v_switch", "product_label": "p_switch",
        "names.self_agent_role": "self_agent", "names.self_product_role": "self_product",
        "names.receipt_container_ref": "settlement_container", "names.fee_sequence_id": "sink_fees",
        "names.fee_id": "fee_p_switch", "fee.invoice_issue_date_policy": "same_day",
        "fee.payment_due_date_policy": "same_day", "fee.settlement_value_date_policy": "same_day"},
    "kit_bank_pop": {},
    "kit_attach_instrument": {"withdraws_per_month": 0, "daily_attrition": 0},
    "kit_attach_channel": {},
}


@pytest.mark.parametrize("kit", sorted(EXPECTED_SUGGESTIONS))
def test_every_default_a_kit_applies_is_noted_as_a_suggestion(kit):
    doc, kit_op = staged(kit)
    ctx = run(doc, kit_op)
    notes = [n for n in notes_of(ctx, "default_applied") if n.get("kit") == kit]
    assert {n["field"]: n["value"] for n in notes} == EXPECTED_SUGGESTIONS[kit]
    assert all(n["operation"] == kit and n["message"] for n in notes)


def test_the_four_party_path_notes_the_ids_and_roles_it_suggests():
    doc, kit_op = staged("kit_four_party_card_path")
    suggestions = {n["field"]: n["value"] for n in notes_of(run(doc, kit_op), "default_applied")
                   if n.get("kit") == "kit_four_party_card_path"}
    assert suggestions == {
        "instrument_intents.spend_authorization": "Purchase-Authorization",
        "instrument_intents.refund_authorization": "Refund-Authorization",
        **{f"hop_intent_ids.{hop}.{message}": f"{hop.capitalize()}-{final}"
           for hop in ("acquirer", "scheme", "processor")
           for message, final in (("Spend-Authorization", "Purchase-Authorization"),
                                  ("Spend-Clearing", "Purchase"),
                                  ("Return-Authorization", "Refund-Authorization"),
                                  ("Return-Clearing", "Refund"))},
        "scheme.fee.trigger_ids": ["Scheme-Purchase"],
        "scheme.fee.invoice_issue_date_policy": "same_day",
        "scheme.fee.payment_due_date_policy": "same_day",
        "scheme.fee.settlement_value_date_policy": "same_day",
        "scheme.names.settlement_container_ref": "settlement_container",
        "scheme.names.demand_sequence_id": "card_settlement_demands",
        "scheme.names.purchase_demand_id": "sd_p_net_purchase",
        "scheme.names.refund_demand_id": "sd_p_net_refund",
        "scheme.names.fee_sequence_id": "sink_fees", "scheme.names.fee_id": "fee_p_net",
        "settlement.invoice_issue_date_policy": "same_day",
        "settlement.payment_due_date_policy": "same_day",
        "names.processor_role": "processor", "names.scheme_role": "scheme",
        "names.acquirer_role": "acquirer",
    }


def test_a_name_the_author_gives_is_written_and_is_not_noted_as_a_suggestion():
    names = {"self_agent_role": "bank_vendor", "self_product_role": "bank_product",
             "cash_container_ref": "till", "deposits_container_ref": "books"}
    ctx = run(blank(), without(CUSTODIAN_OP, vendor_label="Harbor Bank",
                               product_label="Harbor Deposits", names=names))
    assert suggested_fields(ctx) == {}
    bank = product(ctx.doc, BANK)
    assert bank["product_label"] == "Harbor Deposits"
    assert bank["pipeline_role_bindings"]["entity_roles"] == {
        "bank_vendor": {"agent_id": BANK_V}, "bank_product": {"product_id": BANK}}
    assert bank["pipeline_role_bindings"]["default_product_role"] == "bank_product"
    containers = profile(ctx.doc, "harbor_bank_profile")["value_container_construction"]
    assert containers == [
        {"container_ref": "till", "path_pattern": "[Container][{bank_product}][Cash]"},
        {"container_ref": "books", "path_pattern": "[Container][{bank_product}][Deposit][{ctx.holder}]"}]
    error = refused(blank(), without(CUSTODIAN_OP, names={"vault_ref": "till"}))
    assert error.reason == "unknown_argument" and error.details["unknown"] == ["vault_ref"]


@pytest.mark.parametrize("kit", KITS)
def test_a_kit_applied_twice_with_the_same_ids_is_refused_id_in_use(kit):
    doc, kit_op = staged(kit)
    once = run(doc, kit_op).doc
    error = refused(once, kit_op)
    assert error.reason == "id_in_use", error.to_dict()


# ================================================================ no shipped id


def _shipped(path: Path) -> dict[str, set[str]]:
    return _authored_ids(d.parse_yaml(path.read_text(encoding="utf-8")))


def _authored_ids(data: dict[str, Any]) -> dict[str, set[str]]:
    """`party`: every vendor_id, product_id, pop_id and pipeline_profile_id of
    a document. `inner`: every name inside its profiles and bindings."""
    ids: dict[str, set[str]] = {"party": set(), "inner": set()}
    for vendor in data["world"]["vendor_agents"]:
        ids["party"].add(vendor["vendor_id"])
        for item in vendor["products"]:
            ids["party"].add(item["product_id"])
            ids["inner"] |= {c["claim_ref"] for c in item.get("claims", [])}
            ids["inner"] |= set(item.get("pipeline_role_bindings", {}).get("entity_roles", {}))
    ids["party"] |= {pop["pop_id"] for pop in data["world"]["pops"]}
    for prof in data["pipeline"]["pipeline_profiles"]:
        ids["party"].add(prof["pipeline_profile_id"])
        for intent in prof.get("transaction_intents", []):
            ids["inner"].add(intent["intent_id"])
            ids["inner"] |= {leg["outgoing_intent_id"] for leg in intent["destinations"]}
        ids["inner"] |= {row["ledger_ref"] for row in prof.get("ledger_construction", [])}
        ids["inner"] |= {row["container_ref"] for row in prof.get("value_container_construction", [])}
        for sequence in prof.get("fee_sequences", []):
            ids["inner"].add(sequence["sequence_id"])
            ids["inner"] |= {fee["fee_id"] for fee in sequence["fees"]}
        for sequence in prof.get("settlement_demand_sequences", []):
            ids["inner"].add(sequence["sequence_id"])
            ids["inner"] |= {dm["settlement_demand_id"] for dm in sequence["settlement_demands"]}
    return ids


# Names the shipped worlds share with the contract: chapters 40 and 50 name
# them, the loader or the engine reads them, and a kit must write them as they
# are. `self_agent`, `self_product` and `Withdraw-Payout` are the names the
# kit table of spec 97 uses; a kit offers them as suggestions.
CONTRACT_TOKENS = {
    *models.RESERVED_INTENT_IDS, models.LOAD_FUNDING_INTENT_ID, models.FUNDING_RAIL_ROLE,
    models.CORRESPONDENT_ROLE, models.CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    models.FEE_FUNDING_RAIL_LOAD, models.SD_LOAD_POP_TO_RAIL, models.SD_LOAD_RAIL_TO_ISSUER,
    models.SD_WITHDRAW_ISSUER_TO_RAIL, models.SD_WITHDRAW_RAIL_TO_POP,
    "customer_funds", "settlement_funds", "withdrawn_funds",
    # The loader's default claim_ref of a Pop, and the key of its own-funds section.
    models.DEFAULT_POP_CLAIM_REF,
    "self_agent", "self_product", "Withdraw-Payout",
}
# Keys, not authored names: `settlement` is an argument spec 97 gives the
# four-party kit (§Settlement in the four-party kit), and `fees` is the field
# of a fee sequence in chapter 40, which the route reader reads. A shipped
# world happens to use both words as claim refs.
KEYS_NOT_NAMES = {"settlement", "fees"}


@pytest.mark.parametrize("module", [kits, kit_profiles, routes], ids=["kits", "kit_profiles", "routes"])
def test_no_kit_module_contains_an_id_of_a_shipped_world(module):
    source = Path(module.__file__).read_text(encoding="utf-8")
    for path in (DEFAULT_PATH, FIXTURE_PATH):
        shipped = _shipped(path)
        assert len(shipped["party"]) > 15 and len(shipped["inner"]) > 40
        # Every vendor_id, product_id, pop_id and pipeline_profile_id.
        assert [i for i in sorted(shipped["party"]) if i in source] == []
        # And every name inside a shipped profile that is not a contract token:
        # intents, ledgers, containers, sequences, fees, demands, claims, roles.
        quoted = [i for i in sorted(shipped["inner"] - CONTRACT_TOKENS - KEYS_NOT_NAMES)
                  if f'"{i}"' in source or f"'{i}'" in source]
        assert quoted == [], quoted


@pytest.mark.parametrize("operations", [DIRECT_WORLD, PATH_WORLD], ids=["direct", "four_party"])
def test_a_kit_world_built_on_suggestions_shares_no_name_with_a_shipped_world(operations):
    """What the kits suggest is their own: but for the contract tokens, no id
    and no name of a kit-built world is one of a shipped world."""
    built = _authored_ids(world(operations))
    for path in (DEFAULT_PATH, FIXTURE_PATH):
        shipped = _shipped(path)
        assert built["party"] & shipped["party"] == set()
        assert (built["inner"] & shipped["inner"]) - CONTRACT_TOKENS == set()


# ============================================================= parties and cash


def test_a_kit_that_needs_a_party_names_the_kit_that_creates_it():
    doc = world(DIRECT_WORLD[:1])
    error = refused(doc, ISSUER_OP)
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_funding_rail"
    assert error.details["id"] == RAIL

    doc = world(DIRECT_WORLD[:2])
    error = refused(doc, without(ISSUER_OP, correspondent_product={"product_id": "p_nowhere"}))
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_custodian_bank"
    error = refused(doc, without(ISSUER_OP, correspondent_product={"product_id": RAIL}))
    assert error.reason == "not_allowed" and error.details["codes"] == ["E_CUSTODIAN_INVALID"]

    doc = world(DIRECT_WORLD[:4])
    error = refused(doc, BANK_POP_OP)
    assert error.reason == "missing_companion" and error.details["companion"] == "create_pop"
    error = refused(doc, ATTACH_CARD_OP)
    assert error.reason == "missing_companion" and error.details["companion"] == "create_pop"

    doc = world((POP_OP,))
    error = refused(doc, without(BANK_POP_OP, "top_up_backing_cash"))
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_custodian_bank"
    error = refused(doc, ATTACH_CARD_OP)
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_prepaid_issuer"
    error = refused(doc, ATTACH_SHOPS_OP)
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_channel"

    error = refused(blank(), without(CHANNEL_OP, destination_role="acquirer",
                                     destination_selector={"product_id": "p_acq"}))
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_path_sink"
    error = refused(blank(), without(CHANNEL_OP, destination_role="acquirer"))
    assert error.reason == "missing_argument" and error.details["missing"] == ["destination_selector"]


def test_the_kits_compose_into_a_larger_world_that_stays_valid():
    """Two issuers on one rail and one bank, two Pops (one keeps everything as
    cash), and a second product on a vendor a kit made: the contracts the
    kits author name products, so the world still loads (ADR-0008 decision 86)."""
    ctx = run(
        world(DIRECT_WORLD),
        without(ISSUER_OP, vendor_id="v_finch", product_id="p_finch_card",
                pipeline_profile_id="finch_profile"),
        without(ATTACH_CARD_OP, product_id="p_finch_card", opening_balance=500),
        without(POP_OP, pop_id="pop_students", pop_label="Students", pop_count=300),
        without(BANK_POP_OP, pop_id="pop_students", cash_share=1),
        without(ATTACH_CARD_OP, pop_id="pop_students", product_id="p_finch_card", opening_balance=0),
        without(ATTACH_SHOPS_OP, pop_id="pop_students"),
        op("create_product", vendor_id=RAIL_V, product_id="p_wire_extra", product_label="Extra",
           product_class="SinkProduct", pipeline_profile_id="wire_profile",
           entity_roles={"self_agent": {"agent_id": RAIL_V},
                         "self_product": {"product_id": "p_wire_extra"}},
           default_product_role="self_product"),
    )
    assert assert_accepted(ctx.doc) == []
    # The second issuer's claims were added to the bank's cash, not put in place of it.
    rows = product(ctx.doc, BANK)["deposit_opening_balances"]
    assert d.container_openings(product(ctx.doc, BANK))[0]["opening_amount"] == sum(
        r["opening_amount"] for r in rows) == 177000.0


def test_a_link_is_refused_on_a_product_of_the_wrong_class():
    doc = world(DIRECT_WORLD[:5])
    error = refused(doc, without(ATTACH_CARD_OP, product_id=SHOPS))
    assert error.reason == "not_allowed" and error.details["product_class"] == "SinkChannelProduct"
    error = refused(doc, without(ATTACH_SHOPS_OP, product_id=CARD))
    assert error.reason == "not_allowed"
    assert error.details["codes"] == ["E_CHANNEL_LINK_CLASS_INVALID"]


def test_backing_cash_is_raised_on_request_and_checked_otherwise():
    doc = world(DIRECT_WORLD[:2])  # the custodian opens with no cash

    # Not asked to raise it, and it would be short: the payment source is missing.
    error = refused(doc, without(ISSUER_OP, "top_up_backing_cash"))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["top_up_backing_cash"]
    assert error.details["codes"] == ["E_CUSTODIAN_CASH_SHORT"]
    assert error.details["shortfall"] == 51000.0
    assert error.details["backing"] == {"product_id": BANK, "container_ref": "cash_container",
                                        "opening_amount": 0.0, "needed": 51000.0}

    # Asked: the custodian's cash rises by what the kit opens, and the preview says so.
    ctx = run(doc, ISSUER_OP)
    assert d.container_openings(product(ctx.doc, BANK))[0]["opening_amount"] == 51000.0
    top_up = next(f for f in ctx.money_facts if f["amount"] == "Backing cash top-up")
    assert top_up["opening_amount"] == {"from": 0.0, "raised_by": 51000.0, "to": 51000.0}
    assert top_up["holder"] == f"product '{BANK}' of vendor '{BANK_V}'"
    assert "E_CUSTODIAN_CASH_SHORT" in top_up["runtime_resolution"]

    # Cash that already covers the claims needs no raise and gets none.
    covered = run(doc, op("set_container_opening", product_id=BANK,
                          container_ref="cash_container", opening_amount=60000)).doc
    ctx = run(covered, without(ISSUER_OP, "top_up_backing_cash"))
    assert "Backing cash top-up" not in fact_amounts(ctx)
    assert d.container_openings(product(ctx.doc, BANK))[0]["opening_amount"] == 60000


def test_a_pops_claim_is_covered_by_the_custodians_cash():
    doc = world(DIRECT_WORLD[:5])  # the custodian's cash equals the issuer's two claims
    error = refused(doc, without(BANK_POP_OP, "top_up_backing_cash"))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["top_up_backing_cash"]
    assert error.details["codes"] == ["E_CUSTODIAN_CASH_SHORT"]
    assert error.details["shortfall"] == 75000.0
    ctx = run(doc, BANK_POP_OP)
    assert d.container_openings(product(ctx.doc, BANK))[0]["opening_amount"] == 126000.0
    assert "E_CUSTODIAN_CASH_SHORT" not in [e.code for e in report(ctx.doc).errors]


def test_an_opening_balance_is_covered_by_the_issuers_customer_funds_cash():
    doc = world(DIRECT_WORLD[:6])  # the issuer's customer-funds cash opens at 0
    error = refused(doc, without(ATTACH_CARD_OP, "top_up_backing_cash"))
    assert error.reason == "missing_money_fact"
    assert error.details["missing"] == ["top_up_backing_cash"]
    assert error.details["codes"] == ["E_OPENING_CASH_SHORT"]

    ctx = run(doc, ATTACH_CARD_OP)
    cash = next(r for r in d.container_openings(product(ctx.doc, CARD))
                if r["container_ref"] == models.CUSTOMER_FUNDS_CASH_CONTAINER_REF)
    assert cash["opening_amount"] == 2000.0
    assert "E_OPENING_CASH_SHORT" not in [e.code for e in report(ctx.doc).errors]

    # No opening balance: nothing to cover, nothing raised.
    ctx = run(doc, without(ATTACH_CARD_OP, "top_up_backing_cash", opening_balance=0))
    assert "Backing cash top-up" not in fact_amounts(ctx)


def test_banking_a_pop_switches_the_load_debtor_and_says_so():
    doc = world(DIRECT_WORLD[:5])
    demand = d.require_demand(profile(doc, "wire_profile"), models.SD_LOAD_POP_TO_RAIL)
    assert demand["debtor_role"] == "ctx.pop"  # no Pop was banked when the rail was made
    ctx = run(doc, BANK_POP_OP)
    assert d.require_demand(profile(ctx.doc, "wire_profile"),
                            models.SD_LOAD_POP_TO_RAIL)["debtor_role"] == models.LOAD_PAYER_ROLE
    assert [e["args"] for e in ctx.expanded if e["op"] == "set_demand_parties"] == [{
        "pipeline_profile_id": "wire_profile", "settlement_demand_id": models.SD_LOAD_POP_TO_RAIL,
        "debtor_role": models.LOAD_PAYER_ROLE}]
    switched = notes_of(ctx, "load_debtor_switched")
    assert len(switched) == 1 and switched[0]["previous"] == "ctx.pop"
    assert switched[0]["codes"] == ["E_POP_SETTLEMENT_INVALID"]

    # A rail made once a Pop is banked names load_payer from the start.
    ctx = run(ctx.doc, without(RAIL_OP, vendor_id="v_wire_2", product_id="p_wire_2",
                               pipeline_profile_id="wire_2_profile"))
    assert d.require_demand(profile(ctx.doc, "wire_2_profile"),
                            models.SD_LOAD_POP_TO_RAIL)["debtor_role"] == models.LOAD_PAYER_ROLE
    assert notes_of(ctx, "load_debtor_chosen")[0]["value"] == models.LOAD_PAYER_ROLE


def test_a_pop_that_keeps_everything_as_cash_is_banked_with_no_claim_row():
    doc = world(DIRECT_WORLD[:5])
    ctx = run(doc, without(BANK_POP_OP, "top_up_backing_cash", cash_share=1))
    assert d.require_pop(ctx.doc, POP)["own_funds"]["cash_share"] == 1
    assert [e["op"] for e in ctx.expanded] == ["bind_pop_custodian", "set_demand_parties"]
    assert all(r["holder_id"] != POP for r in product(ctx.doc, BANK)["deposit_opening_balances"])


def test_a_reserved_intent_id_is_refused_where_a_kit_would_relabel_into_it():
    error = refused(blank(), without(CHANNEL_OP, outgoing_intent_ids={"Spend": "Return"}))
    assert error.reason == "reserved_id"
    assert error.details["codes"] == ["E_PIPELINE_INTENT_ID_RESERVED"]
    doc = world(DIRECT_WORLD[:2])
    error = refused(doc, without(ISSUER_OP, spend_intent_id="Spend"))
    assert error.reason == "reserved_id"
    error = refused(blank(), without(CHANNEL_OP, outgoing_intent_ids={"Spend-Clearing": "Purchase"}))
    assert error.reason == "unknown_argument"  # a single_message channel has no clearing


def test_a_dual_message_channel_needs_its_capture_delay():
    dual = without(CHANNEL_OP, message_pattern="dual_message")
    error = refused(blank(), dual)
    assert error.reason == "missing_argument" and error.details["missing"] == ["capture_delay_days"]
    ctx = run(blank(), without(dual, capture_delay_days=2, capture_rate=0.9))
    shops = product(ctx.doc, SHOPS)
    assert (shops["message_pattern"], shops["capture_delay_days"], shops["capture_rate"]) == (
        "dual_message", 2, 0.9)
    assert suggested_fields(ctx)["outgoing_intent_ids.Spend-Clearing"] == "Purchase"
    assert suggested_fields(ctx)["outgoing_intent_ids.Spend-Authorization"] == "Purchase-Authorization"
    error = refused(blank(), without(CHANNEL_OP, capture_delay_days=1))
    assert error.reason == "not_allowed"


def test_the_four_party_path_reads_the_issuer_ids_or_asks_for_them():
    doc = world(DIRECT_WORLD[:2] + (PATH_ISSUER_OP,))
    read = {"instrument_intents.spend": "Card-Purchase", "instrument_intents.refund": "Card-Refund"}
    # Not named and not given: read from the issuer profile of the instrument
    # the new channel accepts.
    ctx = run(doc, without(FOUR_PARTY_OP, "instrument_profile_id"))
    assert {n["field"]: n["value"] for n in notes_of(ctx, "read_from_document")} == read
    assert "instrument_intents.spend" not in suggested_fields(ctx)
    # Named: read from that profile.
    ctx = run(doc, FOUR_PARTY_OP)
    assert {n["field"]: n["value"] for n in notes_of(ctx, "read_from_document")} == read
    # No instrument and no profile named: the kit's own suggestion.
    ctx = run(world(DIRECT_WORLD[:2]), without(FOUR_PARTY_OP, "instrument_profile_id"))
    assert suggested_fields(ctx)["instrument_intents.spend"] == "Purchase"
    assert suggested_fields(ctx)["instrument_intents.refund"] == "Refund"
    # No kit leaves the retired note: a mismatch is the preview's to report.
    assert notes_of(ctx, "instrument_intent_unhandled") == []
    # Given: the author's ids win over the profile.
    ctx = run(doc, without(FOUR_PARTY_OP, instrument_intents={"spend": "Buy", "refund": "Unbuy"}))
    last_hop = profile(ctx.doc, "proc_profile")["transaction_intents"]
    assert [i["destinations"][0]["outgoing_intent_id"] for i in last_hop] == [
        "Buy-Authorization", "Buy", "Unbuy-Authorization", "Unbuy"]
    # A profile that is not there, and one that posts no purchase.
    error = refused(doc, without(FOUR_PARTY_OP, instrument_profile_id="no_such_profile"))
    assert error.reason == "missing_companion" and error.details["companion"] == "kit_prepaid_issuer"
    error = refused(doc, without(FOUR_PARTY_OP, instrument_profile_id="wire_profile"))
    assert error.reason == "missing_argument"
    assert error.details["missing"] == ["instrument_intents.spend", "instrument_intents.refund"]
    assert error.details["candidates"] == {"instrument_intents.spend": [],
                                           "instrument_intents.refund": []}


# ================================================== acceptance criterion 2
#
# Every kit on configs/prototype_v3_runtime_example.yaml. The ids below are
# the ids of that config.

D_POP = "pop_main"
D_BANK = "prod_proto_bank_deposits"
D_RAIL = "prod_bank_transfer"
D_ALPHA = "prod_prepaid_alpha"
D_CHANNEL = "prod_card_acceptance"
D_ISSUER_PROFILE = "prepaid_card_pipeline"


@pytest.fixture()
def default_doc() -> dict[str, Any]:
    doc = d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))
    assert report(doc).valid
    return doc


NEW_POP_OP = without(POP_OP, daily_transact_amount={"amount": 20, "currency": "USD"},
                     own_funds={"opening_amount": {"amount": 100, "currency": "USD"},
                                "daily_income": {"amount": 10, "currency": "USD"}},
                     spending_needs=[{**NEED, "share": 1.0,
                                      "avg_ticket": {"amount": 10, "currency": "USD"}}])
D_ISSUER_OP = without(ISSUER_OP, funding_rail_product={"product_id": D_RAIL},
                      correspondent_product={"product_id": D_BANK})
D_FOUR_PARTY_OP = without(FOUR_PARTY_OP, instrument_profile_id=D_ISSUER_PROFILE)

APPLIED_ON_DEFAULT = {
    "kit_custodian_bank": (without(CUSTODIAN_OP, cash_opening_amount=1000),),
    "kit_funding_rail": (RAIL_OP,),
    "kit_prepaid_issuer": (D_ISSUER_OP,),
    "kit_path_sink": (PATH_SINK_OP,),
    "kit_channel": (CHANNEL_OP,),
    "kit_four_party_card_path": (
        D_FOUR_PARTY_OP,
        op("update_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.5),
        without(ATTACH_SHOPS_OP, pop_id=D_POP, spend_share=0.5)),
    "kit_bank_pop": (NEW_POP_OP, without(BANK_POP_OP, custodian_product={"product_id": D_BANK})),
    "kit_attach_instrument": (NEW_POP_OP, without(ATTACH_CARD_OP, product_id=D_ALPHA)),
    "kit_attach_channel": (
        CHANNEL_OP,
        op("update_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.5),
        without(ATTACH_SHOPS_OP, pop_id=D_POP, spend_share=0.5)),
}


@pytest.mark.parametrize("kit", KITS)
def test_criterion_2_every_kit_applies_to_the_default_world_and_it_stays_valid(default_doc, kit):
    ctx = run(default_doc, *APPLIED_ON_DEFAULT[kit])
    assert kit in {e["from_kit"] for e in ctx.expanded} | {
        o["op"] for o in APPLIED_ON_DEFAULT[kit]}
    warnings = assert_accepted(ctx.doc)
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" not in warnings
    assert "W_CLEARING_ROUTE_MISSES_INSTRUMENT" not in warnings


REFUSED_ON_DEFAULT = {
    # Ids of the default world are taken.
    "kit_custodian_bank": (without(CUSTODIAN_OP, product_id=D_BANK), "id_in_use"),
    "kit_funding_rail": (without(RAIL_OP, pipeline_profile_id="funding_rail_pipeline"), "id_in_use"),
    "kit_prepaid_issuer": (without(D_ISSUER_OP, pipeline_profile_id=D_ISSUER_PROFILE), "id_in_use"),
    "kit_path_sink": (without(PATH_SINK_OP, vendor_id="vendor_scheme"), "id_in_use"),
    "kit_channel": (without(CHANNEL_OP, product_id=D_CHANNEL), "id_in_use"),
    "kit_four_party_card_path": (
        without(FOUR_PARTY_OP, instrument_profile_id="no_such_profile"), "missing_companion"),
    # The Pop of the default world is banked, holds the card and spends at the channel.
    "kit_bank_pop": (without(BANK_POP_OP, pop_id=D_POP, custodian_product={"product_id": D_BANK}),
                     "id_in_use"),
    "kit_attach_instrument": (without(ATTACH_CARD_OP, pop_id=D_POP, product_id=D_ALPHA), "id_in_use"),
    "kit_attach_channel": (without(ATTACH_SHOPS_OP, pop_id=D_POP, product_id=D_CHANNEL), "id_in_use"),
}


@pytest.mark.parametrize("kit", KITS)
def test_criterion_2_a_kit_the_default_world_cannot_take_is_refused_with_a_named_reason(default_doc, kit):
    operation, reason = REFUSED_ON_DEFAULT[kit]
    error = refused(default_doc, operation)
    assert error.reason == reason, error.to_dict()
    assert error.message and (error.operation == kit or error.from_kit == kit)


def test_on_the_default_world_the_kits_read_what_the_document_already_says(default_doc):
    # A Pop of the default world is banked, so a new rail bills load_payer.
    ctx = run(default_doc, RAIL_OP)
    assert d.require_demand(profile(ctx.doc, "wire_profile"),
                            models.SD_LOAD_POP_TO_RAIL)["debtor_role"] == models.LOAD_PAYER_ROLE
    # The shipped rail declares no payout intent of its own, so the new issuer
    # forwards a Withdraw under the suggestion; a rail made by the kit declares
    # one, and that one is read (see the four-party world above).
    ctx = run(default_doc, D_ISSUER_OP)
    assert "names.withdraw_payout_intent_id" not in {
        n["field"] for n in notes_of(ctx, "read_from_document")}
    assert suggested_fields(ctx)["names.withdraw_payout_intent_id"] == "Withdraw-Payout"
    # The four-party path relabels into the ids the shipped issuer profile posts
    # on, and into the authorization ids the shipped routes deliver.
    ctx = run(default_doc, D_FOUR_PARTY_OP)
    read = {n["field"]: n["value"] for n in notes_of(ctx, "read_from_document")}
    assert read == {"instrument_intents.spend": "Purchase-Clearing-Issuer",
                    "instrument_intents.refund": "Refund-Clearing-Issuer",
                    "instrument_intents.spend_authorization": "Purchase-Authorization-Issuer",
                    "instrument_intents.refund_authorization": "Refund-Authorization-Issuer"}
    # The bank's cash is found as chapter 40 defines it, not by a name.
    ctx = run(default_doc, NEW_POP_OP, without(BANK_POP_OP, custodian_product={"product_id": D_BANK}))
    top_up = next(f for f in ctx.money_facts if f["amount"] == "Backing cash top-up")
    assert top_up["container_ref"] == "custodian_cash_container"
    assert top_up["opening_amount"]["raised_by"] == 75000.0


# ============================================================== review findings

_MONEY_OBJECT = {"amount": 100, "currency": "USD", "per": "unit"}

# Finding nested-unknown-keys-written: (kit, changed arguments, the stray key).
NESTED_UNKNOWN_KEYS: list[tuple[str, dict[str, Any], str]] = [
    ("kit_prepaid_issuer", {"onboarding_friction": {"min": 0.1, "max": 0.2, "mean": 0.15}}, "mean"),
    ("kit_prepaid_issuer", {"transaction_friction": {"min": 0.1, "max": 0.2, "mean": 0.15}}, "mean"),
    ("kit_prepaid_issuer", {"funding_rail_product": {"product_id": RAIL, "role": "rail"}}, "role"),
    ("kit_prepaid_issuer", {"correspondent_product": {"product_id": BANK, "claim_ref": "x"}}, "claim_ref"),
    ("kit_prepaid_issuer", {"names": {"settlement_claim": "s"}}, "settlement_claim"),
    ("kit_funding_rail", {"load_fee": {"count_cost": {"amount": 0.05, "per": "txn"},
                                       "payer_role": "ctx.instrument"}}, "per"),
    ("kit_funding_rail", {"withdraw_fee": {"amount_percentage": 0.001, "payer_role": "ctx.instrument",
                                           "payee_role": "self_agent"}}, "payee_role"),
    ("kit_channel", {"served_needs": [{**NEED, "share": 0.5}]}, "share"),
    ("kit_channel", {"coding_table": {"default": {"mcc": "5942", "threeds_rate": 0.0, "interchange": 0.02}}},
     "interchange"),
    ("kit_channel", {"destination_role": "acquirer", "destination_selector": {"product_id": CARD, "vendor": "v"}},
     "vendor"),
    ("kit_path_sink", {"forwards": [{"intent_id": "Switch-Purchase", "outgoing_intent_id": "Purchase",
                                     "value_date_policy": "same_day"}]}, "value_date_policy"),
    ("kit_four_party_card_path", {"channel": {**FOUR_PARTY_OP["args"]["channel"], "destination_role": "x"}},
     "destination_role"),
    ("kit_four_party_card_path", {"acquirer": {**FOUR_PARTY_OP["args"]["acquirer"], "forwards": []}}, "forwards"),
    ("kit_four_party_card_path", {"instrument_intents": {"purchase": "Purchase"}}, "purchase"),
    ("kit_four_party_card_path", {"hop_intent_ids": {"issuer": {}}}, "issuer"),
    ("kit_bank_pop", {"custodian_product": {"product_id": BANK, "cash_share": 0.5}}, "cash_share"),
    ("kit_bank_pop", {"opening_amount": _MONEY_OBJECT}, "per"),
    ("kit_attach_instrument", {"opening_balance": _MONEY_OBJECT}, "per"),
    ("kit_attach_instrument", {"load_target_amount": _MONEY_OBJECT}, "per"),
]


@pytest.mark.parametrize("kit,changed,stray", NESTED_UNKNOWN_KEYS,
                         ids=[f"{k}:{s}" for k, _, s in NESTED_UNKNOWN_KEYS])
def test_nested_unknown_keys_written_are_refused(kit, changed, stray):
    """A key a nested object of a kit does not have is refused; none is handed
    on to a primitive that would write it or drop it."""
    doc, kit_op = staged(kit)
    error = refused(doc, without(kit_op, **changed))
    assert error.reason == "unknown_argument", error.message
    assert error.details["unknown"] == [stray]


def test_nested_unknown_keys_written_every_fixed_shape_of_a_kit_is_closed():
    """Every nested object of a kit is a closed group, or a map whose keys the
    author names and whose values have one declared shape. None is a bare
    object, and a group whose keys the message pattern decides is closed too."""
    maps: set[tuple[str, str]] = set()

    def walk(name: str, path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        for option in schema.get("anyOf", ()):
            walk(name, path, option)
        if schema.get("type") == "object":
            each = schema.get("additionalProperties")
            if each is False:
                assert schema.get("properties"), (name, path)
            else:
                # A map with authored keys: the key and the value are declared.
                assert isinstance(each, dict) and each, (name, path)
                assert schema.get("propertyNames", {}).get("type") == "string", (name, path)
                maps.add((name, path))
                walk(name, f"{path}.*", each)
            for key, sub in (schema.get("properties") or {}).items():
                walk(name, f"{path}.{key}", sub)
        if schema.get("type") == "array":
            assert isinstance(schema.get("items"), dict) and schema["items"], (name, path)
        walk(name, path, schema.get("items"))

    for name in KITS:
        for key, schema in registry.get_spec(name).params.items():
            walk(name, key, schema)
    assert maps == {
        ("kit_prepaid_issuer", "instrument_roles"),
        ("kit_channel", "coding_table"),
        ("kit_four_party_card_path", "channel.coding_table"),
    }
    # The ids of a channel and of each hop are one field per message id.
    messages = {"Spend", "Return", "Spend-Authorization", "Spend-Clearing", "Return-Authorization",
                "Return-Clearing"}
    assert set(registry.get_spec("kit_channel").params["outgoing_intent_ids"]["properties"]) == messages
    hops = registry.get_spec("kit_four_party_card_path").params["hop_intent_ids"]["properties"]
    assert set(hops) == {"acquirer", "scheme", "processor"}
    assert all(set(hop["properties"]) == messages for hop in hops.values())


# Finding empty-string-ids-accepted: (kit, changed arguments).
EMPTY_IDS: list[tuple[str, dict[str, Any]]] = [
    *((kit, {key: ""}) for kit in ("kit_custodian_bank", "kit_funding_rail", "kit_prepaid_issuer",
                                   "kit_channel", "kit_path_sink")
      for key in ("vendor_id", "product_id", "pipeline_profile_id")),
    ("kit_custodian_bank", {"names": {"cash_container_ref": ""}}),
    ("kit_custodian_bank", {"names": {"self_product_role": "  "}}),
    ("kit_funding_rail", {"names": {"demand_sequence_id": ""}}),
    ("kit_funding_rail", {"names": {"withdraw_fee_id": " "}}),
    ("kit_prepaid_issuer", {"names": {"settlement_claim_ref": ""}}),
    ("kit_prepaid_issuer", {"spend_intent_id": ""}),
    ("kit_prepaid_issuer", {"refund_intent_id": "  "}),
    ("kit_channel", {"outgoing_intent_ids": {"Spend": ""}}),
    ("kit_path_sink", {"forwards": [{"intent_id": "", "outgoing_intent_id": "Purchase"}]}),
    ("kit_path_sink", {"forwards": [{"intent_id": "Switch-Purchase", "outgoing_intent_id": ""}],
                       "fee": None, "receipt_opening_amount": None}),
    ("kit_four_party_card_path", {"acquirer": {**FOUR_PARTY_OP["args"]["acquirer"], "vendor_id": ""}}),
    ("kit_four_party_card_path", {"channel": {**FOUR_PARTY_OP["args"]["channel"], "product_id": ""}}),
    ("kit_four_party_card_path", {"instrument_intents": {"spend": ""}}),
    ("kit_bank_pop", {"claim_ref": ""}),
    ("kit_bank_pop", {"claim_ref": "   "}),
]


@pytest.mark.parametrize("kit,changed", EMPTY_IDS, ids=[f"{k}:{sorted(c)[0]}:{i}" for i, (k, c) in enumerate(EMPTY_IDS)])
def test_empty_string_ids_accepted_are_refused(kit, changed):
    """A kit creates nothing under an empty or whitespace-only id, and does not
    read an empty id as "not given" and write a suggestion in its place."""
    doc, kit_op = staged(kit)
    error = refused(doc, without(kit_op, **changed))
    assert error.reason == "invalid_argument", (error.reason, error.message)



# ------------------------------------------------- renames later in the batch


def _renames_of_the_direct_world() -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Every vendor, product, profile and Pop of the direct world under a new
    id, as the renames that follow the kits in one batch."""
    new_ids: dict[str, str] = {}
    renames: list[dict[str, Any]] = []
    for field, kind, ids in (
            ("product_id", "product", (BANK, RAIL, CARD, SHOPS)),
            ("vendor_id", "vendor", (BANK_V, RAIL_V, ISSUER_V, SHOPS_V)),
            ("pipeline_profile_id", "profile", ("harbor_bank_profile", "wire_profile", CARD_PROFILE,
                                                "shops_profile")),
            ("pop_id", "pop", (POP,))):
        for old in ids:
            new_ids[old] = f"renamed_{len(new_ids)}"
            renames.append(op(f"rename_{kind}", **{field: old, f"new_{field}": new_ids[old]}))
    return new_ids, renames


def test_rename_in_batch_every_kit_fact_names_the_final_ids():
    """A kit names its money facts when it runs. A rename later in the same
    batch changes an id the fact names: the fact follows it, and nothing else
    about the fact changes."""
    plain = run(blank(), *DIRECT_WORLD)
    new_ids, renames = _renames_of_the_direct_world()
    renamed = run(blank(), *DIRECT_WORLD, *renames)
    assert renamed.doc != plain.doc and len(renamed.money_facts) == len(plain.money_facts) > 10

    text = json.dumps(plain.money_facts)
    named = 0
    for old, new in new_ids.items():
        text, count = re.subn(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])", new, text)
        named += count
    assert named > 40, "the facts of the kits name the parties by id"
    expected = json.loads(text)
    for got, want in zip(renamed.money_facts, expected):
        assert got == want
    # The same holds for a chain: each id renamed twice.
    again = [op(o["op"], **{k: (v + "_b" if k.startswith("new_") else new_ids[v])
                            for k, v in o["args"].items()}) for o in renames]
    chained = run(blank(), *DIRECT_WORLD, *renames, *again)
    assert chained.money_facts == json.loads(re.sub(r"(renamed_\d+)", r"\1_b", text))


def test_rename_in_batch_a_fee_and_a_demand_fact_follow_their_own_rename():
    doc, kit_op = staged("kit_path_sink")
    ctx = run(doc, kit_op,
              op("rename_fee", pipeline_profile_id="switch_profile", fee_id="fee_p_switch", new_fee_id="fee_x"),
              op("rename_container", pipeline_profile_id="switch_profile",
                 container_ref="settlement_container", new_container_ref="till"),
              op("rename_profile", pipeline_profile_id="switch_profile", new_pipeline_profile_id="switch_x"))
    fee = next(f for f in ctx.money_facts if f["amount"] == "Fee")
    assert (fee["pipeline_profile_id"], fee["fee_id"]) == ("switch_x", "fee_x")
    assert "profile 'switch_x' fee_sequences" in fee["profile_and_field"] and ".fees[fee_x]" in fee["profile_and_field"]
    assert "container 'till'" in fee["payment_source"]

    doc, kit_op = staged("kit_funding_rail")
    ctx = run(doc, kit_op, op("rename_demand", pipeline_profile_id="wire_profile",
                              settlement_demand_id=models.SD_WITHDRAW_RAIL_TO_POP,
                              new_settlement_demand_id="sd_payout"))
    withdraw = next(f for f in ctx.money_facts if f["amount"] == "Withdraw")
    assert withdraw["settlement_demand_id"] == "sd_payout"
    assert withdraw["profile_and_field"] == "profile 'wire_profile' settlement demand 'sd_payout'"
    # The other demand of the profile kept its id.
    load = next(f for f in ctx.money_facts if f["amount"] == "Load")
    assert load["settlement_demand_id"] == models.SD_LOAD_POP_TO_RAIL


# ------------------------------------- a draft section of another type
#
# A kit reads the document it is applied to. A section, a row or an id of
# another type in a part it only reads is passed over: the kit answers with
# what it would answer without it, or with a named refusal.

_NEW_POP = op(
    "create_pop", pop_id="pop_n", pop_label="N", pop_count=10, daily_onboard=0, daily_active=0,
    daily_transact_amount=1, refund_to_purchase_ratio=0, own_funds={"opening_amount": 1, "daily_income": 1},
    spending_needs=[{**NEED, "share": 1, "avg_ticket": 1}])
_ATTACH_ALPHA = op("kit_attach_instrument", pop_id="pop_n", product_id="prod_prepaid_alpha",
                   load_target_amount=5, opening_balance=2, top_up_backing_cash=True)
_BANK_NEW_POP = op("kit_bank_pop", pop_id="pop_n", custodian_product={"product_id": "prod_proto_bank_deposits"},
                   cash_share=0.5, top_up_backing_cash=True)
_SECOND_PATH = op(
    "kit_four_party_card_path",
    channel=dict(vendor_id=SHOPS_V, product_id=SHOPS, pipeline_profile_id="shops_profile",
                 accepted_instrument_classes=[PREPAID], message_pattern="dual_message",
                 capture_delay_days=1, served_needs=[NEED], coding_table=CODING),
    acquirer=dict(vendor_id="v_acq", product_id="p_acq", pipeline_profile_id="acq_profile"),
    scheme=dict(vendor_id="v_net", product_id="p_net", pipeline_profile_id="net_profile",
                settlement_opening_amount=0),
    processor=dict(vendor_id="v_proc", product_id="p_proc", pipeline_profile_id="proc_profile"),
    instrument_profile_id="prepaid_card_pipeline")


def _default_world() -> dict[str, Any]:
    return d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("wrong", [5, True, "x", {"a": 1}, [5, "x", None], None], ids=repr)
def test_wrong_typed_section_read_a_kit_passes_over_it(wrong):
    def put(change) -> dict[str, Any]:
        doc = _default_world()
        change(doc)
        return doc

    def bank(doc: dict[str, Any]) -> dict[str, Any]:
        return d.require_product(doc, "prod_proto_bank_deposits")[1]

    def issuer_profile(doc: dict[str, Any]) -> dict[str, Any]:
        return d.require_profile(doc, "prepaid_card_pipeline")

    cases = [
        # The links of another Pop, read for the cash that covers opening balances.
        (lambda doc: d.pops(doc)[0].__setitem__("product_links", wrong), [_NEW_POP, _ATTACH_ALPHA]),
        # The opening rows of the custodian, read for the cash that covers a new claim.
        (lambda doc: bank(doc).__setitem__("deposit_opening_balances", wrong), [_NEW_POP, _BANK_NEW_POP]),
        # A trigger and a fee id of the instrument's profile, read for its money-moving intents.
        (lambda doc: issuer_profile(doc)["posting_rules"][0].__setitem__("trigger_id", wrong), [_SECOND_PATH]),
        (lambda doc: issuer_profile(doc)["fee_sequences"][0]["fees"][0].__setitem__("fee_id", wrong),
         [_SECOND_PATH]),
    ]
    for change, operations in cases:
        doc = put(change)
        before = copy.deepcopy(doc)
        try:
            registry.run_batch(doc, operations)
        except OperationError as refusal:
            assert refusal.reason and refusal.message
        assert doc == before


# ======================================================================
# Review fixes of handoff 98 (ADR-0012 decisions 24 and 25): spec 97
# §Fitting kits to existing routes, §Settlement in the four-party kit,
# acceptance criteria 21, 22, 23, 25 and 26. Criterion 24, the mismatch
# report, is in tests/test_wb_routes.py.
#
# The edited worlds are exported and run in the simulation, unchanged.

D_BETA = "prod_prepaid_beta"
D_ACQUIRER = "prod_acquiring"
D_SCHEME = "prod_scheme_access"
D_PROCESSOR = "prod_processor_services"
D_PURCHASE, D_REFUND = "Purchase-Clearing-Issuer", "Refund-Clearing-Issuer"
D_PURCHASE_AUTH, D_REFUND_AUTH = "Purchase-Authorization-Issuer", "Refund-Authorization-Issuer"
# The need of the default Pop that no shipped channel serves.
D_UNSERVED_NEED = {"geography": "overseas", "category": "travel", "presence": "in_person"}
D_TEXT = DEFAULT_PATH.read_text(encoding="utf-8")


def default_session():
    session = SessionStore().open(yaml_text=D_TEXT)
    assert session.state()["valid"] is True
    return session


def confirmed(session, *operations: dict[str, Any]) -> dict[str, Any]:
    """Preview a batch, confirm it, and return the preview."""
    body = session.preview(list(operations))
    session.apply(body["preview_id"])
    return body


def read_notes(source: Any) -> dict[str, Any]:
    notes = source.notes if isinstance(source, registry.OpContext) else source["notes"]
    return {note["field"]: note["value"] for note in notes if note["kind"] == "read_from_document"}


def read_from(source: Any) -> dict[str, str]:
    """Argument -> where the kit says it read the value. The text is the
    note's `source`, and the note's message says the same to the author."""
    notes = source.notes if isinstance(source, registry.OpContext) else source["notes"]
    found: dict[str, str] = {}
    for note in notes:
        if note["kind"] != "read_from_document":
            continue
        assert isinstance(note["source"], str) and note["source"].strip(), note
        assert note["source"] in note["message"] and note["field"] in note["message"], note
        assert repr(note["value"]) in note["message"], note
        found[note["field"]] = note["source"]
    return found


def assert_read_from(source: Any, argument: str, *words: str) -> None:
    where = read_from(source)[argument]
    assert all(word in where for word in words), (argument, where, words)


async def run_export(session, ticks: int) -> tuple[SimulationEngine, list[dict]]:
    """Export the session's world, load it with the simulation loader and run
    it. The engine is the shipped one."""
    cfg, _warnings = load_config_from_string(session.export()["normalized_yaml"])
    engine = SimulationEngine(cfg)
    engine.state_from_idle()
    queue = engine.subscribe()
    for _ in range(ticks):
        await engine._run_one_tick(next_day_mode=True)
    events: list[dict] = []
    while True:
        try:
            events.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return engine, events


def events_of(events: list[dict], name: str, **fields: Any) -> list[dict[str, Any]]:
    return [e["data"] for e in events if e["event"] == name
            and all(e["data"].get(key) == value for key, value in fields.items())]


def purchase_postings(events: list[dict], product_id: str, trigger_id: str) -> list[dict[str, Any]]:
    """The postings that lower a holder's `customer_funds` at an issuer."""
    return events_of(events, "posting_entry_event", product_id=product_id, trigger_id=trigger_id,
                     source_ledger_ref="customer_funds", destination_ledger_ref="settlement_funds")


def money(events: list[dict[str, Any]], key: str = "amount") -> float:
    return sum(_amount(e[key]) for e in events)


# ------------------------------------------------- criterion 21: the issuer


async def test_criterion_21_a_new_issuer_fits_the_shipped_routes_and_its_balance_falls_on_a_purchase():
    assert not {"spend_intent_id", "refund_intent_id", "instrument_roles"} & set(D_ISSUER_OP["args"])
    session = default_session()
    body = confirmed(session, D_ISSUER_OP)
    doc = body["document"]["parsed"]
    card_key = (ISSUER_V, CARD)

    # It posts on the ids the shipped routes deliver.
    assert read_notes(body)["spend_intent_id"] == D_PURCHASE
    assert read_notes(body)["refund_intent_id"] == D_REFUND
    world_after = routes.World(doc)
    assert world_after.posted_by(card_key) == {"purchase": [D_PURCHASE], "refund": [D_REFUND]}
    # It binds the roles those routes read through ctx.instrument.<role>, to
    # what the shipped cards bind them to.
    roles = product(doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    alpha_roles = product(doc, D_ALPHA)["pipeline_role_bindings"]["entity_roles"]
    for role in ("scheme_access_product", "processor_services_product"):
        assert roles[role] == alpha_roles[role]
        assert read_notes(body)[f"instrument_roles.{role}"] == alpha_roles[role]
        # "... and the preview says so": the channel whose routes read the
        # role, the reference they read it through, and that one selector was found.
        assert_read_from(body, f"instrument_roles.{role}", f"channel(s) '{D_CHANNEL}'", f"role '{role}'",
                         f"ctx.instrument.{role}", "this one selector")
    # "One distinct candidate is used, and the preview says where it was
    # read": the message and the channel of the route that delivers the id.
    assert_read_from(body, "spend_intent_id", "Spend-Clearing", f"channel '{D_CHANNEL}'",
                     "reaches the new instrument")
    assert_read_from(body, "refund_intent_id", "Return-Clearing", f"channel '{D_CHANNEL}'",
                     "reaches the new instrument")
    # A role no route reads is not copied.
    assert "cardholder_counterparty" not in roles
    # So the shipped channel reaches the new card, under ids it posts on.
    for route in world_after.routes(money_moving_only=True):
        if route.instrument == card_key:
            assert route.walk.followed and route.walk.reached
            assert set(route.walk.arriving_ids) <= {D_PURCHASE, D_REFUND}
    assert body["route_mismatches"] == [] and body["valid"] is True

    # Linked to the existing Pop, with a settled opening balance and no loads:
    # the only thing that lowers the balance is a purchase.
    opening = 60000.0
    confirmed(session, op(
        "kit_attach_instrument", pop_id=D_POP, product_id=CARD, load_target_amount=50,
        opening_balance=opening, onboarded_count=2000, loads_per_month=0, top_up_backing_cash=True))
    assert session.state()["valid"] is True
    engine, events = await run_export(session, 5)

    purchases = purchase_postings(events, CARD, D_PURCHASE)
    assert purchases, "a purchase cleared at the new issuer"
    assert all(D_POP in p["source_ledger_path"] for p in purchases)
    # The purchases came over the shipped route: the shipped processor handed
    # them to the new card under that id, for roots of the shipped channel.
    arrived = events_of(events, "transaction_intent_event", intent_id=D_PURCHASE,
                        destination_product_id=CARD, status="executed")
    assert arrived and {(a["product_id"], a["origin_product_id"]) for a in arrived} == {
        (D_PROCESSOR, D_CHANNEL)}
    assert money(purchases) == pytest.approx(money(arrived), abs=0.01 * len(arrived))
    refunds = events_of(events, "posting_entry_event", product_id=CARD, trigger_id=D_REFUND,
                        source_ledger_ref="settlement_funds", destination_ledger_ref="customer_funds")
    # Nothing was loaded, so the row is the opening balance less what cleared.
    ledger = engine.model.vendors[ISSUER_V].products[CARD].customer_funds_ledger(D_POP)
    assert money(purchases) > money(refunds) > 0
    assert ledger < opening
    assert ledger == pytest.approx(opening - money(purchases) + money(refunds),
                                   abs=0.01 * (len(purchases) + len(refunds)))


def test_criterion_21_the_issuer_reads_nothing_it_was_given():
    session = default_session()
    given = without(D_ISSUER_OP, spend_intent_id="Lark-Buy", refund_intent_id="Lark-Back",
                    instrument_roles={"scheme_access_product": {"product_id": D_PROCESSOR},
                                      "loyalty_partner": {"agent_id": "vendor_scheme"}})
    body = session.preview([given])
    doc = body["document"]["parsed"]
    assert routes.World(doc).posted_by((ISSUER_V, CARD)) == {"purchase": ["Lark-Buy"], "refund": ["Lark-Back"]}
    roles = product(doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    # The author's selector is used for a role the routes read, and a role the
    # author adds is bound as given.
    assert roles["scheme_access_product"] == {"product_id": D_PROCESSOR}
    assert roles["loyalty_partner"] == {"agent_id": "vendor_scheme"}
    assert not {"spend_intent_id", "refund_intent_id", "instrument_roles.scheme_access_product"} & set(
        read_notes(body))


def test_the_issuer_refuses_an_instrument_role_it_cannot_bind():
    doc = d.parse_yaml(D_TEXT)
    for roles, reason in (
            ({"funding_rail_product": {"product_id": D_RAIL}}, "invalid_argument"),   # the kit's own
            ({"self_agent": {"agent_id": "vendor_scheme"}}, "invalid_argument"),
            ({"ctx.instrument": {"product_id": D_SCHEME}}, "invalid_argument"),
            ({"scheme": {}}, "invalid_argument"),
            ({"scheme": {"local": True, "product_id": D_SCHEME}}, "invalid_argument"),
            ({"scheme": {"product_id": D_SCHEME, "role": "x"}}, "unknown_argument"),
            ({"scheme": {"product_id": "p_nowhere"}}, "missing_companion")):
        error = refused(doc, without(D_ISSUER_OP, instrument_roles=roles))
        assert error.reason == reason, (roles, error.to_dict())


def test_an_issuer_made_before_any_route_takes_the_ids_of_the_other_issuer_profiles():
    """No channel yet: there is no route to read. The ids of the issuer
    profiles other instruments bind are the candidates."""
    doc = world(DIRECT_WORLD[:2] + (PATH_ISSUER_OP,))
    second = without(ISSUER_OP, vendor_id="v_finch", product_id="p_finch_card",
                     pipeline_profile_id="finch_profile")
    ctx = run(doc, second)
    assert read_notes(ctx) == {"names.withdraw_payout_intent_id": "Withdraw-Payout",
                               "spend_intent_id": "Card-Purchase", "refund_intent_id": "Card-Refund"}
    # The note names the profile and the instrument the id was read from.
    assert_read_from(ctx, "spend_intent_id", f"profile '{CARD_PROFILE}'", f"instrument '{CARD}'",
                     "posts a purchase")
    assert_read_from(ctx, "refund_intent_id", f"profile '{CARD_PROFILE}'", f"instrument '{CARD}'",
                     "posts a refund")
    assert_read_from(ctx, "names.withdraw_payout_intent_id", f"the profile of rail product '{RAIL}'")
    assert routes.World(ctx.doc).posted_by(("v_finch", "p_finch_card")) == {
        "purchase": ["Card-Purchase"], "refund": ["Card-Refund"]}


# ------------------------------------- criterion 22: the channel and the path

# A channel of this file that serves the need the default Pop has nowhere to
# spend, so that what it clears is its own.
_D22_CHANNEL = dict(vendor_id=SHOPS_V, product_id=SHOPS, pipeline_profile_id="shops_profile",
                    accepted_instrument_classes=[PREPAID], served_needs=[D_UNSERVED_NEED],
                    coding_table={"default": {"mcc": "4722", "threeds_rate": 0.0}})
D22_KITS: dict[str, dict[str, Any]] = {
    "channel_to_instrument": op(
        "kit_channel", **_D22_CHANNEL, message_pattern="dual_message", capture_delay_days=1,
        destination_role="ctx.instrument"),
    "channel_to_the_existing_acquirer": op(
        "kit_channel", **_D22_CHANNEL, message_pattern="single_message",
        destination_role="acquirer", destination_selector={"product_id": D_ACQUIRER}),
    "four_party_card_path": op(
        "kit_four_party_card_path",
        channel=dict(**_D22_CHANNEL, message_pattern="dual_message", capture_delay_days=1),
        acquirer=dict(vendor_id="v_acq", product_id="p_acq", pipeline_profile_id="acq_profile"),
        scheme=dict(vendor_id="v_net", product_id="p_net", pipeline_profile_id="net_profile",
                    settlement_opening_amount=1000),
        processor=dict(vendor_id="v_proc", product_id="p_proc", pipeline_profile_id="proc_profile")),
}
# What each kit reads from the default world when no intent id is given.
D22_READ: dict[str, dict[str, str]] = {
    "channel_to_instrument": {
        "outgoing_intent_ids.Spend-Clearing": D_PURCHASE, "outgoing_intent_ids.Return-Clearing": D_REFUND,
        "outgoing_intent_ids.Spend-Authorization": D_PURCHASE_AUTH,
        "outgoing_intent_ids.Return-Authorization": D_REFUND_AUTH},
    "channel_to_the_existing_acquirer": {
        "outgoing_intent_ids.Spend": "Purchase-Presentment",
        "outgoing_intent_ids.Return": "Refund-Presentment"},
    "four_party_card_path": {
        "instrument_intents.spend": D_PURCHASE, "instrument_intents.refund": D_REFUND,
        "instrument_intents.spend_authorization": D_PURCHASE_AUTH,
        "instrument_intents.refund_authorization": D_REFUND_AUTH},
}

# Where each of those is read: what the note of the preview must name.
_POSTED_BY_BOTH_CARDS = (f"profile '{D_ISSUER_PROFILE}'", f"instrument '{D_ALPHA}'", f"instrument '{D_BETA}'")
_DELIVERED_TO_BOTH_CARDS = (f"channel '{D_CHANNEL}'", f"instrument '{D_ALPHA}'", f"instrument '{D_BETA}'")
D22_READ_FROM: dict[str, dict[str, tuple[str, ...]]] = {
    "channel_to_instrument": {
        "outgoing_intent_ids.Spend-Clearing": (*_POSTED_BY_BOTH_CARDS, "posts a purchase"),
        "outgoing_intent_ids.Return-Clearing": (*_POSTED_BY_BOTH_CARDS, "posts a refund"),
        "outgoing_intent_ids.Spend-Authorization": ("Spend-Authorization", *_DELIVERED_TO_BOTH_CARDS),
        "outgoing_intent_ids.Return-Authorization": ("Return-Authorization", *_DELIVERED_TO_BOTH_CARDS)},
    # A single-message purchase is read from the money-moving purchase of the
    # shipped dual-message channel: its clearing.
    "channel_to_the_existing_acquirer": {
        "outgoing_intent_ids.Spend": ("Spend-Clearing", f"channel '{D_CHANNEL}'", f"product '{D_ACQUIRER}'"),
        "outgoing_intent_ids.Return": ("Return-Clearing", f"channel '{D_CHANNEL}'", f"product '{D_ACQUIRER}'")},
    "four_party_card_path": {
        "instrument_intents.spend": (*_POSTED_BY_BOTH_CARDS, "posts a purchase"),
        "instrument_intents.refund": (*_POSTED_BY_BOTH_CARDS, "posts a refund"),
        "instrument_intents.spend_authorization": ("Spend-Authorization", *_DELIVERED_TO_BOTH_CARDS),
        "instrument_intents.refund_authorization": ("Return-Authorization", *_DELIVERED_TO_BOTH_CARDS)},
}


def test_the_four_party_path_with_a_named_profile_says_it_read_the_ids_from_that_profile(default_doc):
    ctx = run(default_doc, D_FOUR_PARTY_OP)
    assert read_notes(ctx)["instrument_intents.spend"] == D_PURCHASE
    assert read_from(ctx)["instrument_intents.spend"] == f"profile '{D_ISSUER_PROFILE}' posts a purchase on it"
    assert read_from(ctx)["instrument_intents.refund"] == f"profile '{D_ISSUER_PROFILE}' posts a refund on it"


@pytest.mark.parametrize("case", sorted(D22_KITS))
async def test_criterion_22_a_new_channel_delivers_under_the_ids_the_shipped_issuer_posts_on(case):
    kit_op = D22_KITS[case]
    session = default_session()
    body = confirmed(session, kit_op)
    assert read_notes(body) == D22_READ[case]
    # "One distinct candidate is used, and the preview says where it was read."
    assert set(read_from(body)) == set(D22_READ[case])
    for argument, words in D22_READ_FROM[case].items():
        assert_read_from(body, argument, *words)
    assert body["valid"] is True and body["route_mismatches"] == []

    # Purchases and refunds reach both shipped cards under the ids their profile posts on.
    doc = body["document"]["parsed"]
    world_after = routes.World(doc)
    posted = world_after.posted_ids(profile(doc, D_ISSUER_PROFILE))
    assert posted == {"purchase": [D_PURCHASE], "refund": [D_REFUND]}
    delivered = {(route.instrument[1], route.message.direction): route.walk.arriving_ids
                 for route in world_after.routes(money_moving_only=True)
                 if route.channel == (SHOPS_V, SHOPS)}
    assert delivered == {(card, direction): posted[direction]
                         for card in (D_ALPHA, D_BETA) for direction in ("purchase", "refund")}

    # A share of the Pop's spend goes to the new channel.
    confirmed(session,
              op("update_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.6),
              op("kit_attach_channel", pop_id=D_POP, product_id=SHOPS, spend_share=0.4))
    assert session.state()["valid"] is True
    engine, events = await run_export(session, 12)

    # Spend was accepted at the new channel and reached the cards under the posted id.
    spends = events_of(events, "action_outcome", intent_kind="Spend", product_id=SHOPS)
    assert spends and any(s["status"] == "success" for s in spends)
    own = [a for a in events_of(events, "transaction_intent_event", intent_id=D_PURCHASE,
                                origin_product_id=SHOPS, status="executed")
           if a["destination_product_id"] in (D_ALPHA, D_BETA) and _amount(a["amount"]) > 0]
    assert own, "a purchase of the new channel reached a card as the posted id"
    # customer_funds moved on it: in each tick, at each card, what is posted
    # out of customer_funds on that id is what was handed to the card under
    # it, the new channel's purchases included.
    for tick_id, card in {(a["tick_id"], a["destination_product_id"]) for a in own}:
        arrived = events_of(events, "transaction_intent_event", tick_id=tick_id,
                            destination_product_id=card, intent_id=D_PURCHASE, status="executed")
        posted_now = [p for p in purchase_postings(events, card, D_PURCHASE) if p["tick_id"] == tick_id]
        assert money(posted_now) == pytest.approx(money(arrived), abs=0.01 * len(arrived))
        from_new = [a for a in own if (a["tick_id"], a["destination_product_id"]) == (tick_id, card)]
        assert money(posted_now) >= money(from_new) > 0
    # Nothing was left unpaid or reported to the operator on the way.
    assert events_of(events, "operator_message_event") == []


async def test_criterion_22_the_new_scheme_of_the_path_settles_with_the_shipped_issuers():
    """The four-party path on the default world: its scheme bills the shipped
    issuers for what its channel cleared, and they pay from their settlement
    claim at the shipped bank into the scheme's container."""
    session = default_session()
    confirmed(session, D22_KITS["four_party_card_path"],
              op("update_channel_link", pop_id=D_POP, product_id=D_CHANNEL, spend_share=0.6),
              op("kit_attach_channel", pop_id=D_POP, product_id=SHOPS, spend_share=0.4))
    engine, events = await run_export(session, 12)
    paid = [r for r in events_of(events, "settlement_resolution_event", pipeline_profile_id="net_profile",
                                 invoice_category="settlement_demand", final_status="paid")]
    assert paid and {r["payer_product_id"] for r in paid} <= {D_ALPHA, D_BETA}
    transfers = [x for x in events_of(events, "value_transfer_event", pipeline_profile_id="net_profile")
                 if x["transfer_id"] in {i for r in paid for i in r["transfer_ids"]}]
    assert transfers and all(
        x["source_product_id"] == D_BANK and x["source_claim_ref"] == "settlement"
        and x["source_holder_id"] in (D_ALPHA, D_BETA)
        and (x["destination_product_id"], x["destination_container_ref"]) == ("p_net", "settlement_container")
        for x in transfers)
    store = engine._pipeline_executor.balance_store
    assert store.balance("p_net", "settlement_container") == pytest.approx(
        1000 + money(transfers), abs=0.01 * len(transfers))


def test_a_channel_that_forwards_through_an_instrument_role_reads_the_ids_sent_to_that_product():
    ctx = run(d.parse_yaml(D_TEXT), op(
        "kit_channel", **_D22_CHANNEL, message_pattern="dual_message", capture_delay_days=1,
        destination_role="ctx.instrument.scheme_access_product"))
    assert read_notes(ctx) == {
        "outgoing_intent_ids.Spend-Authorization": "Purchase-Authorization-Scheme",
        "outgoing_intent_ids.Spend-Clearing": "Purchase-Clearing-Scheme",
        "outgoing_intent_ids.Return-Authorization": "Refund-Authorization-Scheme",
        "outgoing_intent_ids.Return-Clearing": "Refund-Clearing-Scheme"}
    assert routes.route_mismatches(d.parse_yaml(D_TEXT), ctx.doc) == []


def test_a_channel_to_a_product_no_channel_forwards_to_reads_the_ids_that_product_declares():
    """The default world without its channel: nothing forwards to the
    acquirer. Of the ids its profile declares, one ends at the cards under
    the id they post a purchase on, and one under the refund id."""
    doc = run(d.parse_yaml(D_TEXT),
              op("delete_product", product_id=D_CHANNEL, on_reference="cascade")).doc
    assert routes.World(doc).channels() == []
    ctx = run(doc, D22_KITS["channel_to_the_existing_acquirer"])
    assert read_notes(ctx) == D22_READ["channel_to_the_existing_acquirer"]
    # The note says the id is one the acquirer's profile declares, and where its path ends.
    for argument, direction in (("outgoing_intent_ids.Spend", "purchase"), ("outgoing_intent_ids.Return", "refund")):
        assert_read_from(ctx, argument, f"the profile of product '{D_ACQUIRER}' declares it",
                         f"instrument '{D_ALPHA}'", f"posts a {direction} on")


# ------------------------- criterion 32: an omitted authorization id

D_ACQUIRER_AUTH, D_ACQUIRER_REFUND_AUTH = "Purchase-Authorization-Acquirer", "Refund-Authorization-Acquirer"
_DUAL_TO_ACQUIRER = without(D22_KITS["channel_to_the_existing_acquirer"],
                            message_pattern="dual_message", capture_delay_days=1)


def _default_world_without_its_channel() -> dict[str, Any]:
    doc = run(d.parse_yaml(D_TEXT), op("delete_product", product_id=D_CHANNEL, on_reference="cascade")).doc
    assert routes.World(doc).channels() == []
    return doc


def test_criterion_32_two_unused_incoming_ids_of_the_destination_fail_the_preview_and_are_listed():
    """Spec 97 criterion 32, ADR-0012 decision 33. The default world without
    its channel: no channel uses the acquirer. Its profile declares four
    incoming ids; the two that end at the cards under a posted id are read
    for the clearings, and the two left are the candidates of each
    authorization. Two candidates are no answer: the kit asks, and does not
    write an id of its own that the acquirer would not forward."""
    doc = _default_world_without_its_channel()
    error = refused(doc, _DUAL_TO_ACQUIRER)
    assert error.operation == "kit_channel"
    arguments = ["outgoing_intent_ids.Spend-Authorization", "outgoing_intent_ids.Return-Authorization"]
    assert error.details["missing"] == arguments
    for argument in arguments:
        assert _candidates(error, argument) == [D_ACQUIRER_AUTH, D_ACQUIRER_REFUND_AUTH]
        # The incoming ids of the destination, all of them, are there too.
        assert error.details["destination_incoming_ids"][argument] == [
            D_ACQUIRER_AUTH, D_ACQUIRER_REFUND_AUTH, "Purchase-Presentment", "Refund-Presentment"]
    assert f"product '{D_ACQUIRER}'" in error.message

    # With one of them given, that id is used, and the one left is the one
    # candidate of the other authorization: it is used, and the preview says so.
    ctx = run(doc, without(_DUAL_TO_ACQUIRER, outgoing_intent_ids={"Spend-Authorization": D_ACQUIRER_AUTH}))
    written = {i["intent_id"]: i["destinations"][0]["outgoing_intent_id"]
               for i in profile(ctx.doc, "shops_profile")["transaction_intents"]}
    assert written == {"Spend-Authorization": D_ACQUIRER_AUTH, "Spend-Clearing": "Purchase-Presentment",
                       "Return-Authorization": D_ACQUIRER_REFUND_AUTH, "Return-Clearing": "Refund-Presentment"}
    assert read_notes(ctx) == {"outgoing_intent_ids.Spend-Clearing": "Purchase-Presentment",
                               "outgoing_intent_ids.Return-Clearing": "Refund-Presentment",
                               "outgoing_intent_ids.Return-Authorization": D_ACQUIRER_REFUND_AUTH}
    assert_read_from(ctx, "outgoing_intent_ids.Return-Authorization", f"product '{D_ACQUIRER}'",
                     "declares it as an incoming intent", "Return-Authorization", "the one such id")
    assert not [field for field in suggested_fields(ctx) if field.startswith("outgoing_intent_ids")]
    # Nothing is declared on the acquirer: it declared the ids already.
    assert notes_of(ctx, "intent_declared") == []
    assert profile(ctx.doc, "acquiring_pipeline") == profile(doc, "acquiring_pipeline")
    assert_accepted(ctx.doc)
    # Every message of the new channel reaches the cards.
    world_after = routes.World(ctx.doc)
    assert all(route.walk.followed and route.walk.reached for route in world_after.routes())
    # Both given: both used, nothing read for them.
    ctx = run(doc, without(_DUAL_TO_ACQUIRER, outgoing_intent_ids={
        "Spend-Authorization": D_ACQUIRER_REFUND_AUTH, "Return-Authorization": D_ACQUIRER_AUTH}))
    assert "outgoing_intent_ids.Return-Authorization" not in read_notes(ctx)


def test_decision_33_no_candidate_while_the_destination_declares_incoming_ids_fails_and_lists_them():
    """A kit-built acquirer declares the two ids of a single-message path. A
    dual-message channel sent to it reads them for its clearings; nothing is
    left for an authorization, and the acquirer would not forward an id it
    does not declare. The kit asks and lists the acquirer's incoming ids."""
    doc = run(blank(), *PATH_WORLD[:3], without(
        FOUR_PARTY_OP, channel={**FOUR_PARTY_OP["args"]["channel"], "message_pattern": "single_message",
                                "capture_delay_days": None})).doc
    incoming = [i["intent_id"] for i in profile(doc, "acq_profile")["transaction_intents"]]
    assert len(incoming) == 2
    second = op("kit_channel", vendor_id="v_stall", product_id="p_stall", pipeline_profile_id="stall_profile",
                accepted_instrument_classes=[PREPAID], message_pattern="dual_message", capture_delay_days=1,
                served_needs=[NEED], coding_table=CODING, destination_role="acquirer",
                destination_selector={"product_id": "p_acq"})
    error = refused(doc, second)
    arguments = ["outgoing_intent_ids.Spend-Authorization", "outgoing_intent_ids.Return-Authorization"]
    assert error.reason == "missing_argument" and error.details["missing"] == arguments
    for argument in arguments:
        assert _candidates(error, argument) == incoming
    # The author declares the ids on the acquirer and gives them.
    declared = run(doc, *(op("add_intent", pipeline_profile_id="acq_profile", intent_id=intent_id,
                             destinations=[{"destination_role": "scheme", "outgoing_intent_id": f"Net-{intent_id}",
                                            "value_date_policy": "same_day"}])
                          for intent_id in ("Acq-Auth", "Acq-Refund-Auth"))).doc
    # Two unused ids: still a choice. One given: the other is read.
    assert _candidates(refused(declared, second), arguments[0]) == ["Acq-Auth", "Acq-Refund-Auth"]
    ctx = run(declared, without(second, outgoing_intent_ids={"Return-Authorization": "Acq-Refund-Auth"}))
    assert read_notes(ctx)["outgoing_intent_ids.Spend-Authorization"] == "Acq-Auth"


def test_decision_33_the_suggestion_is_used_only_where_the_destination_declares_no_incoming_id():
    """A destination that declares no incoming id takes the kit's own
    suggestion, and the kit declares that id on it."""
    # A bare sink: a product and an empty profile.
    doc = run(blank(), op("create_profile", pipeline_profile_id="hub_profile"),
              op("create_vendor", vendor_id="v_hub", vendor_label="Hub", product={
                  "product_id": "p_hub", "product_label": "Hub", "product_class": "SinkProduct",
                  "pipeline_profile_id": "hub_profile"})).doc
    to_hub = without(CHANNEL_OP, message_pattern="dual_message", capture_delay_days=1,
                     destination_role="hub", destination_selector={"product_id": "p_hub"})
    ctx = run(doc, to_hub)
    suggested = suggested_fields(ctx)
    auth = {message: suggested[f"outgoing_intent_ids.{message}"]
            for message in ("Spend-Authorization", "Return-Authorization")}
    declared = [i for i in profile(ctx.doc, "hub_profile")["transaction_intents"]]
    assert [(i["intent_id"], i.get("destinations") or []) for i in declared] == [
        (auth["Spend-Authorization"], []), (auth["Return-Authorization"], [])]
    # The preview says so, per id, and the write is a primitive of the batch.
    said = {note["field"]: note for note in notes_of(ctx, "intent_declared")}
    assert set(said) == {f"outgoing_intent_ids.{message}" for message in auth}
    for message, intent_id in auth.items():
        note = said[f"outgoing_intent_ids.{message}"]
        assert (note["value"], note["pipeline_profile_id"]) == (intent_id, "hub_profile")
        assert intent_id in note["message"] and "hub_profile" in note["message"]
    assert [e["args"] for e in ctx.expanded if e["op"] == "add_intent"
            and e["args"]["pipeline_profile_id"] == "hub_profile"] == [
        {"pipeline_profile_id": "hub_profile", "intent_id": intent_id} for intent_id in auth.values()]
    # A money-moving id with no candidate is the suggestion too, and is not declared.
    assert suggested["outgoing_intent_ids.Spend-Clearing"] not in [i["intent_id"] for i in declared]
    # With no destination product at all there is nothing to declare on.
    ctx = run(blank(), without(CHANNEL_OP, message_pattern="dual_message", capture_delay_days=1))
    assert notes_of(ctx, "intent_declared") == []
    assert "outgoing_intent_ids.Spend-Authorization" in suggested_fields(ctx)


def test_decision_33_an_issuer_profile_declares_no_id_an_authorization_could_use():
    """A kit-built issuer declares its roots and the ids it posts on. An
    authorization that arrived under a posted id would move money, and no
    profile relabels into a root: neither is a candidate, so a dual-message
    channel sent straight to the instrument takes the kit's suggestion, and
    the kit declares it on the issuer profile."""
    doc = world(DIRECT_WORLD[:3])
    before = [i["intent_id"] for i in profile(doc, CARD_PROFILE)["transaction_intents"]]
    assert before == ["Withdraw", "Onboard", "Purchase", "Refund"]
    dual = without(CHANNEL_OP, message_pattern="dual_message", capture_delay_days=1)
    ctx = run(doc, dual)
    assert read_notes(ctx) == {"outgoing_intent_ids.Spend-Clearing": "Purchase",
                               "outgoing_intent_ids.Return-Clearing": "Refund"}
    auth = [suggested_fields(ctx)[f"outgoing_intent_ids.{message}"]
            for message in ("Spend-Authorization", "Return-Authorization")]
    assert [i["intent_id"] for i in profile(ctx.doc, CARD_PROFILE)["transaction_intents"]] == before + auth
    assert not set(auth) & set(before)
    # A second channel reads the ids the first one delivers.
    second = without(dual, vendor_id="v_stall", product_id="p_stall", pipeline_profile_id="stall_profile")
    again = run(ctx.doc, second)
    assert [read_notes(again)[f"outgoing_intent_ids.{message}"]
            for message in ("Spend-Authorization", "Return-Authorization")] == auth
    assert notes_of(again, "intent_declared") == []
    # The four-party path on the same issuer does the same for the ids the
    # processor relabels into.
    path = run(world(PATH_WORLD[:3]), FOUR_PARTY_OP)
    declared = {note["field"]: note["value"] for note in notes_of(path, "intent_declared")}
    assert declared == {"instrument_intents.spend_authorization": "Card-Purchase-Authorization",
                        "instrument_intents.refund_authorization": "Card-Refund-Authorization"}
    assert [i["intent_id"] for i in profile(path.doc, CARD_PROFILE)["transaction_intents"]][-2:] == list(
        declared.values())
    assert_accepted(run(blank(), *PATH_WORLD).doc)


# --------------------------------------------- criterion 23: two candidates

# A second way to the cards of the default world, under another purchase id.
_KIOSK = op(
    "kit_channel", vendor_id="v_kiosk", product_id="p_kiosk", pipeline_profile_id="kiosk_profile",
    accepted_instrument_classes=[PREPAID], message_pattern="single_message",
    served_needs=[D_UNSERVED_NEED], coding_table={"default": {"mcc": "4722", "threeds_rate": 0.0}})
# A second issuer profile, which posts a purchase on another id.
_OTHER_ISSUER = without(D_ISSUER_OP, vendor_id="v_finch", product_id="p_finch_card",
                        pipeline_profile_id="finch_profile", spend_intent_id="Finch-Purchase")


def _candidates(error: OperationError, argument: str) -> list[Any]:
    assert error.reason == "missing_argument", error.to_dict()
    assert argument in error.details["missing"]
    for candidate in error.details["candidates"][argument]:
        assert str(candidate) in error.message or repr(candidate) in error.message
    return error.details["candidates"][argument]


def test_criterion_23_the_issuer_with_two_candidate_ids_fails_and_lists_both():
    # Two routes deliver a purchase to a new card under two ids.
    doc = run(d.parse_yaml(D_TEXT), without(
        _KIOSK, destination_role="ctx.instrument", outgoing_intent_ids={"Spend": "Kiosk-Purchase"})).doc
    error = refused(doc, D_ISSUER_OP)
    assert error.operation == "kit_prepaid_issuer"
    assert error.details["missing"] == ["spend_intent_id"]  # the refund id has one answer
    assert sorted(_candidates(error, "spend_intent_id")) == ["Kiosk-Purchase", D_PURCHASE]
    # The id the author gives is used.
    ctx = run(doc, without(D_ISSUER_OP, spend_intent_id="Kiosk-Purchase"))
    assert routes.World(ctx.doc).posted_by((ISSUER_V, CARD)) == {
        "purchase": ["Kiosk-Purchase"], "refund": [D_REFUND]}
    assert "spend_intent_id" not in read_notes(ctx)
    # The route that delivers the other id is the preview's to report.
    left = routes.route_mismatches(doc, ctx.doc)
    assert [(e["channel"]["product_id"], e["instrument"]["product_id"], e["arriving_ids"]) for e in left] == [
        (D_CHANNEL, CARD, [D_PURCHASE])]


def test_criterion_23_the_issuer_with_two_candidate_selectors_for_a_role_fails_and_lists_both():
    doc = run(d.parse_yaml(D_TEXT), op(
        "set_role_binding", product_id=D_BETA, role="scheme_access_product",
        selector={"agent_id": "vendor_processor", "product_id": D_PROCESSOR})).doc
    error = refused(doc, D_ISSUER_OP)
    assert error.details["missing"] == ["instrument_roles.scheme_access_product"]
    assert _candidates(error, "instrument_roles.scheme_access_product") == [
        {"product_id": D_SCHEME}, {"agent_id": "vendor_processor", "product_id": D_PROCESSOR}]
    # With the author's selector the role is bound as given, and the roles
    # further down the route are still read.
    ctx = run(doc, without(D_ISSUER_OP, instrument_roles={"scheme_access_product": {"product_id": D_SCHEME}}))
    roles = product(ctx.doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    assert roles["scheme_access_product"] == {"product_id": D_SCHEME}
    assert read_notes(ctx)["instrument_roles.processor_services_product"] == {"product_id": D_PROCESSOR}
    # Two selectors that name one product are one candidate.
    same = run(d.parse_yaml(D_TEXT), op(
        "set_role_binding", product_id=D_BETA, role="scheme_access_product",
        selector={"agent_id": "vendor_scheme", "product_id": D_SCHEME})).doc
    assert read_notes(run(same, D_ISSUER_OP))["instrument_roles.scheme_access_product"] == {
        "product_id": D_SCHEME}


def test_criterion_23_a_role_no_instrument_binds_is_asked_for_with_no_candidate():
    doc = run(blank(), *DIRECT_WORLD[:2], op(
        "kit_path_sink", vendor_id="v_switch", product_id="p_switch", pipeline_profile_id="switch_profile",
        forwards=[{"intent_id": "Switch-Purchase", "outgoing_intent_id": "Purchase"}],
        destination_role="ctx.instrument"), op(
        "kit_channel", **{**_D22_CHANNEL, "served_needs": [NEED], "coding_table": CODING},
        message_pattern="single_message", destination_role="ctx.instrument.switch",
        outgoing_intent_ids={"Spend": "Switch-Purchase", "Return": "Switch-Refund"})).doc
    error = refused(doc, ISSUER_OP)
    assert error.details["missing"] == ["instrument_roles.switch"]
    assert _candidates(error, "instrument_roles.switch") == []
    ctx = run(doc, without(ISSUER_OP, instrument_roles={"switch": {"product_id": "p_switch"}}))
    # With the role bound the route is followed, and the id it delivers is read.
    assert read_notes(ctx)["spend_intent_id"] == "Purchase"


def test_criterion_23_a_channel_to_the_instrument_with_two_candidate_ids_fails_and_lists_both():
    doc = run(d.parse_yaml(D_TEXT), _OTHER_ISSUER).doc
    to_instrument = without(_KIOSK, destination_role="ctx.instrument")
    error = refused(doc, to_instrument)
    assert error.operation == "kit_channel"
    assert error.details["missing"] == ["outgoing_intent_ids.Spend"]
    assert _candidates(error, "outgoing_intent_ids.Spend") == [D_PURCHASE, "Finch-Purchase"]
    ctx = run(doc, without(to_instrument, outgoing_intent_ids={"Spend": "Finch-Purchase"}))
    intents = {i["intent_id"]: i["destinations"][0]["outgoing_intent_id"]
               for i in profile(ctx.doc, "kiosk_profile")["transaction_intents"]}
    assert intents == {"Spend": "Finch-Purchase", "Return": D_REFUND}


def test_criterion_23_a_channel_to_the_acquirer_with_two_candidate_ids_fails_and_lists_both():
    to_acquirer = without(_KIOSK, destination_role="acquirer", destination_selector={"product_id": D_ACQUIRER})
    # Another channel already sends the acquirer a purchase under another id.
    doc = run(d.parse_yaml(D_TEXT), without(
        to_acquirer, vendor_id="v_stall", product_id="p_stall", pipeline_profile_id="stall_profile",
        outgoing_intent_ids={"Spend": "Stall-Presentment"})).doc
    error = refused(doc, to_acquirer)
    assert error.details["missing"] == ["outgoing_intent_ids.Spend"]
    assert _candidates(error, "outgoing_intent_ids.Spend") == ["Purchase-Presentment", "Stall-Presentment"]
    ctx = run(doc, without(to_acquirer, outgoing_intent_ids={"Spend": "Purchase-Presentment"}))
    intents = {i["intent_id"]: i["destinations"][0]["outgoing_intent_id"]
               for i in profile(ctx.doc, "kiosk_profile")["transaction_intents"]}
    assert intents == {"Spend": "Purchase-Presentment", "Return": "Refund-Presentment"}


def test_criterion_23_the_four_party_path_with_two_candidate_ids_fails_and_lists_both():
    doc = run(d.parse_yaml(D_TEXT), _OTHER_ISSUER).doc
    path_op = D22_KITS["four_party_card_path"]
    error = refused(doc, path_op)
    assert error.operation == "kit_four_party_card_path"
    assert error.details["missing"] == ["instrument_intents.spend"]
    assert _candidates(error, "instrument_intents.spend") == [D_PURCHASE, "Finch-Purchase"]
    # The author's id is used; so is the id of the profile the author names.
    for chosen, expected in ((dict(instrument_intents={"spend": "Finch-Purchase"}), "Finch-Purchase"),
                             (dict(instrument_profile_id=D_ISSUER_PROFILE), D_PURCHASE),
                             (dict(instrument_profile_id="finch_profile"), "Finch-Purchase")):
        ctx = run(doc, without(path_op, **chosen))
        last_hop = {i["intent_id"]: i["destinations"][0]["outgoing_intent_id"]
                    for i in profile(ctx.doc, "proc_profile")["transaction_intents"]}
        assert last_hop[f"Processor-{expected}"] == expected


def test_decision_33_two_delivered_authorization_ids_at_cards_that_declare_none_take_the_suggestion():
    """Existing routes deliver the authorizations to the cards under two ids:
    no single answer. The destination is asked next. The shipped issuer
    profile declares its roots only, so it declares no incoming id an
    authorization could use: the kit's suggestion is used, and the kit
    declares it on that profile. The ids that move money are still read."""
    # A second channel delivers the authorizations to the cards under other ids.
    other = without(_KIOSK, message_pattern="dual_message", capture_delay_days=1,
                    destination_role="ctx.instrument",
                    outgoing_intent_ids={"Spend-Authorization": "Kiosk-Auth",
                                         "Return-Authorization": "Kiosk-Refund-Auth"})
    doc = run(d.parse_yaml(D_TEXT), other).doc
    assert [i["intent_id"] for i in profile(doc, D_ISSUER_PROFILE)["transaction_intents"]] == ["Withdraw", "Onboard"]

    ctx = run(doc, D22_KITS["channel_to_instrument"])
    assert read_notes(ctx) == {"outgoing_intent_ids.Spend-Clearing": D_PURCHASE,
                               "outgoing_intent_ids.Return-Clearing": D_REFUND}
    suggested = suggested_fields(ctx)
    assert suggested["outgoing_intent_ids.Spend-Authorization"] not in ("Kiosk-Auth", D_PURCHASE_AUTH)
    assert suggested["outgoing_intent_ids.Return-Authorization"] not in ("Kiosk-Refund-Auth", D_REFUND_AUTH)
    written = {i["intent_id"]: i["destinations"][0]["outgoing_intent_id"]
               for i in profile(ctx.doc, "shops_profile")["transaction_intents"]}
    assert written == {
        "Spend-Authorization": suggested["outgoing_intent_ids.Spend-Authorization"],
        "Spend-Clearing": D_PURCHASE,
        "Return-Authorization": suggested["outgoing_intent_ids.Return-Authorization"],
        "Return-Clearing": D_REFUND}
    # "The kit then declares that id on the destination."
    assert [i["intent_id"] for i in profile(ctx.doc, D_ISSUER_PROFILE)["transaction_intents"]] == [
        "Withdraw", "Onboard", written["Spend-Authorization"], written["Return-Authorization"]]
    assert {note["value"] for note in notes_of(ctx, "intent_declared")} == {
        written["Spend-Authorization"], written["Return-Authorization"]}
    assert_accepted(ctx.doc)

    path = run(doc, D22_KITS["four_party_card_path"])
    assert read_notes(path) == {"instrument_intents.spend": D_PURCHASE, "instrument_intents.refund": D_REFUND}
    suggested = suggested_fields(path)
    assert {"instrument_intents.spend_authorization", "instrument_intents.refund_authorization"} <= set(suggested)
    # With one route only, the same two ids are read, not suggested.
    alone = run(d.parse_yaml(D_TEXT), D22_KITS["channel_to_instrument"])
    assert read_notes(alone) == D22_READ["channel_to_instrument"]
    assert notes_of(alone, "intent_declared") == []

    # Once the profile declares incoming ids an authorization could use, and
    # channels deliver every one of them, a further channel is asked.
    error = refused(ctx.doc, without(D22_KITS["channel_to_instrument"], vendor_id="v_third",
                                     product_id="p_third", pipeline_profile_id="third_profile"))
    assert error.reason == "missing_argument"
    assert error.details["missing"] == ["outgoing_intent_ids.Spend-Authorization",
                                        "outgoing_intent_ids.Return-Authorization"]
    assert _candidates(error, "outgoing_intent_ids.Spend-Authorization") == [
        written["Spend-Authorization"], written["Return-Authorization"]]


# ------------------------- what the pickers of a purchase or refund id offer


def test_the_four_party_pickers_offer_the_ids_the_issuer_profile_posts_on_for_their_direction(default_doc):
    """Spec 97 §Editor UI: a picker offers the matching entries of the draft.
    `instrument_intents.spend` names a purchase id of the issuer profile and
    `.refund` a refund id (§Fitting kits to existing routes); roots, fees and
    settlement demands the profile also posts on are no such id."""
    from tests.test_wb_catalog_shapes import offered

    index = catalog_refs.reference_index(default_doc)
    world_now = routes.World(default_doc)
    issuer_profile = profile(default_doc, D_ISSUER_PROFILE)
    every = {entry["id"] for entry in index["posting_rule"] if entry["profile"] == D_ISSUER_PROFILE}
    assert {"Withdraw", "sd_load_rail_to_issuer", "sd_withdraw_issuer_to_rail", D_PURCHASE, D_REFUND} <= every
    for key, direction, own in (("spend", "purchase", D_PURCHASE), ("refund", "refund", D_REFUND)):
        mark = schema_at("kit_four_party_card_path", f"instrument_intents.{key}")["x-ref"]
        assert mark == {"kind": "posting_rule", "where": {"posts": direction},
                        "profile": "instrument_profile_id"}
        ids = offered(index, mark, {"profile": D_ISSUER_PROFILE})
        assert ids == world_now.posted_ids(issuer_profile)[direction] == [own]
        # Before the profile is chosen: the ids of that direction of every profile.
        assert offered(index, mark, {}) == [own]
        # What is offered is what the kit takes for that argument.
        for intent_id in ids:
            taken = run(default_doc, without(D_FOUR_PARTY_OP, instrument_intents={key: intent_id}))
            assert key not in {note["field"].split(".")[-1] for note in notes_of(taken, "read_from_document")}
        # What is left out, the kit refuses there: the other direction, a
        # root, a fee, a settlement demand.
        for intent_id in sorted(every - set(ids)):
            error = refused(default_doc, without(D_FOUR_PARTY_OP, instrument_intents={key: intent_id}))
            assert error.reason in ("invalid_argument", "id_in_use", "reserved_id"), (intent_id, error.reason)
    # The entries say which they are: one direction, or none.
    posts = {entry["id"]: entry["posts"] for entry in index["posting_rule"]
             if entry["profile"] == D_ISSUER_PROFILE}
    assert posts[D_PURCHASE] == "purchase" and posts[D_REFUND] == "refund"
    assert {posts[left_out] for left_out in every - {D_PURCHASE, D_REFUND}} == {None}
    # A rule of a profile that is no issuer profile posts neither.
    assert {entry["posts"] for entry in index["posting_rule"] if entry["profile"] != D_ISSUER_PROFILE} == {None}
    # Asset transfers have no such reading.
    assert all("posts" not in entry for entry in index["asset_transfer"])


def test_the_issuer_pickers_offer_the_ids_money_moving_routes_deliver_to_an_instrument(default_doc):
    """`spend_intent_id` is the id a money-moving purchase reaches the
    instrument under, `refund_intent_id` that of a refund. The pickers offer
    those, and not the authorization ids or the id of the other direction
    that the same hop also forwards to the instrument."""
    from tests.test_wb_catalog_shapes import offered

    index = catalog_refs.reference_index(default_doc)
    to_instrument = {entry["id"] for entry in index["outgoing_intent"]
                     if entry["destination_role"] == "ctx.instrument"}
    assert to_instrument == {D_PURCHASE, D_REFUND, D_PURCHASE_AUTH, D_REFUND_AUTH}
    read = read_notes(run(default_doc, D_ISSUER_OP))
    card_key = (ISSUER_V, CARD)
    for argument, flag, own in (("spend_intent_id", "delivers_purchase", D_PURCHASE),
                                ("refund_intent_id", "delivers_refund", D_REFUND)):
        mark = schema_at("kit_prepaid_issuer", argument)["x-ref"]
        assert mark == {"kind": "outgoing_intent", "where": {flag: True}}
        ids = offered(index, mark, {})
        # The one candidate the kit itself reads when the argument is omitted.
        assert ids == [read[argument]] == [own]
        # An offered id leaves no mismatch at the new card.
        for intent_id in ids:
            body = default_session().preview([without(D_ISSUER_OP, **{argument: intent_id})])
            assert body["valid"] is True and body["route_mismatches"] == []
        # An id left out is refused, or leaves the new card with a route
        # that does not move its balance.
        for intent_id in sorted(to_instrument - set(ids)):
            try:
                body = default_session().preview([without(D_ISSUER_OP, **{argument: intent_id})])
            except EditorError as error:
                assert error.extra["refusal"]["reason"] == "invalid_argument", (intent_id, error.extra)
                continue
            assert [m for m in body["route_mismatches"]
                    if (m["instrument"]["vendor_id"], m["instrument"]["product_id"]) == card_key], intent_id
    # One entry per destination leg; a leg that hands over no money-moving
    # message has neither flag.
    for entry in index["outgoing_intent"]:
        assert isinstance(entry["delivers_purchase"], bool) and isinstance(entry["delivers_refund"], bool)
        if entry["id"] in (D_PURCHASE_AUTH, D_REFUND_AUTH) or entry["destination_role"] != "ctx.instrument":
            assert not entry["delivers_purchase"] and not entry["delivers_refund"], entry


def test_the_issuer_pickers_follow_the_routes_of_a_kit_built_world_and_offer_nothing_without_one():
    from tests.test_wb_catalog_shapes import offered

    spend = schema_at("kit_prepaid_issuer", "spend_intent_id")["x-ref"]
    refund = schema_at("kit_prepaid_issuer", "refund_intent_id")["x-ref"]
    # Behind acquirer, scheme and processor, with ids of the author's own.
    index = catalog_refs.reference_index(world(PATH_WORLD))
    assert offered(index, spend, {}) == ["Card-Purchase"] and offered(index, refund, {}) == ["Card-Refund"]
    # Straight from a single-message channel to the instrument.
    index = catalog_refs.reference_index(world(DIRECT_WORLD))
    assert offered(index, spend, {}) == ["Purchase"] and offered(index, refund, {}) == ["Refund"]
    # No channel yet: nothing reaches an instrument, so the field is typed.
    index = catalog_refs.reference_index(world(DIRECT_WORLD[:3]))
    assert offered(index, spend, {}) == [] and offered(index, refund, {}) == []
    # A draft that is no document offers nothing, and does not fail.
    for junk in (None, 5, {"pipeline": 5, "world": "x"}, {"pipeline": {"pipeline_profiles": [5, {}]}}):
        index = catalog_refs.reference_index(junk)
        assert offered(index, spend, {}) == [] and index["posting_rule"] == []


# ------------------------------------- criterion 25: settlement at the scheme

SCHEME_V, SCHEME, SCHEME_PROFILE = "v_net", "p_net", "net_profile"


def settlement_world(*, capture_rate: float, refund_ratio: float, scheme_opening: float,
                     **scheme: Any) -> tuple[dict[str, Any], ...]:
    """The four-party world of the kits, with no scheme fee: what moves in
    and out of the scheme's container is settlement and nothing else."""
    path_op = copy.deepcopy(FOUR_PARTY_OP)
    path_op["args"]["channel"]["capture_rate"] = capture_rate
    path_op["args"]["scheme"] = dict(vendor_id=SCHEME_V, product_id=SCHEME,
                                     pipeline_profile_id=SCHEME_PROFILE,
                                     settlement_opening_amount=scheme_opening, **scheme)
    operations = list(PATH_WORLD)
    operations[3] = path_op
    operations[4] = without(POP_OP, refund_to_purchase_ratio=refund_ratio)
    return tuple(operations)


def _settlement_run(events: list[dict]) -> dict[str, Any]:
    """The settlement between the card and the scheme, by issue date."""
    accrued: dict[str, dict[str, float]] = {}
    for demand in events_of(events, "settlement_demand_event", pipeline_profile_id=SCHEME_PROFILE):
        day = accrued.setdefault(demand["invoice_issue_date"], {"purchase": 0.0, "refund": 0.0})
        day["purchase" if demand["settlement_demand_id"] == f"sd_{SCHEME}_purchase" else "refund"] += _amount(
            demand["amount"])
        assert demand["netting"] is True
    invoices = {i["invoice_issue_date"]: i for i in events_of(
        events, "invoice_transaction_event", pipeline_profile_id=SCHEME_PROFILE,
        invoice_category="settlement_demand")}
    resolutions = {r["invoice_id"]: r for r in events_of(
        events, "settlement_resolution_event", pipeline_profile_id=SCHEME_PROFILE,
        invoice_category="settlement_demand")}
    transfers = {x["transfer_id"]: x for x in events_of(events, "value_transfer_event")}
    return {"accrued": accrued, "invoices": invoices, "resolutions": resolutions, "transfers": transfers}


def test_criterion_25_a_world_built_only_from_kits_with_the_four_party_path_loads():
    operations = settlement_world(capture_rate=1.0, refund_ratio=0.02, scheme_opening=0)
    ctx = run(blank(), *operations)
    assert assert_accepted(ctx.doc) == []
    assert {e["from_kit"] for e in ctx.expanded if e["op"] != "create_pop"} >= {
        "kit_four_party_card_path", "kit_path_sink", "kit_channel", "kit_prepaid_issuer"}
    scheme_profile = profile(ctx.doc, SCHEME_PROFILE)
    # One container that is not context-scoped, with the two payment policies sourced from it.
    assert scheme_profile["value_container_construction"] == [
        {"container_ref": "settlement_container", "path_pattern": "[Container][{self_product}][Settlement]"}]
    assert scheme_profile["settlement_payment_policies"] == [
        {"applies_to_category": "settlement_demand", "source_container_ref": "settlement_container"},
        {"applies_to_category": "fee", "source_container_ref": "settlement_container"}]
    # The two demands: the full amount, netted, the same dates, no non-payment
    # sequence; the scheme's own product role on one side, ctx.instrument on the other.
    assert scheme_profile["settlement_demand_sequences"] == [{
        "sequence_id": "card_settlement_demands",
        "settlement_demands": [
            {"settlement_demand_id": "sd_p_net_purchase", "trigger_ids": ["Scheme-Card-Purchase"],
             "creditor_role": "self_product", "debtor_role": "ctx.instrument",
             "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "same_day",
             "netting": True, "amount_percentage": 1.0},
            {"settlement_demand_id": "sd_p_net_refund", "trigger_ids": ["Scheme-Card-Refund"],
             "creditor_role": "ctx.instrument", "debtor_role": "self_product",
             "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "same_day",
             "netting": True, "amount_percentage": 1.0}]}]
    # The triggers are the ids the scheme receives the money-moving messages under.
    incoming = [i["intent_id"] for i in scheme_profile["transaction_intents"]]
    assert {"Scheme-Card-Purchase", "Scheme-Card-Refund"} <= set(incoming)
    scheme_product = product(ctx.doc, SCHEME)
    assert scheme_product["pipeline_role_bindings"]["entity_roles"]["self_product"] == {"product_id": SCHEME}
    assert d.container_openings(scheme_product) == [
        {"container_ref": "settlement_container", "opening_amount": 0.0, "currency": "USD"}]
    assert scheme_profile["fee_sequences"] == []
    # The acquirer and the processor are plain path sinks: no container, no settlement.
    for other in ("acq_profile", "proc_profile", "shops_profile"):
        assert profile(ctx.doc, other)["settlement_demand_sequences"] == []
        assert profile(ctx.doc, other)["value_container_construction"] == []


async def test_criterion_25_net_purchase_settlement_is_paid_from_the_issuers_claim_into_the_scheme_container():
    opening = 250.0
    doc = world(settlement_world(capture_rate=1.0, refund_ratio=0.05, scheme_opening=opening))
    engine, events = await _run_ticks(doc, 14)
    found = _settlement_run(events)
    assert len(found["invoices"]) >= 8
    paid_in = 0.0
    refunds_netted = 0.0
    for day, invoice in found["invoices"].items():
        accrued = found["accrued"][day]
        # The refunds of the day lower what the issuer pays: the two demands net.
        assert accrued["purchase"] > accrued["refund"]
        assert _amount(invoice["amount"]) == pytest.approx(accrued["purchase"] - accrued["refund"], abs=0.02)
        assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == (SCHEME, CARD)
        resolution = found["resolutions"][invoice["invoice_id"]]
        assert resolution["final_status"] == "paid" and resolution["payer_product_id"] == CARD
        (transfer_id,) = resolution["transfer_ids"]
        transfer = found["transfers"][transfer_id]
        # From the issuer's settlement claim at its correspondent ...
        assert (transfer["source_product_id"], transfer["source_holder_id"], transfer["source_claim_ref"]) == (
            BANK, CARD, "settlement_claim")
        # ... into the scheme's container.
        assert (transfer["destination_product_id"], transfer["destination_container_ref"]) == (
            SCHEME, "settlement_container")
        assert _amount(transfer["amount"]) == pytest.approx(_amount(invoice["amount"]))
        paid_in += _amount(transfer["amount"])
        refunds_netted += accrued["refund"]
    assert refunds_netted > 0
    store = engine._pipeline_executor.balance_store
    assert store.balance(SCHEME, "settlement_container") == pytest.approx(opening + paid_in, abs=0.01)
    # The claim the issuer pays from is filled by its own transfer on the same
    # purchase, so the settlement leaves the claim where it opened.
    filled = [x for x in found["transfers"].values()
              if x["trigger_id"] == "Card-Purchase" and x["destination_holder_id"] == CARD
              and x["destination_claim_ref"] == "settlement_claim"]
    assert money(filled) == pytest.approx(sum(day["purchase"] for day in found["accrued"].values()), abs=0.05)
    snapshot = engine.build_snapshot()
    scheme_row = next(c for c in snapshot["containers"] if c["product_id"] == SCHEME)
    assert scheme_row["opening_balance"] == opening
    assert scheme_row["current_balance"] == pytest.approx(opening + paid_in, abs=0.01)
    assert events_of(events, "operator_message_event") == []


async def test_criterion_25_a_net_refund_is_paid_back_from_the_scheme_container_into_the_issuers_claim():
    """A quarter of each authorized purchase is captured and every purchase is
    refunded in full, so each day's refunds exceed its cleared purchases."""
    opening = 20000.0
    doc = world(settlement_world(capture_rate=0.25, refund_ratio=1.0, scheme_opening=opening))
    engine, events = await _run_ticks(doc, 14)
    found = _settlement_run(events)
    assert len(found["invoices"]) >= 8
    paid_back = 0.0
    for day, invoice in found["invoices"].items():
        accrued = found["accrued"][day]
        assert accrued["refund"] > accrued["purchase"] > 0
        assert _amount(invoice["amount"]) == pytest.approx(accrued["refund"] - accrued["purchase"], abs=0.02)
        # The net invoice runs the other way: the scheme owes the instrument.
        assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == (CARD, SCHEME)
        resolution = found["resolutions"][invoice["invoice_id"]]
        assert resolution["final_status"] == "paid" and resolution["payer_product_id"] == SCHEME
        (transfer_id,) = resolution["transfer_ids"]
        transfer = found["transfers"][transfer_id]
        assert (transfer["source_product_id"], transfer["source_container_ref"]) == (
            SCHEME, "settlement_container")
        assert (transfer["destination_product_id"], transfer["destination_holder_id"],
                transfer["destination_claim_ref"]) == (BANK, CARD, "settlement_claim")
        paid_back += _amount(transfer["amount"])
    store = engine._pipeline_executor.balance_store
    assert store.balance(SCHEME, "settlement_container") == pytest.approx(opening - paid_back, abs=0.01)
    # From the claim the issuer's refund transfer credits the balance.
    credited = [x for x in found["transfers"].values()
                if x["trigger_id"] == "Card-Refund" and x["source_holder_id"] == CARD
                and x["source_claim_ref"] == "settlement_claim"]
    assert money(credited) == pytest.approx(sum(day["refund"] for day in found["accrued"].values()), abs=0.05)
    assert events_of(events, "operator_message_event") == []


@pytest.mark.parametrize("claim_opening, fails", [(0, True), (50000, False)], ids=["no_float", "float"])
async def test_the_issuers_settlement_claim_needs_a_float_on_a_net_refund_day(claim_opening, fails):
    """What the `Refund settlement` fact says, on the engine as it is. The
    issuer's refund transfer draws its settlement claim in the tick of the
    refund; the scheme's net refund payment reaches the claim in the
    settlement pass. With no opening float a refund transfer fails for lack
    of funds, is not tried again, and the balance stays short of the ledger."""
    operations = list(settlement_world(capture_rate=0.25, refund_ratio=1.0, scheme_opening=20000.0))
    operations[2] = without(operations[2], settlement_claim_opening_amount=claim_opening)
    engine, events = await _run_ticks(world(tuple(operations)), 8)
    # Every day is a net-refund day, and the scheme pays each net refund into the claim.
    found = _settlement_run(events)
    assert found["invoices"] and all(
        (i["creditor_product_id"], i["debtor_product_id"]) == (CARD, SCHEME) for i in found["invoices"].values())
    assert all(r["final_status"] == "paid" for r in found["resolutions"].values())
    credits = [x for x in found["transfers"].values()
               if x["trigger_id"] == "Card-Refund" and x["source_holder_id"] == CARD
               and x["source_claim_ref"] == "settlement_claim"]
    failed = [x for x in credits if x["status"] != "executed"]
    assert bool(failed) is fails
    assert {x["reason_code"] for x in failed} <= {"INSUFFICIENT_FUNDS"}
    # A failed transfer is one event: nothing tries it again.
    refund_events = events_of(events, "value_transfer_event", trigger_id="Card-Refund", source_holder_id=CARD)
    assert len(refund_events) == len(credits)
    store = engine._pipeline_executor.balance_store
    ledger = engine.model.vendors[ISSUER_V].products[CARD].customer_funds_ledger(POP)
    balance = store.balance(CARD, "balance_container", holder_id=POP)
    # The ledger is credited either way; the balance misses what failed.
    assert ledger - balance == pytest.approx(money(failed), abs=0.05)
    claim = store.balance(BANK, "deposits_container", holder_id=CARD, claim_ref="settlement_claim")
    assert claim == pytest.approx(claim_opening + money(failed), abs=0.05)


def test_criterion_25_omitting_the_scheme_opening_is_refused_as_a_missing_money_fact():
    doc, kit_op = staged("kit_four_party_card_path")
    args = copy.deepcopy(kit_op["args"])
    del args["scheme"]["settlement_opening_amount"]
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.reason == "missing_money_fact" and error.operation == "kit_four_party_card_path"
    assert error.details["missing"] == ["scheme.settlement_opening_amount"]
    assert "scheme.settlement_opening_amount" in error.message
    # Also with no fee on the scheme: the container is always authored.
    del args["scheme"]["fee"]
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.details["missing"] == ["scheme.settlement_opening_amount"]
    # The same through a session preview, which leaves the draft as it was.
    session = SessionStore().open(yaml_text=d.dump_yaml(doc))
    before = session.yaml_text
    with pytest.raises(EditorError) as caught:
        session.preview([{"op": "kit_four_party_card_path", "args": args}])
    assert caught.value.extra["refusal"]["reason"] == "missing_money_fact"
    assert session.yaml_text == before
    # 0 is an amount the author may give.
    args["scheme"]["settlement_opening_amount"] = 0
    assert d.container_openings(product(run(doc, {"op": "kit_four_party_card_path", "args": args}).doc,
                                        SCHEME))[0]["opening_amount"] == 0


def test_criterion_25_the_preview_names_the_three_new_money_rows():
    doc, kit_op = staged("kit_four_party_card_path")
    args = copy.deepcopy(kit_op["args"])
    args["scheme"]["settlement_opening_amount"] = 750
    session = SessionStore().open(yaml_text=d.dump_yaml(doc))
    body = session.preview([{"op": "kit_four_party_card_path", "args": args}])
    facts = {fact["amount"]: fact for fact in body["money_facts"]
             if fact["operation"] == "kit_four_party_card_path"}
    assert {"Scheme settlement container", "Purchase settlement", "Refund settlement"} <= set(facts)
    for name in ("Scheme settlement container", "Purchase settlement", "Refund settlement"):
        for field in ("profile_and_field", "holder", "payment_source", "runtime_resolution"):
            assert isinstance(facts[name][field], str) and facts[name][field].strip(), (name, field)
        assert "opening_amount" in facts[name]

    # The scheme's container opening is named once, as that row and no other.
    of_the_container = [fact["amount"] for fact in body["money_facts"]
                        if fact.get("product_id") == "p_net" and fact.get("container_ref") == "settlement_container"]
    assert of_the_container == ["Scheme settlement container"]
    assert "Path-sink or rail vault" not in {fact["amount"] for fact in body["money_facts"]}

    container = facts["Scheme settlement container"]
    assert "profile 'net_profile' container 'settlement_container'" in container["profile_and_field"]
    assert "value_container_balances[container_ref=settlement_container].opening_amount" in container[
        "profile_and_field"]
    assert container["holder"] == "scheme product 'p_net' of vendor 'v_net'"
    assert container["opening_amount"] == {"amount": 750, "currency": "USD",
                                           "given_as": "scheme.settlement_opening_amount"}
    assert "settlement_demand payment policy" in container["payment_source"]
    assert "pays net refunds" in container["runtime_resolution"]
    assert "E_CREDITOR_RECEIPT_MISSING" in container["runtime_resolution"]

    purchase = facts["Purchase settlement"]
    assert purchase["profile_and_field"] == (
        "profile 'net_profile' settlement demand 'sd_p_net_purchase', amount_percentage 1.0, netting true")
    assert "creditor: scheme product 'p_net'" in purchase["holder"] and "ctx.instrument" in purchase["holder"]
    assert purchase["opening_amount"] is None
    assert "issuer's settlement claim" in purchase["payment_source"]
    assert "netted" in purchase["runtime_resolution"] and "'settlement_container'" in purchase["runtime_resolution"]

    refund = facts["Refund settlement"]
    assert refund["profile_and_field"] == (
        "profile 'net_profile' settlement demand 'sd_p_net_refund', amount_percentage 1.0, netting true")
    assert "creditor 'ctx.instrument'" in refund["holder"] and "debtor: scheme product 'p_net'" in refund["holder"]
    assert refund["opening_amount"] is None
    assert "'settlement_container'" in refund["payment_source"]
    # The fact says why the issuer's settlement claim needs a float: the
    # refund transfer draws it in the tick, the net refund arrives in the pass.
    resolution = refund["runtime_resolution"]
    assert "issuer's settlement claim" in resolution
    assert "in the tick of the refund" in resolution and "settlement pass" in resolution
    assert "opening float" in resolution and "refunds exceed purchases" in resolution


def test_a_hop_with_a_fee_names_its_receipt_as_a_vault_beside_the_scheme_container():
    """The acquirer and the processor keep the path-sink row for the container
    a fee is received in; the scheme's container is the scheme row only."""
    doc, kit_op = staged("kit_four_party_card_path")
    args = copy.deepcopy(kit_op["args"])
    args["acquirer"].update(fee={"amount_percentage": 0.001, "payer_role": "ctx.instrument"},
                            receipt_opening_amount=40)
    ctx = run(doc, {"op": "kit_four_party_card_path", "args": args})
    rows = sorted((fact["amount"], fact["product_id"], fact["opening_amount"]["amount"])
                  for fact in ctx.money_facts if fact.get("container_ref"))
    assert rows == [("Path-sink or rail vault", "p_acq", 40), ("Scheme settlement container", "p_net", 0)]


def test_the_scheme_names_and_the_settlement_dates_may_be_given():
    doc, kit_op = staged("kit_four_party_card_path")
    args = copy.deepcopy(kit_op["args"])
    args["scheme"]["names"] = {
        "settlement_container_ref": "net_vault", "demand_sequence_id": "net_demands",
        "purchase_demand_id": "sd_net_buy", "refund_demand_id": "sd_net_back",
        "self_product_role": "net_product"}
    args["settlement"] = {"payment_due_date_policy": "next_working_day_plus_x",
                          "payment_due_date_offset_days": 1}
    ctx = run(doc, {"op": "kit_four_party_card_path", "args": args})
    scheme_profile = profile(ctx.doc, SCHEME_PROFILE)
    (sequence,) = scheme_profile["settlement_demand_sequences"]
    assert sequence["sequence_id"] == "net_demands"
    purchase, refund = sequence["settlement_demands"]
    assert (purchase["settlement_demand_id"], refund["settlement_demand_id"]) == ("sd_net_buy", "sd_net_back")
    assert (purchase["creditor_role"], refund["debtor_role"]) == ("net_product", "net_product")
    # Both demands share one set of dates, so that they net.
    dates = {key: purchase[key] for key in purchase if "date" in key}
    assert dates == {key: refund[key] for key in refund if "date" in key} == {
        "invoice_issue_date_policy": "same_day", "payment_due_date_policy": "next_working_day_plus_x",
        "payment_due_date_offset_days": 1}
    assert {p["source_container_ref"] for p in scheme_profile["settlement_payment_policies"]} == {"net_vault"}
    # The fee of the scheme is received in the same container.
    fee = next(f for f in ctx.money_facts if f["amount"] == "Fee" and f.get("fee_id") == "fee_p_net")
    assert "container 'net_vault'" in fee["payment_source"]
    suggested = suggested_fields(ctx)
    assert suggested["settlement.invoice_issue_date_policy"] == "same_day"
    assert "settlement.payment_due_date_policy" not in suggested
    assert not {f"scheme.names.{key}" for key in args["scheme"]["names"]} & set(suggested)
    # A plus_x policy without its offset, and two demands under one id, are refused.
    bad = copy.deepcopy(args)
    del bad["settlement"]["payment_due_date_offset_days"]
    error = refused(doc, {"op": "kit_four_party_card_path", "args": bad})
    assert error.reason == "missing_required_field" and error.from_kit == "kit_four_party_card_path"
    bad = copy.deepcopy(args)
    bad["scheme"]["names"]["refund_demand_id"] = "sd_net_buy"
    assert refused(doc, {"op": "kit_four_party_card_path", "args": bad}).reason == "invalid_argument"
    bad = copy.deepcopy(args)
    bad["settlement"]["netting"] = False
    assert refused(doc, {"op": "kit_four_party_card_path", "args": bad}).reason == "unknown_argument"


def test_the_scheme_contracts_stay_valid_when_its_vendor_gets_a_second_product():
    """The demands name the scheme's product role, so the sides still say
    which product pays and receives (E_INVOICE_PARTY_PRODUCT_MISSING)."""
    doc = world(settlement_world(capture_rate=1.0, refund_ratio=0.02, scheme_opening=0))
    ctx = run(doc, op("create_profile", pipeline_profile_id="net_extra_profile"), op(
        "create_product", vendor_id=SCHEME_V, product_id="p_net_extra", product_label="Extra",
        product_class="SinkProduct", pipeline_profile_id="net_extra_profile"))
    assert [p["product_id"] for p in d.require_vendor(ctx.doc, SCHEME_V)["products"]] == [
        SCHEME, "p_net_extra"]
    assert assert_accepted(ctx.doc) == []


def test_a_channel_or_a_path_sink_used_alone_authors_no_settlement():
    for kit in ("kit_channel", "kit_path_sink"):
        doc, kit_op = staged(kit)
        ctx = run(doc, kit_op)
        created = profile(ctx.doc, kit_op["args"]["pipeline_profile_id"])
        assert created["settlement_demand_sequences"] == []
        assert not {"Purchase settlement", "Refund settlement", "Scheme settlement container"} & fact_amounts(ctx)
        assert "add_settlement_demand" not in {e["op"] for e in ctx.expanded}
    # A path sink has a container only for the fee it receives.
    error = refused(blank(), without(PATH_SINK_OP, "fee", settlement_opening_amount=0))
    assert error.reason == "unknown_argument"


# ---------------------------------------------- criterion 26: the Onboard fee

ONBOARD_FEE = (
    op("add_fee_sequence", pipeline_profile_id=CARD_PROFILE, sequence_id="card_fees"),
    op("add_fee", pipeline_profile_id=CARD_PROFILE, sequence_id="card_fees", fee_id="fee_card_issue",
       trigger_ids=["Onboard"], beneficiary_role="self_agent", beneficiary_product_role="self_product",
       payer_role="ctx.pop", invoice_issue_date_policy="same_day", payment_due_date_policy="same_day",
       settlement_value_date_policy="same_day", settlement_trigger_event="invoice_transaction_event",
       count_cost={"amount": 1.5, "currency": "USD"}),
)


async def test_criterion_26_a_fee_triggered_by_onboard_on_a_kit_built_issuer_profile_is_accepted():
    doc = world(DIRECT_WORLD)
    intents = {i["intent_id"]: i["destinations"] for i in profile(doc, CARD_PROFILE)["transaction_intents"]}
    assert intents["Onboard"] == []  # declared, and terminal
    ctx = run(doc, *ONBOARD_FEE)
    assert assert_accepted(ctx.doc) == []
    # Since ADR-0008 decision 102 the loader matches a trigger against the
    # Pop root ids too, so the fee also loads without the declared intent.
    undeclared = run(doc, op("delete_intent", pipeline_profile_id=CARD_PROFILE, intent_id="Onboard"),
                     *ONBOARD_FEE)
    assert [e.code for e in report(undeclared.doc).errors] == []
    # The fee accrues when the Pop onboards, and is invoiced and paid.
    engine, events = await _run_ticks(ctx.doc, 5)
    accrued = events_of(events, "fee_accrual_event", fee_id="fee_card_issue")
    assert accrued and {a["trigger_id"] for a in accrued} == {"Onboard"}
    paid = events_of(events, "settlement_resolution_event", fee_id="fee_card_issue")
    assert paid and {p["final_status"] for p in paid} == {"paid"}


# ======================================================================
# Handoff 105: ADR-0012 decisions 32, 35, 37 and 38 (spec 97 criteria 3, 24,
# 31, 34, 36 and the kit marks of 37).


async def _tick(engine: SimulationEngine) -> list[dict]:
    """Run one tick; the stream envelopes it emitted."""
    queue = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)
    events: list[dict] = []
    while True:
        try:
            events.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return events


def _engine(doc: dict[str, Any]) -> SimulationEngine:
    cfg, _warnings = load_config_from_string(d.dump_yaml(doc))
    engine = SimulationEngine(cfg)
    engine.state_from_idle()
    return engine


def _row_postings(events: list[dict], product_id: str, pop_id: str) -> tuple[list[dict], list[dict]]:
    """(postings out of, postings into) the Pop's `customer_funds` row at a product."""
    posted = events_of(events, "posting_entry_event", product_id=product_id, status="posted")
    out = [e for e in posted if e["source_ledger_ref"] == "customer_funds" and pop_id in e["source_ledger_path"]]
    into = [e for e in posted if e["destination_ledger_ref"] == "customer_funds"
            and pop_id in e["destination_ledger_path"]]
    return out, into


# ---------------------------------------- decision 37: the issuer's own ids


def test_criterion_36_the_issuer_kit_on_a_skeleton_with_no_channel_declares_its_ids_and_loads():
    """Spec 97 criteria 3 and 36, ADR-0012 decision 37. A skeleton with the
    parties the kit depends on and a Pop, and no channel: no profile forwards
    the ids the issuer posts on. The kit declares them on its own profile as
    incoming intents with no onward route, so the loader knows the posting
    triggers (ADR-0008 decision 102) and the draft loads."""
    doc = run(blank(), *DIRECT_WORLD[:2], POP_OP, ISSUER_OP).doc
    assert routes.World(doc).channels() == []
    card_profile = profile(doc, CARD_PROFILE)
    posted = routes.World(doc).posting_triggers(card_profile)
    assert posted == {"purchase": ["Purchase"], "refund": ["Refund"]}
    intents = {i["intent_id"]: i.get("destinations") or [] for i in card_profile["transaction_intents"]}
    for intent_id in (*posted["purchase"], *posted["refund"]):
        assert intents[intent_id] == [], f"{intent_id} is declared, with no onward route"
    result = report(doc)
    assert result.valid, [(e.code, e.message) for e in result.errors]
    assert "E_FEE_TRIGGER_UNKNOWN" not in [e.code for e in result.errors]
    cfg, _warnings = load_config_from_string(d.dump_yaml(doc))
    assert CARD in {product.product_id for vendor in cfg.world.vendor_agents for product in vendor.products}
    # The declarations are primitives of the expanded batch, like every write of a kit.
    ctx = run(world(DIRECT_WORLD[:2]), ISSUER_OP)
    declared = [e["args"]["intent_id"] for e in ctx.expanded
                if e["op"] == "add_intent" and not e["args"].get("destinations")]
    assert declared == ["Onboard", "Purchase", "Refund"]
    # The catalog says so (spec 97 §Kits, the row of the kit).
    entry = next(e for e in registry.catalog() if e["name"] == "kit_prepaid_issuer")
    assert "declared as incoming intents with no onward route" in entry["authors"]

    # Ids the author gives are declared the same way, and that draft loads too.
    given = run(blank(), *DIRECT_WORLD[:2], POP_OP,
                without(ISSUER_OP, spend_intent_id="Lark-Buy", refund_intent_id="Lark-Back")).doc
    assert [i["intent_id"] for i in profile(given, CARD_PROFILE)["transaction_intents"]] == [
        "Withdraw", "Onboard", "Lark-Buy", "Lark-Back"]
    assert report(given).valid

    # It is the declaration that makes it load: without it the posting
    # triggers match nothing, and the loader's answer is still decision 102.
    undeclared = run(doc, op("update_posting_rule", pipeline_profile_id=CARD_PROFILE, trigger_id="Purchase",
                             new_trigger_id="Nowhere-Purchase")).doc
    assert [e.code for e in report(undeclared).errors] == ["E_FEE_TRIGGER_UNKNOWN"]


@pytest.mark.parametrize("operations", [DIRECT_WORLD, PATH_WORLD], ids=["direct", "four_party"])
async def test_decision_37_a_world_whose_issuer_declares_its_ids_moves_the_balance_and_conserves_cash(
        operations):
    """The instrument is the last product of a purchase whether or not its
    profile declares the id: the static walk reaches it, a purchase lowers
    the Pop's `customer_funds`, a refund raises it, and cash is conserved."""
    doc = world(operations)
    assert assert_accepted(doc) == []  # no route misses the instrument
    card_profile = profile(doc, CARD_PROFILE)
    (spend_id,), (refund_id,) = (routes.World(doc).posting_triggers(card_profile)[direction]
                                 for direction in routes.DIRECTIONS)
    declared = {i["intent_id"]: i.get("destinations") or [] for i in card_profile["transaction_intents"]}
    assert declared[spend_id] == [] and declared[refund_id] == []
    for route in routes.World(doc).routes():
        assert route.walk.followed and route.walk.reached

    engine = _engine(doc)
    store = engine._pipeline_executor.balance_store
    opening = _amount(next(link for link in doc["world"]["pops"][0]["product_links"])["opening_balance"])
    total, seen = store.total_cash(), []
    for tick in range(1, 31):
        events = await _tick(engine)
        seen.extend(events)
        income = _amount(events_of(events, "tick_committed")[0]["income_amount"])
        assert store.total_cash() - total == pytest.approx(income, abs=0.01), f"tick {tick}"
        total = store.total_cash()

    out, into = _row_postings(seen, CARD, POP)
    purchases = [e for e in out if e["trigger_id"] == spend_id]
    refunds = [e for e in into if e["trigger_id"] == refund_id]
    assert money(purchases) > money(refunds) > 0
    # What was posted out on the purchase id is what reached the card under it.
    arrived = [a for a in events_of(seen, "transaction_intent_event", destination_product_id=CARD,
                                    intent_id=spend_id, status="executed") if _amount(a["amount"]) > 0]
    assert arrived and money(purchases) == pytest.approx(money(arrived), abs=0.01 * len(arrived))
    # The row is its opening plus what was posted in, less what was posted out.
    ledger = engine.model.vendors[ISSUER_V].products[CARD].customer_funds_ledger(POP)
    assert ledger == pytest.approx(opening + money(into) - money(out), abs=0.01 * (len(into) + len(out)))
    assert events_of(seen, "operator_message_event") == []


def test_criterion_24_ids_a_later_route_does_not_deliver_are_declared_and_reported():
    """Spec 97 criterion 24, amended: "an issuer kit given purchase and refund
    ids that a later route does not deliver declares those ids, so the draft
    can load, and the preview reports the mismatch"."""
    session = SessionStore().open(template="blank_v3")
    confirmed(session, *DIRECT_WORLD[:2],
              without(ISSUER_OP, spend_intent_id="Card-Buy", refund_intent_id="Card-Back"), POP_OP)
    assert session.state()["valid"] is True  # the issuer before any channel
    body = session.preview([without(CHANNEL_OP, outgoing_intent_ids={"Spend": "Shop-Buy", "Return": "Shop-Back"})])
    assert body["ok"] is True and body["valid"] is True
    assert [e["code"] for e in body["validation"]["errors"]] == []
    assert [(e["message"], e["arriving_ids"], e["posted_ids"]) for e in body["route_mismatches"]] == [
        ("Return", ["Shop-Back"], ["Card-Back"]), ("Spend", ["Shop-Buy"], ["Card-Buy"])]
    # A channel with no ids reads the declared ones, and reports none.
    fitted = session.preview([CHANNEL_OP])
    assert read_notes(fitted) == {"outgoing_intent_ids.Spend": "Card-Buy", "outgoing_intent_ids.Return": "Card-Back"}
    assert fitted["route_mismatches"] == []


# ------------------- decision 32: what the run posts is what the report says

_OTHER_LEDGER = (
    op("add_ledger", pipeline_profile_id=CARD_PROFILE, ledger_ref="merchant_payable",
       path_pattern="[Funds][{self_product}][Merchant]"),
    op("update_posting_rule", pipeline_profile_id=CARD_PROFILE, trigger_id="Purchase",
       destination_ledger_ref="merchant_payable"),
    op("update_posting_rule", pipeline_profile_id=CARD_PROFILE, trigger_id="Refund",
       source_ledger_ref="merchant_payable"),
)


def _forwarded_purchase(role: str) -> tuple[dict[str, Any], ...]:
    """The card's profile forwards `Purchase` as `Purchase-Booked` to `role`
    and posts the purchase on the forwarded id."""
    return (
        op("add_destination", pipeline_profile_id=CARD_PROFILE, intent_id="Purchase", destination_role=role,
           outgoing_intent_id="Purchase-Booked", value_date_policy="same_day"),
        op("update_posting_rule", pipeline_profile_id=CARD_PROFILE, trigger_id="Purchase",
           new_trigger_id="Purchase-Booked"),
    )


D32_CASES: dict[str, tuple[dict[str, Any], ...]] = {
    # the operations on the direct kit world after which a purchase still lowers the balance
    "debit_onto_another_ledger": _OTHER_LEDGER,
    "posting_on_a_forwarded_id": (
        op("set_role_binding", product_id=CARD, role="booking_desk", selector={"product_id": RAIL}),
        *_forwarded_purchase("booking_desk")),
}


async def _purchases_at_the_card(session: Any) -> tuple[list[dict], list[dict]]:
    """Run the session's world: (the purchases that reached the card as
    `Purchase`, the postings out of the Pop's `customer_funds` row)."""
    _engine_, events = await run_export(session, 6)
    arrived = [a for a in events_of(events, "transaction_intent_event", destination_product_id=CARD,
                                    intent_id="Purchase", status="executed") if _amount(a["amount"]) > 0]
    assert arrived, "purchases reached the card as 'Purchase'"
    return arrived, _row_postings(events, CARD, POP)[0]


@pytest.mark.parametrize("case", sorted(D32_CASES))
async def test_criteria_24_and_31_the_mismatch_report_follows_what_the_run_posts(case):
    """Spec 97 criteria 24 (last sentence) and 31, ADR-0012 decision 32: "a
    profile that debits `customer_funds` onto a ledger other than
    `settlement_funds`, or that posts on an id it forwards, is not reported
    as a mismatch when that posting is what the run uses". And when the run
    does not post (the forwarding leg leads to the local sink), the report
    says so. The engine is the judge: the world is run."""
    session = SessionStore().open(template="blank_v3")
    confirmed(session, *DIRECT_WORLD)
    body = confirmed(session, *D32_CASES[case])
    assert body["valid"] is True, body["validation"]["errors"]
    assert body["route_mismatches"] == []
    arrived, out = await _purchases_at_the_card(session)
    assert money(out) == pytest.approx(money(arrived), abs=0.01 * len(arrived))
    assert {e["trigger_id"] for e in out} == set(
        routes.World(body["document"]["parsed"]).posting_triggers(
            profile(body["document"]["parsed"], CARD_PROFILE))["purchase"])
    if case != "posting_on_a_forwarded_id":
        return
    # The same leg to the local sink forwards nothing: the run posts
    # nothing on the forwarded id, and the preview says so.
    body = confirmed(session, op("set_role_binding", product_id=CARD, role="booking_desk",
                                 selector={"local": True}))
    assert body["valid"] is True
    assert [(e["message"], e["arriving_ids"], e["posted_ids"]) for e in body["route_mismatches"]] == [
        ("Spend", ["Purchase"], ["Purchase-Booked"])]
    _arrived, out = await _purchases_at_the_card(session)
    assert out == [], "the purchase does not lower the balance"


@pytest.mark.parametrize("operations", [DIRECT_WORLD, PATH_WORLD], ids=["direct", "four_party"])
async def test_decision_32_a_purchase_posting_that_reads_a_fee_amount_is_reported_and_is_no_candidate(
        operations):
    """ADR-0012 decision 32: "The mismatch report and the kit candidates use
    this rule. A warning that the balance will not move follows what the run
    actually posts." A posting rule whose `amount_basis` is `fee_amount`
    posts the amount of the fee its trigger names; on a purchase id there is
    no such fee and the run posts nothing. The engine is the judge: the
    world is run before and after the edit."""
    session = SessionStore().open(template="blank_v3")
    body = confirmed(session, *operations)
    assert body["valid"] is True and body["route_mismatches"] == []
    (spend_id,) = routes.World(body["document"]["parsed"]).posting_triggers(
        profile(body["document"]["parsed"], CARD_PROFILE))["purchase"]

    async def purchases() -> tuple[list[dict], list[dict]]:
        _engine_, events = await run_export(session, 6)
        arrived = [a for a in events_of(events, "transaction_intent_event", destination_product_id=CARD,
                                        intent_id=spend_id, status="executed") if _amount(a["amount"]) > 0]
        assert arrived, "purchases reached the card"
        return arrived, [e for e in _row_postings(events, CARD, POP)[0] if e["trigger_id"] == spend_id]

    arrived, out = await purchases()
    assert money(out) == pytest.approx(money(arrived), abs=0.01 * len(arrived))

    body = confirmed(session, op("update_posting_rule", pipeline_profile_id=CARD_PROFILE, trigger_id=spend_id,
                                 amount_basis="fee_amount"))
    assert body["valid"] is True, body["validation"]["errors"]
    assert [(e["direction"], e["arriving_ids"], e["posted_ids"], e["consequence"])
            for e in body["route_mismatches"]] == [
        ("purchase", [spend_id], [], "the purchase does not lower the balance")]
    _arrived, out = await purchases()
    assert out == [], "the run posts nothing on the purchase id"

    # The rule is no candidate for a kit either: a new channel reads no
    # purchase id from the draft, while the refund id is still read.
    after = body["document"]["parsed"]
    triggers = routes.World(after).posting_triggers(profile(after, CARD_PROFILE))
    assert triggers["purchase"] == [] and len(triggers["refund"]) == 1
    stall = dict(vendor_id="v_stall", product_id="p_stall", pipeline_profile_id="stall_profile")
    assert read_notes(run(after, without(CHANNEL_OP, **stall))) == {
        "outgoing_intent_ids.Return": triggers["refund"][0]}


def test_criterion_31_a_new_issuer_reads_the_trigger_of_a_debit_onto_another_ledger():
    """Spec 97 criterion 31: on a world whose issuer debits `customer_funds`
    onto a ledger other than `settlement_funds`, "a route that delivers that
    posting's trigger reports no mismatch, and a new issuer kit with no ids
    reads that trigger"."""
    base = run(blank(), *DIRECT_WORLD[:2], without(ISSUER_OP, spend_intent_id="Card-Buy"), *DIRECT_WORLD[3:], *(
        without(o, trigger_id="Card-Buy") if o["args"].get("trigger_id") == "Purchase" else o
        for o in _OTHER_LEDGER)).doc
    rules = {r["trigger_id"]: (r["source_ledger_ref"], r["destination_ledger_ref"])
             for r in profile(base, CARD_PROFILE)["posting_rules"]}
    assert rules["Card-Buy"] == ("customer_funds", "merchant_payable")
    assert rules["Refund"] == ("merchant_payable", "customer_funds")
    assert routes.route_mismatches(None, base) == []
    second = without(ISSUER_OP, vendor_id="v_finch", product_id="p_finch_card", pipeline_profile_id="finch_profile")
    # From the route that delivers it to the new card.
    ctx = run(base, second)
    assert read_notes(ctx)["spend_intent_id"] == "Card-Buy" and read_notes(ctx)["refund_intent_id"] == "Refund"
    assert_read_from(ctx, "spend_intent_id", "Spend", f"channel '{SHOPS}'", "reaches the new instrument")
    assert routes.route_mismatches(base, ctx.doc) == []
    # With no channel: from the other issuer's profile, whose posting it is.
    no_channel = run(base, op("delete_product", product_id=SHOPS, on_reference="cascade")).doc
    ctx = run(no_channel, second)
    assert read_notes(ctx)["spend_intent_id"] == "Card-Buy"
    assert_read_from(ctx, "spend_intent_id", f"profile '{CARD_PROFILE}'", f"instrument '{CARD}'", "posts a purchase")
    # The channel and the four-party kits read it the same way.
    stall = dict(vendor_id="v_stall", product_id="p_stall", pipeline_profile_id="stall_profile")
    channel = run(no_channel, without(CHANNEL_OP, **stall))
    assert read_notes(channel) == {"outgoing_intent_ids.Spend": "Card-Buy", "outgoing_intent_ids.Return": "Refund"}
    path = run(no_channel, without(FOUR_PARTY_OP, channel={**FOUR_PARTY_OP["args"]["channel"], **stall}))
    assert read_notes(path)["instrument_intents.spend"] == "Card-Buy"


def test_decision_32_an_id_the_issuer_profile_forwards_is_a_candidate_beside_the_one_it_posts_on():
    """A profile that receives `Purchase`, forwards it as `Purchase-Booked`
    and posts on `Purchase-Booked` lowers the balance under either id. A new
    channel has two candidates and is asked; the note of a read says which
    kind of id it is."""
    doc = run(world(DIRECT_WORLD[:3]), *_forwarded_purchase("funding_rail_product")).doc
    error = refused(doc, CHANNEL_OP)
    assert error.details["missing"] == ["outgoing_intent_ids.Spend"]
    assert _candidates(error, "outgoing_intent_ids.Spend") == ["Purchase-Booked", "Purchase"]
    for chosen in ("Purchase", "Purchase-Booked"):
        ctx = run(doc, without(CHANNEL_OP, outgoing_intent_ids={"Spend": chosen}))
        assert routes.route_mismatches(doc, ctx.doc) == []
    # A named profile says which of its ids is forwarded.
    error = refused(doc, without(FOUR_PARTY_OP, instrument_profile_id=CARD_PROFILE))
    assert _candidates(error, "instrument_intents.spend") == ["Purchase-Booked", "Purchase"]
    assert "forwards it as 'Purchase-Booked'" in error.message or "Purchase-Booked" in error.message


# -------------- decision 35: the roles a fee or a demand reads from the instrument

D_SCHEME_PROFILE = "scheme_access_pipeline"
_SPONSOR_FEE = op(
    "add_fee", pipeline_profile_id=D_SCHEME_PROFILE, sequence_id="scheme_fee_sequence", fee_id="fee_scheme_sponsor",
    trigger_ids=["Purchase-Clearing-Scheme"], beneficiary_role="self_agent", beneficiary_product_role="self_product",
    payer_role="ctx.instrument.sponsor_product", invoice_issue_date_policy="same_day",
    payment_due_date_policy="same_day", settlement_value_date_policy="same_day",
    settlement_trigger_event="invoice_transaction_event", count_cost={"amount": 0.01, "currency": "USD"})


def _sponsored_world(selector_of: Any) -> dict[str, Any]:
    """The default world with a scheme fee whose payer is read from the
    instrument, and the role bound on both shipped cards."""
    doc = run(d.parse_yaml(D_TEXT), *(
        op("set_role_binding", product_id=card, role="sponsor_product", selector=selector_of(card))
        for card in (D_ALPHA, D_BETA)), _SPONSOR_FEE).doc
    assert report(doc).valid
    return doc


def test_criterion_34_a_role_a_fee_reads_from_the_instrument_is_bound_by_the_copy_rule():
    """Spec 97 criterion 34, ADR-0012 decision 35: "when a route's fee reads
    a role through `ctx.instrument.<role>`, `kit_prepaid_issuer` binds that
    role by the same copy-or-ask rule as a routing role"."""
    doc = _sponsored_world(lambda card: {"product_id": D_PROCESSOR})
    ctx = run(doc, D_ISSUER_OP)
    roles = product(ctx.doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    assert roles["sponsor_product"] == {"product_id": D_PROCESSOR}
    assert read_notes(ctx)["instrument_roles.sponsor_product"] == {"product_id": D_PROCESSOR}
    # The preview says what reads the role: the fee, its profile's product, the field.
    assert_read_from(ctx, "instrument_roles.sponsor_product", f"channel(s) '{D_CHANNEL}'",
                     "ctx.instrument.sponsor_product", "fee 'fee_scheme_sponsor'", f"product '{D_SCHEME}'",
                     "payer_role", "this one selector")
    # The routing roles are still read, and said to be read by a destination.
    assert_read_from(ctx, "instrument_roles.scheme_access_product", "forwards", "this one selector")
    # The catalog says what the kit binds (spec 97 §Kits, the row of the kit).
    entry = next(e for e in registry.catalog() if e["name"] == "kit_prepaid_issuer")
    assert "including roles a fee or settlement demand reads" in entry["authors"]
    assert "a fee or a settlement demand" in entry["arguments"]["properties"]["instrument_roles"]["description"]
    # Linked to the Pop, the loader walks the route to the new card and
    # resolves the fee's payer there.
    linked = run(ctx.doc, op("kit_attach_instrument", pop_id=D_POP, product_id=CARD, load_target_amount=50,
                             opening_balance=0))
    assert report(linked.doc).valid
    # Without the binding the loader refuses that walk: the role is one the kit has to bind.
    unbound = run(linked.doc, op("clear_role_binding", product_id=CARD, role="sponsor_product"))
    assert [e.code for e in report(unbound.doc).errors] == ["E_PIPELINE_CONTEXT_REF_UNRESOLVED"]


def test_criterion_34_a_role_the_kit_cannot_copy_fails_the_preview_with_missing_argument():
    """Each shipped card binds the role to its own product: two selectors,
    and no one to copy. The criterion: "the preview of a kit that omitted a
    role it cannot copy fails with `missing_argument`"."""
    doc = _sponsored_world(lambda card: {"product_id": card})
    error = refused(doc, D_ISSUER_OP)
    assert error.operation == "kit_prepaid_issuer"
    assert error.details["missing"] == ["instrument_roles.sponsor_product"]
    assert _candidates(error, "instrument_roles.sponsor_product") == [
        {"product_id": D_ALPHA}, {"product_id": D_BETA}]
    assert "fee 'fee_scheme_sponsor'" in error.message
    # The author's selector is used. It may name the card the kit is creating.
    ctx = run(doc, without(D_ISSUER_OP, instrument_roles={"sponsor_product": {"product_id": CARD}}))
    roles = product(ctx.doc, CARD)["pipeline_role_bindings"]["entity_roles"]
    assert roles["sponsor_product"] == {"product_id": CARD}
    assert "instrument_roles.sponsor_product" not in read_notes(ctx)
    linked = run(ctx.doc, op("kit_attach_instrument", pop_id=D_POP, product_id=CARD, load_target_amount=50,
                             opening_balance=0))
    assert report(linked.doc).valid
    # A role no instrument binds is asked for with no candidate.
    nobody = run(d.parse_yaml(D_TEXT), without(_SPONSOR_FEE, fee_id="fee_idle", trigger_ids=["Never-Sent"])).doc
    assert "instrument_roles.sponsor_product" not in read_notes(run(nobody, D_ISSUER_OP))


def test_decision_35_a_role_a_settlement_demand_reads_is_bound_too():
    """The creditor of a settlement demand on the route, read from the
    instrument: copied from the shipped cards like a routing role."""
    demand = op(
        "add_settlement_demand", pipeline_profile_id=D_SCHEME_PROFILE,
        sequence_id=d.require_profile(d.parse_yaml(D_TEXT), D_SCHEME_PROFILE)[
            "settlement_demand_sequences"][0]["sequence_id"],
        settlement_demand_id="sd_scheme_sponsor", trigger_ids=["Refund-Clearing-Scheme"],
        creditor_role="ctx.instrument.refund_agent", debtor_role="self_agent",
        debtor_product_role=None, invoice_issue_date_policy="same_day", payment_due_date_policy="same_day",
        amount_percentage=0.001)
    demand["args"].pop("debtor_product_role")
    doc = run(d.parse_yaml(D_TEXT), *(
        op("set_role_binding", product_id=card, role="refund_agent", selector={"product_id": D_PROCESSOR})
        for card in (D_ALPHA, D_BETA)), demand).doc
    walk = routes.World(doc).route((("vendor_merchants_row"), D_CHANNEL), ("vendor_alpha", D_ALPHA),
                                   routes.Message("Return-Clearing", "refund", True)).walk
    assert walk.contract_roles == ["refund_agent"]
    ctx = run(doc, D_ISSUER_OP)
    assert read_notes(ctx)["instrument_roles.refund_agent"] == {"product_id": D_PROCESSOR}
    assert_read_from(ctx, "instrument_roles.refund_agent", "settlement demand 'sd_scheme_sponsor'", "creditor_role")


# ----------------------------------------- decision 38: the narrowed pickers


def test_criterion_37_the_kit_pickers_carry_the_marks_that_narrow_them():
    """Spec 97 criterion 37, ADR-0012 decision 38 (the marks; what the
    entries carry is the catalog's): the issuer-profile picker offers
    profiles that post on `customer_funds`, the funding-rail picker products
    whose profile declares `Load`, the custodian pickers `CustodianProduct`.
    The argument is still a string: a typed id is taken."""
    path = schema_at("kit_four_party_card_path", "instrument_profile_id")
    assert path["type"] == "string"
    assert path["x-ref"] == {"kind": "profile", "where": {"posts_customer_funds": True}}
    rail = schema_at("kit_prepaid_issuer", "funding_rail_product.product_id")
    assert rail["type"] == "string"
    assert rail["x-ref"]["kind"] == "product" and rail["x-ref"]["where"] == {"declares_load": True}
    for kit, argument in (("kit_prepaid_issuer", "correspondent_product"), ("kit_bank_pop", "custodian_product")):
        custodian = schema_at(kit, f"{argument}.product_id")
        assert custodian["x-ref"]["kind"] == "product"
        assert custodian["x-ref"]["classes"] == [models.CUSTODIAN_PRODUCT_CLASS]
    # No kit argument is a `custodian_role`: the issuer kit binds the
    # contract's own role name to the custodian the author picks.
    for kit in KITS:
        assert "custodian_role" not in json.dumps(registry.get_spec(kit).params)
    # The marks are hints. A product whose profile declares no `Load`, and a
    # profile that posts nothing on customer_funds, are still taken when typed.
    doc = world(DIRECT_WORLD[:2] + (PATH_SINK_OP,))
    assert "Load" not in [i["intent_id"] for i in profile(doc, "switch_profile")["transaction_intents"]]
    typed = run(doc, without(ISSUER_OP, funding_rail_product={"product_id": "p_switch"}))
    assert product(typed.doc, CARD)["pipeline_role_bindings"]["entity_roles"]["funding_rail_product"] == {
        "product_id": "p_switch"}
    assert not [r for r in profile(doc, "wire_profile").get("posting_rules") or []
                if "customer_funds" in (r["source_ledger_ref"], r["destination_ledger_ref"])]
    error = refused(world(DIRECT_WORLD[:3]), without(FOUR_PARTY_OP, instrument_profile_id="wire_profile"))
    assert error.reason == "missing_argument"  # asked for its ids, not refused for being no issuer profile


# ------------------------------------------------ a damaged draft is read


def _positions(node: Any, prefix: tuple = ()):
    yield prefix
    children = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in children:
        yield from _positions(value, prefix + (key,))


def test_a_kit_that_reads_routes_answers_or_refuses_on_a_damaged_draft():
    """The kits read candidates from the document. With a value of another
    type at any position of the default world, each of them applies or is
    refused by name: none fails any other way, and the document is untouched."""
    doc = d.parse_yaml(D_TEXT)
    readers = [D_ISSUER_OP, D22_KITS["channel_to_instrument"], D22_KITS["channel_to_the_existing_acquirer"],
               D22_KITS["four_party_card_path"],
               op("kit_channel", **_D22_CHANNEL, message_pattern="single_message",
                  destination_role="ctx.instrument.scheme_access_product")]
    positions = [position for position in _positions(doc) if position]
    assert len(positions) > 1000
    tried = 0
    for index, position in enumerate(positions):
        junk = ([5], {"a": 1}, "x", None, 7)[index % 5]
        damaged = copy.deepcopy(doc)
        node = damaged
        for step in position[:-1]:
            node = node[step]
        node[position[-1]] = junk
        before = copy.deepcopy(damaged)
        kit_op = readers[index % len(readers)]
        try:
            registry.run_batch(damaged, [kit_op])
        except OperationError as refusal:
            assert refusal.reason and refusal.message
        assert damaged == before
        tried += 1
    assert tried == len(positions)


# ================================================================
# A catalog mark outside the kits, found by the same review of the catalog
# (spec 97 §Delete, §Editor UI): `rebind` requires `rebind_map`.


def test_rebind_map_is_marked_required_while_on_reference_is_rebind(default_doc):
    """Every guided delete that takes `rebind_map` shows it while
    `on_reference` is `rebind` and marks it required there, so a form says so
    before submit. The mark is true: with references left, the delete is
    refused without the map and names it."""
    takes = sorted(spec.name for spec in registry.all_specs() if "rebind_map" in spec.params)
    assert all(name.startswith("delete_") for name in takes), takes
    assert {"delete_calendar", "delete_region", "delete_vendor", "delete_product", "delete_profile",
            "delete_intent", "delete_ledger", "delete_container", "delete_fee",
            "delete_settlement_demand"} <= set(takes)
    # A Pop's references have no other target: `delete_pop` takes no map.
    assert "delete_pop" not in takes
    for name in takes:
        spec = registry.get_spec(name)
        schema = spec.params["rebind_map"]
        assert schema["x-when"] == {"on_reference": ["rebind"]}, name
        assert schema["x-required"] == {"on_reference": ["rebind"]}, name
        # The delete makes the refusal itself, with the references that remain.
        assert "rebind_map" not in spec.required, name
    target = dict(pipeline_profile_id="scheme_access_pipeline", fee_id="fee_scheme_access_refund")
    error = refused(default_doc, op("delete_fee", **target, on_reference="rebind"))
    assert error.reason == "missing_argument" and error.details["missing"] == ["rebind_map"]
    assert error.details["references"]
    # With the map the same delete is taken.
    run(default_doc, op("delete_fee", **target, on_reference="rebind",
                        rebind_map={"*": {"fee_id": "fee_scheme_access"}}))
