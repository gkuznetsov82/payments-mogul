"""Acceptance tests of handoff 105, the kit rulings (ADR-0012 decisions 32-38).

Spec `97-world-builder-editor.md` criteria 31-38 and the sentences the
2027-01-02 amendment added to criteria 3 and 24. Written from the spec text
by a reader who did not build the work: every expectation below is a
sentence of spec 97, of handoff 105 (its Money section) or of ADR-0012
decisions 32-38, quoted where it is used.

Everything goes through the editor session API (`fastapi` TestClient of
`engine.world_builder.service.app`), the real loader
(`engine.config.loader.load_config_from_string`) and, where a sentence speaks
of what a run does, the real engine (`SimulationEngine`). The tests that run
the engine say so in their docstring.

Worlds: the default world (template `prototype_v3_runtime_example`), the
blank template, and worlds built here with operations and kits. The ids the
tests author are their own.

Two shapes are taken from the coordinator's contract for this handoff, which
fixes how the spec sentences are written on the wire: the `withheld_fixes[]`
list of a preview (criterion 38) and the `where` part of an `x-ref` mark,
matched against the fields of a `helpers.references` entry (criterion 37).
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.config.loader import load_config_from_string
from engine.simulation.engine import SimulationEngine
from engine.world_builder.editor.session import store
from engine.world_builder.service import app

BLANK = "blank_v3"
DEFAULT = "prototype_v3_runtime_example"

PREPAID = "RetailPayment-Card-Prepaid"
CUSTODIAN = "CustodianProduct"
CUSTOMER_FUNDS = "customer_funds"
SETTLEMENT_FUNDS = "settlement_funds"
ROOT_IDS = {"Spend", "Return", "Onboard", "Load", "Withdraw"}
MESSAGE_IDS = {"Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing"}

# ---- the default world, as shipped (read, never authored by a kit)
POP = "pop_main"
SHIPPED_CHANNEL = "prod_card_acceptance"
SHIPPED_ACQUIRER = "prod_acquiring"
SHIPPED_ALPHA = ("vendor_alpha", "prod_prepaid_alpha")
SHIPPED_BETA = ("vendor_beta", "prod_prepaid_beta")
SHIPPED_ISSUER_PROFILE = "prepaid_card_pipeline"
SHIPPED_RAIL = "prod_bank_transfer"
SHIPPED_RAIL_PROFILE = "funding_rail_pipeline"
SHIPPED_RAIL_FEE_SEQUENCE = "funding_rail_fee_sequence"
SHIPPED_BANK = "prod_proto_bank_deposits"
SHIPPED_SCHEME_PROFILE = "scheme_access_pipeline"
SHIPPED_SCHEME_FEE_SEQUENCE = "scheme_fee_sequence"
SHIPPED_SCHEME_CLEARING = "Purchase-Clearing-Scheme"
SHIPPED_PROCESSOR_VENDOR = "vendor_processor"
SHIPPED_ACQUIRER_VENDOR = "vendor_acquirer_row"
SHIPPED_PURCHASE = "Purchase-Clearing-Issuer"
SHIPPED_REFUND = "Refund-Clearing-Issuer"

# ---- ids of this file
GAMMA = ("vendor_gamma", "prod_prepaid_gamma", "gamma_card_pipeline")
SHOP = ("vendor_corner_shops", "prod_corner_acceptance", "corner_acceptance_pipeline")
LANE = ("vendor_lane_acquirer", "prod_lane_acquiring", "lane_acquiring_pipeline")
LANE_IDS = ("Auth-Lane-One", "Auth-Lane-Two")
GROCERY = {"geography": "domestic", "category": "grocery", "presence": "in_person"}

K_BANK = ("v_bank", "p_bank", "bank_profile")
K_RAIL = ("v_rail", "p_rail", "rail_profile")
K_ISSUER = ("v_issuer", "p_card", "issuer_profile")
K_ISSUER_2 = ("v_issuer_two", "p_card_two", "issuer_two_profile")
K_CHANNEL = ("v_shops", "p_accept", "accept_profile")
K_BOOKS = ("v_books", "p_books", "books_profile")
K_POP = "pop_k"
K_OPENING = 100000.0

SURCHARGE = "fee_rail_load_surcharge"
RAIL_LOAD_FEE = "fee_funding_rail_load"
LOAD_DEMAND = "sd_load_pop_to_rail"
LOAD_FUNDING = "Load-Funding"
SPONSORED_FEE = "fee_scheme_sponsored"
SPONSORED_DEMAND = "sd_scheme_sponsored"


# ------------------------------------------------------------------ fixtures


@pytest.fixture(autouse=True)
def drafts_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nothing is written outside pytest's tmp_path."""
    directory = tmp_path / "drafts"
    monkeypatch.setenv("PAYMENTS_MOGUL_WB_DRAFTS_DIR", str(directory))
    return directory


@pytest.fixture(autouse=True)
def close_sessions() -> Iterator[None]:
    known = {session.session_id for session in store.sessions()}
    yield
    for session in store.sessions():
        if session.session_id not in known:
            store.close(session.session_id, on_dirty="discard")


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


# ------------------------------------------------------- session API helpers


def op(name: str, **args: Any) -> dict[str, Any]:
    return {"op": name, "args": args}


def open_session(client: TestClient, template: str) -> str:
    response = client.post("/session/open", json={"template": template})
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["session_id"]
    return state["session_id"]


def get_state(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def current(client: TestClient, session_id: str) -> dict[str, Any]:
    """The parsed document of the session."""
    return get_state(client, session_id)["document"]["parsed"]


def post_preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> httpx.Response:
    return client.post(f"/session/{session_id}/preview", json={"operations": list(operations)})


def preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preview_id"]
    return body


def refusal(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """The refusal of a batch that cannot be applied; the draft is as it was."""
    before = get_state(client, session_id)["document"]["yaml_text"]
    response = post_preview(client, session_id, *operations)
    assert response.status_code != 200, f"the preview was not refused: {response.text[:2000]}"
    body = response.json()
    assert body["ok"] is False and "preview_id" not in body
    assert isinstance(body["refusal"]["reason"], str) and body["refusal"]["reason"]
    assert get_state(client, session_id)["document"]["yaml_text"] == before, "a refused preview changed the draft"
    return body["refusal"]


def confirm(client: TestClient, session_id: str, preview_id: str) -> dict[str, Any]:
    response = client.post(f"/session/{session_id}/apply", json={"preview_id": preview_id})
    assert response.status_code == 200, response.text
    return response.json()


def apply(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """Preview a batch, confirm it, and return the preview."""
    body = preview(client, session_id, *operations)
    confirm(client, session_id, body["preview_id"])
    return body


def export_text(client: TestClient, session_id: str) -> str:
    response = client.post(f"/session/{session_id}/export")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["exported"] is True
    return body["normalized_yaml"]


def catalog(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}/operations")
    assert response.status_code == 200, response.text
    return response.json()


def proposed(body: dict[str, Any]) -> dict[str, Any]:
    """The document a preview proposes, parsed."""
    return body["document"]["parsed"]


def error_codes(body: dict[str, Any]) -> list[str]:
    return [entry["code"] for entry in body["validation"]["errors"]]


# ----------------------------------------------------- reading a document


def products_of(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {product["product_id"]: dict(product, vendor_id=vendor["vendor_id"])
            for vendor in document["world"]["vendor_agents"] for product in vendor["products"]}


def profile_of(document: dict[str, Any], profile_id: str) -> dict[str, Any]:
    matches = [profile for profile in document["pipeline"]["pipeline_profiles"]
               if profile["pipeline_profile_id"] == profile_id]
    assert len(matches) == 1, f"profile {profile_id!r}: {len(matches)} found"
    return matches[0]


def roles_of(product: dict[str, Any]) -> dict[str, Any]:
    return (product.get("pipeline_role_bindings") or {}).get("entity_roles") or {}


def fees_of(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {fee["fee_id"]: fee for sequence in profile.get("fee_sequences") or []
            for fee in sequence.get("fees") or []}


def demands_of(profile: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {demand["settlement_demand_id"]: demand
            for sequence in profile.get("settlement_demand_sequences") or []
            for demand in sequence.get("settlement_demands") or []}


def intents_of(profile: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Incoming intent id -> its destinations."""
    return {intent["intent_id"]: list(intent.get("destinations") or [])
            for intent in profile.get("transaction_intents") or []}


def _contract_ids(document: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for profile in document["pipeline"]["pipeline_profiles"]:
        out |= set(fees_of(profile)) | set(demands_of(profile))
    return out


def _posted_ids(document: dict[str, Any], profile_id: str, side: str) -> set[str]:
    """Spec 97 §Fitting kits to existing routes: "The purchase ids of an issuer
    profile are the triggers of its postings that debit `customer_funds`. Its
    refund ids are the triggers of its postings that credit `customer_funds`.
    The other side of the posting may be any ledger. Roots, channel message
    ids, fees, and settlement demands of any profile are left out." """
    left_out = ROOT_IDS | MESSAGE_IDS | _contract_ids(document)
    return {rule["trigger_id"] for rule in profile_of(document, profile_id).get("posting_rules") or []
            if rule.get(side) == CUSTOMER_FUNDS and rule["trigger_id"] not in left_out}


def purchase_ids(document: dict[str, Any], profile_id: str) -> set[str]:
    return _posted_ids(document, profile_id, "source_ledger_ref")


def refund_ids(document: dict[str, Any], profile_id: str) -> set[str]:
    return _posted_ids(document, profile_id, "destination_ledger_ref")


def _values(node: Any) -> Iterator[Any]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _values(value)
    else:
        yield node


def _lists(node: Any) -> Iterator[list[Any]]:
    if isinstance(node, dict):
        for value in node.values():
            yield from _lists(value)
    elif isinstance(node, list):
        yield node
        for value in node:
            yield from _lists(value)


def names(node: Any, value: str) -> bool:
    """True when the JSON value names `value`: as a key, as a whole scalar, or inside a text."""
    return any(isinstance(leaf, str) and value in leaf for leaf in _values(node))


def lists_exactly(node: Any, candidates: Iterable[Any]) -> bool:
    """True when some list inside the JSON value holds exactly these candidates."""
    wanted = sorted(json.dumps(candidate, sort_keys=True) for candidate in candidates)
    return any(sorted(json.dumps(item, sort_keys=True) for item in found) == wanted for found in _lists(node))


def mismatches_naming(body: dict[str, Any], *values: str) -> list[dict[str, Any]]:
    return [entry for entry in body["route_mismatches"] if all(names(entry, value) for value in values)]


# ------------------------------------------------------ simulation helpers


def engine_for(text: str) -> SimulationEngine:
    """The exported text, loaded by the simulation loader and ready to tick."""
    config, _warnings = load_config_from_string(text)
    engine = SimulationEngine(config)
    engine.state_from_idle()
    return engine


async def _one_tick(engine: SimulationEngine) -> list[dict[str, Any]]:
    queue = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)
    out: list[dict[str, Any]] = []
    while True:
        try:
            out.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return out


def run_ticks(engine: SimulationEngine, ticks: int) -> list[dict[str, Any]]:
    """Run `ticks` ticks; every stream envelope they emitted."""
    async def go() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for _ in range(ticks):
            out.extend(await _one_tick(engine))
        return out
    return asyncio.run(go())


def events_of(events: list[dict[str, Any]], name: str, **where: Any) -> list[dict[str, Any]]:
    out = [envelope["data"] for envelope in events if envelope["event"] == name]
    for key, value in where.items():
        out = [data for data in out if data.get(key) == value]
    return out


def amount(value: dict[str, Any]) -> float:
    return float(value["amount"])


def ledger_row(engine: SimulationEngine, product_id: str, pop_id: str) -> float:
    """The Pop's row of the issuer's `customer_funds` ledger."""
    return engine._pipeline_executor.ledger_store.balance(product_id, CUSTOMER_FUNDS, pop_id)


def customer_postings(events: list[dict[str, Any]], product_id: str, pop_id: str) -> tuple[list[dict], list[dict]]:
    """(postings out of, postings into) the Pop's `customer_funds` row at the product."""
    posted = events_of(events, "posting_entry_event", product_id=product_id, status="posted")
    out = [p for p in posted if p["source_ledger_ref"] == CUSTOMER_FUNDS and pop_id in p["source_ledger_path"]]
    into = [p for p in posted
            if p["destination_ledger_ref"] == CUSTOMER_FUNDS and pop_id in p["destination_ledger_path"]]
    return out, into


def arrivals_at(events: list[dict[str, Any]], instrument_id: str, intent_id: str) -> list[dict[str, Any]]:
    """The executed intents that reached the instrument under `intent_id`, with money."""
    return [e for e in events_of(events, "transaction_intent_event", destination_product_id=instrument_id,
                                 intent_id=intent_id, status="executed")
            if amount(e["amount"]) > 0]


# ------------------------------------------------------------- kit calls


def issuer_kit(ids: tuple[str, str, str] = GAMMA, rail: str = SHIPPED_RAIL, bank: str = SHIPPED_BANK,
               **more: Any) -> dict[str, Any]:
    """`kit_prepaid_issuer`; by default with no intent ids and no `instrument_roles`."""
    vendor_id, product_id, profile_id = ids
    return op("kit_prepaid_issuer", vendor_id=vendor_id, product_id=product_id, pipeline_profile_id=profile_id,
              funding_rail_product={"product_id": rail}, correspondent_product={"product_id": bank},
              customer_funds_cash_opening_amount=0.0, settlement_claim_opening_amount=50000.0,
              fee_claim_opening_amount=1000.0, top_up_backing_cash=True, **more)


def channel_kit(ids: tuple[str, str, str] = SHOP, pattern: str = "single_message",
                destination_role: str = "ctx.instrument", destination_selector: Optional[dict] = None,
                **more: Any) -> dict[str, Any]:
    """`kit_channel`; by default with no outgoing ids."""
    vendor_id, product_id, profile_id = ids
    args: dict[str, Any] = dict(
        vendor_id=vendor_id, product_id=product_id, pipeline_profile_id=profile_id,
        accepted_instrument_classes=[PREPAID], message_pattern=pattern, served_needs=[GROCERY],
        coding_table={"default": {"mcc": "5411", "threeds_rate": 0.0}}, destination_role=destination_role)
    if pattern == "dual_message":
        args["capture_delay_days"] = 1
    if destination_selector is not None:
        args["destination_selector"] = destination_selector
    return op("kit_channel", **args, **more)


def bank_kit(ids: tuple[str, str, str] = K_BANK, **more: Any) -> dict[str, Any]:
    return op("kit_custodian_bank", vendor_id=ids[0], product_id=ids[1], pipeline_profile_id=ids[2],
              cash_opening_amount=0.0, **more)


def rail_kit(ids: tuple[str, str, str] = K_RAIL, **more: Any) -> dict[str, Any]:
    return op("kit_funding_rail", vendor_id=ids[0], product_id=ids[1], pipeline_profile_id=ids[2],
              settlement_opening_amount=0.0, **more)


def path_sink_kit(ids: tuple[str, str, str], forwards: list[tuple[str, str]], destination_role: str = "ctx.instrument",
                  **more: Any) -> dict[str, Any]:
    return op("kit_path_sink", vendor_id=ids[0], product_id=ids[1], pipeline_profile_id=ids[2],
              forwards=[{"intent_id": incoming, "outgoing_intent_id": outgoing} for incoming, outgoing in forwards],
              destination_role=destination_role, **more)


def pop_op(pop_id: str = K_POP) -> dict[str, Any]:
    """1,000 persons, half of them active, spend 10.00 each a tick; no own funds, no income."""
    return op("create_pop", pop_id=pop_id, pop_label="Kit Pop", pop_count=1000, daily_onboard=0.0,
              daily_active=0.5, daily_transact_amount=10.0, refund_to_purchase_ratio=0.1,
              own_funds={"opening_amount": 0.0, "daily_income": 0.0},
              spending_needs=[dict(GROCERY, share=1.0, avg_ticket=20.0)])


def card_link(pop_id: str = K_POP, product_id: str = K_ISSUER[1]) -> dict[str, Any]:
    """Everyone holds the card, with a settled opening balance, and never loads."""
    return op("kit_attach_instrument", pop_id=pop_id, product_id=product_id, load_target_amount=0.0,
              opening_balance=K_OPENING, loads_per_month=0, onboarded_count=1000, top_up_backing_cash=True)


def channel_link(pop_id: str = K_POP, product_id: str = K_CHANNEL[1]) -> dict[str, Any]:
    return op("kit_attach_channel", pop_id=pop_id, product_id=product_id, spend_share=1.0)


def skeleton(client: TestClient, *more: dict[str, Any]) -> str:
    """The blank template with a custodian bank and a funding rail from their
    kits: the parties an issuer kit depends on. No channel. Then `more`, one
    batch each."""
    session_id = open_session(client, BLANK)
    for call in (bank_kit(), rail_kit(), *more):
        apply(client, session_id, call)
    return session_id


def kit_issuer(ids: tuple[str, str, str] = K_ISSUER, **more: Any) -> dict[str, Any]:
    return issuer_kit(ids, rail=K_RAIL[1], bank=K_BANK[1], **more)


def declares_with_no_onward_route(document: dict[str, Any], profile_id: str, intent_id: str) -> bool:
    """Spec 97: "declared as incoming intents with no onward route"."""
    intents = intents_of(profile_of(document, profile_id))
    return intent_id in intents and intents[intent_id] == []


def loads(text: str) -> None:
    """The real loader accepts the text (it raises otherwise)."""
    load_config_from_string(text)


# ======================================================================
# Criterion 31. On a world whose issuer debits `customer_funds` onto a
# ledger other than `settlement_funds`, a route that delivers that posting's
# trigger reports no mismatch, and a new issuer kit with no ids reads that
# trigger.
# ======================================================================

TRANSIT = "purchases_in_transit"
REFUND_TRANSIT = "refunds_in_transit"


def other_ledger_ops(profile_id: str, purchase_id: str, refund_id: str) -> list[dict[str, Any]]:
    """The issuer profile debits `customer_funds` onto a ledger of its own for
    a purchase, and credits it from another ledger of its own for a refund.
    Neither posting touches `settlement_funds`."""
    return [
        op("add_ledger", pipeline_profile_id=profile_id, ledger_ref=TRANSIT,
           path_pattern="[Funds][Card][Purchases-In-Transit]"),
        op("add_ledger", pipeline_profile_id=profile_id, ledger_ref=REFUND_TRANSIT,
           path_pattern="[Funds][Card][Refunds-In-Transit]"),
        op("update_posting_rule", pipeline_profile_id=profile_id, trigger_id=purchase_id,
           destination_ledger_ref=TRANSIT),
        op("update_posting_rule", pipeline_profile_id=profile_id, trigger_id=refund_id,
           source_ledger_ref=REFUND_TRANSIT),
    ]


def assert_posts_off_settlement_funds(document: dict[str, Any], profile_id: str,
                                      purchase_id: str, refund_id: str) -> None:
    rules = {rule["trigger_id"]: rule for rule in profile_of(document, profile_id)["posting_rules"]}
    assert (rules[purchase_id]["source_ledger_ref"], rules[purchase_id]["destination_ledger_ref"]) == \
        (CUSTOMER_FUNDS, TRANSIT)
    assert (rules[refund_id]["source_ledger_ref"], rules[refund_id]["destination_ledger_ref"]) == \
        (REFUND_TRANSIT, CUSTOMER_FUNDS)


def test_c31_a_route_that_delivers_the_trigger_of_a_debit_onto_another_ledger_reports_no_mismatch(
        client: TestClient) -> None:
    """The default world, its issuer profile changed in the batch so that the
    purchase debits `customer_funds` onto a ledger other than
    `settlement_funds` (and the refund credits it from another one). The
    shipped routes still deliver the triggers of those postings, so the batch
    reports no mismatch (decision 32: "The other ledger of that posting may
    be any ledger")."""
    session_id = open_session(client, DEFAULT)
    body = preview(client, session_id, *other_ledger_ops(SHIPPED_ISSUER_PROFILE, SHIPPED_PURCHASE, SHIPPED_REFUND))
    assert_posts_off_settlement_funds(proposed(body), SHIPPED_ISSUER_PROFILE, SHIPPED_PURCHASE, SHIPPED_REFUND)
    assert body["route_mismatches"] == [], body["route_mismatches"]
    assert body["valid"] is True and error_codes(body) == []


def test_c31_the_same_edit_with_a_trigger_no_route_delivers_is_reported(client: TestClient) -> None:
    """The control of the test above: the report does look at this batch.
    When the changed posting takes a trigger the routes do not deliver, the
    purchase no longer lowers the balance and the preview says so for each
    shipped instrument (spec 97 §Mismatch report: "the mismatches the batch
    introduced")."""
    session_id = open_session(client, DEFAULT)
    stray = "Purchase-Nobody-Delivers"
    body = preview(
        client, session_id,
        op("add_ledger", pipeline_profile_id=SHIPPED_ISSUER_PROFILE, ledger_ref=TRANSIT,
           path_pattern="[Funds][Card][Purchases-In-Transit]"),
        op("update_posting_rule", pipeline_profile_id=SHIPPED_ISSUER_PROFILE, trigger_id=SHIPPED_PURCHASE,
           new_trigger_id=stray, destination_ledger_ref=TRANSIT))
    for _vendor, instrument in (SHIPPED_ALPHA, SHIPPED_BETA):
        found = mismatches_naming(body, SHIPPED_CHANNEL, instrument, "Spend-Clearing", SHIPPED_PURCHASE)
        assert found, f"no mismatch for {instrument}: {body['route_mismatches']}"


def test_c31_a_posting_that_credits_customer_funds_on_the_purchase_id_is_still_a_mismatch(
        client: TestClient) -> None:
    """The rule is the row and the direction, not the ledger pair: "A purchase
    lowers a Pop's balance when the issuer profile has a posting that debits
    that Pop's `customer_funds` row". A profile whose only posting on the id
    the purchase arrives under credits `customer_funds` has no purchase id,
    and the purchase is reported ("that issuer profile's ids for the same
    direction")."""
    session_id = open_session(client, DEFAULT)
    body = preview(client, session_id,
                   op("update_posting_rule", pipeline_profile_id=SHIPPED_ISSUER_PROFILE, trigger_id=SHIPPED_PURCHASE,
                      source_ledger_ref=SETTLEMENT_FUNDS, destination_ledger_ref=CUSTOMER_FUNDS))
    assert purchase_ids(proposed(body), SHIPPED_ISSUER_PROFILE) == set()
    for _vendor, instrument in (SHIPPED_ALPHA, SHIPPED_BETA):
        assert mismatches_naming(body, SHIPPED_CHANNEL, instrument, "Spend-Clearing", SHIPPED_PURCHASE), \
            body["route_mismatches"]
    assert not mismatches_naming(body, "Return-Clearing"), "the refund still raises the balance"


def test_c31_a_new_channel_that_delivers_that_trigger_reports_no_mismatch(client: TestClient) -> None:
    """The route is created by the batch: a channel kit with no ids on the
    world whose issuer posts onto the other ledger. It delivers the trigger
    of that posting, and nothing is reported."""
    session_id = open_session(client, DEFAULT)
    apply(client, session_id, *other_ledger_ops(SHIPPED_ISSUER_PROFILE, SHIPPED_PURCHASE, SHIPPED_REFUND))
    body = preview(client, session_id, channel_kit())
    forwards = intents_of(profile_of(proposed(body), SHOP[2]))
    assert [d["outgoing_intent_id"] for d in forwards["Spend"]] == [SHIPPED_PURCHASE]
    assert [d["outgoing_intent_id"] for d in forwards["Return"]] == [SHIPPED_REFUND]
    assert body["route_mismatches"] == [], body["route_mismatches"]


def test_c31_a_new_issuer_kit_with_no_ids_reads_that_trigger_on_the_default_world(client: TestClient) -> None:
    session_id = open_session(client, DEFAULT)
    apply(client, session_id, *other_ledger_ops(SHIPPED_ISSUER_PROFILE, SHIPPED_PURCHASE, SHIPPED_REFUND))
    body = preview(client, session_id, issuer_kit())
    document = proposed(body)
    assert purchase_ids(document, GAMMA[2]) == {SHIPPED_PURCHASE}
    assert refund_ids(document, GAMMA[2]) == {SHIPPED_REFUND}
    assert body["route_mismatches"] == [], body["route_mismatches"]
    assert body["valid"] is True and error_codes(body) == []


def test_c31_a_new_issuer_kit_reads_that_trigger_from_the_other_issuer_profile(client: TestClient) -> None:
    """No channel in the world, so the candidates are "the ids of the issuer
    profiles other instruments bind". The one other issuer posts its purchase
    from `customer_funds` onto a ledger other than `settlement_funds`; that
    trigger is still its purchase id, and the new kit reads it. (Read as a
    posting onto `settlement_funds` only, the profile would have no purchase
    id and the kit would fall back to its own suggestion.)"""
    purchase_id, refund_id = "Till-Purchase", "Till-Refund"
    session_id = skeleton(client, kit_issuer(spend_intent_id=purchase_id, refund_intent_id=refund_id))
    apply(client, session_id, *other_ledger_ops(K_ISSUER[2], purchase_id, refund_id))
    assert_posts_off_settlement_funds(current(client, session_id), K_ISSUER[2], purchase_id, refund_id)

    body = preview(client, session_id, kit_issuer(K_ISSUER_2))
    document = proposed(body)
    assert purchase_ids(document, K_ISSUER_2[2]) == {purchase_id}
    assert refund_ids(document, K_ISSUER_2[2]) == {refund_id}
    # "One distinct candidate is used, and the preview says where it was read."
    for argument, value in (("spend_intent_id", purchase_id), ("refund_intent_id", refund_id)):
        said = [note for note in body["notes"] if names(note, argument) and names(note, value)]
        assert said, f"no note says where {argument} = {value!r} was read: {body['notes']}"


def test_c31_an_id_the_issuer_profile_forwards_as_a_purchase_id_is_a_candidate_too(client: TestClient) -> None:
    """Spec 97 §Fitting kits to existing routes: "An id the profile forwards
    is a purchase id or a refund id when the forwarded id is one." The one
    other issuer posts on the id it forwards the purchase as, so its profile
    has two purchase ids, and with no channel in the world a new issuer kit
    with no ids has two distinct candidates: "Several distinct candidates
    fail the preview with `missing_argument`, naming the argument and listing
    the candidates." With the id given, that id is used."""
    session_id, arrives, booked = forwarding_issuer_world(client)
    assert_no_channel(current(client, session_id))
    refused = refusal(client, session_id, kit_issuer(K_ISSUER_2))
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, "spend_intent_id") or names(refused, "refund_intent_id"), refused
    assert lists_exactly(refused, [arrives[0], booked[0]]) or lists_exactly(refused, [arrives[1], booked[1]]), refused

    body = preview(client, session_id, kit_issuer(K_ISSUER_2, spend_intent_id=arrives[0], refund_intent_id=arrives[1]))
    assert purchase_ids(proposed(body), K_ISSUER_2[2]) == {arrives[0]}
    assert refund_ids(proposed(body), K_ISSUER_2[2]) == {arrives[1]}


# ======================================================================
# Criterion 32. A `dual_message` channel kit forwarded to an existing
# acquirer that no channel uses, whose profile declares two unused incoming
# ids, fails the preview with `missing_argument` and lists those ids. With
# one of them given, the preview uses it.
# ======================================================================


def _default_world_with_unused_acquirer(client: TestClient) -> str:
    session_id = open_session(client, DEFAULT)
    apply(client, session_id, path_sink_kit(
        LANE, [(LANE_IDS[0], "Purchase-Authorization-Issuer"), (LANE_IDS[1], "Refund-Authorization-Issuer")]))
    return session_id


def _kit_world_with_unused_acquirer(client: TestClient) -> str:
    session_id = skeleton(client, kit_issuer())
    apply(client, session_id, path_sink_kit(
        LANE, [(LANE_IDS[0], "Card-Authorization"), (LANE_IDS[1], "Card-Refund-Authorization")]))
    return session_id


UNUSED_ACQUIRER_WORLDS = {
    "default_world": _default_world_with_unused_acquirer,
    "world_built_from_kits": _kit_world_with_unused_acquirer,
}


def channel_to_lane(**more: Any) -> dict[str, Any]:
    return channel_kit(SHOP, "dual_message", destination_role="lane_acquirer",
                       destination_selector={"product_id": LANE[1]}, **more)


def forwarded_as(document: dict[str, Any], profile_id: str, message: str) -> list[tuple[str, str]]:
    return [(d["destination_role"], d["outgoing_intent_id"])
            for d in intents_of(profile_of(document, profile_id))[message]]


@pytest.mark.parametrize("world", sorted(UNUSED_ACQUIRER_WORLDS))
def test_c32_two_unused_incoming_ids_fail_the_preview_and_are_listed(client: TestClient, world: str) -> None:
    session_id = UNUSED_ACQUIRER_WORLDS[world](client)
    document = current(client, session_id)
    # What the criterion rests on: the acquirer declares exactly these two
    # incoming ids, and no channel forwards anything to it.
    assert set(intents_of(profile_of(document, LANE[2]))) == set(LANE_IDS)
    assert not any(selector.get("product_id") == LANE[1]
                   for product in products_of(document).values() if product["product_class"] == "SinkChannelProduct"
                   for selector in roles_of(product).values())

    refused = refusal(client, session_id, channel_to_lane())
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, "Spend-Authorization") or names(refused, "Return-Authorization"), \
        f"the refusal does not name the authorization argument: {refused}"
    assert lists_exactly(refused, LANE_IDS), f"the refusal does not list {LANE_IDS}: {refused}"


@pytest.mark.parametrize("world", sorted(UNUSED_ACQUIRER_WORLDS))
def test_c32_with_one_of_them_given_the_preview_uses_it(client: TestClient, world: str) -> None:
    session_id = UNUSED_ACQUIRER_WORLDS[world](client)
    given = LANE_IDS[0]
    response = post_preview(client, session_id, channel_to_lane(outgoing_intent_ids={"Spend-Authorization": given}))
    assert response.status_code == 200, f"with one of the two ids given the preview still fails: {response.text[:1500]}"
    document = proposed(response.json())
    assert forwarded_as(document, SHOP[2], "Spend-Authorization") == [("lane_acquirer", given)]
    # The other authorization is never the kit's own suggestion here: "The
    # kit's own suggestion is used only when the destination declares no
    # incoming id."
    (_role, other), = forwarded_as(document, SHOP[2], "Return-Authorization")
    assert other in LANE_IDS, other
    # The acquirer's profile is as it was: nothing was declared on it.
    assert set(intents_of(profile_of(document, LANE[2]))) == set(LANE_IDS)


@pytest.mark.parametrize("world", sorted(UNUSED_ACQUIRER_WORLDS))
def test_c32_with_both_given_each_message_uses_the_id_given_for_it(client: TestClient, world: str) -> None:
    """Spec 97: "An id the author gives is always used." """
    session_id = UNUSED_ACQUIRER_WORLDS[world](client)
    body = preview(client, session_id, channel_to_lane(
        outgoing_intent_ids={"Spend-Authorization": LANE_IDS[1], "Return-Authorization": LANE_IDS[0]}))
    document = proposed(body)
    assert forwarded_as(document, SHOP[2], "Spend-Authorization") == [("lane_acquirer", LANE_IDS[1])]
    assert forwarded_as(document, SHOP[2], "Return-Authorization") == [("lane_acquirer", LANE_IDS[0])]


def test_c32_no_free_id_while_the_destination_declares_incoming_ids_fails_and_lists_them(client: TestClient) -> None:
    """Decision 33: "Several, or none while the destination declares incoming
    ids, fail the preview with `missing_argument` and list those ids." The
    unused acquirer declares two incoming ids, both of them money-moving
    lanes that end at the instrument under the ids the issuer posts on.
    Whether they count as several candidates or as none left for an
    authorization, the kit does not fall back to its own suggestion: the
    preview fails and lists the destination's incoming ids."""
    lanes = ("Lane-Purchase", "Lane-Refund")
    session_id = open_session(client, DEFAULT)
    apply(client, session_id, path_sink_kit(LANE, [(lanes[0], SHIPPED_PURCHASE), (lanes[1], SHIPPED_REFUND)]))
    for given in ({}, {"outgoing_intent_ids": {"Spend-Clearing": lanes[0], "Return-Clearing": lanes[1]}}):
        refused = refusal(client, session_id, channel_to_lane(**given))
        assert refused["reason"] == "missing_argument", refused
        assert names(refused, "Spend-Authorization") or names(refused, "Return-Authorization"), refused
        assert lists_exactly(refused, lanes), f"the destination's incoming ids are not listed: {refused}"


def test_c32_the_kits_own_suggestion_is_used_only_where_the_destination_declares_no_incoming_id(
        client: TestClient) -> None:
    """Decision 33: "The kit's own suggestion is used only when the
    destination declares no incoming id, and the kit then declares that id on
    the destination." The destination here is a sink whose profile declares
    nothing."""
    bare = ("v_bare", "p_bare", "bare_profile")
    session_id = skeleton(client, kit_issuer())
    apply(client, session_id,
          op("create_profile", pipeline_profile_id=bare[2]),
          op("create_vendor", vendor_id=bare[0], vendor_label="Bare acquirer",
             product=dict(product_id=bare[1], product_label="Bare acquiring", product_class="SinkProduct",
                          pipeline_profile_id=bare[2])))
    assert intents_of(profile_of(current(client, session_id), bare[2])) == {}

    body = preview(client, session_id, channel_kit(SHOP, "dual_message", destination_role="bare_acquirer",
                                                   destination_selector={"product_id": bare[1]}))
    document = proposed(body)
    declared = intents_of(profile_of(document, bare[2]))
    for message in ("Spend-Authorization", "Return-Authorization"):
        (_role, outgoing), = forwarded_as(document, SHOP[2], message)
        assert outgoing in declared, f"{message} is forwarded as {outgoing!r}, which the destination does not declare"
        # "... and the preview says so."
        assert [note for note in body["notes"] if names(note, message) and names(note, outgoing)], body["notes"]


# ======================================================================
# Criterion 33. On a world whose rail has a load fee under an id other than
# `fee_funding_rail_load`, banking the first Pop names that fee and offers
# to add `Load-Funding`. Leaving the offer unaccepted leaves the fee's
# triggers unchanged. Accepting it adds the trigger. `sd_load_pop_to_rail`
# and `fee_funding_rail_load` still receive the trigger as before.
#
# Handoff 105 §Money: "When the author accepts the offered `Load-Funding`
# trigger on a rail fee, the fee's profile, holder, opening amount, and
# payment source stay as that fee already authors them. Runtime then accrues
# the fee when a banked `Load` arrives as `Load-Funding`, as well as when an
# unbanked `Load` arrives as `Load`. A fee the author leaves unchanged keeps
# its current triggers and does not accrue on `Load-Funding`."
# ======================================================================


def unbanked_world_with_a_second_load_fee(client: TestClient) -> str:
    """The default world with its one Pop unbanked (so banking it again banks
    the first Pop), the rail's `sd_load_pop_to_rail` and
    `fee_funding_rail_load` triggered by `Load` alone, and a second fee on
    the rail, under another id, triggered by `Load`. The loader accepts it."""
    session_id = open_session(client, DEFAULT)
    apply(client, session_id,
          op("unbind_pop_custodian", pop_id=POP),
          op("set_demand_parties", pipeline_profile_id=SHIPPED_RAIL_PROFILE, settlement_demand_id=LOAD_DEMAND,
             debtor_role="ctx.pop"))
    apply(client, session_id,
          op("update_settlement_demand", pipeline_profile_id=SHIPPED_RAIL_PROFILE, settlement_demand_id=LOAD_DEMAND,
             trigger_ids=["Load"]),
          op("update_fee", pipeline_profile_id=SHIPPED_RAIL_PROFILE, fee_id=RAIL_LOAD_FEE, trigger_ids=["Load"]))
    body = apply(client, session_id,
                 op("add_fee", pipeline_profile_id=SHIPPED_RAIL_PROFILE, sequence_id=SHIPPED_RAIL_FEE_SEQUENCE,
                    fee_id=SURCHARGE, trigger_ids=["Load"], beneficiary_role="self_agent",
                    beneficiary_product_role="self_product", payer_role="ctx.instrument",
                    settlement_value_date_policy="same_day", count_cost={"amount": 0.05, "currency": "USD"}))
    assert body["valid"] is True and error_codes(body) == [], error_codes(body)
    document = current(client, session_id)
    assert not any((pop.get("own_funds") or {}).get("custodian_product") for pop in document["world"]["pops"])
    rail = profile_of(document, SHIPPED_RAIL_PROFILE)
    assert fees_of(rail)[SURCHARGE]["trigger_ids"] == ["Load"]
    assert fees_of(rail)[RAIL_LOAD_FEE]["trigger_ids"] == ["Load"]
    assert demands_of(rail)[LOAD_DEMAND]["trigger_ids"] == ["Load"]
    return session_id


def bank_with_the_kit() -> list[dict[str, Any]]:
    return [op("kit_bank_pop", pop_id=POP, custodian_product={"product_id": SHIPPED_BANK}, cash_share=0.2,
               top_up_backing_cash=True)]


def bank_with_primitives(document: dict[str, Any]) -> list[dict[str, Any]]:
    """`bind_pop_custodian` with the opening row spec 97 asks for in the same
    batch: `(1 - cash_share) x opening_amount x pop_count`."""
    pop = next(p for p in document["world"]["pops"] if p["pop_id"] == POP)
    opening = pop["own_funds"]["opening_amount"]
    per_person = float(opening["amount"] if isinstance(opening, dict) else opening)
    return [op("bind_pop_custodian", pop_id=POP, custodian_product={"product_id": SHIPPED_BANK}, cash_share=0.2),
            op("set_deposit_opening", product_id=SHIPPED_BANK, holder_id=POP, claim_ref="own_funds",
               opening_amount=round(0.8 * per_person * pop["pop_count"], 2))]


def load_funding_offers(body: dict[str, Any], fee_id: str) -> list[dict[str, Any]]:
    """The entries of the preview that name the fee and offer an `update_fee`
    that adds `Load-Funding` to its triggers."""
    out = []
    for entry in body["companion_fixes"]:
        adds = [o for o in entry["operations"]
                if o["op"] == "update_fee" and o["args"].get("fee_id") == fee_id
                and LOAD_FUNDING in (o["args"].get("trigger_ids") or [])]
        if adds and names({k: v for k, v in entry.items() if k != "operations"}, fee_id):
            out.append(entry)
    return out


def debtor_fix(body: dict[str, Any]) -> dict[str, Any]:
    """The offered fix for `E_POP_SETTLEMENT_INVALID` (spec 97 §Companion fixes, second row)."""
    found = [entry for entry in body["companion_fixes"] if entry.get("code") == "E_POP_SETTLEMENT_INVALID"]
    assert len(found) == 1, body["companion_fixes"]
    return found[0]


def rail_triggers(document: dict[str, Any]) -> dict[str, list[str]]:
    rail = profile_of(document, SHIPPED_RAIL_PROFILE)
    return {SURCHARGE: fees_of(rail)[SURCHARGE]["trigger_ids"],
            RAIL_LOAD_FEE: fees_of(rail)[RAIL_LOAD_FEE]["trigger_ids"],
            LOAD_DEMAND: demands_of(rail)[LOAD_DEMAND]["trigger_ids"]}


def test_c33_banking_the_first_pop_with_the_kit_names_the_fee_and_offers_load_funding(client: TestClient) -> None:
    session_id = unbanked_world_with_a_second_load_fee(client)
    body = preview(client, session_id, *bank_with_the_kit())
    offers = load_funding_offers(body, SURCHARGE)
    assert len(offers) == 1, f"the preview does not name {SURCHARGE} with an offer to add Load-Funding: " \
                             f"{body['companion_fixes']}"
    (offered,) = [o for o in offers[0]["operations"] if o["op"] == "update_fee"]
    assert offered["args"]["pipeline_profile_id"] == SHIPPED_RAIL_PROFILE
    assert offered["args"]["trigger_ids"] == ["Load", LOAD_FUNDING]
    # The kit's own switch leaves nothing for the loader to refuse.
    assert body["valid"] is True and error_codes(body) == [], error_codes(body)


def test_c33_leaving_the_offer_unaccepted_leaves_the_fee_triggers_unchanged(client: TestClient) -> None:
    """"Do not add that trigger unless the author accepts" (handoff 105,
    delivery 4): not in the preview, and not after the batch is confirmed."""
    session_id = unbanked_world_with_a_second_load_fee(client)
    body = preview(client, session_id, *bank_with_the_kit())
    assert load_funding_offers(body, SURCHARGE)
    assert rail_triggers(proposed(body))[SURCHARGE] == ["Load"]
    confirm(client, session_id, body["preview_id"])
    assert rail_triggers(current(client, session_id))[SURCHARGE] == ["Load"]
    assert get_state(client, session_id)["valid"] is True


def test_c33_accepting_the_offer_adds_the_trigger_and_changes_nothing_else(client: TestClient) -> None:
    """The author accepts "by adding its operations to the same batch and
    previewing again". The fee gains the trigger; the rest of the document is
    what the unaccepted batch leaves ("A fee trigger offered under decision
    34 changes no opening amount and no payment source")."""
    session_id = unbanked_world_with_a_second_load_fee(client)
    first = preview(client, session_id, *bank_with_the_kit())
    (offer,) = load_funding_offers(first, SURCHARGE)

    accepted = preview(client, session_id, *bank_with_the_kit(), *offer["operations"])
    assert rail_triggers(proposed(accepted))[SURCHARGE] == ["Load", LOAD_FUNDING]
    assert accepted["valid"] is True and error_codes(accepted) == []
    # Nothing is offered for a fee that has the trigger.
    assert load_funding_offers(accepted, SURCHARGE) == []

    left = copy.deepcopy(proposed(first))
    fees_of(profile_of(left, SHIPPED_RAIL_PROFILE))[SURCHARGE]["trigger_ids"] = ["Load", LOAD_FUNDING]
    assert proposed(accepted) == left, "accepting the offer changed more than the fee's triggers"


def test_c33_the_load_demand_and_the_rail_load_fee_still_receive_the_trigger_from_the_kit(
        client: TestClient) -> None:
    """Decision 34: "`kit_bank_pop` and the offered debtor fix still add
    `Load-Funding` to `sd_load_pop_to_rail` and to `fee_funding_rail_load`."
    Whether or not the offer for the other fee is accepted."""
    session_id = unbanked_world_with_a_second_load_fee(client)
    first = preview(client, session_id, *bank_with_the_kit())
    (offer,) = load_funding_offers(first, SURCHARGE)
    accepted = preview(client, session_id, *bank_with_the_kit(), *offer["operations"])
    for body in (first, accepted):
        triggers = rail_triggers(proposed(body))
        assert triggers[LOAD_DEMAND] == ["Load", LOAD_FUNDING]
        assert triggers[RAIL_LOAD_FEE] == ["Load", LOAD_FUNDING]
        assert demands_of(profile_of(proposed(body), SHIPPED_RAIL_PROFILE))[LOAD_DEMAND]["debtor_role"] == "load_payer"


def test_c33_banking_with_bind_pop_custodian_names_the_fee_beside_the_debtor_fix(client: TestClient) -> None:
    """Spec 97 §Companion fixes, second row: the debtor fix, and "The preview
    also names every other fee on that rail whose triggers include `Load` and
    omit `Load-Funding`, and offers `update_fee` to add `Load-Funding`. That
    fee changes only if the author accepts." """
    session_id = unbanked_world_with_a_second_load_fee(client)
    bank = bank_with_primitives(current(client, session_id))
    body = preview(client, session_id, *bank)
    assert "E_POP_SETTLEMENT_INVALID" in error_codes(body)
    fix = debtor_fix(body)
    offers = load_funding_offers(body, SURCHARGE)
    assert len(offers) == 1, body["companion_fixes"]
    assert rail_triggers(proposed(body))[SURCHARGE] == ["Load"]

    # The debtor fix alone: valid, the demand and the rail load fee receive
    # the trigger as before, and the other fee is as the author wrote it.
    fixed = preview(client, session_id, *bank, *fix["operations"])
    assert fixed["valid"] is True and error_codes(fixed) == [], error_codes(fixed)
    triggers = rail_triggers(proposed(fixed))
    assert triggers[LOAD_DEMAND] == ["Load", LOAD_FUNDING]
    assert triggers[RAIL_LOAD_FEE] == ["Load", LOAD_FUNDING]
    assert triggers[SURCHARGE] == ["Load"]
    assert len(load_funding_offers(fixed, SURCHARGE)) == 1, "the offer is gone though the fee is unchanged"

    # The debtor fix and the offer: the other fee gains the trigger too.
    both = preview(client, session_id, *bank, *fix["operations"], *offers[0]["operations"])
    assert both["valid"] is True and error_codes(both) == []
    assert rail_triggers(proposed(both)) == {SURCHARGE: ["Load", LOAD_FUNDING],
                                             RAIL_LOAD_FEE: ["Load", LOAD_FUNDING],
                                             LOAD_DEMAND: ["Load", LOAD_FUNDING]}


def test_c33_banking_with_set_own_funds_names_the_fee_too(client: TestClient) -> None:
    """The condition is the document the batch leaves ("at least one Pop binds
    a custodian"), whichever operation bound the custodian."""
    session_id = unbanked_world_with_a_second_load_fee(client)
    bind, opening = bank_with_primitives(current(client, session_id))
    body = preview(client, session_id, op("set_own_funds", **bind["args"]), opening)
    assert "E_POP_SETTLEMENT_INVALID" in error_codes(body), body["validation"]["errors"]
    debtor_fix(body)
    assert len(load_funding_offers(body, SURCHARGE)) == 1, body["companion_fixes"]
    assert rail_triggers(proposed(body))[SURCHARGE] == ["Load"]


def test_c33_every_other_load_fee_of_the_rail_is_named_and_no_other_fee(client: TestClient) -> None:
    """"Any other fee on that rail whose triggers include `Load` and omit
    `Load-Funding` is named in the preview." Two such fees are named, one
    offer each; a fee that already triggers on `Load-Funding`, and a fee that
    does not trigger on `Load`, are not. Accepting one offer leaves the other
    fee as written."""
    levy, both = "fee_rail_load_levy", "fee_rail_load_any"
    session_id = unbanked_world_with_a_second_load_fee(client)
    rail = profile_of(current(client, session_id), SHIPPED_RAIL_PROFILE)
    not_on_load = [fee_id for fee_id, fee in fees_of(rail).items() if "Load" not in fee["trigger_ids"]]
    assert not_on_load, "the shipped rail has no fee off Load any more"

    def fee(fee_id: str, triggers: list[str]) -> dict[str, Any]:
        return op("add_fee", pipeline_profile_id=SHIPPED_RAIL_PROFILE, sequence_id=SHIPPED_RAIL_FEE_SEQUENCE,
                  fee_id=fee_id, trigger_ids=triggers, beneficiary_role="self_agent",
                  beneficiary_product_role="self_product", payer_role="ctx.instrument",
                  settlement_value_date_policy="same_day", amount_percentage=0.001)
    added = apply(client, session_id, fee(levy, ["Load"]), fee(both, ["Load", LOAD_FUNDING]))
    assert added["valid"] is True, added["validation"]["errors"]

    body = preview(client, session_id, *bank_with_the_kit())
    assert len(load_funding_offers(body, SURCHARGE)) == 1 and len(load_funding_offers(body, levy)) == 1
    assert load_funding_offers(body, SURCHARGE)[0] is not load_funding_offers(body, levy)[0], \
        "one entry for two fees: the author cannot accept one and leave the other"
    for fee_id in (both, *not_on_load):
        assert load_funding_offers(body, fee_id) == [], f"{fee_id} is offered Load-Funding"

    accepted = preview(client, session_id, *bank_with_the_kit(), *load_funding_offers(body, levy)[0]["operations"])
    fees = fees_of(profile_of(proposed(accepted), SHIPPED_RAIL_PROFILE))
    assert fees[levy]["trigger_ids"] == ["Load", LOAD_FUNDING]
    assert fees[SURCHARGE]["trigger_ids"] == ["Load"]
    assert len(load_funding_offers(accepted, SURCHARGE)) == 1 and load_funding_offers(accepted, levy) == []


def test_c33_on_a_world_built_from_kits_banking_the_first_pop_names_the_other_load_fee(client: TestClient) -> None:
    """The same rule on a world with none of the shipped ids: a rail from
    `kit_funding_rail` with its own load fee, a second load fee under another
    id, and one unbanked Pop, banked with `kit_bank_pop`."""
    price = {"count_cost": {"amount": 0.1, "currency": "USD"}, "payer_role": "ctx.instrument"}
    session_id = open_session(client, BLANK)
    apply(client, session_id, bank_kit())
    apply(client, session_id, rail_kit(load_fee=price))
    apply(client, session_id, kit_issuer())
    apply(client, session_id, op("create_pop", pop_id=K_POP, pop_label="Kit Pop", pop_count=1000, daily_onboard=0.1,
                                 daily_active=0.5, daily_transact_amount=10.0, refund_to_purchase_ratio=0.0,
                                 own_funds={"opening_amount": 50.0, "daily_income": 5.0},
                                 spending_needs=[dict(GROCERY, share=1.0, avg_ticket=20.0)]))
    rail = profile_of(current(client, session_id), K_RAIL[2])
    assert RAIL_LOAD_FEE in fees_of(rail), f"the rail kit wrote no {RAIL_LOAD_FEE}: {sorted(fees_of(rail))}"
    (sequence_id,) = [s["sequence_id"] for s in rail["fee_sequences"]
                      if any(f["fee_id"] == RAIL_LOAD_FEE for f in s["fees"])]
    apply(client, session_id,
          op("add_fee", pipeline_profile_id=K_RAIL[2], sequence_id=sequence_id, fee_id=SURCHARGE,
             trigger_ids=["Load"], beneficiary_role="self_agent", beneficiary_product_role="self_product",
             payer_role="ctx.instrument", settlement_value_date_policy="same_day",
             count_cost={"amount": 0.05, "currency": "USD"}))
    assert get_state(client, session_id)["valid"] is True, get_state(client, session_id)["validation"]["errors"]

    bank = op("kit_bank_pop", pop_id=K_POP, custodian_product={"product_id": K_BANK[1]}, cash_share=0.5,
              top_up_backing_cash=True)
    body = preview(client, session_id, bank)
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    (offer,) = load_funding_offers(body, SURCHARGE)
    (offered_op,) = [o for o in offer["operations"] if o["op"] == "update_fee"]
    assert offered_op["args"]["pipeline_profile_id"] == K_RAIL[2]
    rail = profile_of(proposed(body), K_RAIL[2])
    assert fees_of(rail)[SURCHARGE]["trigger_ids"] == ["Load"]
    assert LOAD_FUNDING in fees_of(rail)[RAIL_LOAD_FEE]["trigger_ids"]
    assert LOAD_FUNDING in demands_of(rail)[LOAD_DEMAND]["trigger_ids"]
    assert demands_of(rail)[LOAD_DEMAND]["debtor_role"] == "load_payer"

    accepted = preview(client, session_id, bank, *offer["operations"])
    assert accepted["valid"] is True and error_codes(accepted) == []
    assert fees_of(profile_of(proposed(accepted), K_RAIL[2]))[SURCHARGE]["trigger_ids"] == ["Load", LOAD_FUNDING]


def _fee_accruals(events: list[dict[str, Any]], fee_id: str) -> list[dict[str, Any]]:
    return [e for e in events_of(events, "fee_accrual_event", fee_id=fee_id) if amount(e["fee_amount"]) > 0]


def test_c33_run_the_fee_accrues_on_load_funding_only_after_the_offer_is_accepted(client: TestClient) -> None:
    """Runs the engine (three exports, five ticks each). Handoff 105 §Money:
    the fee accrues when an unbanked `Load` arrives as `Load`; left
    unchanged it "does not accrue on `Load-Funding`"; accepted, "Runtime then
    accrues the fee when a banked `Load` arrives as `Load-Funding`". The
    rail's own load fee shows in each run that loads did arrive."""
    ticks = 5

    # Unbanked: a Load arrives as Load, and both fees accrue on it.
    session_id = unbanked_world_with_a_second_load_fee(client)
    events = run_ticks(engine_for(export_text(client, session_id)), ticks)
    assert _fee_accruals(events, RAIL_LOAD_FEE), "no load reached the rail in the unbanked run"
    unbanked = _fee_accruals(events, SURCHARGE)
    assert unbanked and {e["trigger_id"] for e in unbanked} == {"Load"}
    parties = {(e["payer_product_id"], e["beneficiary_product_id"]) for e in unbanked}

    # Banked, the offer left unaccepted: loads arrive as Load-Funding, the
    # rail's own fee accrues on them, and the other fee does not accrue.
    first = apply(client, session_id, *bank_with_the_kit())
    (offer,) = load_funding_offers(first, SURCHARGE)
    events = run_ticks(engine_for(export_text(client, session_id)), ticks)
    own = _fee_accruals(events, RAIL_LOAD_FEE)
    assert own and {e["trigger_id"] for e in own} == {LOAD_FUNDING}, "no banked load reached the rail"
    assert _fee_accruals(events, SURCHARGE) == [], "a fee the author left unchanged accrued on a banked load"

    # Banked, the offer accepted: the fee accrues when the banked Load
    # arrives as Load-Funding, once for each accrual of the rail's own fee.
    apply(client, session_id, *offer["operations"])
    events = run_ticks(engine_for(export_text(client, session_id)), ticks)
    own = _fee_accruals(events, RAIL_LOAD_FEE)
    accepted = _fee_accruals(events, SURCHARGE)
    assert accepted and {e["trigger_id"] for e in accepted} == {LOAD_FUNDING}
    assert len(accepted) == len(own)
    # "The fee's profile, holder, opening amount, and payment source stay as
    # that fee already authors them": the same products owe it and the same
    # product is owed as on an unbanked load, under the rail's profile.
    assert {(e["payer_product_id"], e["beneficiary_product_id"]) for e in accepted} == parties
    assert {e["beneficiary_product_id"] for e in accepted} == {SHIPPED_RAIL}
    assert {e["pipeline_profile_id"] for e in accepted} == {SHIPPED_RAIL_PROFILE}


def test_c33_run_with_a_banked_and_an_unbanked_pop_the_accepted_fee_accrues_on_both_loads(
        client: TestClient) -> None:
    """Runs the engine (two exports, five ticks each). One Pop is banked, its
    copy is not. Handoff 105 §Money: "Runtime then accrues the fee when a
    banked `Load` arrives as `Load-Funding`, as well as when an unbanked
    `Load` arrives as `Load`." Left unaccepted, the fee accrues on the
    unbanked Pop's loads only."""
    session_id = unbanked_world_with_a_second_load_fee(client)
    apply(client, session_id, op("clone_pop", pop_id=POP, new_pop_id="pop_cash_only"))
    first = apply(client, session_id, *bank_with_the_kit())
    assert first["valid"] is True and error_codes(first) == [], first["validation"]["errors"]
    (offer,) = load_funding_offers(first, SURCHARGE)

    events = run_ticks(engine_for(export_text(client, session_id)), 5)
    assert {e["trigger_id"] for e in _fee_accruals(events, RAIL_LOAD_FEE)} == {"Load", LOAD_FUNDING}, \
        "the run does not have both a banked and an unbanked load"
    assert {e["trigger_id"] for e in _fee_accruals(events, SURCHARGE)} == {"Load"}

    apply(client, session_id, *offer["operations"])
    events = run_ticks(engine_for(export_text(client, session_id)), 5)
    own, accepted = _fee_accruals(events, RAIL_LOAD_FEE), _fee_accruals(events, SURCHARGE)
    assert {e["trigger_id"] for e in accepted} == {"Load", LOAD_FUNDING}
    assert sorted(e["trigger_id"] for e in accepted) == sorted(e["trigger_id"] for e in own)


# ======================================================================
# Criterion 34. When a route's fee reads a role through
# `ctx.instrument.<role>`, `kit_prepaid_issuer` binds that role by the same
# copy-or-ask rule as a routing role. The preview of a kit that omitted a
# role it cannot copy fails with `missing_argument`.
# ======================================================================

SPONSOR = "sponsor_product"
ALPHA_SELECTOR = {"product_id": SHIPPED_ALPHA[1]}
BETA_SELECTOR = {"product_id": SHIPPED_BETA[1]}


def sponsored_fee(role: str) -> dict[str, Any]:
    """A fee of the shipped scheme, which is on the shipped route, paid by
    the role the instrument binds under `role`."""
    return op("add_fee", pipeline_profile_id=SHIPPED_SCHEME_PROFILE, sequence_id=SHIPPED_SCHEME_FEE_SEQUENCE,
              fee_id=SPONSORED_FEE, trigger_ids=[SHIPPED_SCHEME_CLEARING], beneficiary_role="self_agent",
              beneficiary_product_role="self_product", payer_role=f"ctx.instrument.{role}",
              settlement_value_date_policy="same_day", count_cost={"amount": 0.01, "currency": "USD"})


def world_with_a_role_read_by_a_contract(client: TestClient, contract: dict[str, Any], role: str,
                                         alpha: Optional[dict], beta: Optional[dict]) -> str:
    session_id = open_session(client, DEFAULT)
    ops = [contract]
    if alpha is not None:
        ops.append(op("set_role_binding", product_id=SHIPPED_ALPHA[1], role=role, selector=alpha))
    if beta is not None:
        ops.append(op("set_role_binding", product_id=SHIPPED_BETA[1], role=role, selector=beta))
    apply(client, session_id, *ops)
    return session_id


def routing_roles_bound_by_the_shipped_instruments(document: dict[str, Any]) -> dict[str, Any]:
    """The roles the shipped routes forward through `ctx.instrument.<role>`,
    with the selector the shipped instruments bind (criterion 21)."""
    read = {d["destination_role"].split(".", 2)[2]
            for profile in document["pipeline"]["pipeline_profiles"]
            for destinations in intents_of(profile).values() for d in destinations
            if d["destination_role"].startswith("ctx.instrument.")}
    alpha = roles_of(products_of(document)[SHIPPED_ALPHA[1]])
    return {role: alpha[role] for role in read if role != "funding_rail_product"}


def test_c34_a_role_a_route_fee_reads_is_copied_when_the_instruments_bind_one_selector(client: TestClient) -> None:
    session_id = world_with_a_role_read_by_a_contract(client, sponsored_fee(SPONSOR), SPONSOR,
                                                      ALPHA_SELECTOR, ALPHA_SELECTOR)
    assert get_state(client, session_id)["valid"] is True
    routing = routing_roles_bound_by_the_shipped_instruments(current(client, session_id))
    assert routing and SPONSOR not in routing, "the role is read by the fee only, not by a destination"

    body = preview(client, session_id, issuer_kit())
    bound = roles_of(products_of(proposed(body))[GAMMA[1]])
    assert bound.get(SPONSOR) == ALPHA_SELECTOR, bound
    # The same rule as the routing roles, which are still copied.
    for role, selector in routing.items():
        assert bound.get(role) == selector, (role, bound)
    # "... and the preview says so."
    assert [note for note in body["notes"] if names(note, SPONSOR)], body["notes"]
    assert body["valid"] is True and error_codes(body) == [], error_codes(body)


def test_c34_a_role_a_route_fee_reads_is_asked_for_when_the_instruments_bind_two_selectors(
        client: TestClient) -> None:
    session_id = world_with_a_role_read_by_a_contract(client, sponsored_fee(SPONSOR), SPONSOR,
                                                      ALPHA_SELECTOR, BETA_SELECTOR)
    refused = refusal(client, session_id, issuer_kit())
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, SPONSOR), f"the refusal does not name the role: {refused}"
    assert lists_exactly(refused, [ALPHA_SELECTOR, BETA_SELECTOR]), f"the candidates are not listed: {refused}"


def test_c34_a_role_the_kit_cannot_copy_fails_the_preview_with_missing_argument(client: TestClient) -> None:
    """No instrument binds the role: there is nothing to copy. (That draft
    has a hard error of its own; a draft may be invalid, and the kit still
    finds the role in the document.)"""
    session_id = world_with_a_role_read_by_a_contract(client, sponsored_fee(SPONSOR), SPONSOR, None, None)
    refused = refusal(client, session_id, issuer_kit())
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, SPONSOR), f"the refusal does not name the role: {refused}"


@pytest.mark.parametrize("bindings", ["two_selectors", "no_selector"])
def test_c34_the_authors_selector_for_that_role_is_used(client: TestClient, bindings: str) -> None:
    alpha, beta = (ALPHA_SELECTOR, BETA_SELECTOR) if bindings == "two_selectors" else (None, None)
    session_id = world_with_a_role_read_by_a_contract(client, sponsored_fee(SPONSOR), SPONSOR, alpha, beta)
    own = {"product_id": GAMMA[1]}
    body = preview(client, session_id, issuer_kit(instrument_roles={SPONSOR: own}))
    assert roles_of(products_of(proposed(body))[GAMMA[1]]).get(SPONSOR) == own


def test_c34_a_role_read_on_the_creditor_side_of_a_route_fee_is_bound_by_the_same_rule(client: TestClient) -> None:
    """The fee "reads a role through `ctx.instrument.<role>`" on whichever
    side names it; here the beneficiary's product."""
    role = "rebate_partner_product"
    selector = {"product_id": "prod_scheme_access"}
    fee = op("add_fee", pipeline_profile_id=SHIPPED_SCHEME_PROFILE, sequence_id=SHIPPED_SCHEME_FEE_SEQUENCE,
             fee_id=SPONSORED_FEE, trigger_ids=[SHIPPED_SCHEME_CLEARING], beneficiary_role="self_agent",
             beneficiary_product_role=f"ctx.instrument.{role}", payer_role="ctx.instrument",
             settlement_value_date_policy="same_day", count_cost={"amount": 0.01, "currency": "USD"})
    session_id = world_with_a_role_read_by_a_contract(client, fee, role, selector, selector)
    body = preview(client, session_id, issuer_kit())
    assert roles_of(products_of(proposed(body))[GAMMA[1]]).get(role) == selector

    apply(client, session_id, op("set_role_binding", product_id=SHIPPED_BETA[1], role=role,
                                 selector={"product_id": "prod_processor_services"}))
    refused = refusal(client, session_id, issuer_kit())
    assert refused["reason"] == "missing_argument" and names(refused, role), refused


def test_c34_a_role_a_route_settlement_demand_reads_is_bound_by_the_same_rule(client: TestClient) -> None:
    """Decision 35: "each role that a fee or a settlement demand on a route
    reads through `ctx.instrument.<role>`"."""
    role = "settlement_agent_product"
    session_id = open_session(client, DEFAULT)
    scheme = profile_of(current(client, session_id), SHIPPED_SCHEME_PROFILE)
    sequence_id = scheme["settlement_demand_sequences"][0]["sequence_id"]
    demand = op("add_settlement_demand", pipeline_profile_id=SHIPPED_SCHEME_PROFILE, sequence_id=sequence_id,
                settlement_demand_id=SPONSORED_DEMAND, trigger_ids=[SHIPPED_SCHEME_CLEARING],
                creditor_role="self_product", debtor_role=f"ctx.instrument.{role}",
                invoice_issue_date_policy="same_day", payment_due_date_policy="same_day",
                amount_percentage=0.001, netting=False)
    own_alpha, own_beta = ALPHA_SELECTOR, BETA_SELECTOR

    # Two selectors: asked.
    apply(client, session_id, demand,
          op("set_role_binding", product_id=SHIPPED_ALPHA[1], role=role, selector=own_alpha),
          op("set_role_binding", product_id=SHIPPED_BETA[1], role=role, selector=own_beta))
    refused = refusal(client, session_id, issuer_kit())
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, role), refused
    assert lists_exactly(refused, [own_alpha, own_beta]), refused

    # One selector: copied.
    apply(client, session_id, op("set_role_binding", product_id=SHIPPED_BETA[1], role=role, selector=own_alpha))
    body = preview(client, session_id, issuer_kit())
    assert roles_of(products_of(proposed(body))[GAMMA[1]]).get(role) == own_alpha


# ======================================================================
# Criterion 35. A kit call that gives two roles of one new party the same
# name is refused and names both arguments.
# ======================================================================


B2 = ("vendor_b2", "prod_b2", "b2_pipeline")
R2 = ("vendor_r2", "prod_r2", "r2_pipeline")


def _names(**names_: str) -> dict[str, Any]:
    return {"names": dict(names_)}


def _four_party(channel_names: Optional[dict] = None, acquirer_names: Optional[dict] = None,
                names_: Optional[dict] = None) -> dict[str, Any]:
    def hop(prefix: str, more: Optional[dict] = None) -> dict[str, Any]:
        return dict(vendor_id=f"vendor_{prefix}", product_id=f"prod_{prefix}", pipeline_profile_id=f"{prefix}_pipeline",
                    **({"names": more} if more else {}))
    channel = dict(hop("fp_channel", channel_names), accepted_instrument_classes=[PREPAID],
                   message_pattern="single_message", served_needs=[GROCERY],
                   coding_table={"default": {"mcc": "5411", "threeds_rate": 0.0}})
    args: dict[str, Any] = dict(channel=channel, acquirer=hop("fp_acquirer", acquirer_names),
                                scheme=dict(hop("fp_scheme"), settlement_opening_amount=0.0),
                                processor=hop("fp_processor"))
    if names_:
        args["names"] = names_
    return op("kit_four_party_card_path", **args)


def _sink(destination_role: str = "ctx.instrument", **more: Any) -> dict[str, Any]:
    selector = {} if destination_role.startswith("ctx.") else {"destination_selector": {"product_id": SHIPPED_ACQUIRER}}
    return path_sink_kit(LANE, [("Lane-Purchase", SHIPPED_PURCHASE)], destination_role, **selector, **more)


def _to_acquirer(destination_role: str, **more: Any) -> dict[str, Any]:
    return channel_kit(SHOP, destination_role=destination_role,
                       destination_selector={"product_id": SHIPPED_ACQUIRER}, **more)


#: case -> (the call with two role arguments that resolve to one name, the two
#: arguments, the same call with the two names apart). All on the default world.
SHARED_ROLE_NAMES: dict[str, tuple[Callable[[], dict], tuple[str, str], Callable[[], dict]]] = {
    "custodian_bank_self_roles": (
        lambda: bank_kit(B2, **_names(self_agent_role="party", self_product_role="party")),
        ("self_agent_role", "self_product_role"),
        lambda: bank_kit(B2, **_names(self_agent_role="party", self_product_role="party_product"))),
    "funding_rail_self_roles": (
        lambda: rail_kit(R2, **_names(self_agent_role="party", self_product_role="party")),
        ("self_agent_role", "self_product_role"),
        lambda: rail_kit(R2, **_names(self_agent_role="party", self_product_role="party_product"))),
    "path_sink_self_roles": (
        lambda: _sink(**_names(self_agent_role="party", self_product_role="party")),
        ("self_agent_role", "self_product_role"),
        lambda: _sink(**_names(self_agent_role="party", self_product_role="party_product"))),
    "path_sink_destination_and_self_product": (
        lambda: _sink("next_hop", **_names(self_product_role="next_hop")),
        ("destination_role", "self_product_role"),
        lambda: _sink("next_hop", **_names(self_product_role="lane_product"))),
    "channel_self_roles": (
        lambda: channel_kit(**_names(self_agent_role="party", self_product_role="party")),
        ("self_agent_role", "self_product_role"),
        lambda: channel_kit(**_names(self_agent_role="party", self_product_role="party_product"))),
    "channel_destination_and_self_agent": (
        lambda: _to_acquirer("shop_side", **_names(self_agent_role="shop_side")),
        ("destination_role", "self_agent_role"),
        lambda: _to_acquirer("shop_side", **_names(self_agent_role="shop_owner"))),
    "prepaid_issuer_self_roles": (
        lambda: issuer_kit(**_names(self_agent_role="party", self_product_role="party")),
        ("self_agent_role", "self_product_role"),
        lambda: issuer_kit(**_names(self_agent_role="party", self_product_role="party_product"))),
    "prepaid_issuer_instrument_role_and_self_product": (
        lambda: issuer_kit(instrument_roles={"card_side": {"product_id": SHIPPED_ACQUIRER}},
                           **_names(self_product_role="card_side")),
        ("instrument_roles", "self_product_role"),
        lambda: issuer_kit(instrument_roles={"card_side": {"product_id": SHIPPED_ACQUIRER}},
                           **_names(self_product_role="card_product"))),
    "prepaid_issuer_instrument_role_and_the_rail_role": (
        lambda: issuer_kit(instrument_roles={"funding_rail_product": {"product_id": SHIPPED_ACQUIRER}}),
        ("funding_rail_product", "instrument_roles"),
        lambda: issuer_kit(instrument_roles={"second_rail_product": {"product_id": SHIPPED_ACQUIRER}})),
    "four_party_acquirer_scheme_role_and_self_product": (
        lambda: _four_party(acquirer_names={"self_product_role": "next_party"}, names_={"scheme_role": "next_party"}),
        ("scheme_role", "self_product_role"),
        lambda: _four_party(acquirer_names={"self_product_role": "acquirer_product"}, names_={"scheme_role": "next_party"})),
    "four_party_acquirer_self_roles": (
        lambda: _four_party(acquirer_names={"self_agent_role": "party", "self_product_role": "party"}),
        ("self_agent_role", "self_product_role"),
        lambda: _four_party(acquirer_names={"self_agent_role": "party", "self_product_role": "party_product"})),
    "four_party_channel_acquirer_role_and_self_product": (
        lambda: _four_party(channel_names={"self_product_role": "shop_side"}, names_={"acquirer_role": "shop_side"}),
        ("acquirer_role", "self_product_role"),
        lambda: _four_party(channel_names={"self_product_role": "shop_product"}, names_={"acquirer_role": "shop_side"})),
}


@pytest.mark.parametrize("case", sorted(SHARED_ROLE_NAMES))
def test_c35_two_roles_of_one_new_party_with_one_name_are_refused_and_both_arguments_named(
        client: TestClient, case: str) -> None:
    shared, arguments, apart = SHARED_ROLE_NAMES[case]
    session_id = open_session(client, DEFAULT)
    # With the two names apart the call previews: the refusal below is for the shared name.
    preview(client, session_id, apart())

    refused = refusal(client, session_id, shared())
    for argument in arguments:
        assert names(refused, argument), f"the refusal does not name {argument!r}: {refused}"


def test_c35_a_role_name_equal_to_the_suggestion_of_the_other_argument_is_refused(client: TestClient) -> None:
    """"Resolve to the same role name": one name given, the other left to the
    kit's suggestion. The suggestion is read from the preview of the same kit
    with nothing given, not assumed here."""
    session_id = open_session(client, DEFAULT)
    body = preview(client, session_id, bank_kit(B2))
    product = products_of(proposed(body))[B2[1]]
    (suggested_product_role,) = [role for role, selector in roles_of(product).items()
                                 if selector == {"product_id": B2[1]}]

    refused = refusal(client, session_id, bank_kit(B2,
                                                   **_names(self_agent_role=suggested_product_role)))
    for argument in ("self_agent_role", "self_product_role"):
        assert names(refused, argument), f"the refusal does not name {argument!r}: {refused}"


def test_c35_the_kit_does_not_keep_one_binding_and_drop_the_other(client: TestClient) -> None:
    """Spec 97: "The kit does not keep one binding and drop the other." The
    refused call leaves no vendor, product or profile behind."""
    session_id = open_session(client, DEFAULT)
    before = current(client, session_id)
    refusal(client, session_id, _to_acquirer("shop_side", **_names(self_agent_role="shop_side")))
    after = current(client, session_id)
    assert after == before
    assert SHOP[1] not in products_of(after)


# ======================================================================
# Criterion 36. `kit_prepaid_issuer` on a skeleton with no channel declares
# its purchase and refund ids on the new profile. The loader does not answer
# `E_FEE_TRIGGER_UNKNOWN` for those postings.
#
# Criterion 3, amended sentence. `kit_prepaid_issuer` on a skeleton with a
# Pop and no channel declares the purchase and refund ids it posts on, and
# that draft loads.
# ======================================================================


def assert_declares_what_it_posts_on(document: dict[str, Any], profile_id: str) -> tuple[str, str]:
    purchases, refunds = purchase_ids(document, profile_id), refund_ids(document, profile_id)
    assert len(purchases) == 1 and len(refunds) == 1, (purchases, refunds)
    for intent_id in purchases | refunds:
        assert declares_with_no_onward_route(document, profile_id, intent_id), \
            f"{intent_id!r} is posted on and not declared with no onward route: " \
            f"{intents_of(profile_of(document, profile_id))}"
    return next(iter(purchases)), next(iter(refunds))


def assert_no_channel(document: dict[str, Any]) -> None:
    assert not [p for p in products_of(document).values() if p["product_class"] == "SinkChannelProduct"]


@pytest.mark.parametrize("given", [{}, {"spend_intent_id": "Kiosk-Purchase", "refund_intent_id": "Kiosk-Refund"}],
                         ids=["no_ids_given", "ids_given"])
def test_c36_the_issuer_kit_on_a_skeleton_with_no_channel_declares_its_purchase_and_refund_ids(
        client: TestClient, given: dict[str, str]) -> None:
    session_id = skeleton(client)
    assert_no_channel(current(client, session_id))
    body = preview(client, session_id, kit_issuer(**given))
    purchase_id, refund_id = assert_declares_what_it_posts_on(proposed(body), K_ISSUER[2])
    if given:
        assert (purchase_id, refund_id) == (given["spend_intent_id"], given["refund_intent_id"])
    assert "E_FEE_TRIGGER_UNKNOWN" not in error_codes(body)


@pytest.mark.parametrize("given", [{}, {"spend_intent_id": "Kiosk-Purchase", "refund_intent_id": "Kiosk-Refund"}],
                         ids=["no_ids_given", "ids_given"])
def test_c36_the_loader_does_not_answer_fee_trigger_unknown_for_those_postings(
        client: TestClient, given: dict[str, str]) -> None:
    """The blank skeleton has no Pop, and the loader stops at its first hard
    error, so the answer for the postings is read once the world has a Pop
    (added after the issuer, with no channel anywhere): the session is valid,
    and the real loader accepts the draft text and the export."""
    session_id = skeleton(client)
    apply(client, session_id, kit_issuer(**given))
    body = apply(client, session_id, pop_op())
    assert_no_channel(proposed(body))
    assert "E_FEE_TRIGGER_UNKNOWN" not in error_codes(body), body["validation"]["errors"]
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    loads(body["document"]["yaml_text"])
    loads(export_text(client, session_id))


def test_c03_the_issuer_kit_on_a_skeleton_with_a_pop_and_no_channel_declares_its_ids_and_the_draft_loads(
        client: TestClient) -> None:
    session_id = skeleton(client, pop_op())
    assert_no_channel(current(client, session_id))
    body = apply(client, session_id, kit_issuer())
    assert_declares_what_it_posts_on(proposed(body), K_ISSUER[2])
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    state = get_state(client, session_id)
    assert state["valid"] is True
    loads(state["document"]["yaml_text"])
    loads(export_text(client, session_id))


def test_c03_run_that_draft_with_the_pop_linked_to_the_card_ticks_and_keeps_the_balance(client: TestClient) -> None:
    """Runs the engine (three ticks). The same draft "after the matching
    links and openings are set": the Pop holds the card with a settled
    opening balance. With no channel nothing is spent through the card, and
    the Pop's `customer_funds` row stays at its opening."""
    session_id = skeleton(client, pop_op(), kit_issuer(), card_link())
    assert get_state(client, session_id)["valid"] is True
    engine = engine_for(export_text(client, session_id))
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(K_OPENING)
    events = run_ticks(engine, 3)
    assert len(events_of(events, "tick_committed")) == 3
    out, into = customer_postings(events, K_ISSUER[1], K_POP)
    assert out == [] and into == []
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(K_OPENING)


# ======================================================================
# Criterion 24, amended sentences.
#
# "An issuer kit given purchase and refund ids that a later route does not
# deliver declares those ids, so the draft can load, and the preview reports
# the mismatch."
#
# "A profile that debits `customer_funds` onto a ledger other than
# `settlement_funds`, or that posts on an id it forwards, is not reported as
# a mismatch when that posting is what the run uses."
# ======================================================================

ODD = ("Buy-Odd", "Back-Odd")
OTHER = ("Buy-Other", "Back-Other")


def test_c24_an_issuer_given_ids_a_later_route_does_not_deliver_declares_them_and_the_draft_loads(
        client: TestClient) -> None:
    session_id = skeleton(client, pop_op())
    body = apply(client, session_id, kit_issuer(spend_intent_id=ODD[0], refund_intent_id=ODD[1]))
    document = proposed(body)
    assert purchase_ids(document, K_ISSUER[2]) == {ODD[0]} and refund_ids(document, K_ISSUER[2]) == {ODD[1]}
    for intent_id in ODD:
        assert declares_with_no_onward_route(document, K_ISSUER[2], intent_id)
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    loads(export_text(client, session_id))

    # The later route delivers other ids: reported, and the draft still loads.
    later = apply(client, session_id, channel_kit(K_CHANNEL, outgoing_intent_ids={"Spend": OTHER[0], "Return": OTHER[1]}))
    # "An entry names the channel, the instrument, the message, the id that
    # arrives, the ids the profile posts on, and the consequence: the purchase
    # does not lower the balance, or the refund does not raise it."
    for message, arrives, posted, verb in (("Spend", OTHER[0], ODD[0], "lower"), ("Return", OTHER[1], ODD[1], "raise")):
        found = mismatches_naming(later, K_CHANNEL[1], K_ISSUER[1], message, arrives, posted)
        assert len(found) == 1, f"{message}: {later['route_mismatches']}"
        assert names(found[0], "balance") and names(found[0], verb), found[0]
    assert later["valid"] is True and error_codes(later) == [], later["validation"]["errors"]
    loads(export_text(client, session_id))


def test_c24_an_issuer_given_ids_the_shipped_route_does_not_deliver_loads_and_is_reported(client: TestClient) -> None:
    """The route is already there (the default world). The kit declares the
    ids it was given, so the loader has no `E_FEE_TRIGGER_UNKNOWN` to answer,
    and the preview of the kit reports the mismatch on the shipped route."""
    session_id = open_session(client, DEFAULT)
    body = preview(client, session_id, issuer_kit(spend_intent_id=ODD[0], refund_intent_id=ODD[1]))
    document = proposed(body)
    for intent_id in ODD:
        assert declares_with_no_onward_route(document, GAMMA[2], intent_id)
    assert "E_FEE_TRIGGER_UNKNOWN" not in error_codes(body)
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    loads(body["document"]["yaml_text"])
    for message, arrives, posted in (("Spend-Clearing", SHIPPED_PURCHASE, ODD[0]),
                                     ("Return-Clearing", SHIPPED_REFUND, ODD[1])):
        found = mismatches_naming(body, SHIPPED_CHANNEL, GAMMA[1], message, arrives, posted)
        assert len(found) == 1, f"{message}: {body['route_mismatches']}"


def test_c24_run_the_reported_mismatch_is_what_the_run_does(client: TestClient) -> None:
    """Runs the engine (two ticks). Decision 32: "A warning that the balance
    will not move follows what the run actually posts." On the world of the
    reported mismatch purchases reach the instrument under the id the channel
    delivers, and the Pop's `customer_funds` row is not lowered."""
    session_id = skeleton(client, pop_op(), kit_issuer(spend_intent_id=ODD[0], refund_intent_id=ODD[1]), card_link())
    body = apply(client, session_id, channel_kit(K_CHANNEL, outgoing_intent_ids={"Spend": OTHER[0], "Return": OTHER[1]}))
    assert mismatches_naming(body, K_CHANNEL[1], K_ISSUER[1], "Spend", OTHER[0])
    apply(client, session_id, channel_link())

    engine = engine_for(export_text(client, session_id))
    events = run_ticks(engine, 2)
    assert arrivals_at(events, K_ISSUER[1], OTHER[0]), "no purchase reached the instrument"
    out, _into = customer_postings(events, K_ISSUER[1], K_POP)
    assert out == []
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(K_OPENING)


def test_c24_run_a_debit_onto_another_ledger_is_no_mismatch_and_is_what_the_run_uses(client: TestClient) -> None:
    """Runs the engine (two ticks). The issuer debits `customer_funds` onto a
    ledger other than `settlement_funds`; a channel built with no ids reads
    that trigger and delivers it; the preview reports nothing; and in the run
    each purchase lowers the Pop's `customer_funds` row through that posting."""
    purchase_id, refund_id = "Till-Purchase", "Till-Refund"
    session_id = skeleton(client, pop_op(), kit_issuer(spend_intent_id=purchase_id, refund_intent_id=refund_id),
                          card_link())
    apply(client, session_id, *other_ledger_ops(K_ISSUER[2], purchase_id, refund_id))

    body = apply(client, session_id, channel_kit(K_CHANNEL))
    forwards = intents_of(profile_of(proposed(body), K_CHANNEL[2]))
    assert [d["outgoing_intent_id"] for d in forwards["Spend"]] == [purchase_id]
    assert [d["outgoing_intent_id"] for d in forwards["Return"]] == [refund_id]
    assert body["route_mismatches"] == [], body["route_mismatches"]
    apply(client, session_id, channel_link())
    assert get_state(client, session_id)["valid"] is True

    engine = engine_for(export_text(client, session_id))
    events = run_ticks(engine, 2)
    arrived = arrivals_at(events, K_ISSUER[1], purchase_id)
    assert arrived, "no purchase reached the instrument"
    out, into = customer_postings(events, K_ISSUER[1], K_POP)
    assert out and {p["destination_ledger_ref"] for p in out} == {TRANSIT}
    assert {p["source_ledger_ref"] for p in into} <= {REFUND_TRANSIT}
    spent = sum(amount(p["amount"]) for p in out)
    returned = sum(amount(p["amount"]) for p in into)
    assert spent == pytest.approx(sum(amount(e["amount"]) for e in arrived))
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(K_OPENING - spent + returned)
    assert ledger_row(engine, K_ISSUER[1], K_POP) < K_OPENING


def forwarding_issuer_world(client: TestClient) -> tuple[str, tuple[str, str], tuple[str, str]]:
    """An issuer whose profile forwards the purchase and the refund it
    receives to a bookkeeping product under other ids, and posts on those
    forwarded ids. Returns the session, the ids that arrive and the ids the
    profile posts on."""
    arrives = ("Card-Purchase", "Card-Refund")
    booked = ("Card-Purchase-Booked", "Card-Refund-Booked")
    session_id = skeleton(client, pop_op(), kit_issuer(spend_intent_id=arrives[0], refund_intent_id=arrives[1]),
                          card_link())
    apply(client, session_id,
          op("create_profile", pipeline_profile_id=K_BOOKS[2]),
          op("add_intent", pipeline_profile_id=K_BOOKS[2], intent_id=booked[0]),
          op("add_intent", pipeline_profile_id=K_BOOKS[2], intent_id=booked[1]),
          op("create_vendor", vendor_id=K_BOOKS[0], vendor_label="Card bookkeeping",
             product=dict(product_id=K_BOOKS[1], product_label="Card bookkeeping", product_class="SinkProduct",
                          pipeline_profile_id=K_BOOKS[2])),
          op("set_role_binding", product_id=K_ISSUER[1], role="books_product", selector={"product_id": K_BOOKS[1]}),
          op("add_destination", pipeline_profile_id=K_ISSUER[2], intent_id=arrives[0],
             destination_role="books_product", outgoing_intent_id=booked[0], value_date_policy="same_day"),
          op("add_destination", pipeline_profile_id=K_ISSUER[2], intent_id=arrives[1],
             destination_role="books_product", outgoing_intent_id=booked[1], value_date_policy="same_day"),
          op("update_posting_rule", pipeline_profile_id=K_ISSUER[2], trigger_id=arrives[0], new_trigger_id=booked[0]),
          op("update_posting_rule", pipeline_profile_id=K_ISSUER[2], trigger_id=arrives[1], new_trigger_id=booked[1]))
    document = current(client, session_id)
    rules = {rule["trigger_id"]: rule for rule in profile_of(document, K_ISSUER[2])["posting_rules"]}
    assert rules[booked[0]]["source_ledger_ref"] == CUSTOMER_FUNDS
    assert rules[booked[1]]["destination_ledger_ref"] == CUSTOMER_FUNDS
    assert arrives[0] not in rules and arrives[1] not in rules
    return session_id, arrives, booked


def test_c24_run_a_posting_on_an_id_the_profile_forwards_is_no_mismatch_and_is_what_the_run_uses(
        client: TestClient) -> None:
    """Runs the engine (two ticks). The issuer profile posts on the id it
    forwards the purchase as, not on the id the purchase arrives under. A
    channel that delivers the arriving id reports no mismatch, and in the
    run each purchase lowers the Pop's `customer_funds` row."""
    session_id, arrives, booked = forwarding_issuer_world(client)
    body = apply(client, session_id, channel_kit(K_CHANNEL, outgoing_intent_ids={"Spend": arrives[0],
                                                                                 "Return": arrives[1]}))
    assert body["route_mismatches"] == [], body["route_mismatches"]
    apply(client, session_id, channel_link())
    assert get_state(client, session_id)["valid"] is True, get_state(client, session_id)["validation"]["errors"]

    engine = engine_for(export_text(client, session_id))
    events = run_ticks(engine, 2)
    arrived = arrivals_at(events, K_ISSUER[1], arrives[0])
    assert arrived, "no purchase reached the instrument"
    out, into = customer_postings(events, K_ISSUER[1], K_POP)
    assert out, "the posting on the forwarded id did not run"
    assert {p["trigger_id"] for p in out} == {booked[0]}, "the run posted on another id than the forwarded one"
    spent = sum(amount(p["amount"]) for p in out)
    returned = sum(amount(p["amount"]) for p in into)
    assert spent == pytest.approx(sum(amount(e["amount"]) for e in arrived))
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(K_OPENING - spent + returned)
    assert ledger_row(engine, K_ISSUER[1], K_POP) < K_OPENING


def test_c24_a_channel_that_delivers_neither_the_arriving_nor_the_forwarded_id_is_still_reported(
        client: TestClient) -> None:
    """The control of the test above: on the same world a channel that
    delivers an id the profile neither posts on nor forwards is reported."""
    session_id, _arrives, booked = forwarding_issuer_world(client)
    body = preview(client, session_id, channel_kit(K_CHANNEL, outgoing_intent_ids={"Spend": OTHER[0],
                                                                                   "Return": OTHER[1]}))
    assert mismatches_naming(body, K_CHANNEL[1], K_ISSUER[1], "Spend", OTHER[0]), body["route_mismatches"]
    assert mismatches_naming(body, K_CHANNEL[1], K_ISSUER[1], "Return", OTHER[1]), body["route_mismatches"]


# ======================================================================
# Criterion 37. On the default world, the issuer-profile picker omits a
# profile that does not post on `customer_funds`, the funding-rail picker
# omits a product whose profile does not declare `Load`, and the
# custodian-role picker offers only `CustodianProduct`.
#
# A picker offers the entries of `helpers.references[<kind>]` that the
# argument's `x-ref` mark admits: its `classes`, and each field of its
# `where` equal on the entry (the coordinator's contract for the mark).
# What each picker must offer is computed here from the document alone.
# ======================================================================


def operation_schema(catalog_body: dict[str, Any], name: str) -> dict[str, Any]:
    (found,) = [entry for entry in catalog_body["operations"] + catalog_body["kits"] if entry["name"] == name]
    return found["arguments"]


def offered(catalog_body: dict[str, Any], mark: dict[str, Any]) -> list[dict[str, Any]]:
    entries = catalog_body["helpers"]["references"][mark["kind"]]
    classes = mark.get("classes")
    where = mark.get("where") or {}
    return [entry for entry in entries
            if (not classes or entry.get("product_class") in classes)
            and all(entry.get(key) == value for key, value in where.items())]


def schema_nodes(node: Any, key: str) -> Iterator[dict[str, Any]]:
    """Every schema node filed under the property name `key`, at any depth."""
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and isinstance(value, dict) and ("type" in value or "x-ref" in value):
                yield value
            yield from schema_nodes(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from schema_nodes(value, key)


def test_c37_the_issuer_profile_picker_omits_a_profile_that_does_not_post_on_customer_funds(
        client: TestClient) -> None:
    session_id = open_session(client, DEFAULT)
    document, catalog_body = current(client, session_id), catalog(client, session_id)
    posting = {profile["pipeline_profile_id"] for profile in document["pipeline"]["pipeline_profiles"]
               if any(CUSTOMER_FUNDS in (rule.get("source_ledger_ref"), rule.get("destination_ledger_ref"))
                      for rule in profile.get("posting_rules") or [])}
    every = {profile["pipeline_profile_id"] for profile in document["pipeline"]["pipeline_profiles"]}
    assert posting == {SHIPPED_ISSUER_PROFILE} and every - posting, "the default world is not as this test reads it"

    node = operation_schema(catalog_body, "kit_four_party_card_path")["properties"]["instrument_profile_id"]
    assert node["x-ref"]["kind"] == "profile"
    picker = {entry["id"] for entry in offered(catalog_body, node["x-ref"])}
    assert picker == posting, f"offered {sorted(picker)}; the profiles that post on customer_funds are {sorted(posting)}"
    # "The author may still type an id the picker does not offer": a text field, not a closed list.
    assert node["type"] == "string" and "enum" not in node


def test_c37_the_funding_rail_picker_omits_a_product_whose_profile_does_not_declare_load(client: TestClient) -> None:
    session_id = open_session(client, DEFAULT)
    document, catalog_body = current(client, session_id), catalog(client, session_id)
    declaring = {product_id for product_id, product in products_of(document).items()
                 if product.get("pipeline_profile_id")
                 and "Load" in intents_of(profile_of(document, product["pipeline_profile_id"]))}
    assert SHIPPED_RAIL in declaring and set(products_of(document)) - declaring, \
        "the default world is not as this test reads it"

    rail = operation_schema(catalog_body, "kit_prepaid_issuer")["properties"]["funding_rail_product"]
    node = rail["properties"]["product_id"]
    assert node["x-ref"]["kind"] == "product"
    picker = {entry["id"] for entry in offered(catalog_body, node["x-ref"])}
    assert picker == declaring, f"offered {sorted(picker)}; the products whose profile declares Load are " \
                                f"{sorted(declaring)}"
    for omitted in (SHIPPED_ACQUIRER, SHIPPED_CHANNEL, SHIPPED_ALPHA[1]):
        assert omitted not in picker
    assert node["type"] == "string" and "enum" not in node


def test_c37_every_custodian_role_picker_offers_only_custodian_products(client: TestClient) -> None:
    session_id = open_session(client, DEFAULT)
    document, catalog_body = current(client, session_id), catalog(client, session_id)
    products = products_of(document)

    def names_a_custodian(product_id: str, role: str) -> bool:
        selector = roles_of(products[product_id]).get(role) or {}
        target = products.get(selector.get("product_id") or "")
        return target is not None and target["product_class"] == CUSTODIAN

    custodian_roles = {(product_id, role) for product_id, product in products.items()
                       for role in roles_of(product) if names_a_custodian(product_id, role)}
    other_roles = {(product_id, role) for product_id, product in products.items()
                   for role in roles_of(product)} - custodian_roles
    assert (SHIPPED_ALPHA[1], "correspondent_product") in custodian_roles and other_roles

    pickers = [(entry["name"], node) for entry in catalog_body["operations"] + catalog_body["kits"]
               for node in schema_nodes(entry["arguments"], "custodian_role")]
    with_picker = {name for name, node in pickers if (node.get("x-ref") or {}).get("kind") == "role"}
    # The operations of spec 97 that take a custodian role from the author.
    for name in ("set_product_claim", "set_settlement_claim_ref", "set_fee_claim_ref", "add_asset_transfer",
                 "add_payment_policy", "add_ledger_map", "create_product"):
        assert name in with_picker, f"{name} has no custodian-role picker: {sorted(with_picker)}"

    for name, node in pickers:
        mark = node.get("x-ref")
        assert mark and mark["kind"] == "role", f"{name}: custodian_role is not a role picker: {node}"
        picker = {(entry["product"], entry["id"]) for entry in offered(catalog_body, mark)}
        assert picker, f"{name}: the custodian-role picker offers nothing"
        assert picker <= custodian_roles, \
            f"{name}: the custodian-role picker offers roles that do not name a CustodianProduct: " \
            f"{sorted(picker - custodian_roles)}"
        assert picker == custodian_roles, f"{name}: the picker omits {sorted(custodian_roles - picker)}"
        assert node["type"] == "string" and "enum" not in node


def test_c37_the_three_pickers_follow_the_draft_on_a_world_built_from_kits(client: TestClient) -> None:
    """The marks are rules over the draft, not a list of shipped ids: on a
    world built here from kits the same three pickers offer the new issuer
    profile, the products whose profile declares `Load`, and the roles that
    name the new custodian."""
    session_id = skeleton(client, kit_issuer())
    document, catalog_body = current(client, session_id), catalog(client, session_id)
    products = products_of(document)

    profile_node = operation_schema(catalog_body, "kit_four_party_card_path")["properties"]["instrument_profile_id"]
    assert {entry["id"] for entry in offered(catalog_body, profile_node["x-ref"])} == {K_ISSUER[2]}

    rail_node = operation_schema(catalog_body, "kit_prepaid_issuer")["properties"]["funding_rail_product"]
    declaring = {product_id for product_id, product in products.items()
                 if "Load" in intents_of(profile_of(document, product["pipeline_profile_id"]))}
    assert K_RAIL[1] in declaring and K_ISSUER[1] not in declaring
    assert {entry["id"] for entry in offered(catalog_body, rail_node["properties"]["product_id"]["x-ref"])} == declaring

    claim_node = operation_schema(catalog_body, "set_product_claim")["properties"]["custodian_role"]
    custodian_roles = {(product_id, role) for product_id, product in products.items()
                       for role, selector in roles_of(product).items()
                       if products.get(selector.get("product_id") or "", {}).get("product_class") == CUSTODIAN}
    assert (K_ISSUER[1], "correspondent_product") in custodian_roles
    assert {(entry["product"], entry["id"]) for entry in offered(catalog_body, claim_node["x-ref"])} == custodian_roles


# ======================================================================
# Criterion 38. A batch whose companion fix is withheld says in the preview
# that no fix is offered and why.
#
# Spec 97 §Companion fixes: "When a fix is withheld because adding the role
# would add another product to a settlement chain, the preview says that no
# fix is offered and names that reason."
#
# The case: a scheme fee paid by `ctx.instrument.<role>`, which both shipped
# instruments bind to one vendor by `agent_id` alone. When that vendor gets
# a second product the side is `E_INVOICE_PARTY_PRODUCT_MISSING`; repairing
# it would bind, on each instrument, a new role that names the vendor's
# first product, a product the other instrument does not name.
# ======================================================================

SPONSOR_ROLE = "sponsor"


def sponsored_world(client: TestClient, sponsor_vendor: str) -> str:
    session_id = open_session(client, DEFAULT)
    selector = {"agent_id": sponsor_vendor}
    body = apply(client, session_id, sponsored_fee(SPONSOR_ROLE),
                 op("set_role_binding", product_id=SHIPPED_ALPHA[1], role=SPONSOR_ROLE, selector=selector),
                 op("set_role_binding", product_id=SHIPPED_BETA[1], role=SPONSOR_ROLE, selector=selector))
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    return session_id


def second_product(vendor_id: str) -> dict[str, Any]:
    return op("create_product", vendor_id=vendor_id, product_id="prod_second_line", product_label="Second line",
              product_class="SinkProduct", pipeline_profile_id="acquiring_pipeline")


def withheld_for(body: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [entry for entry in body["withheld_fixes"] if entry.get("code") == code]


def assert_says_no_fix_and_why(body: dict[str, Any]) -> None:
    said = withheld_for(body, "E_INVOICE_PARTY_PRODUCT_MISSING")
    assert said, f"the preview does not say that a fix is withheld: withheld_fixes={body['withheld_fixes']}, " \
                 f"companion_fixes={body['companion_fixes']}"
    for entry in said:
        text = entry["text"]
        assert isinstance(text, str) and "no fix is offered" in text.lower(), text
        # "... and names that reason": another product in a settlement chain.
        assert "settlement chain" in text.lower(), text
        assert isinstance(entry["reason"], str) and entry["reason"]
    assert any(SPONSORED_FEE in entry["text"] for entry in said), f"the side is not named: {said}"


def operations_touching_the_sponsored_side(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [o for entry in body["companion_fixes"] for o in entry["operations"]
            if o["args"].get("fee_id") == SPONSORED_FEE
            or (o["op"] == "set_role_binding" and o["args"].get("product_id") in (SHIPPED_ALPHA[1], SHIPPED_BETA[1]))]


def test_c38_a_batch_whose_only_fix_is_withheld_says_that_no_fix_is_offered_and_why(client: TestClient) -> None:
    """The grown vendor is named by `agent_id` alone only through the role
    the instruments bind, and no instrument names its product, so no side can
    be repaired: the preview offers nothing for the code and says why."""
    session_id = sponsored_world(client, SHIPPED_ACQUIRER_VENDOR)
    document = current(client, session_id)
    for _vendor, instrument in (SHIPPED_ALPHA, SHIPPED_BETA):
        assert SHIPPED_ACQUIRER not in {selector.get("product_id")
                                        for selector in roles_of(products_of(document)[instrument]).values()}
    body = preview(client, session_id, second_product(SHIPPED_ACQUIRER_VENDOR))
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body), body["validation"]["errors"]
    assert [entry for entry in body["companion_fixes"]
            if entry.get("code") == "E_INVOICE_PARTY_PRODUCT_MISSING"] == [], body["companion_fixes"]
    assert_says_no_fix_and_why(body)


def test_c38_a_side_whose_product_the_instruments_already_name_is_repaired_and_nothing_is_withheld(
        client: TestClient) -> None:
    """The other side of the rule: "The fix reuses a role already bound to
    that product". Both shipped instruments already name the processor's
    product by `product_id`, so pointing the side at that role adds no
    product to a settlement chain: the fix is offered, repairs the document,
    and the preview says nothing about a withheld fix."""
    session_id = sponsored_world(client, SHIPPED_PROCESSOR_VENDOR)
    grow = second_product(SHIPPED_PROCESSOR_VENDOR)
    body = preview(client, session_id, grow)
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body), body["validation"]["errors"]
    fixes = [entry for entry in body["companion_fixes"] if entry.get("code") == "E_INVOICE_PARTY_PRODUCT_MISSING"]
    assert len(fixes) == 1 and fixes[0]["operations"], body["companion_fixes"]
    assert body["withheld_fixes"] == [], body["withheld_fixes"]
    assert not [o for o in fixes[0]["operations"] if o["op"] == "set_role_binding"], fixes[0]["operations"]

    accepted = preview(client, session_id, grow, *fixes[0]["operations"])
    assert accepted["valid"] is True and error_codes(accepted) == [], accepted["validation"]["errors"]
    assert accepted["withheld_fixes"] == []


def test_c38_a_batch_with_one_side_repaired_and_one_withheld_says_so_for_the_withheld_side(
        client: TestClient) -> None:
    """The grown vendor is a shipped issuer: its own contract sides get the
    fix of criterion 29, the side read through the other instrument does not,
    and the preview says why, before and after the offered fix is accepted."""
    session_id = sponsored_world(client, SHIPPED_ALPHA[0])
    grow = second_product(SHIPPED_ALPHA[0])
    body = preview(client, session_id, grow)
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(body), body["validation"]["errors"]
    fixes = [entry for entry in body["companion_fixes"] if entry.get("code") == "E_INVOICE_PARTY_PRODUCT_MISSING"]
    assert len(fixes) == 1 and fixes[0]["operations"], body["companion_fixes"]
    assert operations_touching_the_sponsored_side(body) == []
    assert_says_no_fix_and_why(body)

    accepted = preview(client, session_id, grow, *fixes[0]["operations"])
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" in error_codes(accepted), \
        "the withheld side was repaired by a fix that was said to be withheld"
    assert_says_no_fix_and_why(accepted)


def test_c38_a_batch_with_nothing_withheld_says_nothing(client: TestClient) -> None:
    """The fix of criterion 29 on the unchanged default world repairs every
    side; nothing is withheld, and an unrelated edit withholds nothing."""
    session_id = open_session(client, DEFAULT)
    body = preview(client, session_id, second_product(SHIPPED_ALPHA[0]))
    assert [entry for entry in body["companion_fixes"] if entry.get("code") == "E_INVOICE_PARTY_PRODUCT_MISSING"]
    assert body["withheld_fixes"] == []
    unrelated = preview(client, session_id, op("update_vendor", vendor_id=SHIPPED_ALPHA[0], vendor_label="Alpha"))
    assert unrelated["withheld_fixes"] == [] and unrelated["companion_fixes"] == []
