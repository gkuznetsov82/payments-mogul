"""World Builder review fixes: the acceptance criteria of spec 97, items 21-26
(handoff 98 §Review fixes; ADR-0012 decisions 24 and 25).

Written from the text of `docs/spec/97-world-builder-editor.md` (§Kits,
§Fitting kits to existing routes, §Settlement in the four-party kit, §Money
facts) and of `docs/spec/70-test-strategy.md`: "kits added to the default
world are run in the simulation and move `customer_funds`; a kit-built
four-party world settles purchases and refunds; tests also cover route
mismatches".

Every edit goes through the session API the editor UI uses (`preview`, then
`apply`); no test edits a document directly. "Run in the simulation" means:
the world is exported through `POST /session/{id}/export`, the exported text
is loaded by the simulation loader, ticks are run by `SimulationEngine`, and
the assertions read the engine's own stores and its event stream. Nothing is
mocked.

What a route delivers and what an issuer profile posts on are worked out
here, by `_arrivals` and `_posted_ids`, from the definitions of §Fitting kits
to existing routes. They do not call the editor's own route code.

The ids of the parties these tests add are this file's own. The ids used with
a shipped world are the ids of that world.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config.loader import ConfigValidationError, load_config_from_string
from engine.simulation.engine import SimulationEngine
from engine.world_builder.editor.session import store
from engine.world_builder.service import app

REPO = Path(__file__).resolve().parents[1]

BLANK = "blank_v3"
DEFAULT = "prototype_v3_runtime_example"
SHIPPED_FILES = {
    "v3_runtime_example": REPO / "configs" / "prototype_v3_runtime_example.yaml",
    "v2_foundations_example": REPO / "configs" / "prototype_v2_foundations_example.yaml",
    "v0": REPO / "configs" / "prototype_v0.yaml",
    "v3_pipeline_full_fixture": REPO / "tests" / "fixtures" / "v3_pipeline_full.yaml",
}

PREPAID = "RetailPayment-Card-Prepaid"

#: Contract tokens of spec 97 §Fitting kits to existing routes.
CUSTOMER_FUNDS = "customer_funds"
SETTLEMENT_FUNDS = "settlement_funds"
ROOT_IDS = {"Spend", "Return", "Onboard", "Load", "Withdraw"}
MESSAGE_IDS = {"Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing"}
#: message pattern -> (money-moving purchase, money-moving refund, authorizations)
MESSAGES = {
    "single_message": ("Spend", "Return", ()),
    "dual_message": ("Spend-Clearing", "Return-Clearing", ("Spend-Authorization", "Return-Authorization")),
}
PATTERNS = tuple(MESSAGES)

# ---- the shipped default world (configs/prototype_v3_runtime_example.yaml)
POP = "pop_main"
SHIPPED_CHANNEL = "prod_card_acceptance"
SHIPPED_CHANNEL_VENDOR = "vendor_merchants_row"
SHIPPED_ACQUIRER = "prod_acquiring"
SHIPPED_INSTRUMENTS = ("prod_prepaid_alpha", "prod_prepaid_beta")
SHIPPED_ISSUER_PROFILE = "prepaid_card_pipeline"
SHIPPED_RAIL = "prod_bank_transfer"
SHIPPED_BANK = "prod_proto_bank_deposits"
#: The ids the shipped routes deliver a cleared purchase and refund under.
SHIPPED_PURCHASE = "Purchase-Clearing-Issuer"
SHIPPED_REFUND = "Refund-Clearing-Issuer"

# ---- parties these tests add to the default world
NEW_ISSUER = ("vendor_gamma", "prod_prepaid_gamma", "gamma_card_pipeline")
NEW_CHANNEL = ("vendor_new_merchants", "prod_new_acceptance", "new_acceptance_pipeline")
GROCERY = {"geography": "domestic", "category": "grocery", "presence": "in_person"}

# ---- the world built only from kits
K_BANK = ("v_bank", "p_bank", "bank_profile")
K_RAIL = ("v_rail", "p_rail", "rail_profile")
K_ISSUER = ("v_issuer", "p_card", "issuer_profile")
K_CHANNEL = ("v_merchants", "p_accept", "accept_profile")
K_ACQUIRER = ("v_acquirer", "p_acquire", "acquirer_profile")
K_SCHEME = ("v_scheme", "p_scheme", "scheme_profile")
K_PROCESSOR = ("v_processor", "p_process", "processor_profile")
K_POP = "pop_k"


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


def open_session(client: TestClient, **source: Any) -> dict[str, Any]:
    response = client.post("/session/open", json=source)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["session_id"]
    return state


def get_state(client: TestClient, session_id: str) -> dict[str, Any]:
    response = client.get(f"/session/{session_id}")
    assert response.status_code == 200, response.text
    return response.json()


def post_preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> httpx.Response:
    return client.post(f"/session/{session_id}/preview", json={"operations": list(operations)})


def preview(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["preview_id"]
    return body


def refusal(client: TestClient, session_id: str, *operations: dict[str, Any]) -> dict[str, Any]:
    """The refusal of a batch that cannot be applied, and the session is as it was."""
    before = get_state(client, session_id)["document"]["yaml_text"]
    response = post_preview(client, session_id, *operations)
    assert response.status_code == 422, response.text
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


def proposed(body: dict[str, Any]) -> dict[str, Any]:
    """The document a preview proposes, parsed."""
    return body["document"]["parsed"]


def error_codes(body: dict[str, Any]) -> list[str]:
    return [entry["code"] for entry in body["validation"]["errors"]]


def warning_codes(body: dict[str, Any]) -> list[str]:
    return [entry["code"] for entry in body["validation"]["warnings"]]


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


def _named_product(document: dict[str, Any], selector: dict[str, Any]) -> Optional[str]:
    """The product a role selector names: its `product_id`, or the one
    product of the vendor an `agent_id` names."""
    if selector.get("product_id"):
        return selector["product_id"]
    if selector.get("agent_id"):
        owned = [pid for pid, product in products_of(document).items()
                 if product["vendor_id"] == selector["agent_id"]]
        return owned[0] if len(owned) == 1 else None
    return None


def _arrivals(document: dict[str, Any], channel_id: str, message: str, instrument_id: str) -> dict[str, set[str]]:
    """product_id -> the ids `message` of the channel arrives under there,
    when it is spent with `instrument_id` (spec 97: "a route is the path one
    channel message takes from a channel to an instrument"). Destinations are
    resolved as chapter 33 states: `ctx.instrument` is the instrument,
    `ctx.instrument.<role>` is the instrument's binding of the role, any
    other role is the forwarding product's own binding. The walk stops at
    the instrument."""
    products = products_of(document)
    arrived: dict[str, set[str]] = {}

    def resolve(owner: dict[str, Any], role: str) -> Optional[str]:
        if role == "ctx.instrument":
            return instrument_id
        if role.startswith("ctx.instrument."):
            selector = roles_of(products[instrument_id]).get(role[len("ctx.instrument."):])
        else:
            selector = roles_of(owner).get(role)
        return _named_product(document, selector) if selector else None

    def walk(product_id: str, intent_id: str, depth: int) -> None:
        arrived.setdefault(product_id, set()).add(intent_id)
        if product_id == instrument_id or depth > 16:
            return
        product = products[product_id]
        for intent in profile_of(document, product["pipeline_profile_id"]).get("transaction_intents") or []:
            if intent["intent_id"] != intent_id:
                continue
            for destination in intent.get("destinations") or []:
                target = resolve(product, destination["destination_role"])
                if target in products:
                    walk(target, destination["outgoing_intent_id"], depth + 1)

    walk(channel_id, message, 0)
    return arrived


def delivered(document: dict[str, Any], channel_id: str, message: str, instrument_id: str) -> set[str]:
    """The ids `message` reaches the instrument under; empty when it does not."""
    return _arrivals(document, channel_id, message, instrument_id).get(instrument_id, set())


def _contract_ids(document: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for profile in document["pipeline"]["pipeline_profiles"]:
        for sequence in profile.get("fee_sequences") or []:
            ids |= {fee["fee_id"] for fee in sequence.get("fees") or []}
        for sequence in profile.get("settlement_demand_sequences") or []:
            ids |= {demand["settlement_demand_id"] for demand in sequence.get("settlement_demands") or []}
    return ids


def _posted_ids(document: dict[str, Any], profile_id: str, source: str, destination: str) -> set[str]:
    """Spec 97: "the purchase ids of an issuer profile are the triggers of
    its postings from customer_funds to settlement_funds. Its refund ids are
    the triggers of the reverse postings. Roots, channel message ids, fees,
    and settlement demands of any profile are left out"."""
    triggers = {rule["trigger_id"] for rule in profile_of(document, profile_id).get("posting_rules") or []
                if rule["source_ledger_ref"] == source and rule["destination_ledger_ref"] == destination}
    return triggers - ROOT_IDS - MESSAGE_IDS - _contract_ids(document)


def purchase_ids(document: dict[str, Any], profile_id: str) -> set[str]:
    return _posted_ids(document, profile_id, CUSTOMER_FUNDS, SETTLEMENT_FUNDS)


def refund_ids(document: dict[str, Any], profile_id: str) -> set[str]:
    return _posted_ids(document, profile_id, SETTLEMENT_FUNDS, CUSTOMER_FUNDS)


def demands_of(profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [demand for sequence in profile.get("settlement_demand_sequences") or []
            for demand in sequence.get("settlement_demands") or []]


def _values(node: Any) -> Iterator[Any]:
    """Every scalar inside a JSON value."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _values(value)
    else:
        yield node


def _lists(node: Any) -> Iterator[list[Any]]:
    """Every list inside a JSON value."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _lists(value)
    elif isinstance(node, list):
        yield node
        for value in node:
            yield from _lists(value)


def names(node: Any, value: str) -> bool:
    """True when the JSON value names `value`: as a whole scalar, or inside a text."""
    return any(isinstance(leaf, str) and value in leaf for leaf in _values(node))


def lists_exactly(node: Any, candidates: Iterable[Any]) -> bool:
    """True when some list inside the JSON value holds exactly these candidates."""
    wanted = sorted(json.dumps(candidate, sort_keys=True) for candidate in candidates)
    return any(sorted(json.dumps(item, sort_keys=True) for item in found) == wanted for found in _lists(node))


def assert_asks_to_choose(refused: dict[str, Any], argument: str, candidates: Iterable[Any]) -> None:
    """Spec 97: "several distinct candidates fail the preview with
    `missing_argument`, naming the argument and listing the candidates"."""
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, argument), f"the refusal does not name {argument!r}: {refused}"
    assert lists_exactly(refused, candidates), f"the refusal does not list {list(candidates)!r}: {refused}"


def mismatches_naming(body: dict[str, Any], *values: str) -> list[dict[str, Any]]:
    """The entries of `route_mismatches[]` that name every one of `values`."""
    return [entry for entry in body["route_mismatches"] if all(names(entry, value) for value in values)]


# ------------------------------------------------------ simulation helpers


def engine_for(text: str) -> SimulationEngine:
    """The exported text, loaded by the simulation loader and ready to tick."""
    config, _warnings = load_config_from_string(text)
    engine = SimulationEngine(config)
    engine.state_from_idle()
    return engine


async def run_tick(engine: SimulationEngine) -> list[dict[str, Any]]:
    """Run one tick; the stream envelopes it emitted."""
    queue = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)
    out: list[dict[str, Any]] = []
    while True:
        try:
            out.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            engine.unsubscribe(queue)
            return out


def events_of(events: list[dict[str, Any]], name: str, **where: Any) -> list[dict[str, Any]]:
    out = [envelope["data"] for envelope in events if envelope["event"] == name]
    for key, value in where.items():
        out = [data for data in out if data.get(key) == value]
    return out


def money(value: dict[str, Any]) -> float:
    return float(value["amount"])


def total(rows: Iterable[dict[str, Any]], key: str = "amount") -> float:
    return round(sum(money(row[key]) for row in rows), 2)


def ledger_row(engine: SimulationEngine, product_id: str, pop_id: str) -> float:
    """The Pop's row of the issuer's `customer_funds` ledger."""
    return engine._pipeline_executor.ledger_store.balance(product_id, CUSTOMER_FUNDS, pop_id)


def container(engine: SimulationEngine, product_id: str, container_ref: str,
              holder_id: Optional[str] = None, claim_ref: Optional[str] = None) -> float:
    return engine._pipeline_executor.balance_store.balance(
        product_id, container_ref, holder_id=holder_id, claim_ref=claim_ref)


def customer_postings(events: list[dict[str, Any]], product_id: str, pop_id: str) -> tuple[list[dict], list[dict]]:
    """(postings out of, postings into) the Pop's `customer_funds` row at the product."""
    posted = events_of(events, "posting_entry_event", product_id=product_id, status="posted")
    out = [p for p in posted if p["source_ledger_ref"] == CUSTOMER_FUNDS and pop_id in p["source_ledger_path"]]
    into = [p for p in posted
            if p["destination_ledger_ref"] == CUSTOMER_FUNDS and pop_id in p["destination_ledger_path"]]
    return out, into


def arrivals_at(events: list[dict[str, Any]], instrument_id: str, intent_id: str,
                **where: Any) -> list[dict[str, Any]]:
    """The executed intents that reached the instrument under `intent_id`, with money."""
    return [e for e in events_of(events, "transaction_intent_event", destination_product_id=instrument_id,
                                 intent_id=intent_id, status="executed", **where)
            if money(e["amount"]) > 0]


def payment_legs(events: list[dict[str, Any]], transfer_ids: list[str]) -> list[dict[str, Any]]:
    """The transfers a paid resolution names, without the backing-cash events."""
    return [t for t in events_of(events, "value_transfer_event")
            if t["transfer_id"] in transfer_ids and t["backing_of_transfer_id"] is None]


# ------------------------------------------------------------- kit calls


def issuer_kit(ids: tuple[str, str, str] = NEW_ISSUER, rail: str = SHIPPED_RAIL, bank: str = SHIPPED_BANK,
               customer_cash: float = 0.0, settlement_claim: float = 5000.0, **more: Any) -> dict[str, Any]:
    """`kit_prepaid_issuer`; by default with no intent ids and no `instrument_roles`."""
    vendor_id, product_id, profile_id = ids
    return op("kit_prepaid_issuer", vendor_id=vendor_id, product_id=product_id, pipeline_profile_id=profile_id,
              funding_rail_product={"product_id": rail}, correspondent_product={"product_id": bank},
              customer_funds_cash_opening_amount=customer_cash, settlement_claim_opening_amount=settlement_claim,
              fee_claim_opening_amount=1000.0, top_up_backing_cash=True, **more)


def channel_args(ids: tuple[str, str, str], pattern: str, capture_rate: Optional[float] = None) -> dict[str, Any]:
    vendor_id, product_id, profile_id = ids
    args: dict[str, Any] = dict(
        vendor_id=vendor_id, product_id=product_id, pipeline_profile_id=profile_id,
        accepted_instrument_classes=[PREPAID], message_pattern=pattern, served_needs=[GROCERY],
        coding_table={"default": {"mcc": "5411", "threeds_rate": 0.0}})
    if pattern == "dual_message":
        args["capture_delay_days"] = 1
        if capture_rate is not None:
            args["capture_rate"] = capture_rate
    return args


def channel_kit(ids: tuple[str, str, str] = NEW_CHANNEL, pattern: str = "single_message",
                destination_role: str = "ctx.instrument", destination_selector: Optional[dict] = None,
                capture_rate: Optional[float] = None, **more: Any) -> dict[str, Any]:
    """`kit_channel`; by default with no outgoing ids."""
    args = channel_args(ids, pattern, capture_rate)
    if destination_selector is not None:
        args["destination_selector"] = destination_selector
    return op("kit_channel", destination_role=destination_role, **args, **more)


def channel_to_acquirer_kit(ids: tuple[str, str, str] = NEW_CHANNEL, pattern: str = "single_message",
                            **more: Any) -> dict[str, Any]:
    return channel_kit(ids, pattern, destination_role="acquirer",
                       destination_selector={"product_id": SHIPPED_ACQUIRER}, **more)


def four_party_kit(channel: tuple[str, str, str], acquirer: tuple[str, str, str], scheme: tuple[str, str, str],
                   processor: tuple[str, str, str], pattern: str = "single_message",
                   scheme_opening: Optional[float] = 0.0, capture_rate: Optional[float] = None,
                   scheme_more: Optional[dict] = None, **more: Any) -> dict[str, Any]:
    """`kit_four_party_card_path`; by default without `instrument_profile_id` and intent ids."""
    def hop(ids: tuple[str, str, str]) -> dict[str, Any]:
        return dict(vendor_id=ids[0], product_id=ids[1], pipeline_profile_id=ids[2])

    scheme_args = dict(hop(scheme), **(scheme_more or {}))
    if scheme_opening is not None:
        scheme_args["settlement_opening_amount"] = scheme_opening
    return op("kit_four_party_card_path", channel=channel_args(channel, pattern, capture_rate),
              acquirer=hop(acquirer), scheme=scheme_args, processor=hop(processor), **more)


NEW_ACQUIRER = ("vendor_new_acquirer", "prod_new_acquiring", "new_acquiring_pipeline")
NEW_SCHEME = ("vendor_new_scheme", "prod_new_scheme", "new_scheme_pipeline")
NEW_PROCESSOR = ("vendor_new_processor", "prod_new_processor", "new_processor_pipeline")


def new_four_party_kit(pattern: str = "single_message", **more: Any) -> dict[str, Any]:
    return four_party_kit(NEW_CHANNEL, NEW_ACQUIRER, NEW_SCHEME, NEW_PROCESSOR, pattern, **more)


#: The three kit uses of criterion 22, each on the default world with nothing given.
CHANNEL_USES = {
    "kit_channel_to_ctx_instrument": channel_kit,
    "kit_channel_to_the_existing_acquirer": channel_to_acquirer_kit,
    "kit_four_party_card_path": new_four_party_kit,
}


# ---- the world built only from kits


def kit_world(pattern: str = "single_message", path: str = "four_party", issuer_first: bool = True,
              refund_ratio: float = 0.1, capture_rate: Optional[float] = None,
              scheme_opening: Optional[float] = 1000.0, settlement_claim: float = 50000.0,
              daily_onboard: float = 0.0, onboarded: int = 1000,
              scheme_more: Optional[dict] = None, **four_more: Any) -> list[dict[str, Any]]:
    """A world from the blank template: a custodian bank, a funding rail, a
    prepaid issuer and a card path, each from its kit with default ids; then
    one Pop (no kit creates a Pop) and the two attach kits.

    1,000 persons, half of them active, spend 10.00 each a tick: 5,000.00 of
    purchases a tick, all at the one channel with the one card. The card
    opens with a settled balance of 100,000.00 and never loads."""
    bank = op("kit_custodian_bank", vendor_id=K_BANK[0], product_id=K_BANK[1], pipeline_profile_id=K_BANK[2],
              cash_opening_amount=0.0)
    rail = op("kit_funding_rail", vendor_id=K_RAIL[0], product_id=K_RAIL[1], pipeline_profile_id=K_RAIL[2],
              settlement_opening_amount=0.0)
    issuer = issuer_kit(K_ISSUER, rail=K_RAIL[1], bank=K_BANK[1], settlement_claim=settlement_claim)
    if path == "four_party":
        card_path = four_party_kit(K_CHANNEL, K_ACQUIRER, K_SCHEME, K_PROCESSOR, pattern,
                                   scheme_opening=scheme_opening, capture_rate=capture_rate,
                                   scheme_more=scheme_more, **four_more)
    else:
        card_path = channel_kit(K_CHANNEL, pattern, capture_rate=capture_rate)
    pop = op("create_pop", pop_id=K_POP, pop_label="Kit Pop", pop_count=1000, daily_onboard=daily_onboard,
             daily_active=0.5, daily_transact_amount=10.0, refund_to_purchase_ratio=refund_ratio,
             own_funds={"opening_amount": 0.0, "daily_income": 0.0},
             spending_needs=[dict(GROCERY, share=1.0, avg_ticket=20.0)])
    card = op("kit_attach_instrument", pop_id=K_POP, product_id=K_ISSUER[1], load_target_amount=0.0,
              opening_balance=100000.0 if onboarded else 0.0, loads_per_month=0, onboarded_count=onboarded,
              top_up_backing_cash=True)
    spend = op("kit_attach_channel", pop_id=K_POP, product_id=K_CHANNEL[1], spend_share=1.0)
    parties = [bank, rail, issuer, card_path] if issuer_first else [bank, rail, card_path, issuer]
    return parties + [pop, card, spend]


def build_kit_world(client: TestClient, **options: Any) -> str:
    """Apply the kit world, one kit a batch; the session id."""
    session_id = open_session(client, template=BLANK)["session_id"]
    for call in kit_world(**options):
        apply(client, session_id, call)
    return session_id


def default_session(client: TestClient) -> tuple[str, dict[str, Any]]:
    state = open_session(client, template=DEFAULT)
    return state["session_id"], state["document"]["parsed"]


# ======================================================================
# Criterion 21. On the default world, `kit_prepaid_issuer` with no intent ids
# and no `instrument_roles` posts on the ids the shipped routes deliver and
# binds the roles those routes read. Linked to the existing Pop, the export
# loads, and running it lowers that Pop's `customer_funds` at the new issuer
# when a purchase clears.
# ======================================================================


def test_c21_the_shipped_routes_deliver_one_purchase_id_and_one_refund_id(client: TestClient) -> None:
    """What the criterion rests on, read from the shipped world by this
    file's own route walk: every shipped route delivers a cleared purchase
    and a cleared refund under one id each, the ids the shipped issuer
    profile posts on."""
    _session_id, shipped = default_session(client)
    for instrument in SHIPPED_INSTRUMENTS:
        assert delivered(shipped, SHIPPED_CHANNEL, "Spend-Clearing", instrument) == {SHIPPED_PURCHASE}
        assert delivered(shipped, SHIPPED_CHANNEL, "Return-Clearing", instrument) == {SHIPPED_REFUND}
    assert purchase_ids(shipped, SHIPPED_ISSUER_PROFILE) == {SHIPPED_PURCHASE}
    assert refund_ids(shipped, SHIPPED_ISSUER_PROFILE) == {SHIPPED_REFUND}


def test_c21_the_issuer_kit_posts_on_the_ids_the_shipped_routes_deliver(client: TestClient) -> None:
    session_id, shipped = default_session(client)
    body = preview(client, session_id, issuer_kit())
    document = proposed(body)
    profile_id = NEW_ISSUER[2]

    # No intent id was given: the profile posts a purchase and a refund on
    # the ids the shipped route delivers to an instrument.
    shipped_card = SHIPPED_INSTRUMENTS[0]
    assert purchase_ids(document, profile_id) == delivered(shipped, SHIPPED_CHANNEL, "Spend-Clearing", shipped_card)
    assert refund_ids(document, profile_id) == delivered(shipped, SHIPPED_CHANNEL, "Return-Clearing", shipped_card)
    assert purchase_ids(document, profile_id) == {SHIPPED_PURCHASE}
    assert refund_ids(document, profile_id) == {SHIPPED_REFUND}

    # And those are the ids the shipped route delivers to the new instrument itself.
    assert delivered(document, SHIPPED_CHANNEL, "Spend-Clearing", NEW_ISSUER[1]) == {SHIPPED_PURCHASE}
    assert delivered(document, SHIPPED_CHANNEL, "Return-Clearing", NEW_ISSUER[1]) == {SHIPPED_REFUND}

    assert body["valid"] is True and error_codes(body) == []
    assert body["route_mismatches"] == []


def test_c21_the_preview_says_where_each_omitted_id_was_read(client: TestClient) -> None:
    """Spec 97: "one distinct candidate is used, and the preview says where it was read"."""
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, issuer_kit())
    for argument, value in (("spend_intent_id", SHIPPED_PURCHASE), ("refund_intent_id", SHIPPED_REFUND)):
        said = [note for note in body["notes"] if names(note, argument) and names(note, value)]
        assert said, f"no note of the preview says {argument} was read as {value!r}"
        assert any(names(note, SHIPPED_CHANNEL) for note in said), (
            f"the note on {argument} does not say which route it was read from: {said}")


def test_c21_the_issuer_kit_binds_the_roles_the_shipped_routes_read(client: TestClient) -> None:
    session_id, shipped = default_session(client)
    body = preview(client, session_id, issuer_kit())
    document = proposed(body)
    new_product = products_of(document)[NEW_ISSUER[1]]
    shipped_instrument = products_of(shipped)[SHIPPED_INSTRUMENTS[0]]

    # The roles the shipped profiles read from the instrument.
    read = {destination["destination_role"][len("ctx.instrument."):]
            for profile in shipped["pipeline"]["pipeline_profiles"]
            for intent in profile.get("transaction_intents") or []
            for destination in intent.get("destinations") or []
            if destination["destination_role"].startswith("ctx.instrument.")}
    assert {"scheme_access_product", "processor_services_product"} <= read, read
    for role in sorted(read):
        assert role in roles_of(new_product), f"the new instrument does not bind {role!r}"
    # A role the kit does not bind itself names the product the shipped instruments bind it to.
    for role in ("scheme_access_product", "processor_services_product"):
        assert _named_product(document, roles_of(new_product)[role]) == \
            _named_product(shipped, roles_of(shipped_instrument)[role]), role
        said = [note for note in body["notes"] if names(note, f"instrument_roles.{role}")]
        assert said, f"the preview does not say that role {role!r} was read from the document"
        # "... and the preview says so": it names the channel whose routes read the role.
        assert any(names(note, SHIPPED_CHANNEL) for note in said), (
            f"the note on role {role!r} does not say which routes read it: {said}")

    # So every message of the shipped channel reaches the new instrument.
    for message in sorted(MESSAGE_IDS):
        assert delivered(document, SHIPPED_CHANNEL, message, NEW_ISSUER[1]), (
            f"{message} does not reach the new instrument")


#: The link of criterion 21: 3,000 persons hold the new card with 200.00 each, and never load.
C21_OPENING = 600000.0


def _linked_new_issuer(client: TestClient, session_id: str, **issuer_more: Any) -> None:
    apply(client, session_id, issuer_kit(customer_cash=C21_OPENING, **issuer_more))
    linked = apply(client, session_id, op(
        "kit_attach_instrument", pop_id=POP, product_id=NEW_ISSUER[1], load_target_amount=0.0,
        opening_balance=C21_OPENING, loads_per_month=0, onboarded_count=3000))
    assert linked["valid"] is True, error_codes(linked)


async def test_c21_linked_to_the_existing_pop_a_cleared_purchase_lowers_customer_funds_at_the_new_issuer(
        client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    _linked_new_issuer(client, session_id)

    text = export_text(client, session_id)
    engine = engine_for(text)                                  # the export loads
    card = NEW_ISSUER[1]
    assert ledger_row(engine, card, POP) == C21_OPENING

    # Tick 1: the shipped channel is dual-message. The Pop's Spend with the
    # new card is authorized; nothing has cleared, so the ledger has not moved.
    events = await run_tick(engine)
    authorized = total([o for o in events_of(events, "action_outcome", intent_kind="Spend", pop_id=POP,
                                             instrument_product_id=card, product_id=SHIPPED_CHANNEL)],
                       "successful_total_amount")
    assert authorized > 0, "the Pop spent nothing with the new card"
    assert customer_postings(events, card, POP) == ([], [])
    assert ledger_row(engine, card, POP) == C21_OPENING

    # Tick 2: the purchase clears. It reaches the new instrument under the
    # id its profile posts on, and the Pop's customer_funds row falls.
    before = ledger_row(engine, card, POP)
    events = await run_tick(engine)
    after = ledger_row(engine, card, POP)
    cleared = arrivals_at(events, card, SHIPPED_PURCHASE, pop_id=POP, origin_product_id=SHIPPED_CHANNEL)
    refunded = arrivals_at(events, card, SHIPPED_REFUND, pop_id=POP, origin_product_id=SHIPPED_CHANNEL)
    assert cleared and total(cleared) == authorized, "the shipped channel captures in full after one day"

    out, into = customer_postings(events, card, POP)
    assert {(p["trigger_id"], p["destination_ledger_ref"]) for p in out} == {(SHIPPED_PURCHASE, SETTLEMENT_FUNDS)}
    assert {(p["trigger_id"], p["source_ledger_ref"]) for p in into} == {(SHIPPED_REFUND, SETTLEMENT_FUNDS)}
    assert total(out) == total(cleared) and total(into) == total(refunded)

    assert after < before
    assert after == pytest.approx(before - total(out) + total(into), abs=0.01 * (len(out) + len(into)))
    assert before - after > 0.9 * total(cleared), "the cleared purchase is what lowered the row"
    # The container row of the Pop's balance follows the ledger row.
    balance_ref = products_of(yaml.safe_load(text))[card]["balance_container_ref"]
    assert container(engine, card, balance_ref, holder_id=POP) == pytest.approx(after, abs=0.01)


# ======================================================================
# Criterion 22. On the same world, `kit_channel` forwarding to
# `ctx.instrument`, `kit_channel` forwarding to the existing acquirer, and
# `kit_four_party_card_path` without `instrument_profile_id` each deliver
# purchases and refunds under the ids the shipped issuer profile posts on.
# With a share of the Pop's spend linked to the new channel, running each
# export moves `customer_funds` on a purchase.
# ======================================================================


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("use", sorted(CHANNEL_USES))
def test_c22_the_kit_delivers_purchases_and_refunds_under_the_ids_the_shipped_issuer_posts_on(
        client: TestClient, use: str, pattern: str) -> None:
    session_id, shipped = default_session(client)
    body = preview(client, session_id, CHANNEL_USES[use](pattern=pattern))
    document = proposed(body)
    purchase, refund, authorizations = MESSAGES[pattern]
    channel = NEW_CHANNEL[1]
    posted_purchases = purchase_ids(shipped, SHIPPED_ISSUER_PROFILE)
    posted_refunds = refund_ids(shipped, SHIPPED_ISSUER_PROFILE)

    for instrument in SHIPPED_INSTRUMENTS:
        got_purchase = delivered(document, channel, purchase, instrument)
        got_refund = delivered(document, channel, refund, instrument)
        assert got_purchase and got_purchase <= posted_purchases, (use, pattern, got_purchase)
        assert got_refund and got_refund <= posted_refunds, (use, pattern, got_refund)
        for message in authorizations:
            reached = delivered(document, channel, message, instrument)
            assert reached, f"{message} of the new channel does not reach {instrument}"
            # An authorization moves no money: it never arrives under a money-moving id.
            assert not reached & (posted_purchases | posted_refunds)

    assert body["valid"] is True and error_codes(body) == []
    assert body["route_mismatches"] == []

    # "One distinct candidate is used, and the preview says where it was read."
    first_hop = _named_product(document, roles_of(products_of(document)[channel]).get("acquirer") or {})
    argument, value = {
        "kit_channel_to_ctx_instrument": (f"outgoing_intent_ids.{purchase}", SHIPPED_PURCHASE),
        "kit_four_party_card_path": ("instrument_intents.spend", SHIPPED_PURCHASE),
        "kit_channel_to_the_existing_acquirer": (
            f"outgoing_intent_ids.{purchase}",
            next(iter(_arrivals(document, channel, purchase, SHIPPED_INSTRUMENTS[0]).get(first_hop, {""})))),
    }[use]
    said = [note for note in body["notes"] if names(note, argument) and names(note, value)]
    assert said, f"no note of the preview says {argument} was read as {value!r}"
    # Where: the issuer profile that posts on the id, or the shipped channel
    # that sends the acquirer the same kind of message under it.
    where = {
        "kit_channel_to_ctx_instrument": SHIPPED_ISSUER_PROFILE,
        "kit_four_party_card_path": SHIPPED_ISSUER_PROFILE,
        "kit_channel_to_the_existing_acquirer": SHIPPED_CHANNEL,
    }[use]
    assert any(names(note, where) for note in said), (
        f"the note on {argument} does not say where it was read ({where!r}): {said}")


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c22_the_channel_to_the_acquirer_forwards_under_the_ids_the_shipped_channel_sends_it(
        client: TestClient, pattern: str) -> None:
    """Spec 97, candidates of `kit_channel` forwarding to an existing
    product: "the ids under which existing channels forward the same kind of
    message (purchase or refund, money-moving or authorization) to that
    product"."""
    session_id, shipped = default_session(client)
    document = proposed(preview(client, session_id, channel_to_acquirer_kit(pattern=pattern)))
    purchase, refund, authorizations = MESSAGES[pattern]
    instrument = SHIPPED_INSTRUMENTS[0]
    same_kind = {purchase: "Spend-Clearing", refund: "Return-Clearing",
                 "Spend-Authorization": "Spend-Authorization", "Return-Authorization": "Return-Authorization"}
    for message in (purchase, refund, *authorizations):
        sent = _arrivals(document, NEW_CHANNEL[1], message, instrument)[SHIPPED_ACQUIRER]
        assert sent == _arrivals(shipped, SHIPPED_CHANNEL, same_kind[message], instrument)[SHIPPED_ACQUIRER], message


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("use", sorted(CHANNEL_USES))
async def test_c22_with_a_share_of_the_pops_spend_at_the_new_channel_a_purchase_moves_customer_funds(
        client: TestClient, use: str, pattern: str) -> None:
    session_id, _shipped = default_session(client)
    apply(client, session_id, CHANNEL_USES[use](pattern=pattern))
    # A share of the Pop's spend: the shipped channel keeps 0.6, the new one takes 0.4.
    linked = apply(client, session_id,
                   op("update_channel_link", pop_id=POP, vendor_id=SHIPPED_CHANNEL_VENDOR,
                      product_id=SHIPPED_CHANNEL, spend_share=0.6),
                   op("kit_attach_channel", pop_id=POP, product_id=NEW_CHANNEL[1], spend_share=0.4))
    assert linked["valid"] is True and linked["route_mismatches"] == []

    engine = engine_for(export_text(client, session_id))
    channel = NEW_CHANNEL[1]
    through_new_channel = 0.0
    refunds_through_new_channel = 0.0
    settled_with_new_scheme = 0.0
    for _tick in range(4):
        before = {card: ledger_row(engine, card, POP) for card in SHIPPED_INSTRUMENTS}
        events = await run_tick(engine)
        for card in SHIPPED_INSTRUMENTS:
            out, into = customer_postings(events, card, POP)
            # Every move of the Pop's customer_funds row is a posting of the tick.
            moved = ledger_row(engine, card, POP) - before[card]
            assert moved == pytest.approx(total(into) - total(out), abs=0.01 * (len(out) + len(into) + 1))

            # A purchase that came through the new channel reached the card
            # under the id the shipped issuer profile posts on, and was posted
            # out of customer_funds for its own amount.
            purchases = arrivals_at(events, card, SHIPPED_PURCHASE, pop_id=POP, origin_product_id=channel)
            posted_purchases = Counter(p["amount"]["amount"] for p in out if p["trigger_id"] == SHIPPED_PURCHASE)
            assert not Counter(e["amount"]["amount"] for e in purchases) - posted_purchases, (
                "a purchase through the new channel was not posted out of customer_funds")
            all_purchases = arrivals_at(events, card, SHIPPED_PURCHASE, pop_id=POP)
            assert sum(posted_purchases.values()) == len(all_purchases), "one posting for each purchase that arrived"
            through_new_channel += total(purchases)

            refunds = arrivals_at(events, card, SHIPPED_REFUND, pop_id=POP, origin_product_id=channel)
            posted_refunds = Counter(p["amount"]["amount"] for p in into if p["trigger_id"] == SHIPPED_REFUND)
            assert not Counter(e["amount"]["amount"] for e in refunds) - posted_refunds
            refunds_through_new_channel += total(refunds)

        for resolution in events_of(events, "settlement_resolution_event", invoice_category="settlement_demand",
                                    creditor_agent_id=NEW_SCHEME[0]):
            assert resolution["final_status"] == "paid", resolution
            settled_with_new_scheme += money(resolution["settled_amount"])

        # Nothing of the new channel arrives at a card under any other money id.
        strays = [e for e in events_of(events, "transaction_intent_event", origin_product_id=channel,
                                       status="executed")
                  if e.get("destination_product_id") in SHIPPED_INSTRUMENTS and money(e["amount"]) > 0
                  and e.get("message_kind") in ("financial", "clearing")
                  and e["intent_id"] not in (SHIPPED_PURCHASE, SHIPPED_REFUND)]
        assert strays == []

    assert through_new_channel > 0, "no purchase went through the new channel in four ticks"
    assert refunds_through_new_channel > 0, "no refund went through the new channel in four ticks"
    if use == "kit_four_party_card_path":
        # The new scheme settled those purchases with the shipped issuers.
        assert settled_with_new_scheme > 0, "the new scheme was paid no purchase settlement"


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c22_a_channel_forwarding_through_a_role_of_the_instrument_reads_the_ids_sent_to_that_product(
        client: TestClient, pattern: str) -> None:
    """Spec 97: `kit_channel` may forward "to an existing product, directly
    or through `ctx.instrument.<role>`". Here it forwards to the scheme the
    instrument binds, past the acquirer."""
    session_id, shipped = default_session(client)
    role = "scheme_access_product"
    scheme = _named_product(shipped, roles_of(products_of(shipped)[SHIPPED_INSTRUMENTS[0]])[role])
    body = preview(client, session_id, channel_kit(pattern=pattern, destination_role=f"ctx.instrument.{role}"))
    document = proposed(body)
    purchase, refund, authorizations = MESSAGES[pattern]
    for instrument in SHIPPED_INSTRUMENTS:
        assert delivered(document, NEW_CHANNEL[1], purchase, instrument) == {SHIPPED_PURCHASE}
        assert delivered(document, NEW_CHANNEL[1], refund, instrument) == {SHIPPED_REFUND}
        assert SHIPPED_ACQUIRER not in _arrivals(document, NEW_CHANNEL[1], purchase, instrument)
        assert scheme in _arrivals(document, NEW_CHANNEL[1], purchase, instrument)
        for message in authorizations:
            assert delivered(document, NEW_CHANNEL[1], message, instrument), message
    assert body["valid"] is True and body["route_mismatches"] == []


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c22_with_no_channel_left_the_channel_to_the_acquirer_reads_the_ids_the_acquirer_profile_declares(
        client: TestClient, pattern: str) -> None:
    """Spec 97, second source of candidates for a channel that forwards to an
    existing product: "when there are none, the incoming ids that product's
    profile declares and whose path ends at an instrument under one of that
    issuer profile's ids for the same direction"."""
    session_id, _shipped = default_session(client)
    removed = apply(client, session_id, op("delete_product", product_id=SHIPPED_CHANNEL, on_reference="cascade"))
    assert SHIPPED_CHANNEL not in products_of(proposed(removed)) and removed["valid"] is True

    body = preview(client, session_id, channel_to_acquirer_kit(pattern=pattern))
    purchase, refund, _authorizations = MESSAGES[pattern]
    for instrument in SHIPPED_INSTRUMENTS:
        assert delivered(proposed(body), NEW_CHANNEL[1], purchase, instrument) == {SHIPPED_PURCHASE}
        assert delivered(proposed(body), NEW_CHANNEL[1], refund, instrument) == {SHIPPED_REFUND}
    assert body["route_mismatches"] == []


# ======================================================================
# Criterion 23. With two different candidate ids, each of those kits fails
# the preview and lists both. With an id given by the author, that id is
# used.
# ======================================================================

OTHER_PURCHASE = "Card-Purchase"
OTHER_REFUND = "Card-Refund"
OTHER_ISSUER = ("vendor_delta", "prod_prepaid_delta", "delta_card_pipeline")
SIDE_CHANNEL = ("vendor_side_merchants", "prod_side_acceptance", "side_acceptance_pipeline")


def _a_second_route_delivers_other_ids(client: TestClient, session_id: str) -> None:
    """A second channel that forwards straight to the instrument under ids of
    its own: the routes of the draft now deliver two purchase ids and two
    refund ids."""
    apply(client, session_id, channel_kit(SIDE_CHANNEL, outgoing_intent_ids={"Spend": OTHER_PURCHASE,
                                                                             "Return": OTHER_REFUND}))


def _a_second_issuer_profile_posts_on_other_ids(client: TestClient, session_id: str) -> None:
    """A second issuer whose profile posts on ids of its own: the issuer
    profiles of the draft now post on two purchase ids and two refund ids."""
    apply(client, session_id, issuer_kit(OTHER_ISSUER, spend_intent_id=OTHER_PURCHASE,
                                         refund_intent_id=OTHER_REFUND))


OTHER_PRESENTMENT = "Other-Presentment"
OTHER_REFUND_PRESENTMENT = "Other-Refund-Presentment"


def _a_second_channel_sends_the_acquirer_other_ids(client: TestClient, session_id: str) -> None:
    """A second channel that forwards to the shipped acquirer under ids of
    its own: existing channels now send it two purchase ids and two refund
    ids."""
    apply(client, session_id, channel_to_acquirer_kit(
        SIDE_CHANNEL, outgoing_intent_ids={"Spend": OTHER_PRESENTMENT, "Return": OTHER_REFUND_PRESENTMENT}))


def test_c23_two_delivered_ids_fail_the_issuer_kit_and_it_lists_both(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    _a_second_route_delivers_other_ids(client, session_id)

    refused = refusal(client, session_id, issuer_kit())
    assert_asks_to_choose(refused, "spend_intent_id", [SHIPPED_PURCHASE, OTHER_PURCHASE])
    assert_asks_to_choose(refused, "refund_intent_id", [SHIPPED_REFUND, OTHER_REFUND])

    # One of the two given: only the other is still asked for.
    refused = refusal(client, session_id, issuer_kit(spend_intent_id=SHIPPED_PURCHASE))
    assert_asks_to_choose(refused, "refund_intent_id", [SHIPPED_REFUND, OTHER_REFUND])
    assert not names(refused, "spend_intent_id")


@pytest.mark.parametrize("given", [
    (SHIPPED_PURCHASE, OTHER_REFUND),            # one candidate of each route
    ("Own-Purchase", "Own-Refund"),              # no candidate at all
])
def test_c23_the_issuer_kit_uses_the_ids_the_author_gives(client: TestClient, given: tuple[str, str]) -> None:
    session_id, _shipped = default_session(client)
    _a_second_route_delivers_other_ids(client, session_id)
    body = preview(client, session_id, issuer_kit(spend_intent_id=given[0], refund_intent_id=given[1]))
    assert purchase_ids(proposed(body), NEW_ISSUER[2]) == {given[0]}
    assert refund_ids(proposed(body), NEW_ISSUER[2]) == {given[1]}


def test_c23_an_id_the_author_gives_is_used_also_when_the_document_gives_one_answer(client: TestClient) -> None:
    """Spec 97: "an id the author gives is always used"."""
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, issuer_kit(spend_intent_id=OTHER_PURCHASE, refund_intent_id=OTHER_REFUND))
    assert purchase_ids(proposed(body), NEW_ISSUER[2]) == {OTHER_PURCHASE}
    assert refund_ids(proposed(body), NEW_ISSUER[2]) == {OTHER_REFUND}

    body = preview(client, session_id, channel_kit(outgoing_intent_ids={"Spend": OTHER_PURCHASE,
                                                                        "Return": OTHER_REFUND}))
    for instrument in SHIPPED_INSTRUMENTS:
        assert delivered(proposed(body), NEW_CHANNEL[1], "Spend", instrument) == {OTHER_PURCHASE}
        assert delivered(proposed(body), NEW_CHANNEL[1], "Return", instrument) == {OTHER_REFUND}


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c23_two_issuer_profiles_fail_the_channel_kit_to_the_instrument_and_it_lists_both(
        client: TestClient, pattern: str) -> None:
    session_id, _shipped = default_session(client)
    _a_second_issuer_profile_posts_on_other_ids(client, session_id)
    purchase, refund, _authorizations = MESSAGES[pattern]

    refused = refusal(client, session_id, channel_kit(pattern=pattern))
    assert_asks_to_choose(refused, f"outgoing_intent_ids.{purchase}", [SHIPPED_PURCHASE, OTHER_PURCHASE])
    assert_asks_to_choose(refused, f"outgoing_intent_ids.{refund}", [SHIPPED_REFUND, OTHER_REFUND])

    # With the ids given by the author, they are the ids the channel forwards under.
    body = preview(client, session_id, channel_kit(
        pattern=pattern, outgoing_intent_ids={purchase: OTHER_PURCHASE, refund: OTHER_REFUND}))
    for instrument in (*SHIPPED_INSTRUMENTS, OTHER_ISSUER[1]):
        assert delivered(proposed(body), NEW_CHANNEL[1], purchase, instrument) == {OTHER_PURCHASE}
        assert delivered(proposed(body), NEW_CHANNEL[1], refund, instrument) == {OTHER_REFUND}


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c23_two_ids_sent_to_the_acquirer_fail_the_channel_kit_to_it_and_it_lists_both(
        client: TestClient, pattern: str) -> None:
    session_id, shipped = default_session(client)
    _a_second_channel_sends_the_acquirer_other_ids(client, session_id)
    purchase, refund, _authorizations = MESSAGES[pattern]
    instrument = SHIPPED_INSTRUMENTS[0]
    shipped_purchase = _arrivals(shipped, SHIPPED_CHANNEL, "Spend-Clearing", instrument)[SHIPPED_ACQUIRER]
    shipped_refund = _arrivals(shipped, SHIPPED_CHANNEL, "Return-Clearing", instrument)[SHIPPED_ACQUIRER]
    assert len(shipped_purchase) == 1 and len(shipped_refund) == 1

    refused = refusal(client, session_id, channel_to_acquirer_kit(pattern=pattern))
    assert_asks_to_choose(refused, f"outgoing_intent_ids.{purchase}", [*shipped_purchase, OTHER_PRESENTMENT])
    assert_asks_to_choose(refused, f"outgoing_intent_ids.{refund}", [*shipped_refund, OTHER_REFUND_PRESENTMENT])

    # With the ids given by the author, the acquirer receives the messages under them.
    given = {purchase: next(iter(shipped_purchase)), refund: "Own-Refund-Presentment"}
    body = preview(client, session_id, channel_to_acquirer_kit(pattern=pattern, outgoing_intent_ids=given))
    for message, intent_id in given.items():
        assert _arrivals(proposed(body), NEW_CHANNEL[1], message, instrument)[SHIPPED_ACQUIRER] == {intent_id}


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c23_two_issuer_profiles_fail_the_four_party_kit_and_it_lists_both(client: TestClient, pattern: str) -> None:
    session_id, _shipped = default_session(client)
    _a_second_issuer_profile_posts_on_other_ids(client, session_id)
    purchase, refund, _authorizations = MESSAGES[pattern]

    refused = refusal(client, session_id, new_four_party_kit(pattern=pattern))
    assert_asks_to_choose(refused, "instrument_intents.spend", [SHIPPED_PURCHASE, OTHER_PURCHASE])
    assert_asks_to_choose(refused, "instrument_intents.refund", [SHIPPED_REFUND, OTHER_REFUND])

    # With the ids given by the author, they are the ids the path delivers.
    body = preview(client, session_id, new_four_party_kit(
        pattern=pattern, instrument_intents={"spend": SHIPPED_PURCHASE, "refund": OTHER_REFUND}))
    for instrument in (*SHIPPED_INSTRUMENTS, OTHER_ISSUER[1]):
        assert delivered(proposed(body), NEW_CHANNEL[1], purchase, instrument) == {SHIPPED_PURCHASE}
        assert delivered(proposed(body), NEW_CHANNEL[1], refund, instrument) == {OTHER_REFUND}


def test_c23_a_named_instrument_profile_gives_the_four_party_kit_its_ids(client: TestClient) -> None:
    """Spec 97, candidates of `kit_four_party_card_path`: "the ids of
    `instrument_profile_id` when given". "A named `instrument_profile_id`
    with no candidate still fails the preview"."""
    session_id, _shipped = default_session(client)
    _a_second_issuer_profile_posts_on_other_ids(client, session_id)
    body = preview(client, session_id, new_four_party_kit(instrument_profile_id=OTHER_ISSUER[2]))
    assert delivered(proposed(body), NEW_CHANNEL[1], "Spend", OTHER_ISSUER[1]) == {OTHER_PURCHASE}
    assert delivered(proposed(body), NEW_CHANNEL[1], "Return", OTHER_ISSUER[1]) == {OTHER_REFUND}

    # A profile that posts no purchase and no refund gives no candidate.
    refused = refusal(client, session_id, new_four_party_kit(instrument_profile_id="funding_rail_pipeline"))
    assert refused["reason"] == "missing_argument", refused
    assert names(refused, "instrument_intents.spend") and names(refused, "instrument_intents.refund")


def test_c23_two_selectors_for_a_role_the_routes_read_fail_the_issuer_kit_and_it_lists_both(
        client: TestClient) -> None:
    """Spec 97 §Roles read from the instrument: without exactly one distinct
    selector "the preview fails with `missing_argument`, naming the role and
    listing the candidates"; with the author's selector, that one is used."""
    session_id, shipped = default_session(client)
    role = "scheme_access_product"
    first = roles_of(products_of(shipped)[SHIPPED_INSTRUMENTS[0]])[role]
    second = {"product_id": "prod_scheme_access_b"}
    # A second scheme, and one shipped instrument bound to it.
    setup = apply(client, session_id,
                  op("clone_vendor", vendor_id="vendor_scheme", new_vendor_id="vendor_scheme_b",
                     product_id_map={"prod_scheme_access": second["product_id"]}),
                  op("set_role_binding", product_id=SHIPPED_INSTRUMENTS[1], role=role, selector=second))
    assert setup["valid"] is True, error_codes(setup)

    refused = refusal(client, session_id, issuer_kit())
    assert_asks_to_choose(refused, f"instrument_roles.{role}", [first, second])

    body = preview(client, session_id, issuer_kit(instrument_roles={role: second}))
    assert roles_of(products_of(proposed(body))[NEW_ISSUER[1]])[role] == second
    assert body["valid"] is True and body["route_mismatches"] == []
    # The route to the new instrument now runs through the second scheme.
    assert second["product_id"] in _arrivals(proposed(body), SHIPPED_CHANNEL, "Spend-Clearing", NEW_ISSUER[1])


def test_c23_with_no_route_the_issuer_kit_reads_the_ids_of_the_other_issuer_profiles(client: TestClient) -> None:
    """Spec 97, candidates of `kit_prepaid_issuer`: the ids routes deliver;
    "when there are none, the ids of the issuer profiles other instruments
    bind". "No candidate leaves the kit's own suggestion"."""
    session_id = open_session(client, template=BLANK)["session_id"]
    bank, rail = kit_world()[:2]
    apply(client, session_id, bank)
    apply(client, session_id, rail)
    second = ("v_issuer_two", "p_card_two", "issuer_two_profile")

    # No route and no other issuer: the kit's own suggestion, shown as such.
    alone = preview(client, session_id, issuer_kit(K_ISSUER, rail=K_RAIL[1], bank=K_BANK[1]))
    (suggested_purchase,) = purchase_ids(proposed(alone), K_ISSUER[2])
    (suggested_refund,) = refund_ids(proposed(alone), K_ISSUER[2])
    for argument, value in (("spend_intent_id", suggested_purchase), ("refund_intent_id", suggested_refund)):
        assert [note for note in alone["notes"] if names(note, argument) and names(note, value)], (
            f"the preview does not show the suggestion used for {argument}")

    # One other issuer profile: its ids are read.
    apply(client, session_id, issuer_kit(K_ISSUER, rail=K_RAIL[1], bank=K_BANK[1],
                                         spend_intent_id=OTHER_PURCHASE, refund_intent_id=OTHER_REFUND))
    read = preview(client, session_id, issuer_kit(second, rail=K_RAIL[1], bank=K_BANK[1]))
    assert purchase_ids(proposed(read), second[2]) == {OTHER_PURCHASE} != {suggested_purchase}
    assert refund_ids(proposed(read), second[2]) == {OTHER_REFUND}
    assert [note for note in read["notes"] if names(note, "spend_intent_id") and names(note, K_ISSUER[2])], (
        "the preview does not say which profile spend_intent_id was read from")

    # Two issuer profiles that post on different ids: the author must choose.
    apply(client, session_id, issuer_kit(second, rail=K_RAIL[1], bank=K_BANK[1],
                                         spend_intent_id="Third-Purchase", refund_intent_id="Third-Refund"))
    refused = refusal(client, session_id, issuer_kit(("v_issuer_three", "p_card_three", "issuer_three_profile"),
                                                     rail=K_RAIL[1], bank=K_BANK[1]))
    assert_asks_to_choose(refused, "spend_intent_id", [OTHER_PURCHASE, "Third-Purchase"])
    assert_asks_to_choose(refused, "refund_intent_id", [OTHER_REFUND, "Third-Refund"])


# ======================================================================
# Criterion 24. A batch that leaves a mismatch previews successfully and
# reports it in `route_mismatches[]`. A batch that creates a mismatched pair
# and repairs it later in the same batch reports none. An unrelated edit on
# either shipped world reports none, and so does building a world only from
# kits with default ids.
# ======================================================================


# Ids the shipped path uses between the acquirer and the scheme. The loader
# knows them (ADR-0008 decision 102: a posting `trigger_id` is an intent or an
# outgoing intent of some profile), and no route delivers them to an
# instrument.
ELSEWHERE_PURCHASE = "Purchase-Clearing-Scheme"
ELSEWHERE_REFUND = "Refund-Clearing-Scheme"


def _mismatching_issuer() -> dict[str, Any]:
    """The new issuer posts on ids the default world declares and that no
    route delivers to an instrument."""
    return issuer_kit(customer_cash=C21_OPENING, spend_intent_id=ELSEWHERE_PURCHASE,
                      refund_intent_id=ELSEWHERE_REFUND)


def test_c24_a_batch_that_leaves_a_mismatch_previews_and_reports_it(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, _mismatching_issuer())

    # One entry for each money-moving message of the shipped channel at the
    # new instrument; the authorizations are not mismatches.
    assert len(body["route_mismatches"]) == 2, body["route_mismatches"]
    (purchase,) = mismatches_naming(body, "Spend-Clearing")
    (refund,) = mismatches_naming(body, "Return-Clearing")
    assert not mismatches_naming(body, "Spend-Authorization") and not mismatches_naming(body, "Return-Authorization")
    # "An entry names the channel, the instrument, the message, the id that
    # arrives, the ids the profile posts on, and the consequence."
    for entry, arriving, posted, consequence in (
            (purchase, SHIPPED_PURCHASE, ELSEWHERE_PURCHASE, "the purchase does not lower the balance"),
            (refund, SHIPPED_REFUND, ELSEWHERE_REFUND, "the refund does not raise")):
        assert names(entry, SHIPPED_CHANNEL), entry
        assert names(entry, NEW_ISSUER[1]), entry
        assert names(entry, arriving), entry
        assert names(entry, posted), entry
        assert names(entry, consequence), entry
    # The shipped instruments are not part of it.
    for card in SHIPPED_INSTRUMENTS:
        assert not mismatches_naming(body, card)
    # It replaces the note `instrument_intent_unhandled`.
    assert not [note for note in body["notes"] if names(note, "instrument_intent_unhandled")]


def test_c24_the_report_is_no_validation_code_and_does_not_change_valid(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    matching = preview(client, session_id, issuer_kit(customer_cash=C21_OPENING))
    mismatching = preview(client, session_id, _mismatching_issuer())
    assert matching["route_mismatches"] == [] and mismatching["route_mismatches"]

    assert mismatching["valid"] is True and matching["valid"] is True
    assert error_codes(mismatching) == [] == error_codes(matching)
    assert sorted(warning_codes(mismatching)) == sorted(warning_codes(matching))
    for entry in mismatching["validation"]["errors"] + mismatching["validation"]["warnings"]:
        assert not names(entry, ELSEWHERE_PURCHASE) and not names(entry, ELSEWHERE_REFUND)


def test_c24_ids_no_profile_declares_are_the_loaders_error_beside_the_report(client: TestClient) -> None:
    """An issuer that posts on ids no profile of the world declares or
    forwards. The preview is not refused and reports the mismatch as before.
    The loader also reports `E_FEE_TRIGGER_UNKNOWN` for the posting trigger
    (ADR-0008 decision 102), so the draft is invalid and is not exported: that
    is the loader's answer, not the report's."""
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, issuer_kit(customer_cash=C21_OPENING, spend_intent_id=OTHER_PURCHASE,
                                                  refund_intent_id=OTHER_REFUND))
    assert len(body["route_mismatches"]) == 2, body["route_mismatches"]
    assert mismatches_naming(body, "Spend-Clearing", NEW_ISSUER[1], SHIPPED_PURCHASE, OTHER_PURCHASE)
    assert mismatches_naming(body, "Return-Clearing", NEW_ISSUER[1], SHIPPED_REFUND, OTHER_REFUND)
    assert body["valid"] is False and error_codes(body) == ["E_FEE_TRIGGER_UNKNOWN"]

    state = confirm(client, session_id, body["preview_id"])
    assert state["valid"] is False and state["exportable"] is False
    with pytest.raises(ConfigValidationError) as raised:
        load_config_from_string(state["document"]["yaml_text"])
    assert raised.value.code == "E_FEE_TRIGGER_UNKNOWN"


def test_c24_the_report_blocks_neither_confirm_nor_export(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, _mismatching_issuer())
    assert body["route_mismatches"]

    state = confirm(client, session_id, body["preview_id"])
    assert state["valid"] is True and state["exportable"] is True and state["export_blockers"] == []
    assert NEW_ISSUER[1] in products_of(state["document"]["parsed"])

    config, _warnings = load_config_from_string(export_text(client, session_id))
    assert NEW_ISSUER[0] in {vendor.vendor_id for vendor in config.world.vendor_agents}


async def test_c24_the_consequence_the_report_names_is_what_the_simulation_does(client: TestClient) -> None:
    """The reported route, run: the cleared purchase reaches the new card
    under the id the shipped route delivers, the card's profile posts on
    another id, and the Pop's `customer_funds` there does not fall."""
    session_id, _shipped = default_session(client)
    _linked_new_issuer(client, session_id, spend_intent_id=ELSEWHERE_PURCHASE, refund_intent_id=ELSEWHERE_REFUND)

    engine = engine_for(export_text(client, session_id))
    card = NEW_ISSUER[1]
    await run_tick(engine)                                   # tick 1: authorization
    events = await run_tick(engine)                          # tick 2: the clearing
    cleared = arrivals_at(events, card, SHIPPED_PURCHASE, pop_id=POP, origin_product_id=SHIPPED_CHANNEL)
    assert total(cleared) > 0, "a purchase cleared at the new card"
    assert customer_postings(events, card, POP) == ([], [])
    assert ledger_row(engine, card, POP) == C21_OPENING, "the purchase did not lower the balance"


def test_c24_a_mismatch_made_and_repaired_in_one_batch_is_not_reported_issuer_side(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    make = issuer_kit(spend_intent_id=OTHER_PURCHASE, refund_intent_id=OTHER_REFUND)
    repair_purchase = op("update_posting_rule", pipeline_profile_id=NEW_ISSUER[2], trigger_id=OTHER_PURCHASE,
                         new_trigger_id=SHIPPED_PURCHASE)
    repair_refund = op("update_posting_rule", pipeline_profile_id=NEW_ISSUER[2], trigger_id=OTHER_REFUND,
                       new_trigger_id=SHIPPED_REFUND)

    assert len(preview(client, session_id, make)["route_mismatches"]) == 2
    repaired = preview(client, session_id, make, repair_purchase, repair_refund)
    assert repaired["route_mismatches"] == []
    assert purchase_ids(proposed(repaired), NEW_ISSUER[2]) == {SHIPPED_PURCHASE}

    # Repairing one direction leaves the other, and only the other, reported.
    half = preview(client, session_id, make, repair_purchase)
    assert len(half["route_mismatches"]) == 1 and mismatches_naming(half, "Return-Clearing", NEW_ISSUER[1])


def test_c24_a_mismatch_made_and_repaired_in_one_batch_is_not_reported_channel_side(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    make = channel_kit(outgoing_intent_ids={"Spend": OTHER_PURCHASE, "Return": OTHER_REFUND})
    repair = [op("update_destination", pipeline_profile_id=NEW_CHANNEL[2], intent_id="Spend", index=0,
                 new_outgoing_intent_id=SHIPPED_PURCHASE),
              op("update_destination", pipeline_profile_id=NEW_CHANNEL[2], intent_id="Return", index=0,
                 new_outgoing_intent_id=SHIPPED_REFUND)]

    made = preview(client, session_id, make)
    # A purchase and a refund at each of the two shipped instruments.
    assert len(made["route_mismatches"]) == 4
    for card in SHIPPED_INSTRUMENTS:
        assert len(mismatches_naming(made, NEW_CHANNEL[1], card)) == 2

    repaired = preview(client, session_id, make, *repair)
    assert repaired["route_mismatches"] == []
    assert repaired["valid"] is True


def _unrelated_edits(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Edits that change no channel, instrument or path: the seed, the label
    of a vendor, the label of a Pop, control defaults."""
    return [
        op("set_scenario", seed=7),
        op("update_vendor", vendor_id=document["world"]["vendor_agents"][0]["vendor_id"], vendor_label="Renamed"),
        op("update_pop", pop_id=document["world"]["pops"][0]["pop_id"], pop_label="Renamed"),
        op("set_control_defaults", accepting_onboard=False),
    ]


@pytest.mark.parametrize("world", sorted(SHIPPED_FILES))
def test_c24_an_unrelated_edit_on_a_shipped_world_reports_none(client: TestClient, world: str) -> None:
    state = open_session(client, yaml_text=SHIPPED_FILES[world].read_text(encoding="utf-8"))
    session_id = state["session_id"]
    assert state["valid"] is True
    edits = _unrelated_edits(state["document"]["parsed"])
    for edit in edits:
        body = preview(client, session_id, edit)
        assert body["route_mismatches"] == [], (world, edit, body["route_mismatches"])
    whole = apply(client, session_id, *edits)
    assert whole["route_mismatches"] == [] and whole["valid"] is True


@pytest.mark.parametrize("world", sorted(SHIPPED_FILES))
def test_c24_an_edit_of_any_party_of_a_shipped_world_reports_none(client: TestClient, world: str) -> None:
    """The shipped worlds hold no mismatch: a batch that changes a product
    of a route would say one again (see the next test), and says none."""
    state = open_session(client, yaml_text=SHIPPED_FILES[world].read_text(encoding="utf-8"))
    session_id = state["session_id"]
    for product_id in products_of(state["document"]["parsed"]):
        body = preview(client, session_id, op("update_product", product_id=product_id, product_label="Relabelled"))
        assert body["route_mismatches"] == [], (world, product_id, body["route_mismatches"])


def test_c24_an_unrelated_party_added_to_the_default_world_reports_none(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, op(
        "kit_custodian_bank", vendor_id="vendor_second_bank", product_id="prod_second_bank",
        pipeline_profile_id="second_bank_pipeline", cash_opening_amount=0.0))
    assert body["route_mismatches"] == [] and body["valid"] is True


def test_c24_a_mismatch_of_the_draft_is_said_again_only_when_its_route_is_changed(client: TestClient) -> None:
    """Spec 97: "the list holds the mismatches the batch introduced and those
    on a route whose channel, instrument, or path the batch created or
    changed"."""
    session_id, _shipped = default_session(client)
    apply(client, session_id, _mismatching_issuer())

    # Not introduced by the batch, and its route untouched: not reported.
    for edit in (op("set_scenario", seed=7),
                 op("update_vendor", vendor_id="vendor_funding_row", vendor_label="Renamed"),
                 op("update_product", product_id=SHIPPED_INSTRUMENTS[0], product_label="Relabelled")):
        assert preview(client, session_id, edit)["route_mismatches"] == [], edit

    # The batch changes the channel, the instrument, or a party on the path.
    for product_id in (SHIPPED_CHANNEL, NEW_ISSUER[1], SHIPPED_ACQUIRER):
        body = preview(client, session_id, op("update_product", product_id=product_id, product_label="Relabelled"))
        assert len(body["route_mismatches"]) == 2, (product_id, body["route_mismatches"])
        assert mismatches_naming(body, "Spend-Clearing", NEW_ISSUER[1], SHIPPED_PURCHASE, ELSEWHERE_PURCHASE)
        assert body["valid"] is True


def test_c24_a_change_of_an_issuer_profile_or_of_a_hop_that_breaks_a_shipped_route_is_reported(
        client: TestClient) -> None:
    """Mismatches a batch introduces on routes that already exist."""
    session_id, _shipped = default_session(client)

    # The shipped issuer profile posts a purchase on another id: both shipped cards.
    body = preview(client, session_id, op("update_posting_rule", pipeline_profile_id=SHIPPED_ISSUER_PROFILE,
                                          trigger_id=SHIPPED_PURCHASE, new_trigger_id="Purchase-Other"))
    assert len(body["route_mismatches"]) == 2
    for card in SHIPPED_INSTRUMENTS:
        (entry,) = mismatches_naming(body, SHIPPED_CHANNEL, card, "Spend-Clearing")
        assert names(entry, SHIPPED_PURCHASE) and names(entry, "Purchase-Other")
        assert names(entry, "the purchase does not lower the balance")

    # The refund posting is deleted: the profile posts a refund on no id.
    body = preview(client, session_id, op("delete_posting_rule", pipeline_profile_id=SHIPPED_ISSUER_PROFILE,
                                          trigger_id=SHIPPED_REFUND))
    assert len(body["route_mismatches"]) == 2
    for card in SHIPPED_INSTRUMENTS:
        (entry,) = mismatches_naming(body, SHIPPED_CHANNEL, card, "Return-Clearing")
        assert names(entry, SHIPPED_REFUND) and names(entry, "the refund does not raise")

    # The last hop delivers the purchase under another id. The batch also
    # leaves a hard error (a fee is triggered by the old id): the preview
    # still succeeds and still reports the routes.
    body = preview(client, session_id, op("update_destination", pipeline_profile_id="processor_services_pipeline",
                                          intent_id="Purchase-Clearing-Processor", index=0,
                                          new_outgoing_intent_id="Purchase-Renamed"))
    assert body["valid"] is False and "E_FEE_TRIGGER_UNKNOWN" in error_codes(body)
    assert len(body["route_mismatches"]) == 2
    for card in SHIPPED_INSTRUMENTS:
        (entry,) = mismatches_naming(body, SHIPPED_CHANNEL, card, "Spend-Clearing")
        assert names(entry, "Purchase-Renamed") and names(entry, SHIPPED_PURCHASE)


def test_c24_a_message_that_also_arrives_under_a_posted_id_is_not_a_mismatch(client: TestClient) -> None:
    """Spec 97: a mismatch is a route on which "none of the ids it arrives
    under is among that issuer profile's ids for the same direction"."""
    session_id, _shipped = default_session(client)
    body = preview(client, session_id, op("add_destination", pipeline_profile_id="processor_services_pipeline",
                                          intent_id="Purchase-Clearing-Processor", destination_role="ctx.instrument",
                                          outgoing_intent_id="Purchase-Copy"))
    assert delivered(proposed(body), SHIPPED_CHANNEL, "Spend-Clearing", SHIPPED_INSTRUMENTS[0]) == {
        SHIPPED_PURCHASE, "Purchase-Copy"}
    assert body["route_mismatches"] == []


def test_c24_a_channel_that_does_not_accept_the_instruments_class_makes_no_route(client: TestClient) -> None:
    """Spec 97: a route runs "from a channel to an instrument whose class the channel accepts"."""
    session_id, _shipped = default_session(client)
    other_ids = {"Spend": OTHER_PURCHASE, "Return": OTHER_REFUND}
    accepting = channel_kit(outgoing_intent_ids=other_ids)
    assert len(preview(client, session_id, accepting)["route_mismatches"]) == 4

    not_accepting = channel_kit(outgoing_intent_ids=other_ids)
    not_accepting["args"]["accepted_instrument_classes"] = ["GenericProduct"]
    assert preview(client, session_id, not_accepting)["route_mismatches"] == []


def test_c24_a_batch_that_repairs_or_removes_a_mismatch_of_the_draft_does_not_report_it(client: TestClient) -> None:
    session_id, _shipped = default_session(client)
    apply(client, session_id, channel_kit(outgoing_intent_ids={"Spend": OTHER_PURCHASE, "Return": OTHER_REFUND}))

    # The purchase is repaired; the refund of the changed channel is still wrong and is said again.
    body = preview(client, session_id, op("update_destination", pipeline_profile_id=NEW_CHANNEL[2], intent_id="Spend",
                                          index=0, new_outgoing_intent_id=SHIPPED_PURCHASE))
    assert len(body["route_mismatches"]) == 2
    assert not mismatches_naming(body, OTHER_PURCHASE)
    for card in SHIPPED_INSTRUMENTS:
        assert mismatches_naming(body, NEW_CHANNEL[1], card, OTHER_REFUND)

    # The channel is deleted with its vendor: no route is left to report.
    body = preview(client, session_id, op("delete_vendor", vendor_id=NEW_CHANNEL[0], on_reference="cascade"))
    assert NEW_CHANNEL[1] not in products_of(proposed(body))
    assert body["route_mismatches"] == []


@pytest.mark.parametrize("issuer_first", [True, False], ids=["issuer_then_path", "path_then_issuer"])
@pytest.mark.parametrize("path", ["four_party", "channel"])
@pytest.mark.parametrize("pattern", PATTERNS)
def test_c24_a_world_built_only_from_kits_with_default_ids_reports_none(
        client: TestClient, pattern: str, path: str, issuer_first: bool) -> None:
    calls = kit_world(pattern=pattern, path=path, issuer_first=issuer_first)

    # One kit a batch: no step reports a mismatch.
    session_id = open_session(client, template=BLANK)["session_id"]
    for call in calls:
        body = apply(client, session_id, call)
        assert body["route_mismatches"] == [], (call["op"], body["route_mismatches"])
    assert body["valid"] is True, error_codes(body)

    # The route exists and the issuer profile posts on what it delivers.
    document = get_state(client, session_id)["document"]["parsed"]
    purchase, refund, _authorizations = MESSAGES[pattern]
    assert delivered(document, K_CHANNEL[1], purchase, K_ISSUER[1]) == purchase_ids(document, K_ISSUER[2]) != set()
    assert delivered(document, K_CHANNEL[1], refund, K_ISSUER[1]) == refund_ids(document, K_ISSUER[2]) != set()

    # The same world as one batch reports none either.
    whole = preview(client, open_session(client, template=BLANK)["session_id"], *calls)
    assert whole["route_mismatches"] == [] and whole["valid"] is True


# ======================================================================
# Criterion 25. A world built only from kits with `kit_four_party_card_path`
# loads. Running it pays net purchase settlement from the issuer's
# settlement claim into the scheme container, and pays a net refund back.
# Omitting `scheme.settlement_opening_amount` is refused as a missing money
# fact. The preview names the three new money rows.
# ======================================================================


def _scheme_parts(document: dict[str, Any]) -> tuple[dict, dict, str, dict, dict]:
    """(scheme product, scheme profile, its container ref, purchase demand, refund demand)."""
    product = products_of(document)[K_SCHEME[1]]
    profile = profile_of(document, K_SCHEME[2])
    (container_row,) = profile["value_container_construction"]
    demands = demands_of(profile)
    (purchase,) = [d for d in demands if d["debtor_role"] == "ctx.instrument"]
    (refund,) = [d for d in demands if d["creditor_role"] == "ctx.instrument"]
    return product, profile, container_row["container_ref"], purchase, refund


def scheme_invoices(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The settlement-demand invoices between the scheme and another party."""
    invoices = events_of(events, "invoice_transaction_event", invoice_category="settlement_demand")
    return [invoice for invoice in invoices
            if K_SCHEME[1] in (invoice["creditor_product_id"], invoice["debtor_product_id"])]


def _issuer_settlement_claim(document: dict[str, Any]) -> tuple[str, str, str]:
    """(custodian product, its deposit container, the issuer's settlement claim_ref)."""
    issuer = products_of(document)[K_ISSUER[1]]
    claim = issuer["settlement_claim_ref"]
    custodian = _named_product(document, roles_of(issuer)[claim["custodian_role"]])
    (deposits,) = [c["container_ref"] for c in profile_of(document, K_BANK[2])["value_container_construction"]
                   if "{ctx.holder}" in c["path_pattern"]]
    return custodian, deposits, claim["claim_ref"]


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c25_a_world_built_only_from_kits_with_the_four_party_path_loads(client: TestClient, pattern: str) -> None:
    session_id = build_kit_world(client, pattern=pattern)
    state = get_state(client, session_id)
    assert state["valid"] is True and state["exportable"] is True, state["validation"]["errors"]

    text = export_text(client, session_id)
    config, warnings = load_config_from_string(text)          # the simulation loader accepts it
    assert [w.code for w in warnings] == []
    assert {vendor.vendor_id for vendor in config.world.vendor_agents} == {
        K_BANK[0], K_RAIL[0], K_ISSUER[0], K_CHANNEL[0], K_ACQUIRER[0], K_SCHEME[0], K_PROCESSOR[0]}
    assert client.post("/validate", json={"yaml_text": text}).json()["valid"] is True


@pytest.mark.parametrize("pattern", PATTERNS)
async def test_c25_net_purchase_settlement_is_paid_from_the_issuers_settlement_claim_into_the_scheme_container(
        client: TestClient, pattern: str) -> None:
    """5,000.00 of purchases and 500.00 of refunds a day: the scheme is owed 4,500.00 net."""
    session_id = build_kit_world(client, pattern=pattern, refund_ratio=0.1, scheme_opening=1000.0)
    text = export_text(client, session_id)
    document = yaml.safe_load(text)
    _product, _profile, scheme_container, purchase_demand, refund_demand = _scheme_parts(document)
    custodian, deposits, claim_ref = _issuer_settlement_claim(document)
    engine = engine_for(text)

    def scheme_cash() -> float:
        return container(engine, K_SCHEME[1], scheme_container)

    def claim() -> float:
        return container(engine, custodian, deposits, holder_id=K_ISSUER[1], claim_ref=claim_ref)

    assert scheme_cash() == 1000.0 and claim() == 50000.0
    if pattern == "dual_message":                              # tick 1 only authorizes
        events = await run_tick(engine)
        assert events_of(events, "settlement_demand_event") == []
        assert scheme_cash() == 1000.0

    scheme_before, claim_before, ledger_before = scheme_cash(), claim(), ledger_row(engine, K_ISSUER[1], K_POP)
    events = await run_tick(engine)

    # The two demands accrue on the money-moving messages, for their whole amounts.
    accrued = events_of(events, "settlement_demand_event")
    (bought,) = [d for d in accrued if d["settlement_demand_id"] == purchase_demand["settlement_demand_id"]]
    (returned,) = [d for d in accrued if d["settlement_demand_id"] == refund_demand["settlement_demand_id"]]
    assert (bought["creditor_product_id"], bought["debtor_product_id"]) == (K_SCHEME[1], K_ISSUER[1])
    assert (returned["creditor_product_id"], returned["debtor_product_id"]) == (K_ISSUER[1], K_SCHEME[1])
    assert money(bought["amount"]) == 5000.0 and money(returned["amount"]) == 500.0
    assert bought["netting"] is True and returned["netting"] is True

    # One invoice for the net: the issuer owes the scheme 4,500.00.
    (invoice,) = scheme_invoices(events)
    assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == (K_SCHEME[1], K_ISSUER[1])
    assert money(invoice["amount"]) == 4500.0

    # It is paid in the same tick, from the issuer's settlement claim at its
    # correspondent into the scheme's container.
    (resolution,) = events_of(events, "settlement_resolution_event", invoice_id=invoice["invoice_id"])
    assert resolution["final_status"] == "paid" and money(resolution["settled_amount"]) == 4500.0
    (leg,) = payment_legs(events, resolution["transfer_ids"])
    assert leg["status"] == "executed" and money(leg["amount"]) == 4500.0
    assert (leg["source_product_id"], leg["source_container_ref"]) == (custodian, deposits)
    assert (leg["source_holder_id"], leg["source_claim_ref"]) == (K_ISSUER[1], claim_ref)
    assert (leg["destination_product_id"], leg["destination_container_ref"]) == (K_SCHEME[1], scheme_container)
    assert leg["destination_holder_id"] is None

    # The stocks: the scheme container holds 4,500.00 more. The claim took
    # the purchase (5,000.00), gave the refund (500.00) and paid the net.
    assert scheme_cash() == pytest.approx(scheme_before + 4500.0, abs=0.005)
    assert claim() == pytest.approx(claim_before + 5000.0 - 500.0 - 4500.0, abs=0.005)
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(ledger_before - 5000.0 + 500.0, abs=0.005)
    assert not [r for r in events_of(events, "settlement_resolution_event") if r["final_status"] != "paid"]
    assert not [t for t in events_of(events, "value_transfer_event") if t["status"] != "executed"]


async def test_c25_a_net_refund_is_paid_back_from_the_scheme_container_into_the_issuers_settlement_claim(
        client: TestClient) -> None:
    """A dual-message channel that captures a quarter of what it authorizes,
    and a Pop that returns as much as it buys: 1,250.00 of purchases and
    5,000.00 of refunds clear a day, so the scheme owes the issuer 3,750.00."""
    session_id = build_kit_world(client, pattern="dual_message", capture_rate=0.25, refund_ratio=1.0,
                                 scheme_opening=10000.0)
    text = export_text(client, session_id)
    document = yaml.safe_load(text)
    _product, _profile, scheme_container, _purchase_demand, _refund_demand = _scheme_parts(document)
    custodian, deposits, claim_ref = _issuer_settlement_claim(document)
    engine = engine_for(text)

    def scheme_cash() -> float:
        return container(engine, K_SCHEME[1], scheme_container)

    def claim() -> float:
        return container(engine, custodian, deposits, holder_id=K_ISSUER[1], claim_ref=claim_ref)

    await run_tick(engine)                                     # tick 1: authorizations
    assert scheme_cash() == 10000.0 and claim() == 50000.0
    ledger_before = ledger_row(engine, K_ISSUER[1], K_POP)
    events = await run_tick(engine)                            # tick 2: clearings

    (invoice,) = scheme_invoices(events)
    assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == (K_ISSUER[1], K_SCHEME[1])
    assert money(invoice["amount"]) == 3750.0

    (resolution,) = events_of(events, "settlement_resolution_event", invoice_id=invoice["invoice_id"])
    assert resolution["final_status"] == "paid" and money(resolution["settled_amount"]) == 3750.0
    (leg,) = payment_legs(events, resolution["transfer_ids"])
    assert leg["status"] == "executed" and money(leg["amount"]) == 3750.0
    assert (leg["source_product_id"], leg["source_container_ref"]) == (K_SCHEME[1], scheme_container)
    assert leg["source_holder_id"] is None
    assert (leg["destination_product_id"], leg["destination_container_ref"]) == (custodian, deposits)
    assert (leg["destination_holder_id"], leg["destination_claim_ref"]) == (K_ISSUER[1], claim_ref)

    # The scheme container paid the net refund. The claim gave the refunds to
    # the Pop's balance (5,000.00), took the purchases (1,250.00) and received the net.
    assert scheme_cash() == pytest.approx(10000.0 - 3750.0, abs=0.005)
    assert claim() == pytest.approx(50000.0 - 5000.0 + 1250.0 + 3750.0, abs=0.005)
    assert ledger_row(engine, K_ISSUER[1], K_POP) == pytest.approx(ledger_before + 5000.0 - 1250.0, abs=0.005)
    assert not [r for r in events_of(events, "settlement_resolution_event") if r["final_status"] != "paid"]
    assert not [t for t in events_of(events, "value_transfer_event") if t["status"] != "executed"]


async def test_c25_an_optional_scheme_fee_is_received_in_the_same_container(client: TestClient) -> None:
    """Spec 97: "the `fee` policy receives an optional scheme fee". A fee of
    0.1% of each purchase, paid by the instrument: 5.00 a day, beside the
    4,500.00 of net purchase settlement."""
    session_id = build_kit_world(client, scheme_opening=1000.0,
                                 scheme_more={"fee": {"amount_percentage": 0.001, "payer_role": "ctx.instrument"}})
    text = export_text(client, session_id)
    document = yaml.safe_load(text)
    _product, profile, scheme_container, _purchase_demand, _refund_demand = _scheme_parts(document)
    custodian, deposits, _settlement_claim = _issuer_settlement_claim(document)
    fee_claim = products_of(document)[K_ISSUER[1]]["fee_claim_ref"]["claim_ref"]
    (fee,) = [fee for sequence in profile["fee_sequences"] for fee in sequence["fees"]]
    engine = engine_for(text)
    fee_claim_before = container(engine, custodian, deposits, holder_id=K_ISSUER[1], claim_ref=fee_claim)

    events = await run_tick(engine)
    (accrued,) = events_of(events, "fee_accrual_event", fee_id=fee["fee_id"])
    assert money(accrued["fee_amount"]) == 5.0
    (resolution,) = events_of(events, "settlement_resolution_event", invoice_category="fee")
    assert resolution["final_status"] == "paid" and money(resolution["settled_amount"]) == 5.0
    (leg,) = payment_legs(events, resolution["transfer_ids"])
    assert (leg["destination_product_id"], leg["destination_container_ref"]) == (K_SCHEME[1], scheme_container)
    assert (leg["source_holder_id"], leg["source_claim_ref"]) == (K_ISSUER[1], fee_claim)

    assert container(engine, K_SCHEME[1], scheme_container) == pytest.approx(1000.0 + 4500.0 + 5.0, abs=0.005)
    assert container(engine, custodian, deposits, holder_id=K_ISSUER[1], claim_ref=fee_claim) == pytest.approx(
        fee_claim_before - 5.0, abs=0.005)


def test_c25_omitting_the_scheme_settlement_opening_is_refused_as_a_missing_money_fact(client: TestClient) -> None:
    session_id = open_session(client, template=BLANK)["session_id"]
    calls = kit_world(scheme_opening=None)
    for call in calls[:3]:
        apply(client, session_id, call)

    refused = refusal(client, session_id, calls[3])
    assert refused["reason"] == "missing_money_fact", refused
    assert names(refused, "scheme.settlement_opening_amount"), refused

    # Refused the same way inside one batch that builds the whole world.
    refused = refusal(client, open_session(client, template=BLANK)["session_id"], *calls)
    assert refused["reason"] == "missing_money_fact" and names(refused, "scheme.settlement_opening_amount")

    # "0 is allowed."
    body = preview(client, session_id, kit_world(scheme_opening=0.0)[3])
    product, _profile, scheme_container, _purchase, _refund = _scheme_parts(proposed(body))
    (row,) = [r for r in product["pipeline_role_bindings"]["value_container_balances"]
              if r["container_ref"] == scheme_container]
    assert row["opening_amount"] == 0


def test_c25_the_scheme_takes_no_receipt_opening_amount_and_no_receipt_container_name(client: TestClient) -> None:
    """Spec 97: on the scheme of this kit `settlement_opening_amount`
    "replaces `receipt_opening_amount`, and the container name replaces
    `receipt_container_ref`"."""
    session_id = open_session(client, template=BLANK)["session_id"]
    for call in kit_world()[:3]:
        apply(client, session_id, call)
    refused = refusal(client, session_id, kit_world(scheme_more={"receipt_opening_amount": 5.0})[3])
    assert names(refused, "receipt_opening_amount"), refused
    refused = refusal(client, session_id, kit_world(scheme_more={"names": {"receipt_container_ref": "vault"}})[3])
    assert names(refused, "receipt_container_ref"), refused
    # It does not stand in for the required fact either.
    refused = refusal(client, session_id, kit_world(scheme_opening=None,
                                                    scheme_more={"receipt_opening_amount": 5.0})[3])
    assert refused["reason"] in ("missing_money_fact", "unknown_argument"), refused


def test_c25_the_preview_names_the_three_new_money_rows(client: TestClient) -> None:
    session_id = open_session(client, template=BLANK)["session_id"]
    calls = kit_world(scheme_opening=2500.0)
    for call in calls[:3]:
        apply(client, session_id, call)
    body = preview(client, session_id, calls[3])
    _product, _profile, scheme_container, purchase_demand, refund_demand = _scheme_parts(proposed(body))

    rows = {}
    for row_name in ("Scheme settlement container", "Purchase settlement", "Refund settlement"):
        matching = [fact for fact in body["money_facts"] if fact["amount"] == row_name]
        assert len(matching) == 1, (
            f"{row_name!r} is named {len(matching)} times in {[fact['amount'] for fact in body['money_facts']]}")
        rows[row_name] = matching[0]
        # A kit that moves or opens money names the profile and field, the
        # holder, the opening amount, the payment source and the runtime resolution.
        for key in ("profile_and_field", "holder", "payment_source", "runtime_resolution"):
            assert isinstance(matching[0][key], str) and matching[0][key].strip(), (row_name, key)
        assert "opening_amount" in matching[0]

    opening = rows["Scheme settlement container"]
    assert names(opening["profile_and_field"], K_SCHEME[2]) and names(opening["profile_and_field"], scheme_container)
    assert names(opening["profile_and_field"], "value_container_balances")
    assert names(opening["holder"], K_SCHEME[1])
    assert opening["opening_amount"]["amount"] == 2500.0, "the amount the author gave"
    assert names(opening["payment_source"], "settlement_demand")

    purchase = rows["Purchase settlement"]
    assert names(purchase["profile_and_field"], K_SCHEME[2])
    assert names(purchase["profile_and_field"], purchase_demand["settlement_demand_id"])
    assert names(purchase["holder"], K_SCHEME[1]) and names(purchase["holder"], "instrument")
    assert purchase["opening_amount"] is None, "none at authoring"
    assert names(purchase["payment_source"], "settlement claim")
    assert names(purchase["runtime_resolution"], scheme_container)

    refund = rows["Refund settlement"]
    assert names(refund["profile_and_field"], K_SCHEME[2])
    assert names(refund["profile_and_field"], refund_demand["settlement_demand_id"])
    assert names(refund["holder"], K_SCHEME[1]) and names(refund["holder"], "instrument")
    assert refund["opening_amount"] is None, "none at authoring"
    assert names(refund["payment_source"], scheme_container)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_c25_the_scheme_profile_carries_the_two_demands_one_container_and_both_policies(
        client: TestClient, pattern: str) -> None:
    """Spec 97 §Settlement in the four-party kit, clause by clause."""
    session_id = build_kit_world(client, pattern=pattern, scheme_opening=1000.0)
    document = get_state(client, session_id)["document"]["parsed"]
    product, profile, scheme_container, purchase_demand, refund_demand = _scheme_parts(document)
    purchase, refund, authorizations = MESSAGES[pattern]

    # Trigger: the id under which the scheme receives the money-moving message.
    at_scheme = {message: _arrivals(document, K_CHANNEL[1], message, K_ISSUER[1])[K_SCHEME[1]]
                 for message in (purchase, refund, *authorizations)}
    assert set(purchase_demand["trigger_ids"]) == at_scheme[purchase] != set()
    assert set(refund_demand["trigger_ids"]) == at_scheme[refund] != set()
    for message in authorizations:                          # an authorization settles nothing
        assert not at_scheme[message] & (set(purchase_demand["trigger_ids"]) | set(refund_demand["trigger_ids"]))

    # Creditor and debtor: the scheme's own product role and ctx.instrument.
    own_role = purchase_demand["creditor_role"]
    assert roles_of(product)[own_role].get("product_id") == K_SCHEME[1], "the role names the scheme's product"
    assert purchase_demand["debtor_role"] == "ctx.instrument"
    assert (refund_demand["creditor_role"], refund_demand["debtor_role"]) == ("ctx.instrument", own_role)

    # Both: the whole amount, netted, one set of dates suggested same_day, no non-payment sequence.
    assert len(demands_of(profile)) == 2
    for demand in (purchase_demand, refund_demand):
        assert demand["amount_percentage"] == 1.0 and demand["netting"] is True
        assert demand["invoice_issue_date_policy"] == "same_day" and demand["payment_due_date_policy"] == "same_day"
        assert not demand.get("non_payment_sequence")
    for key in ("invoice_issue_date_policy", "invoice_issue_date_offset_days",
                "payment_due_date_policy", "payment_due_date_offset_days"):
        assert purchase_demand.get(key) == refund_demand.get(key), key

    # One container that is not context-scoped, opened with the given amount,
    # and a settlement_demand and a fee payment policy sourced from it.
    (container_row,) = profile["value_container_construction"]
    assert "{ctx." not in container_row["path_pattern"]
    (opening,) = product["pipeline_role_bindings"]["value_container_balances"]
    assert (opening["container_ref"], opening["opening_amount"]) == (scheme_container, 1000.0)
    policies = {policy["applies_to_category"]: policy for policy in profile["settlement_payment_policies"]}
    assert set(policies) == {"settlement_demand", "fee"} and len(profile["settlement_payment_policies"]) == 2
    for policy in policies.values():
        assert policy["source_container_ref"] == scheme_container and not policy.get("source_claim")

    # The acquirer and the processor settle nothing.
    assert demands_of(profile_of(document, K_ACQUIRER[2])) == []
    assert demands_of(profile_of(document, K_PROCESSOR[2])) == []


def test_c25_the_settlement_dates_and_the_scheme_names_may_be_given(client: TestClient) -> None:
    session_id = open_session(client, template=BLANK)["session_id"]
    given_names = {"settlement_container_ref": "scheme_vault", "demand_sequence_id": "scheme_demands",
                   "purchase_demand_id": "sd_bought", "refund_demand_id": "sd_returned"}
    dates = {"invoice_issue_date_policy": "next_day_plus_x", "invoice_issue_date_offset_days": 0,
             "payment_due_date_policy": "next_day_plus_x", "payment_due_date_offset_days": 2}
    calls = kit_world(scheme_more={"names": given_names}, settlement=dates)
    for call in calls:
        body = apply(client, session_id, call)
    assert body["valid"] is True, error_codes(body)

    document = get_state(client, session_id)["document"]["parsed"]
    _product, profile, scheme_container, purchase_demand, refund_demand = _scheme_parts(document)
    assert scheme_container == "scheme_vault"
    assert [s["sequence_id"] for s in profile["settlement_demand_sequences"]] == ["scheme_demands"]
    assert purchase_demand["settlement_demand_id"] == "sd_bought"
    assert refund_demand["settlement_demand_id"] == "sd_returned"
    for demand in (purchase_demand, refund_demand):         # both share the dates, so that they net
        for key, value in dates.items():
            assert demand[key] == value, (demand["settlement_demand_id"], key)
        assert demand["netting"] is True
    load_config_from_string(export_text(client, session_id))


def test_c25_the_channel_kit_and_the_path_sink_kit_alone_author_no_settlement(client: TestClient) -> None:
    session_id = open_session(client, template=BLANK)["session_id"]
    calls = kit_world(path="channel")
    for call in calls:
        apply(client, session_id, call)
    sink = op("kit_path_sink", vendor_id="v_sink", product_id="p_sink", pipeline_profile_id="sink_profile",
              forwards=[{"intent_id": "Sink-Purchase", "outgoing_intent_id": "Purchase"}],
              destination_role="ctx.instrument")
    apply(client, session_id, sink)
    document = get_state(client, session_id)["document"]["parsed"]
    for profile_id in (K_CHANNEL[2], "sink_profile"):
        profile = profile_of(document, profile_id)
        assert demands_of(profile) == [], profile_id
        assert not profile.get("settlement_demand_sequences"), profile_id


def test_c25_a_second_product_on_the_scheme_vendor_keeps_the_contracts_valid(client: TestClient) -> None:
    """Spec 97: "naming the scheme's product role keeps the contracts valid
    if that vendor later gets a second product
    (`E_INVOICE_PARTY_PRODUCT_MISSING`)"."""
    session_id = build_kit_world(client)
    body = preview(client, session_id,
                   op("create_profile", pipeline_profile_id="spare_profile"),
                   op("create_product", vendor_id=K_SCHEME[0], product_id="p_scheme_other",
                      product_label="Second scheme product", product_class="SinkProduct",
                      pipeline_profile_id="spare_profile"))
    assert "E_INVOICE_PARTY_PRODUCT_MISSING" not in error_codes(body), body["validation"]["errors"]
    assert body["valid"] is True, body["validation"]["errors"]
    assert not [fix for fix in body["companion_fixes"] if fix["code"] == "E_INVOICE_PARTY_PRODUCT_MISSING"]


# ======================================================================
# Criterion 26. `add_fee` triggered by `Onboard` on a kit-built issuer
# profile gives a document the loader accepts.
# ======================================================================

ONBOARD_FEE = "fee_card_issue"


def _onboard_fee(profile_id: str, own_role: str, own_product_role: str) -> list[dict[str, Any]]:
    """A card-issue fee of 1.00 a person, charged by the issuer to the Pop."""
    return [
        op("add_fee_sequence", pipeline_profile_id=profile_id, sequence_id="issue_fees"),
        op("add_fee", pipeline_profile_id=profile_id, sequence_id="issue_fees", fee_id=ONBOARD_FEE,
           trigger_ids=["Onboard"], beneficiary_role=own_role, beneficiary_product_role=own_product_role,
           payer_role="ctx.pop", invoice_issue_date_policy="same_day", payment_due_date_policy="same_day",
           settlement_value_date_policy="same_day", count_cost={"amount": 1.0, "currency": "USD"}),
    ]


def _own_roles(document: dict[str, Any], product_id: str) -> tuple[str, str]:
    """(the role the product binds to its vendor, the role it binds to itself)."""
    product = products_of(document)[product_id]
    (agent_role,) = [role for role, selector in roles_of(product).items()
                     if selector == {"agent_id": product["vendor_id"]}]
    (product_role,) = [role for role, selector in roles_of(product).items()
                       if selector.get("product_id") == product_id]
    return agent_role, product_role


def test_c26_the_kit_built_issuer_profile_declares_a_terminal_onboard_intent(client: TestClient) -> None:
    """Spec 97 §Kits: the issuer profile carries "a terminal `Onboard` intent"."""
    in_kit_world = profile_of(get_state(client, build_kit_world(client))["document"]["parsed"], K_ISSUER[2])
    session_id, _shipped = default_session(client)
    on_default_world = profile_of(proposed(preview(client, session_id, issuer_kit())), NEW_ISSUER[2])
    for profile in (in_kit_world, on_default_world):
        (onboard,) = [intent for intent in profile["transaction_intents"] if intent["intent_id"] == "Onboard"]
        assert not onboard.get("destinations"), "the Onboard intent is terminal"


@pytest.mark.parametrize("world", ["kit_world", "default_world"])
def test_c26_add_fee_triggered_by_onboard_gives_a_document_the_loader_accepts(client: TestClient, world: str) -> None:
    if world == "kit_world":
        session_id, profile_id, product_id = build_kit_world(client), K_ISSUER[2], K_ISSUER[1]
    else:
        session_id, profile_id, product_id = default_session(client)[0], NEW_ISSUER[2], NEW_ISSUER[1]
        apply(client, session_id, issuer_kit())
    document = get_state(client, session_id)["document"]["parsed"]

    body = apply(client, session_id, *_onboard_fee(profile_id, *_own_roles(document, product_id)))
    assert "E_FEE_TRIGGER_UNKNOWN" not in error_codes(body)
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]

    config, _warnings = load_config_from_string(export_text(client, session_id))
    (profile,) = [p for p in config.pipeline.pipeline_profiles if p.pipeline_profile_id == profile_id]
    (fee,) = [fee for sequence in profile.fee_sequences for fee in sequence.fees if fee.fee_id == ONBOARD_FEE]
    assert fee.trigger_ids == ["Onboard"]


def test_c26_the_loader_knows_the_onboard_trigger_with_or_without_the_declared_intent(client: TestClient) -> None:
    """Since ADR-0008 decision 102 the loader matches a trigger against the
    Pop root ids too, so the same fee on the same profile without its
    `Onboard` intent also loads. The kit still declares the intent, as spec 97
    §Kits says (the test above)."""
    session_id = build_kit_world(client)
    document = get_state(client, session_id)["document"]["parsed"]
    body = preview(client, session_id,
                   op("delete_intent", pipeline_profile_id=K_ISSUER[2], intent_id="Onboard"),
                   *_onboard_fee(K_ISSUER[2], *_own_roles(document, K_ISSUER[1])))
    assert body["valid"] is True and error_codes(body) == [], body["validation"]["errors"]
    load_config_from_string(body["document"]["yaml_text"])


async def test_c26_the_fee_accrues_when_the_pop_onboards_to_the_kit_built_card(client: TestClient) -> None:
    """The accepted document, run: 1,000 persons, none onboarded, a tenth of
    them apply a day, and the issuer has no onboarding friction."""
    session_id = build_kit_world(client, daily_onboard=0.1, onboarded=0)
    document = get_state(client, session_id)["document"]["parsed"]
    apply(client, session_id, *_onboard_fee(K_ISSUER[2], *_own_roles(document, K_ISSUER[1])))

    engine = engine_for(export_text(client, session_id))
    events = await run_tick(engine)
    (onboarded,) = events_of(events, "action_outcome", intent_kind="Onboard", pop_id=K_POP, product_id=K_ISSUER[1])
    assert onboarded["status"] == "accepted" and onboarded["accepted_pop_count"] == 100
    accrued = events_of(events, "fee_accrual_event", fee_id=ONBOARD_FEE)
    assert accrued, "the fee did not accrue on Onboard"
    assert {a["trigger_id"] for a in accrued} == {"Onboard"}
    assert {a["product_id"] for a in accrued} == {K_ISSUER[1]}
    assert total(accrued, "fee_amount") == 100.0, "1.00 for each of the 100 persons onboarded"
    assert {(a["creditor_product_id"], a["debtor_agent_id"]) for a in accrued} == {(K_ISSUER[1], K_POP)}
