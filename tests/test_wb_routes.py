"""World Builder editor: routes read from a draft, and the mismatch report
(spec 97 §Fitting kits to existing routes; ADR-0012 decisions 24, 32 and 35;
handoff 98 review fixes, handoff 105).

These tests hold that:

- `routes.World` follows a channel message to an instrument as the loader's
  static route walk does: bound roles, `ctx.instrument`,
  `ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`, exact intent ids,
  outgoing id renames, the messages of each pattern;
- the purchase ids of an issuer profile are the triggers of its postings
  that debit `customer_funds` and its refund ids those that credit it,
  whatever the other ledger, with the ids the profile forwards as one of
  them; roots, channel message ids, fee ids and settlement demand ids of
  any profile are left out (decision 32; criterion 31 and the last sentence
  of criterion 24);
- the walk records the roles a fee or a settlement demand on a route reads
  through `ctx.instrument.<role>`, chained as the loader's static walk
  chains them (decision 35);
- each posting rule has one direction or none, and the legs that hand a
  money-moving message to an instrument are named as their profile authors
  them: what the pickers of the kits' purchase and refund ids offer;
- nothing in `routes` raises on a malformed draft;
- acceptance criterion 24: a batch that leaves a mismatch previews
  successfully and reports it in `route_mismatches[]`; a batch that creates a
  mismatched pair and repairs it later reports none; an unrelated edit on
  either shipped world reports none; a world built only from kits with
  default ids reports none;
- a mismatch that was already in the draft is reported again when the batch
  created or changed the channel, the instrument, a product the message
  visits, or a profile one of them binds, and is not reported for a change
  off its route.

The ids used with the shipped worlds are the ids of those worlds. The other
ids are this file's own.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.world_builder.editor import document as d
from engine.world_builder.editor import routes
from engine.world_builder.editor.session import SessionStore, store
from engine.world_builder.service import app
from engine.world_builder.validation import validate_yaml_string
from tests.test_wb_kits import CHANNEL_OP, DIRECT_WORLD, ISSUER_OP, PATH_WORLD, op, without

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "v3_pipeline_full.yaml"

PREPAID = "RetailPayment-Card-Prepaid"
ALPHA = ("vendor_alpha", "prod_prepaid_alpha")
BETA = ("vendor_beta", "prod_prepaid_beta")
CARDS = ("vendor_merchants_row", "prod_card_acceptance")
QR = ("vendor_qr_row", "prod_qr_acceptance")
ACQUIRER = ("vendor_acquirer_row", "prod_acquiring")
SCHEME = ("vendor_scheme", "prod_scheme_access")
PROCESSOR = ("vendor_processor", "prod_processor_services")
ISSUER_PROFILE = "prepaid_card_pipeline"

MISMATCH_KEYS = {"channel", "instrument", "message", "direction", "arriving_ids",
                 "pipeline_profile_id", "posted_ids", "consequence", "text"}


@pytest.fixture(autouse=True)
def close_sessions() -> Iterator[None]:
    yield
    for session in store.sessions():
        store.close(session.session_id, on_dirty="discard")


def default_doc() -> dict[str, Any]:
    return d.parse_yaml(DEFAULT_PATH.read_text(encoding="utf-8"))


def fixture_doc() -> dict[str, Any]:
    return d.parse_yaml(FIXTURE_PATH.read_text(encoding="utf-8"))


def message(world: routes.World, channel: routes.Key, message_id: str) -> routes.Message:
    return next(m for m in world.messages(channel) if m.message_id == message_id)


# ============================================================ the route walk


def test_the_messages_of_each_pattern_and_which_of_them_move_money():
    single = routes.messages_of("single_message")
    assert [(m.message_id, m.direction, m.money_moving) for m in single] == [
        ("Spend", "purchase", True), ("Return", "refund", True)]
    dual = routes.messages_of("dual_message")
    assert [(m.message_id, m.direction, m.money_moving) for m in dual] == [
        ("Spend-Authorization", "purchase", False), ("Spend-Clearing", "purchase", True),
        ("Return-Authorization", "refund", False), ("Return-Clearing", "refund", True)]
    # A pattern the loader would refuse is read as the root messages.
    assert [m.message_id for m in routes.messages_of(None)] == ["Spend", "Return"]


def test_the_default_world_is_indexed_as_the_spec_defines_instruments_and_routes():
    world = routes.World(default_doc())
    assert world.executable
    assert sorted(world.instruments()) == [ALPHA, BETA]
    assert world.channels() == [CARDS]
    assert sorted(world.accepted_instruments(CARDS)) == [ALPHA, BETA]
    assert world.channels_accepting(PREPAID) == [CARDS]
    # Four messages to each of the two cards; two of the four move money.
    assert len(world.routes()) == 8
    assert len(world.routes(money_moving_only=True)) == 4
    assert all(route.walk.followed and route.walk.reached for route in world.routes())


def test_a_route_is_followed_through_bound_roles_and_instrument_roles_with_renames():
    world = routes.World(default_doc())
    walk = world.route(CARDS, ALPHA, message(world, CARDS, "Spend-Clearing")).walk
    assert walk.followed and walk.arriving_ids == ["Purchase-Clearing-Issuer"]
    # The id changes at every hop: each product is visited under the id the hop before gave it.
    assert walk.arrivals == {
        CARDS: ["Spend-Clearing"], ACQUIRER: ["Purchase-Presentment"],
        SCHEME: ["Purchase-Clearing-Scheme"], PROCESSOR: ["Purchase-Clearing-Processor"],
        ALPHA: ["Purchase-Clearing-Issuer"]}
    # The acquirer and the scheme read the next hop from the instrument's bindings.
    assert walk.instrument_roles == ["scheme_access_product", "processor_services_product"]
    assert walk.unbound_instrument_roles == []
    assert [leg[3] for leg in walk.legs] == [
        "acquirer_product", "ctx.instrument.scheme_access_product",
        "ctx.instrument.processor_services_product", "ctx.instrument"]
    # The authorization of the same root arrives under its own id.
    auth = world.route(CARDS, BETA, message(world, CARDS, "Spend-Authorization")).walk
    assert auth.arriving_ids == ["Purchase-Authorization-Issuer"]
    refund = world.route(CARDS, BETA, message(world, CARDS, "Return-Clearing")).walk
    assert refund.arriving_ids == ["Refund-Clearing-Issuer"]


@pytest.mark.parametrize("path", [DEFAULT_PATH, FIXTURE_PATH], ids=["default", "fixture"])
def test_the_walk_agrees_with_the_loader_on_the_shipped_worlds(path):
    """The loader walks every linked (channel, instrument, message) and warns
    when one misses the instrument. It warns of none here, and the walk over
    the raw document reaches the instrument on every route."""
    text = path.read_text(encoding="utf-8")
    _config, warnings = load_config_from_string(text)
    assert [w.code for w in warnings if "ROUTE_MISSES_INSTRUMENT" in w.code] == []
    world = routes.World(d.parse_yaml(text))
    found = world.routes()
    assert found and all(route.walk.followed and route.walk.reached for route in found)


def test_the_fixture_has_a_single_message_and_a_dual_message_channel_on_one_profile():
    world = routes.World(fixture_doc())
    assert sorted(world.channels()) == [CARDS, QR]
    purchase = {(route.channel, route.message.message_id): route.walk.arriving_ids
                for route in world.routes(money_moving_only=True)
                if route.message.direction == "purchase"}
    assert purchase == {(CARDS, "Spend-Clearing"): ["Purchase-Clearing-Issuer"],
                        (QR, "Spend"): ["Purchase-Clearing-Issuer"]}


def test_the_posted_ids_leave_out_roots_fees_and_settlement_demands():
    doc = default_doc()
    world = routes.World(doc)
    profile = d.require_profile(doc, ISSUER_PROFILE)
    # The profile also posts customer_funds -> settlement_funds on the root
    # `Withdraw` and the reverse on a paid settlement demand: neither is a
    # purchase id or a refund id.
    between = {(r["trigger_id"], r["source_ledger_ref"]) for r in profile["posting_rules"]
               if {r["source_ledger_ref"], r["destination_ledger_ref"]} == {"customer_funds", "settlement_funds"}}
    assert ("Withdraw", "customer_funds") in between
    assert ("sd_load_rail_to_issuer", "settlement_funds") in between
    assert world.posted_ids(profile) == {"purchase": ["Purchase-Clearing-Issuer"],
                                         "refund": ["Refund-Clearing-Issuer"]}
    assert world.posted_by(ALPHA) == world.posted_ids(profile)
    # A fee id or a demand id of another profile is left out as well.
    profile["posting_rules"].append({"trigger_id": "fee_scheme_access", "source_ledger_ref": "customer_funds",
                                     "destination_ledger_ref": "settlement_funds"})
    profile["posting_rules"].append({"trigger_id": "sd_scheme_refund_clearing",
                                     "source_ledger_ref": "settlement_funds",
                                     "destination_ledger_ref": "customer_funds"})
    profile["posting_rules"].append({"trigger_id": "fee_scheme_missed_settlement",
                                     "source_ledger_ref": "customer_funds",
                                     "destination_ledger_ref": "settlement_funds"})
    assert routes.World(doc).posted_ids(profile) == {"purchase": ["Purchase-Clearing-Issuer"],
                                                     "refund": ["Refund-Clearing-Issuer"]}
    # A profile that posts nothing between the two ledgers has no ids.
    assert world.posted_by(SCHEME) == {"purchase": [], "refund": []}


def test_each_posting_rule_has_the_direction_the_posted_ids_are_read_by():
    """`posting_direction` is the one reading of a rule: the posted ids of a
    profile are the triggers of the rules it gives a direction."""
    doc = default_doc()
    world = routes.World(doc)
    profile = d.require_profile(doc, ISSUER_PROFILE)
    directions = {rule["trigger_id"]: world.posting_direction(rule) for rule in profile["posting_rules"]}
    assert directions["Purchase-Clearing-Issuer"] == "purchase"
    assert directions["Refund-Clearing-Issuer"] == "refund"
    # The root and the paid demand post between the same two ledgers and are neither.
    assert directions["Withdraw"] is None and directions["sd_load_rail_to_issuer"] is None
    assert {t for t, direction in directions.items() if direction} == {
        "Purchase-Clearing-Issuer", "Refund-Clearing-Issuer"}
    for found in world.profiles.values():
        by_direction = {direction: [] for direction in routes.DIRECTIONS}
        for rule in found.get("posting_rules") or []:
            direction = world.posting_direction(rule)
            if direction and rule["trigger_id"] not in by_direction[direction]:
                by_direction[direction].append(rule["trigger_id"])
        assert by_direction == world.posting_triggers(found)
        # No shipped profile forwards an id as one it posts on.
        assert world.posted_ids(found) == world.posting_triggers(found)
    # A channel message id, a fee id, two ledgers of which neither is
    # customer_funds, customer_funds on both sides, a rule with one ledger
    # only and a rule that is no rule.
    for rule in ({"trigger_id": "Spend-Clearing", "source_ledger_ref": "customer_funds",
                  "destination_ledger_ref": "settlement_funds"},
                 {"trigger_id": "fee_scheme_access", "source_ledger_ref": "customer_funds",
                  "destination_ledger_ref": "settlement_funds"},
                 {"trigger_id": "Purchase-Clearing-Issuer", "source_ledger_ref": "settlement_funds",
                  "destination_ledger_ref": "withdrawn_funds"},
                 {"trigger_id": "Purchase-Clearing-Issuer", "source_ledger_ref": "customer_funds",
                  "destination_ledger_ref": "customer_funds"},
                 {"trigger_id": "Purchase-Clearing-Issuer", "source_ledger_ref": "customer_funds"},
                 {"trigger_id": "Purchase-Clearing-Issuer", "destination_ledger_ref": "customer_funds"},
                 {"source_ledger_ref": "customer_funds", "destination_ledger_ref": "settlement_funds"},
                 None, 5, "x", []):
        assert world.posting_direction(rule) is None, rule


@pytest.mark.parametrize("other", ["withdrawn_funds", "merchant_payable", "own_funds"])
def test_decision_32_the_other_ledger_of_a_purchase_or_refund_posting_may_be_any_ledger(other):
    """A posting that debits `customer_funds` lowers the holder's balance and
    one that credits it raises it, whatever the other ledger is."""
    world = routes.World(default_doc())
    debit = {"trigger_id": "Purchase-Clearing-Issuer", "source_ledger_ref": "customer_funds",
             "destination_ledger_ref": other}
    credit = {"trigger_id": "Refund-Clearing-Issuer", "source_ledger_ref": other,
              "destination_ledger_ref": "customer_funds"}
    assert world.posting_direction(debit) == "purchase"
    assert world.posting_direction(credit) == "refund"
    # Roots, fees and settlement demands stay left out, whatever the ledger.
    for trigger in ("Withdraw", "Spend", "fee_scheme_access", "sd_load_rail_to_issuer"):
        assert world.posting_direction({**debit, "trigger_id": trigger}) is None
        assert world.posting_direction({**credit, "trigger_id": trigger}) is None


def test_decision_32_a_posting_that_reads_a_fee_amount_on_an_intent_id_is_no_purchase_posting():
    """ADR-0012 decision 32: "A warning that the balance will not move
    follows what the run actually posts." The run posts a rule whose
    `amount_basis` is `fee_amount` for the amount of the fee its trigger
    names (`PipelineExecutor._amount_for_trigger`); an intent id names no
    fee, so such a rule posts nothing and is neither a purchase nor a refund
    posting, for the report, the kit candidates and the pickers alike."""
    doc = default_doc()
    world = routes.World(doc)
    profile = d.require_profile(doc, ISSUER_PROFILE)
    debit = {"trigger_id": "Purchase-Clearing-Issuer", "source_ledger_ref": "customer_funds",
             "destination_ledger_ref": "settlement_funds"}
    credit = {"trigger_id": "Refund-Clearing-Issuer", "source_ledger_ref": "settlement_funds",
              "destination_ledger_ref": "customer_funds"}
    assert world.posting_direction({**debit, "amount_basis": "fee_amount"}) is None
    assert world.posting_direction({**credit, "amount_basis": "fee_amount"}) is None
    # Any other basis, the default included, posts the amount of the message.
    for basis in (None, "transaction_intent_amount", "Fee_Amount", 5):
        assert world.posting_direction({**debit, "amount_basis": basis}) == "purchase"
        assert world.posting_direction({**credit, "amount_basis": basis}) == "refund"
    assert routes.route_mismatches(None, doc) == []

    # On the shipped world: the purchase posting of the issuer profile reads a
    # fee amount, so the cards post a purchase on no id and both routes say so.
    for rule in profile["posting_rules"]:
        if rule["trigger_id"] == "Purchase-Clearing-Issuer":
            rule["amount_basis"] = "fee_amount"
    after = routes.World(doc)
    assert after.posting_triggers(profile) == {"purchase": [], "refund": ["Refund-Clearing-Issuer"]}
    assert after.posted_ids(profile) == {"purchase": [], "refund": ["Refund-Clearing-Issuer"]}
    found = routes.route_mismatches(default_doc(), doc)
    assert [(m["message"], m["direction"], m["arriving_ids"], m["posted_ids"], m["consequence"])
            for m in found] == [
        ("Spend-Clearing", "purchase", ["Purchase-Clearing-Issuer"], [],
         "the purchase does not lower the balance")] * 2
    assert len({m["instrument"]["product_id"] for m in found}) == 2


# A small world of this file: one channel, two sinks and one instrument.

SHOP, HUB, GATE, CARD = ("v_shop", "p_shop"), ("v_hub", "p_hub"), ("v_gate", "p_gate"), ("v_card", "p_card")


def _legs(*legs: tuple[str, str]) -> list[dict[str, Any]]:
    return [{"destination_role": role, "outgoing_intent_id": outgoing} for role, outgoing in legs]


def small_world() -> dict[str, Any]:
    """p_shop --Spend--> p_hub --> p_gate --> p_card, with a refund that
    returns to the hub through `ctx.upstream` and `ctx.origin` on the way."""
    def product(key: routes.Key, product_class: str, profile_id: str, roles: dict[str, Any],
                **extra: Any) -> dict[str, Any]:
        return {"vendor_id": key[0], "products": [{
            "product_id": key[1], "product_class": product_class, "pipeline_profile_id": profile_id,
            "pipeline_role_bindings": {"entity_roles": roles}, **extra}]}

    return {
        "pipeline": {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": [
            {"pipeline_profile_id": "shop_profile", "transaction_intents": [
                {"intent_id": "Spend", "destinations": _legs(("hub", "Hub-Buy"))},
                {"intent_id": "Return", "destinations": _legs(("hub", "Hub-Back"))}]},
            {"pipeline_profile_id": "hub_profile", "transaction_intents": [
                {"intent_id": "Hub-Buy", "destinations": _legs(("ctx.instrument.gate", "Gate-Buy"))},
                {"intent_id": "Hub-Back", "destinations": _legs(("ctx.instrument.gate", "Gate-Back"))},
                {"intent_id": "Echo", "destinations": _legs(("nowhere", "Lost"))}]},
            {"pipeline_profile_id": "gate_profile", "transaction_intents": [
                {"intent_id": "Gate-Buy", "destinations": _legs(("ctx.instrument", "Buy"))},
                {"intent_id": "Gate-Back", "destinations": _legs(
                    ("ctx.instrument", "Back"), ("ctx.upstream", "Echo"), ("ctx.origin", "Seen"),
                    ("drain", "Dropped"))}]},
            {"pipeline_profile_id": "card_profile", "posting_rules": [
                {"trigger_id": "Buy", "source_ledger_ref": "customer_funds",
                 "destination_ledger_ref": "settlement_funds"},
                {"trigger_id": "Back", "source_ledger_ref": "settlement_funds",
                 "destination_ledger_ref": "customer_funds"}]},
        ]},
        "world": {"vendor_agents": [
            product(SHOP, "SinkChannelProduct", "shop_profile", {"hub": {"product_id": "p_hub"}},
                    accepted_instrument_classes=[PREPAID], message_pattern="single_message"),
            product(HUB, "SinkProduct", "hub_profile", {}),
            product(GATE, "SinkProduct", "gate_profile", {"drain": {"local": True}}),
            product(CARD, PREPAID, "card_profile",
                    {"gate": {"agent_id": "v_gate", "product_id": "p_gate"}},
                    balance_container_ref="balance"),
        ]},
    }


def test_the_money_moving_deliveries_are_the_legs_that_hand_a_purchase_or_a_refund_to_an_instrument():
    """One entry per destination leg a profile authors, named as the profile
    names it, with the direction of the money-moving message that takes it."""
    world = routes.World(small_world())
    assert world.money_moving_deliveries() == {
        ("gate_profile", "Gate-Buy", "ctx.instrument", "Buy"): ["purchase"],
        ("gate_profile", "Gate-Back", "ctx.instrument", "Back"): ["refund"]}
    # The other legs of the refund (to the hub, to the channel, to the local
    # sink) hand nothing to the instrument.
    assert not [leg for leg in world.money_moving_deliveries() if leg[3] in ("Echo", "Seen", "Dropped")]

    # A dual-message channel: the two clearings are deliveries, the two
    # authorizations reach the instrument and are none.
    default = routes.World(default_doc())
    assert default.money_moving_deliveries() == {
        ("processor_services_pipeline", "Purchase-Clearing-Processor", "ctx.instrument",
         "Purchase-Clearing-Issuer"): ["purchase"],
        ("processor_services_pipeline", "Refund-Clearing-Processor", "ctx.instrument",
         "Refund-Clearing-Issuer"): ["refund"]}
    authorization = default.route(CARDS, ALPHA, message(default, CARDS, "Spend-Authorization"))
    assert authorization.walk.arriving_ids == ["Purchase-Authorization-Issuer"]
    # Each delivery is an id a money-moving route arrives under, and the other way round.
    for world_ in (world, default, routes.World(fixture_doc())):
        arriving = {(route.message.direction, intent_id)
                    for route in world_.routes(money_moving_only=True) for intent_id in route.walk.arriving_ids}
        assert arriving == {(direction, leg[3]) for leg, directions in world_.money_moving_deliveries().items()
                            for direction in directions}

    # One leg that takes both a purchase and a refund has both directions.
    both = small_world()
    gate = both["pipeline"]["pipeline_profiles"][2]["transaction_intents"]
    hub = both["pipeline"]["pipeline_profiles"][1]["transaction_intents"]
    hub[1]["destinations"] = _legs(("ctx.instrument.gate", "Gate-Buy"))
    assert routes.World(both).money_moving_deliveries() == {
        ("gate_profile", "Gate-Buy", "ctx.instrument", "Buy"): ["purchase", "refund"]}
    assert gate[0]["intent_id"] == "Gate-Buy"
    # A bound role that selects the instrument delivers like `ctx.instrument`.
    bound = small_world()
    bound["pipeline"]["pipeline_profiles"][2]["transaction_intents"][0]["destinations"] = _legs(("card", "Buy"))
    bound["world"]["vendor_agents"][2]["products"][0]["pipeline_role_bindings"]["entity_roles"]["card"] = {
        "product_id": "p_card"}
    assert ("gate_profile", "Gate-Buy", "card", "Buy") in routes.World(bound).money_moving_deliveries()
    # No channel, no route, no delivery.
    no_channel = small_world()
    del no_channel["world"]["vendor_agents"][0]
    assert routes.World(no_channel).money_moving_deliveries() == {}


def test_context_references_resolve_from_the_walk_and_a_local_sink_forwards_nothing():
    world = routes.World(small_world())
    spend = world.route(SHOP, CARD, message(world, SHOP, "Spend")).walk
    assert spend.followed and spend.arriving_ids == ["Buy"]
    back = world.route(SHOP, CARD, message(world, SHOP, "Return")).walk
    assert back.arriving_ids == ["Back"]
    # ctx.upstream of the gate is the hub; ctx.origin is the channel.
    assert back.arrivals[HUB] == ["Hub-Back", "Echo"]
    assert back.arrivals[SHOP] == ["Return", "Seen"]
    # The hub cannot forward `Echo`: role `nowhere` is not bound. The route is
    # not followed in full, which the loader reports.
    assert back.followed is False
    assert ("v_hub", "p_hub", "Echo", "nowhere", "Lost", None, None) in back.legs
    # The local sink took a leg and forwarded nothing.
    assert ("v_gate", "p_gate", "Gate-Back", "drain", "Dropped", None, None) in back.legs


def test_resolution_refuses_what_the_loader_refuses():
    world = routes.World(small_world())
    at = dict(instrument=CARD, origin=SHOP, upstream=HUB)
    assert world.resolve(SHOP, "hub", **at) == (True, HUB, None)
    assert world.resolve(GATE, "ctx.instrument", **at) == (True, CARD, None)
    assert world.resolve(GATE, "ctx.upstream", **at) == (True, HUB, None)
    assert world.resolve(GATE, "ctx.origin", **at) == (True, SHOP, None)
    assert world.resolve(HUB, "ctx.instrument.gate", **at) == (True, GATE, "gate")
    assert world.resolve(GATE, "drain", **at) == (True, None, None)
    # Not resolved: an unbound role, a role the instrument does not bind,
    # ctx.upstream at the origin, the Pop, a reference that is none of them.
    assert world.resolve(SHOP, "acquirer", **at) == (False, None, None)
    assert world.resolve(HUB, "ctx.instrument.scheme", **at) == (False, None, "scheme")
    assert world.resolve(SHOP, "ctx.upstream", instrument=CARD, origin=SHOP, upstream=None)[0] is False
    assert world.resolve(GATE, "ctx.pop", **at)[0] is False
    assert world.resolve(GATE, "ctx.holder", **at)[0] is False
    assert world.resolve(GATE, "ctx.instrument.", **at)[0] is False
    assert world.resolve(GATE, 7, **at)[0] is False


def test_a_selector_names_an_existing_product_or_does_not_resolve():
    doc = small_world()
    world = routes.World(doc)
    assert world.selector_target({"product_id": "p_gate"}) == (True, GATE)
    assert world.selector_target({"agent_id": "v_gate", "product_id": "p_gate"}) == (True, GATE)
    assert world.selector_target({"local": True}) == (True, None)
    for selector in ({"agent_id": "v_gate"}, {"product_id": "p_none"},
                     {"agent_id": "v_hub", "product_id": "p_gate"}, {}, None, "p_gate"):
        assert world.selector_target(selector) == (False, None), selector
    # A product id two vendors own is named only with its vendor.
    doc["world"]["vendor_agents"].append({"vendor_id": "v_other", "products": [{"product_id": "p_gate"}]})
    world = routes.World(doc)
    assert world.selector_target({"product_id": "p_gate"}) == (False, None)
    assert world.selector_target({"agent_id": "v_other", "product_id": "p_gate"}) == (True, ("v_other", "p_gate"))


def test_a_cycle_ends_the_walk_and_the_route_is_left_to_the_loader():
    doc = small_world()
    gate = d.require_profile(doc, "gate_profile")
    # The gate sends the purchase back to the hub under the id the hub received.
    gate["transaction_intents"][0]["destinations"] = _legs(("ctx.upstream", "Hub-Buy"))
    world = routes.World(doc)
    walk = world.route(SHOP, CARD, message(world, SHOP, "Spend")).walk
    assert walk.followed is False and walk.reached is False
    assert routes.route_mismatches(None, doc) == []


def test_without_an_executable_pipeline_nothing_is_forwarded():
    doc = small_world()
    doc["pipeline"]["pipeline_schema_version"] = "v2_foundations"
    world = routes.World(doc)
    assert world.executable is False
    assert [route.walk.reached for route in world.routes()] == [False, False]
    del doc["pipeline"]
    assert [route.walk.reached for route in routes.World(doc).routes()] == [False, False]


def test_a_kit_follows_routes_to_a_party_it_is_about_to_create():
    world = routes.World(small_world())
    new = world.add_product("v_new", {"product_id": "p_new", "product_class": PREPAID,
                                      "balance_container_ref": "b",
                                      "pipeline_role_bindings": {"entity_roles": {}}})
    assert new == ("v_new", "p_new")
    walk = world.walk(SHOP, "Spend", instrument=new)
    assert walk.unbound_instrument_roles == ["gate"] and not walk.reached
    routes.entity_roles_of(world.products[new])["gate"] = {"product_id": "p_gate"}
    assert world.walk(SHOP, "Spend", instrument=new).arriving_ids == ["Buy"]
    # An id that is taken is not indexed twice.
    assert world.add_product("v_card", {"product_id": "p_card"}) is None


# ====================== decision 32: the ids an issuer profile posts on


def _card_forwards(doc: dict[str, Any], incoming: str, outgoing: str, *, role: str = "books",
                   selector: Any = None, **leg: Any) -> dict[str, Any]:
    """The card's profile declares `incoming` and forwards it as `outgoing`
    to a role the card binds (to the hub unless `selector` says otherwise)."""
    card = d.require_profile(doc, "card_profile")
    card.setdefault("transaction_intents", []).append({"intent_id": incoming, "destinations": [
        {"destination_role": role, "outgoing_intent_id": outgoing, **leg}]})
    _products_of(doc)[CARD]["pipeline_role_bindings"]["entity_roles"][role] = (
        selector if selector is not None else {"product_id": "p_hub"})
    return card


def test_decision_32_an_id_the_profile_forwards_as_a_posted_id_is_a_posted_id():
    """The run time hands a product the ids it forwards a message as, beside
    the id the message arrived under, as triggers of its stages. So a
    profile that receives `Buy`, forwards it as `Booked` and posts on
    `Booked` lowers the balance when `Buy` arrives."""
    doc = small_world()
    card = _card_forwards(doc, "Buy", "Booked")
    card["posting_rules"][0]["trigger_id"] = "Booked"
    world = routes.World(doc)
    assert world.posting_triggers(card) == {"purchase": ["Booked"], "refund": ["Back"]}
    assert world.forwarded_as(card) == {"purchase": {"Buy": ["Booked"]}, "refund": {}}
    # The triggers first, then the ids forwarded as one of them.
    assert world.posted_ids(card) == {"purchase": ["Booked", "Buy"], "refund": ["Back"]}
    assert world.posted_by(CARD) == world.posted_ids(card)
    # The purchase arrives as `Buy` and is no mismatch.
    assert world.route(SHOP, CARD, message(world, SHOP, "Spend")).walk.arriving_ids == ["Buy"]
    assert routes.route_mismatches(None, doc) == []
    # A profile that declares the id it posts on, with or without a leg, is read the same.
    declared = small_world()
    d.require_profile(declared, "card_profile")["transaction_intents"] = [
        {"intent_id": "Buy", "destinations": []}, {"intent_id": "Back"}]
    assert routes.World(declared).posted_by(CARD) == {"purchase": ["Buy"], "refund": ["Back"]}
    assert routes.route_mismatches(None, declared) == []
    both = small_world()
    _card_forwards(both, "Buy", "Noted")
    assert routes.World(both).posted_by(CARD) == {"purchase": ["Buy"], "refund": ["Back"]}
    assert routes.route_mismatches(None, both) == []


@pytest.mark.parametrize("case", ["local_sink", "asynchronous", "root", "not_posted"])
def test_decision_32_only_a_forward_the_run_triggers_on_makes_a_posted_id(case):
    """A synchronous leg to a product hands the forwarded id to the stages
    of the forwarding product. A leg to the local sink forwards nothing, an
    asynchronous leg is resolved later as another arrival, a root is left
    out, and an id forwarded as an id no posting runs on posts nothing: then
    the purchase that arrives as `Buy` does not lower the balance, and the
    report says so."""
    counted = small_world()
    d.require_profile(counted, "card_profile")["posting_rules"][0]["trigger_id"] = "Booked"
    _card_forwards(counted, "Buy", "Booked")
    assert routes.World(counted).posted_by(CARD)["purchase"] == ["Booked", "Buy"]
    assert routes.route_mismatches(None, counted) == []

    doc = small_world()
    card = d.require_profile(doc, "card_profile")
    card["posting_rules"][0]["trigger_id"] = "Booked"
    if case == "local_sink":
        _card_forwards(doc, "Buy", "Booked", selector={"local": True})
    elif case == "asynchronous":
        _card_forwards(doc, "Buy", "Booked", routing_completion_mode="asynchronous")
    elif case == "root":
        _card_forwards(doc, "Withdraw", "Booked")
    else:
        _card_forwards(doc, "Buy", "Elsewhere")
    world = routes.World(doc)
    assert world.posted_by(CARD)["purchase"] == ["Booked"]
    found = routes.route_mismatches(None, doc)
    assert [(e["message"], e["arriving_ids"], e["posted_ids"]) for e in found] == [
        ("Spend", ["Buy"], ["Booked"])]
    # Without the instrument's bindings a leg counts: the profile alone does
    # not say where its role leads.
    if case == "local_sink":
        assert world.posted_ids(card)["purchase"] == ["Booked", "Buy"]


def test_criterion_31_a_debit_onto_another_ledger_is_no_mismatch_and_is_the_posted_id():
    """An issuer that debits `customer_funds` onto a ledger other than
    `settlement_funds`, and credits it from one: the route that delivers
    those triggers reports no mismatch, and they are the profile's ids."""
    doc = small_world()
    card = d.require_profile(doc, "card_profile")
    card["posting_rules"][0]["destination_ledger_ref"] = "merchant_payable"
    card["posting_rules"][1]["source_ledger_ref"] = "refund_clearing"
    # The refund route of the small world has a leg that cannot be followed; mend it.
    d.require_profile(doc, "gate_profile")["transaction_intents"][1]["destinations"] = _legs(
        ("ctx.instrument", "Back"))
    world = routes.World(doc)
    assert world.posted_by(CARD) == {"purchase": ["Buy"], "refund": ["Back"]}
    assert all(route.walk.followed and route.walk.reached for route in world.routes())
    assert routes.route_mismatches(None, doc) == []
    # The same postings on ids the route does not deliver are a mismatch each.
    card["posting_rules"][0]["trigger_id"] = "Purchase"
    card["posting_rules"][1]["trigger_id"] = "Refund"
    assert [(e["message"], e["posted_ids"]) for e in routes.route_mismatches(None, doc)] == [
        ("Return", ["Refund"]), ("Spend", ["Purchase"])]


def test_decision_32_the_mismatch_entry_says_what_the_profile_posts_on_and_what_it_forwards():
    doc = small_world()
    card = _card_forwards(doc, "Received", "Booked")
    card["posting_rules"][0]["trigger_id"] = "Booked"
    (entry,) = routes.route_mismatches(None, doc)
    assert set(entry) == MISMATCH_KEYS
    assert (entry["arriving_ids"], entry["posted_ids"]) == (["Buy"], ["Booked", "Received"])
    for named in ("'Buy'", "posts a purchase on 'Booked'", "'Received'", "forwards", entry["consequence"]):
        assert named in entry["text"], (named, entry["text"])


# ================== decision 35: the roles a contract reads from the instrument


def _contract(doc: dict[str, Any], profile_id: str, kind: str, contract_id: str, triggers: list[str],
              **roles: str) -> None:
    sequences, rows, id_key = {
        "fee": ("fee_sequences", "fees", "fee_id"),
        "demand": ("settlement_demand_sequences", "settlement_demands", "settlement_demand_id")}[kind]
    d.require_profile(doc, profile_id).setdefault(sequences, []).append(
        {"sequence_id": f"{contract_id}_sequence",
         rows: [{id_key: contract_id, "trigger_ids": triggers, **roles}]})


def test_decision_35_the_walk_records_the_roles_a_fee_or_a_demand_on_the_route_reads():
    doc = small_world()
    # A fee of the hub on the id it receives, and a demand of the gate on the
    # id it forwards: each names a party through a role of the instrument.
    _contract(doc, "hub_profile", "fee", "fee_hub", ["Hub-Buy"], beneficiary_role="hub_self",
              payer_role="ctx.instrument.sponsor")
    _contract(doc, "gate_profile", "demand", "sd_gate", ["Buy"], creditor_role="ctx.instrument.biller",
              debtor_role="ctx.instrument")
    world = routes.World(doc)
    walk = world.route(SHOP, CARD, message(world, SHOP, "Spend")).walk
    assert walk.instrument_roles == ["gate"]              # the routing role, as before
    assert walk.contract_roles == ["sponsor", "biller"]
    assert walk.unbound_instrument_roles == ["sponsor", "biller"]
    # What reads each role is said in words: the contract, its profile's product, the field.
    assert any("fee 'fee_hub'" in text and "'p_hub'" in text and "payer_role" in text
               for text in walk.role_readers["sponsor"])
    assert any("settlement demand 'sd_gate'" in text and "creditor_role" in text
               for text in walk.role_readers["biller"])
    assert any("forwards 'Hub-Buy'" in text for text in walk.role_readers["gate"])
    # Bound on the instrument, the roles are read and no longer unbound.
    roles = _products_of(doc)[CARD]["pipeline_role_bindings"]["entity_roles"]
    roles["sponsor"], roles["biller"] = {"product_id": "p_hub"}, {"product_id": "p_gate"}
    walk = routes.World(doc).route(SHOP, CARD, message(world, SHOP, "Spend")).walk
    assert walk.contract_roles == ["sponsor", "biller"] and walk.unbound_instrument_roles == []
    # A contract the message does not trigger, and a role that is no
    # instrument role, are not read.
    other = small_world()
    _contract(other, "hub_profile", "fee", "fee_idle", ["Never"], beneficiary_role="hub_self",
              payer_role="ctx.instrument.sponsor")
    _contract(other, "hub_profile", "fee", "fee_plain", ["Hub-Buy"], beneficiary_role="hub_self",
              payer_role="ctx.instrument")
    assert routes.World(other).route(SHOP, CARD, message(world, SHOP, "Spend")).walk.contract_roles == []
    # The refund of the small world triggers neither contract.
    assert world.route(SHOP, CARD, message(world, SHOP, "Return")).walk.contract_roles == []


def test_decision_35_contracts_are_chained_as_the_loader_chains_them():
    """A fee on a fee, a demand on a fee, and the rules a paid demand
    triggers at the instrument, the origin, the product that issued it and
    the products the instrument binds."""
    doc = small_world()
    _contract(doc, "hub_profile", "fee", "fee_first", ["Hub-Buy"], beneficiary_role="hub_self",
              payer_role="ctx.instrument")
    _contract(doc, "hub_profile", "fee", "fee_second", ["fee_first"], beneficiary_role="hub_self",
              payer_role="ctx.instrument.second_payer")
    _contract(doc, "hub_profile", "demand", "sd_hub", ["fee_second"], creditor_role="hub_self",
              debtor_role="ctx.instrument.hub_debtor")
    # When `sd_hub` is paid: a demand of the card's own profile, and one of
    # the gate's, which the instrument binds.
    _contract(doc, "card_profile", "demand", "sd_card_later", ["sd_hub"], creditor_role="ctx.instrument.auditor",
              debtor_role="ctx.instrument")
    _contract(doc, "gate_profile", "fee", "fee_gate_later", ["sd_hub"], beneficiary_role="gate_self",
              payer_role="ctx.instrument.gate_payer")
    world = routes.World(doc)
    assert world.triggered_contracts(d.require_profile(doc, "hub_profile"), {"Hub-Buy"})[1] == ["sd_hub"]
    walk = world.route(SHOP, CARD, message(world, SHOP, "Spend")).walk
    assert walk.contract_roles == ["second_payer", "hub_debtor", "auditor", "gate_payer"]
    assert walk.followed and walk.arriving_ids == ["Buy"]
    # A demand that triggers itself through another ends.
    _contract(doc, "card_profile", "demand", "sd_loop", ["sd_card_later", "sd_hub"],
              creditor_role="ctx.instrument.loop", debtor_role="ctx.instrument")
    d.require_profile(doc, "card_profile")["settlement_demand_sequences"][0]["settlement_demands"][0][
        "trigger_ids"].append("sd_loop")
    assert "loop" in routes.World(doc).route(SHOP, CARD, message(world, SHOP, "Spend")).walk.contract_roles


# =============================================================== mismatches


def test_a_mismatch_entry_names_the_route_the_ids_and_the_consequence():
    doc = small_world()
    assert routes.route_mismatches(None, doc) == []
    card = d.require_profile(doc, "card_profile")
    card["posting_rules"][0]["trigger_id"] = "Purchase"
    card["posting_rules"][1]["trigger_id"] = "Refund"
    # The refund route has a leg that cannot be followed: it is the loader's.
    found = routes.route_mismatches(None, doc)
    assert [entry["message"] for entry in found] == ["Spend"]
    entry = found[0]
    assert set(entry) == MISMATCH_KEYS
    assert entry["channel"] == {"vendor_id": "v_shop", "product_id": "p_shop"}
    assert entry["instrument"] == {"vendor_id": "v_card", "product_id": "p_card"}
    assert (entry["direction"], entry["arriving_ids"], entry["posted_ids"]) == ("purchase", ["Buy"], ["Purchase"])
    assert entry["pipeline_profile_id"] == "card_profile"
    assert entry["consequence"] == "the purchase does not lower the balance"
    for named in ("p_shop", "p_card", "Spend", "'Buy'", "'Purchase'", "card_profile", entry["consequence"]):
        assert named in entry["text"]
    # With the unresolvable legs gone the refund is reported too, sorted after Return < Spend.
    d.require_profile(doc, "gate_profile")["transaction_intents"][1]["destinations"] = _legs(
        ("ctx.instrument", "Back"))
    found = routes.route_mismatches(None, doc)
    assert [(e["message"], e["direction"], e["consequence"]) for e in found] == [
        ("Return", "refund", "the refund does not raise the balance"),
        ("Spend", "purchase", "the purchase does not lower the balance")]
    # A profile that posts on no id at all is a mismatch with no posted ids.
    card["posting_rules"] = []
    assert [e["posted_ids"] for e in routes.route_mismatches(None, doc)] == [[], []]


def test_only_what_the_batch_introduced_or_touched_is_reported():
    before = small_world()
    d.require_profile(before, "card_profile")["posting_rules"][0]["trigger_id"] = "Purchase"
    assert len(routes.route_mismatches(None, before)) == 1
    # The same document after an edit elsewhere: the mismatch is not the batch's.
    after = copy.deepcopy(before)
    after["world"]["vendor_agents"][1]["vendor_label"] = "Hub"
    assert routes.route_mismatches(before, after) == []
    # The batch changed the path of that route: reported.
    after = copy.deepcopy(before)
    d.require_profile(after, "hub_profile")["transaction_intents"][0]["destinations"][0][
        "outgoing_intent_id"] = "Gate-Buy-2"
    d.require_profile(after, "gate_profile")["transaction_intents"][0]["intent_id"] = "Gate-Buy-2"
    assert [e["message"] for e in routes.route_mismatches(before, after)] == ["Spend"]
    # The batch changed what the instrument posts on, and it still does not fit: reported.
    after = copy.deepcopy(before)
    d.require_profile(after, "card_profile")["posting_rules"][0]["trigger_id"] = "Bought"
    assert [e["posted_ids"] for e in routes.route_mismatches(before, after)] == [["Bought"]]
    # The batch created the instrument of a mismatched route: reported for that one only.
    after = copy.deepcopy(before)
    twin = copy.deepcopy(after["world"]["vendor_agents"][3])
    twin["vendor_id"], twin["products"][0]["product_id"] = "v_twin", "p_twin"
    after["world"]["vendor_agents"].append(twin)
    assert [e["instrument"]["product_id"] for e in routes.route_mismatches(before, after)] == ["p_twin"]
    # The batch repaired it: nothing to report.
    after = copy.deepcopy(before)
    d.require_profile(after, "card_profile")["posting_rules"][0]["trigger_id"] = "Buy"
    assert routes.route_mismatches(before, after) == []


def _products_of(doc: dict[str, Any]) -> dict[routes.Key, dict[str, Any]]:
    return {(vendor["vendor_id"], product["product_id"]): product
            for vendor in doc["world"]["vendor_agents"] for product in vendor["products"]}


@pytest.mark.parametrize("changed", [SHOP, HUB, GATE, CARD], ids=lambda key: key[1])
def test_a_mismatch_of_the_draft_is_said_again_when_the_batch_changes_a_product_of_its_route(changed):
    """The channel, the instrument and every product the message visits are
    the route. A change to one of them that leaves the entry and the path as
    they were still reports the mismatch again."""
    before = small_world()
    d.require_profile(before, "card_profile")["posting_rules"][0]["trigger_id"] = "Purchase"
    was = routes.route_mismatches(None, before)
    assert [e["message"] for e in was] == ["Spend"]
    # A field of the product that no route reads.
    after = copy.deepcopy(before)
    _products_of(after)[changed]["product_label"] = "Renamed"
    assert routes.route_mismatches(before, after) == was
    # A role binding no leg of the route resolves through.
    after = copy.deepcopy(before)
    _products_of(after)[changed]["pipeline_role_bindings"]["entity_roles"]["spare"] = {"local": True}
    assert routes.route_mismatches(before, after) == was
    # The profile the product binds, in a part the route does not follow.
    after = copy.deepcopy(before)
    profile_id = _products_of(after)[changed]["pipeline_profile_id"]
    d.require_profile(after, profile_id)["ledger_construction"] = [
        {"ledger_ref": "notes", "path_pattern": "[Notes]"}]
    assert routes.route_mismatches(before, after) == was


def test_a_mismatch_of_the_draft_is_not_said_again_for_a_change_off_its_route():
    before = small_world()
    d.require_profile(before, "card_profile")["posting_rules"][0]["trigger_id"] = "Purchase"
    # A second instrument on a profile of its own, with a mismatch of its own.
    twin = copy.deepcopy(before["world"]["vendor_agents"][3])
    twin["vendor_id"], twin["products"][0]["product_id"] = "v_twin", "p_twin"
    twin["products"][0]["pipeline_profile_id"] = "twin_profile"
    before["world"]["vendor_agents"].append(twin)
    before["pipeline"]["pipeline_profiles"].append({"pipeline_profile_id": "twin_profile"})
    # A product and a profile no route passes.
    before["world"]["vendor_agents"].append({"vendor_id": "v_far", "products": [{
        "product_id": "p_far", "product_class": "SinkProduct", "pipeline_profile_id": "far_profile"}]})
    before["pipeline"]["pipeline_profiles"].append({"pipeline_profile_id": "far_profile"})
    assert [e["instrument"]["product_id"] for e in routes.route_mismatches(None, before)] == ["p_card", "p_twin"]

    # The product off every route, its profile, a vendor label, a section of the document.
    after = copy.deepcopy(before)
    _products_of(after)[("v_far", "p_far")]["product_label"] = "Far"
    d.require_profile(after, "far_profile")["transaction_intents"] = [{"intent_id": "Go", "destinations": []}]
    after["world"]["vendor_agents"][0]["vendor_label"] = "The shop"
    after["scenario"] = {"seed": 7}
    assert routes.route_mismatches(before, after) == []
    # One instrument changed: its route is said again, the other instrument's is not.
    after = copy.deepcopy(before)
    _products_of(after)[("v_twin", "p_twin")]["product_label"] = "Twin"
    assert [e["instrument"]["product_id"] for e in routes.route_mismatches(before, after)] == ["p_twin"]
    after = copy.deepcopy(before)
    d.require_profile(after, "card_profile")["ledger_construction"] = []
    assert [e["instrument"]["product_id"] for e in routes.route_mismatches(before, after)] == ["p_card"]
    # The channel is on both routes.
    after = copy.deepcopy(before)
    _products_of(after)[SHOP]["capture_rate"] = 0.5
    assert [e["instrument"]["product_id"] for e in routes.route_mismatches(before, after)] == ["p_card", "p_twin"]


# ========================================================== malformed drafts

JUNK: tuple[Any, ...] = (None, 5, True, "x", [], [5, "x", None, {}, []], {}, {"a": 1}, {5: 6}, 1.5)


def _never_raises(doc: Any) -> None:
    world = routes.World(doc)
    for route in world.routes():
        assert isinstance(route.walk.arriving_ids, list)
    for key in world.instruments():
        world.posted_by(key)
    for profile in world.profiles.values():
        assert set(world.posted_ids(profile)) == set(world.posting_triggers(profile)) == set(routes.DIRECTIONS)
        assert set(world.forwarded_as(profile)) == set(routes.DIRECTIONS)
        contracts, demand_ids = world.triggered_contracts(profile, ["Hub-Buy", "Buy", 5, None])
        assert isinstance(contracts, list) and isinstance(demand_ids, list)
    for route in world.routes():
        assert isinstance(route.walk.contract_roles, list) and isinstance(route.walk.role_readers, dict)
    for channel in world.channels():
        world.accepted_instruments(channel)
        world.messages(channel)
    assert isinstance(world.money_moving_deliveries(), dict)
    for profile in world.profiles.values():
        rules = profile.get("posting_rules")
        for rule in rules if isinstance(rules, list) else [rules]:
            assert world.posting_direction(rule) in (None, *routes.DIRECTIONS)
    assert isinstance(routes.route_mismatches(None, doc), list)
    assert isinstance(routes.route_mismatches(doc, doc), list)
    assert isinstance(routes.route_mismatches(small_world(), doc), list)
    assert isinstance(routes.route_mismatches(doc, small_world()), list)


@pytest.mark.parametrize("junk", JUNK, ids=repr)
def test_a_document_that_is_no_document_never_raises(junk):
    _never_raises(junk)
    for section in ("pipeline", "world"):
        _never_raises({section: junk})
    _never_raises({"pipeline": {"pipeline_schema_version": junk, "pipeline_profiles": junk},
                   "world": {"vendor_agents": junk}})
    _never_raises({"pipeline": {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": [junk, junk]},
                   "world": {"vendor_agents": [junk, {"vendor_id": junk, "products": junk},
                                               {"vendor_id": "v", "products": [junk, {"product_id": junk}]}]}})


def _paths(node: Any, prefix: tuple = ()) -> Iterator[tuple]:
    """Every position of a nested document, parents before children."""
    yield prefix
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _paths(value, prefix + (key,))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _paths(value, prefix + (index,))


def _replaced(doc: dict[str, Any], path: tuple, value: Any) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    node = out
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = copy.deepcopy(value)
    return out


@pytest.mark.parametrize("junk", JUNK, ids=repr)
def test_any_value_of_another_type_anywhere_in_a_draft_never_raises(junk):
    """Every position of the small world, in turn, holds a value of another
    type: the walk passes over it and the report is still a list."""
    doc = small_world()
    positions = [path for path in _paths(doc) if path]
    assert len(positions) > 100
    for path in positions:
        _never_raises(_replaced(doc, path, junk))


@pytest.mark.parametrize("path", [DEFAULT_PATH, FIXTURE_PATH], ids=["default", "fixture"])
def test_a_shipped_world_with_any_value_of_another_type_never_raises(path):
    doc = d.parse_yaml(path.read_text(encoding="utf-8"))
    positions = [position for position in _paths(doc) if position]
    assert len(positions) > 1000
    for position in positions:
        for junk in (None, "x", [5], {"a": 1}, 7):
            damaged = _replaced(doc, position, junk)
            assert isinstance(routes.route_mismatches(doc, damaged), list)
            assert isinstance(routes.route_mismatches(damaged, doc), list)


def test_a_draft_that_branches_without_end_is_given_up_not_followed_forever():
    """Twenty layers of two products, each forwarding to both of the next
    layer: a million paths. The walk stops at its budget and says the route
    was not followed."""
    layers = 20
    profiles, vendors = [], []
    for layer in range(layers):
        for side in "ab":
            name = f"n{layer}{side}"
            legs = ([] if layer == layers - 1 else
                    _legs(("left", "Go"), ("right", "Go")))
            profiles.append({"pipeline_profile_id": f"{name}_profile",
                             "transaction_intents": [{"intent_id": "Go", "destinations": legs}]})
            vendors.append({"vendor_id": f"v_{name}", "products": [{
                "product_id": f"p_{name}", "product_class": "SinkProduct",
                "pipeline_profile_id": f"{name}_profile",
                "pipeline_role_bindings": {"entity_roles": {
                    "left": {"product_id": f"p_n{layer + 1}a"},
                    "right": {"product_id": f"p_n{layer + 1}b"}}}}]})
    doc = {"pipeline": {"pipeline_schema_version": "v3_runtime", "pipeline_profiles": profiles},
           "world": {"vendor_agents": vendors}}
    walk = routes.World(doc).walk(("v_n0a", "p_n0a"), "Go")
    assert walk.followed is False


# ================================================== acceptance criterion 24

# A single-message channel that forwards straight to the instrument, with the
# purchase under an id no shipped issuer profile posts on.
ODD_CHANNEL = op(
    "kit_channel", vendor_id="v_kiosk", product_id="p_kiosk", pipeline_profile_id="kiosk_profile",
    accepted_instrument_classes=[PREPAID], message_pattern="single_message",
    served_needs=[{"geography": "overseas", "category": "travel", "presence": "in_person"}],
    coding_table={"default": {"mcc": "4722", "threeds_rate": 0.0}},
    destination_role="ctx.instrument", outgoing_intent_ids={"Spend": "Kiosk-Purchase"})
# What repairs it: the shipped issuer profile also posts a purchase on that id.
REPAIR = op("add_posting_rule", pipeline_profile_id=ISSUER_PROFILE, trigger_id="Kiosk-Purchase",
            source_ledger_ref="customer_funds", destination_ledger_ref="settlement_funds",
            value_date_policy="same_day")


def test_criterion_24_a_batch_that_leaves_a_mismatch_previews_and_reports_it():
    session = SessionStore().open(yaml_text=DEFAULT_PATH.read_text(encoding="utf-8"))
    body = session.preview([ODD_CHANNEL])
    # It is not a refusal and not a validation code: the preview stands and is valid.
    assert body["ok"] is True and body["valid"] is True
    assert body["validation"]["errors"] == []
    assert all("mismatch" not in w["code"].lower() for w in body["validation"]["warnings"])
    found = body["route_mismatches"]
    assert [(e["channel"]["product_id"], e["instrument"]["product_id"], e["message"]) for e in found] == [
        ("p_kiosk", "prod_prepaid_alpha", "Spend"), ("p_kiosk", "prod_prepaid_beta", "Spend")]
    for entry in found:
        assert set(entry) == MISMATCH_KEYS
        assert entry["direction"] == "purchase" and entry["arriving_ids"] == ["Kiosk-Purchase"]
        assert entry["pipeline_profile_id"] == ISSUER_PROFILE
        assert entry["posted_ids"] == ["Purchase-Clearing-Issuer"]
        assert entry["consequence"] == "the purchase does not lower the balance"
    # The refund id was read from the document, so the refund fits.
    assert {n["field"]: n["value"] for n in body["notes"] if n["kind"] == "read_from_document"} == {
        "outgoing_intent_ids.Return": "Refund-Clearing-Issuer"}
    # It blocks neither confirm nor export.
    session.apply(body["preview_id"])
    assert load_config_from_string(session.export()["normalized_yaml"])


def test_criterion_24_the_rest_preview_carries_the_report():
    client = TestClient(app)
    opened = client.post("/session/open", json={"template": "prototype_v3_runtime_example"}).json()
    response = client.post(f"/session/{opened['session_id']}/preview", json={"operations": [ODD_CHANNEL]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid"] is True
    assert [e["instrument"]["product_id"] for e in body["route_mismatches"]] == [
        "prod_prepaid_alpha", "prod_prepaid_beta"]
    assert all(set(entry) == MISMATCH_KEYS for entry in body["route_mismatches"])


def test_criterion_24_a_pair_mismatched_and_repaired_in_one_batch_reports_none():
    session = SessionStore().open(yaml_text=DEFAULT_PATH.read_text(encoding="utf-8"))
    body = session.preview([ODD_CHANNEL, REPAIR])
    assert body["ok"] is True and body["valid"] is True
    assert body["route_mismatches"] == []
    # The same on a world of kits: an issuer and a channel that name different
    # ids, then the issuer's profile gains the posting for the channel's id.
    kit_issuer = without(ISSUER_OP, spend_intent_id="Card-Buy", refund_intent_id="Card-Back")
    kit_channel = without(CHANNEL_OP, outgoing_intent_ids={"Spend": "Shop-Buy", "Return": "Card-Back"})
    pair = [*DIRECT_WORLD[:2], kit_issuer, kit_channel]
    session = SessionStore().open(template="blank_v3")
    left = session.preview(pair)["route_mismatches"]
    assert [(e["arriving_ids"], e["posted_ids"]) for e in left] == [(["Shop-Buy"], ["Card-Buy"])]
    repaired = session.preview([*pair, op(
        "add_posting_rule", pipeline_profile_id=ISSUER_OP["args"]["pipeline_profile_id"],
        trigger_id="Shop-Buy", source_ledger_ref="customer_funds",
        destination_ledger_ref="settlement_funds", value_date_policy="same_day")])
    assert repaired["route_mismatches"] == []


@pytest.mark.parametrize("path, pop_id", [(DEFAULT_PATH, "pop_main"), (FIXTURE_PATH, None)],
                         ids=["default", "fixture"])
def test_criterion_24_an_unrelated_edit_on_a_shipped_world_reports_none(path, pop_id):
    text = path.read_text(encoding="utf-8")
    doc = d.parse_yaml(text)
    assert validate_yaml_string(text).valid
    # Neither shipped world has a mismatch to begin with.
    assert routes.route_mismatches(None, doc) == []
    pop_id = pop_id or doc["world"]["pops"][0]["pop_id"]
    session = SessionStore().open(yaml_text=text)
    for batch in (
            [op("update_pop", pop_id=pop_id, pop_label="Renamed segment")],
            [op("set_scenario", seed=7)],
            [op("update_vendor", vendor_id="vendor_scheme", vendor_label="The scheme")]):
        body = session.preview(batch)
        assert body["ok"] is True and body["route_mismatches"] == [], batch


def test_criterion_24_a_mismatch_already_in_the_draft_is_not_reported_again_by_an_unrelated_edit():
    session = SessionStore().open(yaml_text=DEFAULT_PATH.read_text(encoding="utf-8"))
    session.apply(session.preview([ODD_CHANNEL])["preview_id"])
    body = session.preview([op("update_pop", pop_id="pop_main", pop_label="Renamed segment")])
    assert body["route_mismatches"] == []
    # A batch that touches the route says it again: the instrument's profile
    # changed and the purchase still does not fit.
    body = session.preview([op("add_posting_rule", pipeline_profile_id=ISSUER_PROFILE,
                               trigger_id="Purchase-Presentment", source_ledger_ref="customer_funds",
                               destination_ledger_ref="settlement_funds", value_date_policy="same_day")])
    assert [e["posted_ids"] for e in body["route_mismatches"]] == [
        ["Purchase-Clearing-Issuer", "Purchase-Presentment"]] * 2
    # And the batch that repairs it reports none.
    assert session.preview([REPAIR])["route_mismatches"] == []


# Batches that leave the kiosk's mismatch as it is and change a product of
# its routes, with the instruments whose route is then said again.
TOUCHING = {
    "instrument_label": (
        [op("update_product", product_id="prod_prepaid_alpha", product_label="Alpha card")],
        ["prod_prepaid_alpha"]),
    "instrument_friction": (
        [op("update_product", product_id="prod_prepaid_beta", transaction_friction={"min": 0.0, "max": 0.1})],
        ["prod_prepaid_beta"]),
    "instrument_role": (
        [op("set_role_binding", product_id="prod_prepaid_alpha", role="spare_sink", selector={"local": True})],
        ["prod_prepaid_alpha"]),
    "channel_label": (
        [op("update_product", product_id="p_kiosk", product_label="Kiosk")],
        ["prod_prepaid_alpha", "prod_prepaid_beta"]),
    "channel_needs": (
        [op("update_product", product_id="p_kiosk", served_needs=[])],
        ["prod_prepaid_alpha", "prod_prepaid_beta"]),
    "channel_role": (
        [op("set_role_binding", product_id="p_kiosk", role="spare_sink", selector={"local": True})],
        ["prod_prepaid_alpha", "prod_prepaid_beta"]),
    "channel_profile": (
        [op("add_ledger", pipeline_profile_id="kiosk_profile", ledger_ref="notes", path_pattern="[Notes]")],
        ["prod_prepaid_alpha", "prod_prepaid_beta"]),
    "instrument_profile": (
        [op("add_ledger", pipeline_profile_id=ISSUER_PROFILE, ledger_ref="notes", path_pattern="[Notes]")],
        ["prod_prepaid_alpha", "prod_prepaid_beta"]),
}


@pytest.mark.parametrize("case", sorted(TOUCHING))
def test_criterion_24_a_batch_that_changes_the_channel_or_the_instrument_says_the_mismatch_again(case):
    batch, instruments = TOUCHING[case]
    session = SessionStore().open(yaml_text=DEFAULT_PATH.read_text(encoding="utf-8"))
    first = session.preview([ODD_CHANNEL])
    session.apply(first["preview_id"])
    body = session.preview(batch)
    assert body["ok"] is True
    found = body["route_mismatches"]
    assert [(e["channel"]["product_id"], e["instrument"]["product_id"], e["message"]) for e in found] == [
        ("p_kiosk", instrument, "Spend") for instrument in instruments]
    # The entries are those the first preview gave: only the report is repeated.
    assert all(entry in first["route_mismatches"] for entry in found)


def test_criterion_24_a_change_off_the_mismatched_route_does_not_say_it_again():
    """The kiosk forwards straight to the instrument: the acquirer, the scheme
    and the processor of the shipped card channel are not on its routes."""
    session = SessionStore().open(yaml_text=DEFAULT_PATH.read_text(encoding="utf-8"))
    session.apply(session.preview([ODD_CHANNEL])["preview_id"])
    for batch in (
            [op("update_product", product_id="prod_acquiring", product_label="Acquiring")],
            [op("update_product", product_id="prod_card_acceptance", capture_rate=0.9)],
            [op("set_role_binding", product_id="prod_scheme_access", role="spare_sink", selector={"local": True})],
            [op("add_ledger", pipeline_profile_id="scheme_access_pipeline", ledger_ref="notes", path_pattern="[Notes]")],
            [op("update_vendor", vendor_id="v_kiosk", vendor_label="Kiosks")]):
        body = session.preview(batch)
        assert body["ok"] is True and body["route_mismatches"] == [], batch


@pytest.mark.parametrize("operations", [DIRECT_WORLD, PATH_WORLD], ids=["direct", "four_party"])
def test_criterion_24_a_world_built_only_from_kits_reports_none(operations):
    # One batch per kit, as an author builds it.
    session = SessionStore().open(template="blank_v3")
    for operation in operations:
        body = session.preview([operation])
        assert body["route_mismatches"] == [], operation["op"]
        session.apply(body["preview_id"])
    assert session.state()["valid"] is True
    # And as one batch.
    whole = SessionStore().open(template="blank_v3").preview(list(operations))
    assert whole["valid"] is True and whole["route_mismatches"] == []


def test_criterion_24_kits_with_default_ids_in_either_order_report_none():
    """Default ids only: no intent id is given anywhere. The channel before
    the issuer, and the four-party path before the issuer."""
    plain_issuer = without(ISSUER_OP)
    assert "spend_intent_id" not in plain_issuer["args"]
    for path_op in (CHANNEL_OP, without(PATH_WORLD[3], "instrument_profile_id")):
        session = SessionStore().open(template="blank_v3")
        body = session.preview([*DIRECT_WORLD[:2], path_op, plain_issuer])
        assert body["ok"] is True and body["route_mismatches"] == [], path_op["op"]
        doc = body["document"]["parsed"]
        world = routes.World(doc)
        arriving = {route.message.direction: route.walk.arriving_ids
                    for route in world.routes(money_moving_only=True)}
        assert arriving == {"purchase": ["Purchase"], "refund": ["Refund"]}
