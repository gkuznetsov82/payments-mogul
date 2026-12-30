"""Channel-directed spend, Stage 1 (ADR-0005; handoff 77 acceptance criteria 1-24).

Specs: 33 §Channel-directed spend and chained routing, 31 §Channel-directed
spend contracts, 40 §Channel-directed spend extension, 50 §Channel-directed
spend validation set, 52 §Channel-directed spend fields.

Stage 2 (handoff 78) replaced the Stage 1 "single clearing message" rule with
channel message patterns; `single_message` keeps the Stage 1 behavior (spec 33
§Stage 2 §Single message). These tests therefore run against a single-message
world derived from the shipped fixture: the card channel set to
`single_message`, and the fixture's second (QR) channel and Pop removed.
Dual-message behavior is covered by tests/test_message_patterns.py.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing):
    Pop --Spend / Return--> channel --> acquirer --> scheme --> processor --> issuer
"""

from __future__ import annotations

import asyncio
import copy
import tempfile
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"

CHANNEL = ("vendor_merchants_row", "prod_card_acceptance")
ACQUIRER = ("vendor_acquirer_row", "prod_acquiring")
SCHEME = ("vendor_scheme", "prod_scheme_access")
PROCESSOR = ("vendor_processor", "prod_processor_services")
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
ROUTE = [CHANNEL, ACQUIRER, SCHEME, PROCESSOR, ISSUER]
SPEND_CHAIN = ["Spend", "Purchase-Presentment", "Purchase-Clearing-Scheme",
               "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer"]
RETURN_CHAIN = ["Return", "Refund-Presentment", "Refund-Clearing-Scheme",
                "Refund-Clearing-Processor", "Refund-Clearing-Issuer"]
STAGE_EVENTS = {"fee_accrual_event", "settlement_demand_event",
                "posting_entry_event", "value_transfer_event"}
# Stage 3 (handoff 79) added funding and onboarding traffic to every tick:
# these triggers belong to Load / Withdraw / Onboard chains, not to a spend.
FUNDING_TRIGGERS = {"Load", "Load-Funding", "Withdraw", "Withdraw-Payout", "Onboard", "Card-Issue",
                    "fee_processor_card_issue", "fee_funding_rail_load"}
SPEND_ROOTS = ("Spend", "Return")
NEW_HARD_CODES = {
    "E_INVALID_PRODUCT_CLASS", "E_CHANNEL_ACCEPTANCE_INVALID",
    "E_CHANNEL_LINK_TARGET_MISSING", "E_CHANNEL_LINK_CLASS_INVALID",
    "E_CHANNEL_LINK_DUPLICATE", "E_CHANNEL_SHARE_INVALID",
    "E_PIPELINE_ROLE_NAME_RESERVED", "E_PIPELINE_CONTEXT_REF_INVALID",
    "E_PIPELINE_CONTEXT_REF_UNRESOLVED", "E_PIPELINE_ROUTE_CYCLE",
}
NEW_WARNING_CODES = {"W_POP_NO_CHANNEL_LINKS", "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT",
                     "W_SPEND_ROUTE_MISSES_INSTRUMENT"}


# ---------------------------------------------------------------- helpers

def _shipped_fixture_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


# Stage 5 (handoff 81): spend is one root per spending need. The Stage 1
# tests reason about one Spend per tick and channel, so the Pop of these
# worlds declares a single need whose avg_ticket (22.5 / 1.2) keeps the Stage 1
# count: demand count = pop_count x daily_active x 1.2.
ONE_NEED = {"geography": "domestic", "category": "grocery", "presence": "in_person",
            "share": 1.0, "avg_ticket": 18.75}
CHANNEL_NEEDS = {
    "served_needs": [{"geography": "domestic", "category": "grocery", "presence": "in_person"}],
    "coding_table": {"grocery": {"mcc": "5411", "threeds_rate": 0.0},
                     "default": {"mcc": "5999", "threeds_rate": 0.2}},
}


def _txn_rate(pop) -> float:
    """Transactions per active person per tick under the single need."""
    return pop.daily_transact_amount / pop.spending_needs[0].avg_ticket


def _single_message_world(data: dict) -> dict:
    """Reduce the shipped fixture to its Stage 1 shape: one Pop with one
    spending need, one `single_message` card channel, same route."""
    channel = next(p for v in data["world"]["vendor_agents"] for p in v["products"]
                   if p["product_id"] == CHANNEL[1])
    channel["message_pattern"] = "single_message"
    channel.pop("capture_delay_days", None)
    channel.pop("capture_rate", None)
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != "vendor_qr_row"]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    data["world"]["pops"][0]["spending_needs"] = [dict(ONE_NEED)]
    return data


def _yaml_data() -> dict:
    return _single_message_world(_shipped_fixture_data())


_STAGE1_DIR = Path(tempfile.mkdtemp(prefix="pm_stage1_"))
STAGE1_FIXTURE = _STAGE1_DIR / "v3_single_message.yaml"
STAGE1_FIXTURE.write_text(yamlio.dump(_yaml_data()), encoding="utf-8")


def _write_tmp(tmp_path, data: dict, name: str = "cfg.yaml") -> Path:
    p = tmp_path / name
    p.write_text(yamlio.dump(data), encoding="utf-8")
    return p


def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    return next(p for p in _vendor(data, vendor_id)["products"] if p["product_id"] == product_id)


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _engine_for(path: Path) -> SimulationEngine:
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    return eng


async def _drain(q: asyncio.Queue, timeout: float = 0.0) -> list[dict]:
    """Every envelope already queued. The tick that produced them was awaited
    to the end and the queue is unbounded, so nothing is still in flight;
    waiting on a timeout only made each call cost the timeout."""
    out: list[dict] = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            return out


async def _run_ticks(eng: SimulationEngine, n: int) -> list[dict]:
    q = eng.subscribe()
    for _ in range(n):
        await eng._run_one_tick(next_day_mode=True)
    return await _drain(q)


def _intents(events: list[dict]) -> list[dict]:
    return [e["data"] for e in events if e["event"] == "transaction_intent_event"]


def _outcomes(events: list[dict], kind: str | None = None) -> list[dict]:
    """Transact outcomes of the spend and refund roots (Stage 3's Load and
    Withdraw outcomes excluded unless `kind` names them)."""
    out = [e["data"] for e in events if e["event"] == "action_outcome"
           and e["data"]["action_type"] == "Transact"]
    if kind is not None:
        return [o for o in out if o["intent_kind"] == kind]
    return [o for o in out if o["intent_kind"] in SPEND_ROOTS]


def _outcomes_all(events: list[dict], kind: str | None = None) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "action_outcome"]
    if kind is not None:
        out = [o for o in out if o["intent_kind"] == kind]
    return out


def _spend_stage_events(events: list[dict]) -> list[dict]:
    return [e for e in events if e["event"] in STAGE_EVENTS
            and e["data"].get("trigger_id") not in FUNDING_TRIGGERS]


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _add_second_channel(data: dict, product_id: str = "prod_qr_acceptance",
                        accepted=("RetailPayment-Card-Prepaid",), share: float = 0.4) -> None:
    """Add a second channel product on a new RoTW vendor and link the Pop to it."""
    data["world"]["vendor_agents"].append({
        "vendor_id": "vendor_qr_row",
        "vendor_label": "QR Merchants (RoTW)",
        "operational": True,
        "products": [{
            "product_id": product_id,
            "product_label": "QR Acceptance",
            "product_class": "SinkChannelProduct",
            "accepted_instrument_classes": list(accepted),
            "message_pattern": "single_message",
            **copy.deepcopy(CHANNEL_NEEDS),
            "pipeline_profile_id": "card_acceptance_pipeline",
            "pipeline_role_bindings": {
                "entity_roles": {
                    "self_agent": {"agent_id": "vendor_qr_row"},
                    "self_product": {"product_id": product_id},
                    "acquirer_product": {"product_id": "prod_acquiring"},
                },
                "default_product_role": "self_product",
            },
        }],
    })
    _pop(data)["channel_links"].append({
        "vendor_id": "vendor_qr_row", "product_id": product_id,
        "known": True, "spend_share": share,
    })


def _add_second_issuer(data: dict, pop_id: str = "pop_beta") -> None:
    """Add vendor_beta with its own prepaid card on the same scheme and
    processor, and a Pop that holds only that card."""
    alpha = _product(data, *ISSUER)
    beta = copy.deepcopy(alpha)
    beta["product_id"] = "prod_prepaid_beta"
    beta["product_label"] = "Beta Prepaid Card"
    beta["pipeline_role_bindings"]["entity_roles"]["product_role"] = {"product_id": "prod_prepaid_beta"}
    beta["pipeline_role_bindings"]["entity_roles"]["self_agent"] = {"agent_id": "vendor_beta"}
    beta["pipeline_role_bindings"]["entity_roles"]["cardholder_counterparty"] = {"agent_id": "vendor_beta"}
    data["world"]["vendor_agents"].append({
        "vendor_id": "vendor_beta", "vendor_label": "Vendor Beta", "operational": True,
        "products": [beta],
    })
    pop = copy.deepcopy(_pop(data))
    pop["pop_id"] = pop_id
    pop["pop_label"] = "Beta Pop Segment"
    pop["pop_count"] = 4000
    link = copy.deepcopy(_pop(data)["product_links"][0])
    link.update({"vendor_id": "vendor_beta", "product_id": "prod_prepaid_beta", "onboarded_count": 0})
    pop["product_links"] = [link]
    data["world"]["pops"].append(pop)


# ================================================================ config and validation (1-4)

def test_default_config_loads_with_no_channel_warnings():
    """Criterion 1: the shipped default config (spec 40 §Stage 1 example) loads
    with no hard error and none of the spec 50 channel-directed warnings."""
    cfg, warns = load_config(DEFAULT_CONFIG)
    assert cfg.pipeline is not None and cfg.pipeline.is_runtime
    assert {w.code for w in warns} & NEW_WARNING_CODES == set()
    pop = cfg.world.pops[0]
    assert pop.channel_links and pop.channel_links[0].spend_share == 1.0
    classes = {p.product_class for v in cfg.world.vendor_agents for p in v.products}
    assert "SinkChannelProduct" in classes


def _case_invalid_accepted_class(d):
    _product(d, *CHANNEL)["accepted_instrument_classes"] = ["MysteryClass"]


def _case_acceptance_missing(d):
    del _product(d, *CHANNEL)["accepted_instrument_classes"]


def _case_acceptance_on_non_channel(d):
    _product(d, *ACQUIRER)["accepted_instrument_classes"] = ["RetailPayment-Card-Prepaid"]


def _case_link_target_missing(d):
    _pop(d)["channel_links"][0]["product_id"] = "prod_nowhere"


def _case_link_class_invalid(d):
    _pop(d)["channel_links"][0] = {"vendor_id": ACQUIRER[0], "product_id": ACQUIRER[1],
                                   "known": True, "spend_share": 1.0}


def _case_link_duplicate(d):
    _pop(d)["channel_links"].append(dict(_pop(d)["channel_links"][0]))


def _case_share_out_of_range(d):
    _pop(d)["channel_links"][0]["spend_share"] = 1.5


def _case_share_sum_exceeds_one(d):
    _add_second_channel(d, share=0.6)
    _pop(d)["channel_links"][0]["spend_share"] = 0.6


def _case_role_name_reserved(d):
    _product(d, *CHANNEL)["pipeline_role_bindings"]["entity_roles"]["ctx.acquirer"] = {
        "product_id": "prod_acquiring"}


def _case_context_ref_invalid(d):
    _profile(d, "acquiring_pipeline")["transaction_intents"][0]["destinations"][0][
        "destination_role"] = "ctx.bogus"


def _case_context_ref_unresolved_instrument_role(d):
    # The acquirer reaches the scheme through ctx.instrument.scheme_access_product.
    del _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["scheme_access_product"]


def _case_context_ref_unresolved_upstream_at_origin(d):
    # ctx.upstream is absent on the root at the origin product.
    # The channel receives the fee it issues in a container of its own, so
    # that the config violates only the rule under test (ADR-0008 decision
    # 85: a creditor with no receipt is `E_CREDITOR_RECEIPT_MISSING`).
    _profile(d, "card_acceptance_pipeline")["value_container_construction"] = [
        {"container_ref": "channel_fee_container",
         "path_pattern": "[Container][{self_product}][Fees]"}]
    _profile(d, "card_acceptance_pipeline")["settlement_payment_policies"] = [
        {"applies_to_category": "fee", "source_container_ref": "channel_fee_container"}]
    _profile(d, "card_acceptance_pipeline")["fee_sequences"] = [{
        "sequence_id": "channel_fees",
        "fees": [{
            "fee_id": "fee_channel_upstream",
            "trigger_ids": ["Spend"],
            "beneficiary_role": "self_agent",
            "payer_role": "ctx.upstream",
            "settlement_value_date_policy": "same_day",
            "amount_percentage": 0.01,
        }],
    }]


def _case_route_cycle(d):
    # Issuer forwards the clearing back upstream to the processor under the
    # processor's own incoming id; the processor forwards it to the issuer
    # again: (issuer, Purchase-Clearing-Issuer) is visited twice on one path.
    _profile(d, "prepaid_card_pipeline")["transaction_intents"].append({
        "intent_id": "Purchase-Clearing-Issuer",
        "destinations": [{
            "destination_role": "ctx.upstream",
            "outgoing_intent_id": "Purchase-Clearing-Processor",
            "value_date_policy": "same_day",
            "value_date_offset_days": 0,
            "amount_basis": "transaction_intent_amount",
            "currency_mode": "inherit",
            "routing_completion_mode": "synchronous",
        }],
    })


HARD_ERROR_CASES = [
    ("E_INVALID_PRODUCT_CLASS", _case_invalid_accepted_class),
    ("E_CHANNEL_ACCEPTANCE_INVALID", _case_acceptance_missing),
    ("E_CHANNEL_ACCEPTANCE_INVALID", _case_acceptance_on_non_channel),
    ("E_CHANNEL_LINK_TARGET_MISSING", _case_link_target_missing),
    ("E_CHANNEL_LINK_CLASS_INVALID", _case_link_class_invalid),
    ("E_CHANNEL_LINK_DUPLICATE", _case_link_duplicate),
    ("E_CHANNEL_SHARE_INVALID", _case_share_out_of_range),
    ("E_CHANNEL_SHARE_INVALID", _case_share_sum_exceeds_one),
    ("E_PIPELINE_ROLE_NAME_RESERVED", _case_role_name_reserved),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_context_ref_invalid),
    ("E_PIPELINE_CONTEXT_REF_UNRESOLVED", _case_context_ref_unresolved_instrument_role),
    ("E_PIPELINE_CONTEXT_REF_UNRESOLVED", _case_context_ref_unresolved_upstream_at_origin),
    ("E_PIPELINE_ROUTE_CYCLE", _case_route_cycle),
]


@pytest.mark.parametrize("code,mutate", HARD_ERROR_CASES,
                         ids=[f"{c}:{m.__name__}" for c, m in HARD_ERROR_CASES])
def test_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    """Criterion 2: each hard-error code of spec 50 §Channel-directed spend
    validation set is returned, exactly as written, by a config violating only
    that rule."""
    data = _yaml_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == code, exc.value.message


def test_every_new_hard_code_is_covered():
    assert {c for c, _ in HARD_ERROR_CASES} == NEW_HARD_CODES


def test_warning_pop_no_channel_links(tmp_path):
    """Criterion 3: W_POP_NO_CHANNEL_LINKS is returned without blocking."""
    data = _yaml_data()
    _pop(data)["channel_links"][0]["known"] = False
    cfg, warns = load_config(_write_tmp(tmp_path, data))
    assert "W_POP_NO_CHANNEL_LINKS" in {w.code for w in warns}


def test_warning_channel_no_eligible_instrument(tmp_path):
    """Criterion 3: W_CHANNEL_NO_ELIGIBLE_INSTRUMENT is returned without blocking."""
    data = _yaml_data()
    _product(data, *CHANNEL)["accepted_instrument_classes"] = ["GenericProduct"]
    cfg, warns = load_config(_write_tmp(tmp_path, data))
    assert "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT" in {w.code for w in warns}


@pytest.mark.asyncio
async def test_no_pipeline_section_pops_onboard_and_never_spend(tmp_path):
    """Criterion 3 (as changed by Stage 5, spec 31 §Stage 5): a config with
    no `pipeline` section loads with W_SPEND_ROUTE_MISSES_INSTRUMENT. Its
    Pops onboard; the instrument holds no balance, so its share of wallet is
    zero and no Spend is addressed to the channel at all: every need is
    absorbed by MAL out of own funds. Nothing is recorded on the route and
    no intent event is emitted."""
    data = _yaml_data()
    del data["pipeline"]
    for v in data["world"]["vendor_agents"]:
        for p in v["products"]:
            p.pop("pipeline_profile_id", None)
            p.pop("pipeline_role_bindings", None)
            for key in ("claims", "settlement_claim_ref", "fee_claim_ref"):
                p.pop(key, None)
            p.pop("balance_container_ref", None)
    # A custodian needs a profile; a world without a pipeline has no bank.
    data["world"]["vendor_agents"] = [
        v for v in data["world"]["vendor_agents"]
        if not any(p["product_class"] == "CustodianProduct" for p in v["products"])]
    _pop(data)["product_links"][0].update({"loads_per_month": 0, "opening_balance": 0.0})
    _pop(data)["own_funds"] = {"opening_amount": 10.0, "daily_income": 0.0}
    path = _write_tmp(tmp_path, data)
    cfg, warns = load_config(path)
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" in {w.code for w in warns}

    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    assert any(o["status"] == "accepted" for o in _outcomes_all(events, "Onboard"))
    assert _outcomes(events, "Spend") == [] and _outcomes(events, "Return") == []
    absorbed = _outcomes_all(events, "Absorb")
    assert absorbed and all(o["vendor_id"] == "MAL" and o["status"] == "success" for o in absorbed)
    snap = eng.build_snapshot()
    channel = snap["vendors"][CHANNEL[0]]["products"][CHANNEL[1]]
    issuer = snap["vendors"][ISSUER[0]]["products"][ISSUER[1]]
    assert channel["successful_transact_count"] == 0 and channel["authorized_transact_count"] == 0
    assert issuer["successful_transact_count"] == 0
    assert issuer["onboarded_pop_count"] > 0
    assert snap["pops"]["pop_main"]["mal_wallet_share"] == 1.0
    assert _intents(events) == [], "no executable pipeline: no intent events"


# ================================================================ routing (5-8)

@pytest.mark.asyncio
async def test_one_spend_produces_five_intent_events_sharing_one_root():
    """Criterion 5: the root at the channel plus one forwarded intent each to
    acquirer, scheme, processor and issuer, all executed, one root_intent_id."""
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    spend_intents = [i for i in _intents(events) if i["root_kind"] == "Spend"]
    assert len(spend_intents) == 5
    assert len({i["root_intent_id"] for i in spend_intents}) == 1
    assert [i["intent_id"] for i in spend_intents] == SPEND_CHAIN
    assert all(i["status"] == "executed" for i in spend_intents)
    assert spend_intents[0]["intent_stage"] == "original_incoming"
    assert all(i["intent_stage"] == "routed_outgoing" for i in spend_intents[1:])
    forwarding = [(i["product_id"], i["destination_product_id"]) for i in spend_intents[1:]]
    assert forwarding == [(ROUTE[k][1], ROUTE[k + 1][1]) for k in range(4)]


@pytest.mark.asyncio
async def test_return_produces_equivalent_five_events_over_refund_ids():
    """Criterion 6."""
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    ret_intents = [i for i in _intents(events) if i["root_kind"] == "Return"]
    assert len(ret_intents) == 5
    assert len({i["root_intent_id"] for i in ret_intents}) == 1
    assert [i["intent_id"] for i in ret_intents] == RETURN_CHAIN
    assert all(i["status"] == "executed" for i in ret_intents)
    spend_root = next(i for i in _intents(events) if i["root_kind"] == "Spend")
    assert ret_intents[0]["root_intent_id"] != spend_root["root_intent_id"]


@pytest.mark.asyncio
async def test_refund_substring_gets_no_special_treatment(tmp_path):
    """Criterion 7: only exact intent ids route. A channel entry named
    `Return-Refund-Contract` is not the Return contract: the Pop's `Return`
    finds no match and the channel is its terminal; a lookalike entry
    containing `refund` is never matched either."""
    data = _yaml_data()
    channel_profile = _profile(data, "card_acceptance_pipeline")
    ret = next(i for i in channel_profile["transaction_intents"] if i["intent_id"] == "Return")
    ret["intent_id"] = "Return-Refund-Contract"
    channel_profile["transaction_intents"].append({
        "intent_id": "Spend-refund-lookalike",
        "destinations": [dict(ret["destinations"][0], outgoing_intent_id="Lookalike-Presentment")],
    })
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 1)
    ids = [i["intent_id"] for i in _intents(events)]
    assert ids.count("Return") == 1, "Return root is emitted once and not forwarded"
    assert "Refund-Presentment" not in ids
    assert "Lookalike-Presentment" not in ids
    assert ids.count("Spend") == 1 and "Purchase-Presentment" in ids
    rets = _outcomes(events, "Return")
    assert rets and rets[0]["status"] == "success", "terminal channel still accepts the Return"


@pytest.mark.asyncio
async def test_deeper_route_with_extra_sink_hop_is_forwarded_end_to_end(tmp_path):
    """Criterion 8: a gateway sink between acquirer and scheme is forwarded and
    committed to any depth."""
    data = _yaml_data()
    data["world"]["vendor_agents"].append({
        "vendor_id": "vendor_gateway_row", "vendor_label": "Payment Gateway (RoTW)",
        "operational": True,
        "products": [{
            "product_id": "prod_gateway", "product_label": "Gateway",
            "product_class": "SinkProduct", "pipeline_profile_id": "gateway_pipeline",
            "pipeline_role_bindings": {"entity_roles": {
                "self_agent": {"agent_id": "vendor_gateway_row"},
                "self_product": {"product_id": "prod_gateway"},
            }, "default_product_role": "self_product"},
        }],
    })
    acq = _profile(data, "acquiring_pipeline")
    for intent in acq["transaction_intents"]:
        if intent["intent_id"] not in ("Purchase-Presentment", "Refund-Presentment"):
            continue
        dest = intent["destinations"][0]
        dest["destination_role"] = "gateway_product"
        dest["outgoing_intent_id"] = ("Purchase-Gateway" if intent["intent_id"] == "Purchase-Presentment"
                                      else "Refund-Gateway")
    _product(data, *ACQUIRER)["pipeline_role_bindings"]["entity_roles"]["gateway_product"] = {
        "product_id": "prod_gateway"}
    data["pipeline"]["pipeline_profiles"].append({
        "pipeline_profile_id": "gateway_pipeline",
        "transaction_intents": [
            {"intent_id": "Purchase-Gateway", "destinations": [{
                "destination_role": "ctx.instrument.scheme_access_product",
                "outgoing_intent_id": "Purchase-Clearing-Scheme",
                "value_date_policy": "same_day", "value_date_offset_days": 0,
                "amount_basis": "transaction_intent_amount", "currency_mode": "inherit",
                "routing_completion_mode": "synchronous"}]},
            {"intent_id": "Refund-Gateway", "destinations": [{
                "destination_role": "ctx.instrument.scheme_access_product",
                "outgoing_intent_id": "Refund-Clearing-Scheme",
                "value_date_policy": "same_day", "value_date_offset_days": 0,
                "amount_basis": "transaction_intent_amount", "currency_mode": "inherit",
                "routing_completion_mode": "synchronous"}]},
        ],
    })
    path = _write_tmp(tmp_path, data)
    _, warns = load_config(path)
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" not in {w.code for w in warns}
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    spend_intents = [i for i in _intents(events) if i["root_kind"] == "Spend"]
    assert [i["intent_id"] for i in spend_intents] == [
        "Spend", "Purchase-Presentment", "Purchase-Gateway", "Purchase-Clearing-Scheme",
        "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer"]
    assert all(i["status"] == "executed" for i in spend_intents)
    snap = eng.build_snapshot()
    accepted = _outcomes(events, "Spend")[0]["successful_txn_count"]
    for vid, pid in ROUTE + [("vendor_gateway_row", "prod_gateway")]:
        assert snap["vendors"][vid]["products"][pid]["successful_transact_count"] == accepted


# ================================================================ acceptance ratio (9-13)

def _fixed_issuer_friction(data: dict, f: float) -> None:
    _product(data, *ISSUER)["transaction_friction"] = {"min": f, "max": f}


@pytest.mark.asyncio
async def test_fixed_issuer_friction_scales_pop_result_path_and_events(tmp_path):
    """Criterion 9: with issuer friction fixed at f, a Spend for N and A
    returns N(1-f), A(1-f) to the Pop, commits that quantity on all five
    products and reports it on all five intent events."""
    f = 0.2
    data = _yaml_data()
    _fixed_issuer_friction(data, f)
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 1)
    pop = eng.model.pops["pop_main"]
    # Stage 5: demand is sized by pop_count, not by the onboarded stock.
    active = pop.pop_count * pop.daily_active
    n = active * _txn_rate(pop)
    a = active * pop.daily_transact_amount
    assert n > 0
    spend = _outcomes(events, "Spend")[0]
    assert spend["status"] == "success"
    assert spend["successful_txn_count"] == round(n * (1 - f))
    assert abs(_amount(spend["successful_total_amount"]) - a * (1 - f)) < 0.01
    assert spend["failed_txn_count"] == round(n * f)
    snap = eng.build_snapshot()
    for vid, pid in ROUTE:
        prod = snap["vendors"][vid]["products"][pid]
        assert prod["successful_transact_count"] == spend["successful_txn_count"], (vid, pid)
        assert abs(_amount(prod["successful_transact_amount"]) - a * (1 - f)) < 0.01, (vid, pid)
    for i in [i for i in _intents(events) if i["root_kind"] == "Spend"]:
        assert i["txn_count"] == spend["successful_txn_count"]
        assert abs(_amount(i["amount"]) - a * (1 - f)) < 0.01


@pytest.mark.asyncio
async def test_pop_outcome_and_root_event_agree_every_tick(tmp_path):
    """Criterion 10, with random issuer friction so the agreement is not trivial."""
    data = _yaml_data()
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 4)
    roots = {(i["tick_id"], i["pop_id"], i["root_kind"]): i
             for i in _intents(events) if i["intent_stage"] == "original_incoming"}
    checked = 0
    for o in _outcomes(events):
        root = roots[(o["tick_id"], o["pop_id"], o["intent_kind"])]
        assert root["txn_count"] == o["successful_txn_count"] + (
            o["failed_txn_count"] if root["status"] == "rejected" else 0)
        assert abs(_amount(root["amount"]) - _amount(o["successful_total_amount"])) < 0.01 or (
            root["status"] == "rejected")
        assert (root["status"] == "executed") == (o["status"] == "success")
        checked += 1
    assert checked >= 8


@pytest.mark.asyncio
@pytest.mark.parametrize("closed,expected_reason", [
    (PROCESSOR, "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"),
    (ACQUIRER, "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"),
    (SCHEME, "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"),
    (ISSUER, "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"),
    (CHANNEL, "TRANSACT_CLOSED"),
], ids=["processor", "acquirer", "scheme", "issuer", "channel"])
async def test_closing_any_product_on_the_route_fails_spend_at_channel(tmp_path, closed, expected_reason):
    """Criteria 11 + 12: closing transacting on any product fails the Spend at
    the channel in the same tick with the right reason; nothing is committed
    or emitted anywhere on the route. The Pop starts onboarded and funded with
    no onboarding or funding traffic (Stage 3 routes those through the
    processor and the issuer too), so the closed gate meets the spend alone."""
    data = _yaml_data()
    _pop(data)["daily_onboard"] = 0.0
    _pop(data)["product_links"][0].update({"onboarded_count": 1000, "loads_per_month": 0,
                                           "opening_balance": 1_000_000.0})
    eng = _engine_for(_write_tmp(tmp_path, data))
    eng.model.vendors[closed[0]].products[closed[1]].close_transacting()
    events = await _run_ticks(eng, 1)
    spends = _outcomes(events, "Spend")
    assert spends and spends[0]["status"] == "failure"
    assert spends[0]["reason_code"] == expected_reason
    assert spends[0]["successful_txn_count"] == 0 and spends[0]["failed_txn_count"] > 0
    assert _outcomes(events, "Return") == [], "no Return is generated for a rejected Spend"
    snap = eng.build_snapshot()
    for vid, pid in ROUTE:
        assert snap["vendors"][vid]["products"][pid]["successful_transact_count"] == 0
    assert _spend_stage_events(events) == []
    root = next(i for i in _intents(events) if i["intent_stage"] == "original_incoming"
                and i["root_kind"] == "Spend")
    assert root["status"] == "rejected" and root["reason_code"] == expected_reason
    assert root["txn_count"] == spends[0]["failed_txn_count"], "rejected root carries the requested quantity"
    assert all(i["status"] == "rejected" for i in _intents(events) if i["root_kind"] in SPEND_ROOTS)


@pytest.mark.asyncio
async def test_return_is_never_reduced_by_friction_and_only_stopped_by_gates(tmp_path):
    """Criterion 13."""
    data = _yaml_data()
    _fixed_issuer_friction(data, 0.25)
    path = _write_tmp(tmp_path, data)
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend")[0]
    ret = _outcomes(events, "Return")[0]
    ratio = _pop(data)["refund_to_purchase_ratio"]
    assert ret["status"] == "success" and ret["failed_txn_count"] == 0
    assert abs(_amount(ret["successful_total_amount"])
               - _amount(spend["successful_total_amount"]) * ratio) < 0.01
    ret_root = next(i for i in _intents(events) if i["root_kind"] == "Return")
    assert ret_root["status"] == "executed"

    # Gates still stop it: close the issuer after the Spend has been accepted
    # by making the issuer reject only the Return via a second engine.
    eng2 = _engine_for(path)
    issuer = eng2.model.vendors[ISSUER[0]].products[ISSUER[1]]
    original_own_ratio = issuer.own_ratio

    def gate_returns(ctx, rng, requested_amount=0.0, **kwargs):
        if ctx.root_kind == "Return":
            return 0.0, "TRANSACT_CLOSED"
        return original_own_ratio(ctx, rng, requested_amount, **kwargs)

    issuer.own_ratio = gate_returns  # type: ignore[method-assign]
    events2 = await _run_ticks(eng2, 1)
    assert _outcomes(events2, "Spend")[0]["status"] == "success"
    ret2 = _outcomes(events2, "Return")[0]
    assert ret2["status"] == "failure"
    assert ret2["reason_code"] == "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"


# ================================================================ context roles and stages (14-17)

@pytest.mark.asyncio
async def test_context_roles_name_the_issuer_as_payer_and_debtor():
    """Criterion 14: scheme fee, scheme settlement demand and processor fee
    name the issuer through ctx.instrument with both identities; neither sink
    binds a payer role."""
    cfg, _ = load_config(STAGE1_FIXTURE)
    for vid, pid in (SCHEME, PROCESSOR):
        product = next(p for v in cfg.world.vendor_agents if v.vendor_id == vid
                       for p in v.products if p.product_id == pid)
        assert "payer_role" not in product.pipeline_role_bindings.entity_roles
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    fees = {e["data"]["fee_id"]: e["data"] for e in events if e["event"] == "fee_accrual_event"}
    for fid in ("fee_scheme_access", "fee_processor_services"):
        assert fees[fid]["payer_agent_id"] == ISSUER[0]
        assert fees[fid]["payer_product_id"] == ISSUER[1]
        assert fees[fid]["payer_role"] == "ctx.instrument"
    demands = {e["data"]["settlement_demand_id"]: e["data"]
               for e in events if e["event"] == "settlement_demand_event"}
    assert demands["sd_scheme_purchase_clearing"]["debtor_agent_id"] == ISSUER[0]
    assert demands["sd_scheme_purchase_clearing"]["debtor_product_id"] == ISSUER[1]
    assert demands["sd_scheme_refund_clearing"]["creditor_agent_id"] == ISSUER[0]
    assert demands["sd_scheme_refund_clearing"]["creditor_product_id"] == ISSUER[1]


@pytest.mark.asyncio
async def test_two_issuers_on_one_scheme_and_processor_are_billed_separately(tmp_path):
    """Criterion 15: each issuer is billed only for its own volume and the
    receivable ledgers are separate per issuer."""
    data = _yaml_data()
    _add_second_issuer(data)
    path = _write_tmp(tmp_path, data)
    _, warns = load_config(path)
    assert {w.code for w in warns} & NEW_WARNING_CODES == set()
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    spends = {o["pop_id"]: o for o in _outcomes(events, "Spend")}
    assert set(spends) == {"pop_main", "pop_beta"}
    fees = [e["data"] for e in events if e["event"] == "fee_accrual_event"
            and e["data"]["fee_id"] == "fee_scheme_access"]
    by_payer = {f["payer_product_id"]: f for f in fees}
    assert set(by_payer) == {"prod_prepaid_alpha", "prod_prepaid_beta"}
    for pop_id, product_id in (("pop_main", "prod_prepaid_alpha"), ("pop_beta", "prod_prepaid_beta")):
        basis = _amount(by_payer[product_id]["amount_basis"])
        assert abs(basis - _amount(spends[pop_id]["successful_total_amount"])) < 0.01
        assert by_payer[product_id]["txn_count_basis"] == spends[pop_id]["successful_txn_count"]
    postings = [e["data"] for e in events if e["event"] == "posting_entry_event"
                and e["data"]["trigger_id"] == "fee_scheme_access"]
    paths = {p["source_ledger_path"] for p in postings}
    assert paths == {"[Receivables][prod_scheme_access][From-prod_prepaid_alpha]",
                     "[Receivables][prod_scheme_access][From-prod_prepaid_beta]"}


@pytest.mark.asyncio
async def test_issuer_funds_debit_and_cardholder_fee_triggered_by_processor_intent():
    """Criterion 16."""
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    transfers = [e["data"] for e in events if e["event"] == "value_transfer_event"
                 and e["data"]["product_id"] == ISSUER[1]]
    assert {t["trigger_id"] for t in transfers} >= {"Purchase-Clearing-Issuer", "Refund-Clearing-Issuer"}
    debit = next(t for t in transfers if t["trigger_id"] == "Purchase-Clearing-Issuer")
    assert debit["source_container_ref"] == "customer_funds_container"
    assert debit["status"] == "executed"
    fee = next(e["data"] for e in events if e["event"] == "fee_accrual_event"
               and e["data"]["fee_id"] == "fee_issuer_cardholder_2pct")
    assert fee["trigger_id"] == "Purchase-Clearing-Issuer"
    spend = _outcomes(events, "Spend")[0]
    assert abs(_amount(debit["amount"]) - _amount(spend["successful_total_amount"])) < 0.01


@pytest.mark.asyncio
async def test_stages_run_after_the_stages_of_routed_to_products():
    """Criterion 17: issuer stages before processor stages before scheme
    stages for the same root (post-order along the route)."""
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    spend_root = next(i for i in _intents(events) if i["root_kind"] == "Spend")["root_intent_id"]

    def first_index(product_id: str, trigger: str) -> int:
        for idx, e in enumerate(events):
            if e["event"] in STAGE_EVENTS and e["data"].get("product_id") == product_id \
                    and e["data"].get("trigger_id") == trigger:
                return idx
        raise AssertionError(f"no stage event for {product_id}/{trigger}")

    issuer_idx = first_index(ISSUER[1], "Purchase-Clearing-Issuer")
    processor_idx = first_index(PROCESSOR[1], "Purchase-Clearing-Processor")
    scheme_idx = first_index(SCHEME[1], "Purchase-Clearing-Scheme")
    assert issuer_idx < processor_idx < scheme_idx
    # And all of them after the last Spend-chain intent event was emitted.
    last_spend_intent = max(idx for idx, e in enumerate(events)
                            if e["event"] == "transaction_intent_event"
                            and e["data"]["root_intent_id"] == spend_root)
    assert last_spend_intent < issuer_idx


# ================================================================ Pop behavior (18-21)

@pytest.mark.asyncio
async def test_spend_share_splits_demand_across_accepting_channels(tmp_path):
    """Criterion 18: shares 0.6 / 0.4 on two accepting channels."""
    data = _yaml_data()
    _pop(data)["channel_links"][0]["spend_share"] = 0.6
    _add_second_channel(data, share=0.4)
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 1)
    spends = {o["product_id"]: o for o in _outcomes(events, "Spend")}
    assert set(spends) == {"prod_card_acceptance", "prod_qr_acceptance"}
    pop = eng.model.pops["pop_main"]
    active = pop.pop_count * pop.daily_active
    demand_amt = active * pop.daily_transact_amount
    assert abs(_amount(spends["prod_card_acceptance"]["successful_total_amount"]) - 0.6 * demand_amt) < 0.01
    assert abs(_amount(spends["prod_qr_acceptance"]["successful_total_amount"]) - 0.4 * demand_amt) < 0.01


@pytest.mark.asyncio
async def test_channel_not_accepting_the_instrument_gets_nothing_and_share_is_not_redistributed(tmp_path):
    """Criterion 19."""
    data = _yaml_data()
    _pop(data)["channel_links"][0]["spend_share"] = 0.6
    _add_second_channel(data, accepted=("GenericProduct",), share=0.4)
    path = _write_tmp(tmp_path, data)
    _, warns = load_config(path)
    assert "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT" in {w.code for w in warns}
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    spends = {o["product_id"]: o for o in _outcomes(events, "Spend")}
    assert set(spends) == {"prod_card_acceptance"}
    pop = eng.model.pops["pop_main"]
    active = pop.pop_count * pop.daily_active
    demand_amt = active * pop.daily_transact_amount
    assert abs(_amount(spends["prod_card_acceptance"]["successful_total_amount"]) - 0.6 * demand_amt) < 0.01
    assert eng.build_snapshot()["vendors"]["vendor_qr_row"]["products"]["prod_qr_acceptance"][
        "successful_transact_count"] == 0


@pytest.mark.asyncio
async def test_return_volume_equals_accepted_spend_times_ratio_same_tick_same_channel(tmp_path):
    """Criterion 20."""
    data = _yaml_data()
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    _pop(data)["channel_links"][0]["spend_share"] = 0.5
    _add_second_channel(data, share=0.5)
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 2)
    for tick in (1, 2):
        for channel_pid in ("prod_card_acceptance", "prod_qr_acceptance"):
            spend = next(o for o in _outcomes(events, "Spend")
                         if o["tick_id"] == tick and o["product_id"] == channel_pid)
            ret = next(o for o in _outcomes(events, "Return")
                       if o["tick_id"] == tick and o["product_id"] == channel_pid)
            assert ret["instrument_product_id"] == spend["instrument_product_id"] == ISSUER[1]
            assert abs(_amount(ret["successful_total_amount"])
                       - 0.05 * _amount(spend["successful_total_amount"])) < 0.01
            assert ret["successful_txn_count"] == round(0.05 * spend["successful_txn_count"])


@pytest.mark.asyncio
async def test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend(tmp_path):
    """Criterion 21."""
    from engine.agents.vendor import VendorAgent
    eng = _engine_for(STAGE1_FIXTURE)
    addressed: list[tuple[str, str, str]] = []
    original = VendorAgent.handle_transact_from_pop

    def spy(self, pop_id, product_id, intent_id, instrument, *args, **kwargs):
        addressed.append((self.vendor_id, product_id, intent_id))
        return original(self, pop_id, product_id, intent_id, instrument, *args, **kwargs)

    VendorAgent.handle_transact_from_pop = spy  # type: ignore[method-assign]
    try:
        await _run_ticks(eng, 2)
    finally:
        VendorAgent.handle_transact_from_pop = original  # type: ignore[method-assign]
    assert addressed, "the Pop spends through the channel"
    assert all(v == CHANNEL[0] and p == CHANNEL[1] for v, p, k in addressed if k in SPEND_ROOTS)
    assert {k for _, _, k in addressed} >= {"Spend", "Return"}
    # Stage 3: Load / Withdraw are addressed to the instrument, never to a channel.
    assert all((v, p) == ISSUER for v, p, k in addressed if k in ("Load", "Withdraw"))

    data = _yaml_data()
    _pop(data)["channel_links"] = []
    path = _write_tmp(tmp_path, data)
    _, warns = load_config(path)
    assert "W_POP_NO_CHANNEL_LINKS" in {w.code for w in warns}
    eng2 = _engine_for(path)
    events = await _run_ticks(eng2, 2)
    assert _outcomes(events) == []
    assert [i for i in _intents(events) if i["root_kind"] in SPEND_ROOTS] == []
    onboard = [e for e in events if e["event"] == "action_outcome"
               and e["data"]["action_type"] == "Onboard"]
    assert onboard, "onboarding to the instrument still happens"


# ================================================================ determinism and observability (22-24)

@pytest.mark.asyncio
async def test_determinism_with_two_pops_two_instruments_two_channels(tmp_path):
    """Criterion 22."""
    data = _yaml_data()
    _add_second_issuer(data)
    _pop(data, "pop_main")["channel_links"][0]["spend_share"] = 0.7
    _pop(data, "pop_beta")["channel_links"][0]["spend_share"] = 0.5
    _add_second_channel(data, share=0.3)
    _pop(data, "pop_beta")["channel_links"].append({
        "vendor_id": "vendor_qr_row", "product_id": "prod_qr_acceptance",
        "known": True, "spend_share": 0.5})
    for vid, pid in (ISSUER, ("vendor_beta", "prod_prepaid_beta")):
        _product(data, vid, pid)["transaction_friction"] = {"min": 0.02, "max": 0.2}
        _product(data, vid, pid)["onboarding_friction"] = {"min": 0.0, "max": 0.3}
    path = _write_tmp(tmp_path, data)

    async def signature() -> list[tuple]:
        eng = _engine_for(path)
        events = await _run_ticks(eng, 3)
        sig = []
        for e in events:
            if e["event"] in ("transaction_intent_event", "action_outcome") or e["event"] in STAGE_EVENTS:
                d = e["data"]
                sig.append((e["event"], d.get("tick_id"), d.get("pop_id"), d.get("product_id"),
                            d.get("intent_id") or d.get("intent_kind") or d.get("trigger_id"),
                            str(d.get("amount") or d.get("successful_total_amount") or d.get("fee_amount")),
                            d.get("txn_count", d.get("successful_txn_count")), d.get("status")))
        return sig

    a = await signature()
    b = await signature()
    assert a == b
    assert len({s[2] for s in a if s[0] == "action_outcome"}) == 2
    assert len({s[3] for s in a if s[0] == "action_outcome" and s[4] == "Spend"}) == 2


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_channel_directed_fields():
    """Criterion 23 (spec 52 §Channel-directed spend fields)."""
    eng = _engine_for(STAGE1_FIXTURE)
    events = await _run_ticks(eng, 1)
    for i in _intents(events):
        if i["root_kind"] not in SPEND_ROOTS:
            continue
        assert i["pop_id"] == "pop_main"
        assert (i["instrument_vendor_id"], i["instrument_product_id"]) == ISSUER
        assert (i["origin_vendor_id"], i["origin_product_id"]) == CHANNEL
        if i["intent_stage"] == "original_incoming":
            assert "upstream_vendor_id" not in i and "upstream_product_id" not in i
        else:
            assert i["upstream_product_id"] == i["product_id"]
            assert i["upstream_vendor_id"]
    for o in _outcomes(events):
        assert (o["vendor_id"], o["product_id"]) == CHANNEL
        assert (o["instrument_vendor_id"], o["instrument_product_id"]) == ISSUER
        assert o["intent_kind"] in ("Spend", "Return")
    snap = eng.build_snapshot()
    pop = snap["pops"]["pop_main"]
    assert pop["channel_links"] == [{"vendor_id": CHANNEL[0], "product_id": CHANNEL[1],
                                     "known": True, "spend_share": 1.0}]
    assert pop["product_links"][0]["product_id"] == ISSUER[1]
    recent = snap["recent_outcomes"]
    assert any(o.get("intent_kind") == "Spend" for o in recent)


@pytest.mark.asyncio
async def test_counts_are_integers_and_amounts_at_scale_on_every_new_field(tmp_path):
    """Criterion 24."""
    data = _yaml_data()
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.07, "max": 0.13}
    eng = _engine_for(_write_tmp(tmp_path, data))
    events = await _run_ticks(eng, 2)
    for i in _intents(events):
        assert isinstance(i["txn_count"], int)
        amt = i["amount"]["amount"]
        assert isinstance(amt, str) and len(amt.split(".")[1]) == 2
    for o in _outcomes(events):
        for k in ("successful_txn_count", "failed_txn_count"):
            assert isinstance(o[k], int)
        for k in ("successful_total_amount", "failed_total_amount"):
            assert len(o[k]["amount"].split(".")[1]) == 2
    snap = eng.build_snapshot()
    for v in snap["vendors"].values():
        for p in v["products"].values():
            assert isinstance(p["successful_transact_count"], int)
            assert len(p["successful_transact_amount"]["amount"].split(".")[1]) == 2
    for link in snap["pops"]["pop_main"]["channel_links"]:
        assert isinstance(link["spend_share"], float)


# ================================================================ World Builder (30)

@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=["default_config", "fixture"])
def test_world_builder_validate_normalize_analyze_on_migrated_configs(path):
    """Criterion 30: validate, normalize and analyze succeed on the migrated
    default config and fixture; context references and channel links are not
    reported as unresolved."""
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    body = path.read_text(encoding="utf-8")
    validation = validate_yaml_string(body).to_dict()
    assert validation["errors"] == [], validation["errors"]
    normalized = normalize_yaml_string(body).to_dict()
    assert normalized["normalized_yaml"]
    from engine.config.loader import load_config_from_string
    cfg, _ = load_config_from_string(normalized["normalized_yaml"])
    assert cfg.world.pops[0].channel_links
    report = analyze_yaml_string(body)
    assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]
    kinds = {e.kind for e in report.edges}
    assert "spends_at" in kinds
    assert report.pipeline_aggregate is not None
    assert set(report.pipeline_aggregate.profiles) >= {"card_acceptance_pipeline", "prepaid_card_pipeline"}
