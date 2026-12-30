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
  refused with a named reason.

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
from engine.world_builder.editor import document as d
from engine.world_builder.editor import registry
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
                receipt_opening_amount=0),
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
    "kit_four_party_card_path": {"Fee", "Path-sink or rail vault"},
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
    del args["scheme"]["receipt_opening_amount"]
    args["processor"]["fee"] = {"amount_percentage": 0.001}
    error = refused(doc, {"op": "kit_four_party_card_path", "args": args})
    assert error.reason == "missing_money_fact" and error.operation == "kit_four_party_card_path"
    assert error.details["missing"] == [
        "scheme.receipt_opening_amount", "processor.fee.payer_role", "processor.receipt_opening_amount"]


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
    "kit_channel": {
        "vendor_label": SHOPS_V, "product_label": SHOPS, "names.self_agent_role": "self_agent",
        "names.self_product_role": "self_product",
        "outgoing_intent_ids.Spend": "Purchase", "outgoing_intent_ids.Return": "Refund"},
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


@pytest.mark.parametrize("module", [kits, kit_profiles], ids=["kits", "kit_profiles"])
def test_no_kit_module_contains_an_id_of_a_shipped_world(module):
    source = Path(module.__file__).read_text(encoding="utf-8")
    for path in (DEFAULT_PATH, FIXTURE_PATH):
        shipped = _shipped(path)
        assert len(shipped["party"]) > 15 and len(shipped["inner"]) > 40
        # Every vendor_id, product_id, pop_id and pipeline_profile_id.
        assert [i for i in sorted(shipped["party"]) if i in source] == []
        # And every name inside a shipped profile that is not a contract token:
        # intents, ledgers, containers, sequences, fees, demands, claims, roles.
        quoted = [i for i in sorted(shipped["inner"] - CONTRACT_TOKENS)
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
    # Not named and not given: the suggestion is used, and the preview says no
    # instrument posts on it.
    ctx = run(doc, without(FOUR_PARTY_OP, "instrument_profile_id"))
    assert suggested_fields(ctx)["instrument_intents.spend"] == "Purchase"
    unhandled = notes_of(ctx, "instrument_intent_unhandled")
    assert len(unhandled) == 1 and unhandled[0]["intent_id"] == "Purchase"
    # Named: read, and nothing is left unhandled.
    ctx = run(doc, FOUR_PARTY_OP)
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
    assert error.details["missing"] == ["instrument_intents.spend"]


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
    assert notes_of(ctx, "read_from_document") == []
    assert suggested_fields(ctx)["names.withdraw_payout_intent_id"] == "Withdraw-Payout"
    # The four-party path relabels into the ids the shipped issuer profile posts on.
    ctx = run(default_doc, D_FOUR_PARTY_OP)
    read = {n["field"]: n["value"] for n in notes_of(ctx, "read_from_document")}
    assert read == {"instrument_intents.spend": "Purchase-Clearing-Issuer",
                    "instrument_intents.refund": "Refund-Clearing-Issuer"}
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
    """Every nested object of a kit that declares its keys refuses the rest.
    The open objects are maps whose keys the author or the message pattern names."""
    open_maps: set[tuple[str, str]] = set()

    def walk(name: str, path: str, schema: Any) -> None:
        if not isinstance(schema, dict):
            return
        for option in schema.get("anyOf", ()):
            walk(name, path, option)
        if schema.get("type") == "object":
            if "properties" in schema:
                assert schema.get("additionalProperties") is False, (name, path)
            else:
                open_maps.add((name, path))
            for key, sub in (schema.get("properties") or {}).items():
                walk(name, f"{path}.{key}", sub)
        walk(name, path, schema.get("items"))

    for name in KITS:
        for key, schema in registry.get_spec(name).params.items():
            walk(name, key, schema)
    assert open_maps == {
        ("kit_channel", "coding_table"), ("kit_channel", "outgoing_intent_ids"),
        ("kit_four_party_card_path", "channel.coding_table"),
        *(("kit_four_party_card_path", f"hop_intent_ids.{hop}") for hop in ("acquirer", "scheme", "processor")),
    }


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
    scheme=dict(vendor_id="v_net", product_id="p_net", pipeline_profile_id="net_profile"),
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
