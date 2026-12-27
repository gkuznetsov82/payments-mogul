"""Message patterns, Stage 2 of ADR-0005 (handoff 78, acceptance criteria 1-24).

Specs: 33 §Stage 2 — message patterns, 31 §Stage 2 contracts, 40 §Stage 2,
50 §Stage 2, 52 §Stage 2, 30 §Tick order for channel-directed spend.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing):
    pop_main --Spend / Return--> card channel (dual_message, delay 1, rate 1.0)
    pop_qr   --Spend / Return--> QR channel   (single_message)
    both:  channel --> acquirer --> scheme --> processor --> issuer

Most tests reduce the fixture to the dual-message Pop and channel only
(`_dual_world`), so quantities on the shared route products are those of one
chain. `_single_world` keeps the single-message pair only.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"

CHANNEL = ("vendor_merchants_row", "prod_card_acceptance")
QR_CHANNEL = ("vendor_qr_row", "prod_qr_acceptance")
ACQUIRER = ("vendor_acquirer_row", "prod_acquiring")
SCHEME = ("vendor_scheme", "prod_scheme_access")
PROCESSOR = ("vendor_processor", "prod_processor_services")
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
ROUTE = [CHANNEL, ACQUIRER, SCHEME, PROCESSOR, ISSUER]

AUTH_CHAIN = ["Spend", "Purchase-Authorization-Acquirer", "Purchase-Authorization-Scheme",
              "Purchase-Authorization-Processor", "Purchase-Authorization-Issuer"]
CLEARING_CHAIN = ["Spend-Clearing", "Purchase-Presentment", "Purchase-Clearing-Scheme",
                  "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer"]
REFUND_AUTH_CHAIN = ["Return", "Refund-Authorization-Acquirer", "Refund-Authorization-Scheme",
                     "Refund-Authorization-Processor", "Refund-Authorization-Issuer"]
REFUND_CLEARING_CHAIN = ["Return-Clearing", "Refund-Presentment", "Refund-Clearing-Scheme",
                         "Refund-Clearing-Processor", "Refund-Clearing-Issuer"]
STAGE_EVENTS = {"fee_accrual_event", "settlement_demand_event",
                "posting_entry_event", "value_transfer_event"}
CLEARING_TRIGGERS = {"Purchase-Presentment", "Purchase-Clearing-Scheme",
                     "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer",
                     "Refund-Presentment", "Refund-Clearing-Scheme",
                     "Refund-Clearing-Processor", "Refund-Clearing-Issuer"}
# Stage 3 (handoff 79) added funding and onboarding traffic to every tick:
# these triggers belong to Load / Withdraw / Onboard chains, not to a spend.
FUNDING_TRIGGERS = {"Load", "Load-Funding", "Withdraw", "Withdraw-Payout", "Onboard", "Card-Issue",
                    "fee_processor_card_issue", "fee_funding_rail_load"}
SPEND_ROOTS = ("Spend", "Return")
STAGE2_HARD_CODES = {"E_CHANNEL_MESSAGE_PATTERN_INVALID", "E_CHANNEL_CAPTURE_PARAM_INVALID",
                     "E_PIPELINE_INTENT_ID_RESERVED"}
STAGE2_WARNING_CODES = {"W_SPEND_ROUTE_MISSES_INSTRUMENT", "W_CLEARING_ROUTE_MISSES_INSTRUMENT"}


# ---------------------------------------------------------------- helpers

# Stage 5 (handoff 81): spend is one root per spending need. The Stage 2
# tests reason about one Spend and one Return per tick and channel, so
# pop_main declares a single need whose avg_ticket (22.5 / 1.2) keeps the
# Stage 2 count: demand count = pop_count x daily_active x 1.2.
ONE_NEED = {"geography": "domestic", "category": "grocery", "presence": "in_person",
            "share": 1.0, "avg_ticket": 18.75}


def _fixture_data() -> dict:
    data = yamlio.load(FIXTURE.read_text(encoding="utf-8"))
    _pop(data)["spending_needs"] = [dict(ONE_NEED)]
    return data


def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    return next(p for p in _vendor(data, vendor_id)["products"] if p["product_id"] == product_id)


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _dual_world(**channel_overrides) -> dict:
    """The fixture with only the dual-message Pop and channel."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _product(data, *CHANNEL).update(channel_overrides)
    return data


def _single_world() -> dict:
    """The fixture with only the single-message Pop and channel."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_qr"]
    return data


def _write(tmp_path, data: dict, name: str = "cfg.yaml") -> Path:
    p = tmp_path / name
    p.write_text(yamlio.dump(data), encoding="utf-8")
    return p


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


def _intents(events: list[dict], tick: int | None = None, **where) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "transaction_intent_event"]
    if tick is not None:
        out = [i for i in out if i["tick_id"] == tick]
    for k, v in where.items():
        out = [i for i in out if i.get(k) == v]
    return out


def _outcomes(events: list[dict], kind: str | None = None, tick: int | None = None) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "action_outcome"
           and e["data"]["action_type"] == "Transact"]
    if kind is not None:
        out = [o for o in out if o["intent_kind"] == kind]
    if tick is not None:
        out = [o for o in out if o["tick_id"] == tick]
    return out


def _stage_events(events: list[dict], tick: int | None = None) -> list[dict]:
    """Stage events of the spend and refund chains (funding and onboarding
    chains of Stage 3 excluded)."""
    out = [e["data"] | {"_event": e["event"]} for e in events if e["event"] in STAGE_EVENTS]
    if tick is not None:
        out = [d for d in out if d["tick_id"] == tick]
    return [d for d in out if d.get("trigger_id") not in FUNDING_TRIGGERS]


def _commits(events: list[dict]) -> dict[int, dict]:
    return {e["data"]["tick_id"]: e["data"] for e in events if e["event"] == "tick_committed"}


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _product_snap(eng: SimulationEngine, key: tuple[str, str]) -> dict:
    return eng.build_snapshot()["vendors"][key[0]]["products"][key[1]]


def _channel(eng: SimulationEngine):
    return eng.model.vendors[CHANNEL[0]].products[CHANNEL[1]]


def _issuer(eng: SimulationEngine):
    return eng.model.vendors[ISSUER[0]].products[ISSUER[1]]


def _demand(eng: SimulationEngine, pop_id: str = "pop_main") -> tuple[float, float]:
    """Spend demand (count, amount) of the Pop for the next tick. Stage 5:
    sized by pop_count; the count is the amount over the need's avg_ticket."""
    pop = eng.model.pops[pop_id]
    active = pop.pop_count * pop.daily_active
    amount = active * pop.daily_transact_amount
    return amount / pop.spending_needs[0].avg_ticket, amount


# ================================================================ config and validation (1-4)

def test_default_config_is_dual_message_with_no_stage2_warnings():
    """Criterion 1."""
    cfg, warns = load_config(DEFAULT_CONFIG)
    assert {w.code for w in warns} & STAGE2_WARNING_CODES == set()
    channel = next(p for v in cfg.world.vendor_agents for p in v.products
                   if p.product_class == "SinkChannelProduct")
    assert channel.message_pattern == "dual_message"
    assert channel.capture_delay_days == 1
    assert channel.effective_capture_rate == 1.0
    profile = next(p for p in cfg.pipeline.pipeline_profiles
                   if p.pipeline_profile_id == channel.pipeline_profile_id)
    assert {i.intent_id for i in profile.transaction_intents} == {
        "Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing"}


def _case_pattern_missing(d):
    del _product(d, *CHANNEL)["message_pattern"]


def _case_pattern_unknown(d):
    _product(d, *CHANNEL)["message_pattern"] = "triple_message"


def _case_pattern_on_non_channel(d):
    _product(d, *ACQUIRER)["message_pattern"] = "single_message"


def _case_dual_without_delay(d):
    del _product(d, *CHANNEL)["capture_delay_days"]


def _case_delay_zero(d):
    _product(d, *CHANNEL)["capture_delay_days"] = 0


def _case_delay_fractional(d):
    _product(d, *CHANNEL)["capture_delay_days"] = 1.5


def _case_rate_out_of_range(d):
    _product(d, *CHANNEL)["capture_rate"] = 1.5


def _case_rate_on_single_message(d):
    _product(d, *QR_CHANNEL)["capture_rate"] = 0.9


def _case_delay_on_non_channel(d):
    _product(d, *SCHEME)["capture_delay_days"] = 1


def _case_outgoing_is_message_id(d):
    _profile(d, "acquiring_pipeline")["transaction_intents"][0]["destinations"][0][
        "outgoing_intent_id"] = "Spend-Clearing"


def _case_outgoing_is_root_id(d):
    _profile(d, "processor_services_pipeline")["transaction_intents"][0]["destinations"][0][
        "outgoing_intent_id"] = "Return"


HARD_ERROR_CASES = [
    ("E_CHANNEL_MESSAGE_PATTERN_INVALID", _case_pattern_missing),
    ("E_CHANNEL_MESSAGE_PATTERN_INVALID", _case_pattern_unknown),
    ("E_CHANNEL_MESSAGE_PATTERN_INVALID", _case_pattern_on_non_channel),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_dual_without_delay),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_delay_zero),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_delay_fractional),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_rate_out_of_range),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_rate_on_single_message),
    ("E_CHANNEL_CAPTURE_PARAM_INVALID", _case_delay_on_non_channel),
    ("E_PIPELINE_INTENT_ID_RESERVED", _case_outgoing_is_message_id),
    ("E_PIPELINE_INTENT_ID_RESERVED", _case_outgoing_is_root_id),
]


@pytest.mark.parametrize("code,mutate", HARD_ERROR_CASES,
                         ids=[f"{c}:{m.__name__}" for c, m in HARD_ERROR_CASES])
def test_stage2_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    """Criterion 2."""
    data = _fixture_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == code, exc.value.message


def test_every_stage2_hard_code_is_covered():
    assert {c for c, _ in HARD_ERROR_CASES} == STAGE2_HARD_CODES


def _divert_intent(data: dict, profile_id: str, intent_id: str) -> None:
    """Make a hop forward `intent_id` to itself instead of onward: every id
    stays defined (no E_FEE_TRIGGER_UNKNOWN) but the walk no longer reaches
    the instrument."""
    prof = _profile(data, profile_id)
    entry = next(i for i in prof["transaction_intents"] if i["intent_id"] == intent_id)
    entry["destinations"][0]["destination_role"] = "self_product"


def test_warning_spend_route_misses_instrument_on_authorization_walk(tmp_path):
    """Criterion 3: W_SPEND_ROUTE_MISSES_INSTRUMENT is evaluated on the
    Spend-Authorization walk of a dual-message channel and does not block."""
    data = _dual_world()
    _divert_intent(data, "processor_services_pipeline", "Purchase-Authorization-Processor")
    cfg, warns = load_config(_write(tmp_path, data))
    codes = [w.code for w in warns]
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" in codes
    assert "W_CLEARING_ROUTE_MISSES_INSTRUMENT" not in codes
    assert cfg.pipeline.is_runtime


@pytest.mark.parametrize("dropped", ["Purchase-Clearing-Processor", "Refund-Clearing-Processor"])
def test_warning_clearing_route_misses_instrument(tmp_path, dropped):
    """Criterion 3: a Spend-Clearing or Return-Clearing walk that does not reach
    the instrument returns W_CLEARING_ROUTE_MISSES_INSTRUMENT without blocking."""
    data = _dual_world()
    _divert_intent(data, "processor_services_pipeline", dropped)
    _, warns = load_config(_write(tmp_path, data))
    codes = [w.code for w in warns]
    assert "W_CLEARING_ROUTE_MISSES_INSTRUMENT" in codes
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" not in codes


@pytest.mark.asyncio
async def test_single_message_channel_keeps_stage1_quantities(tmp_path):
    """Criterion 4: at a single_message channel one synchronous chain both
    decides the spend and moves the money in the same tick."""
    eng = _engine_for(_write(tmp_path, _single_world()))
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "success" and spend["message_pattern"] == "single_message"
    spend_intents = _intents(events, tick=1, root_kind="Spend")
    assert [i["intent_id"] for i in spend_intents] == [
        "Spend", "Purchase-Presentment", "Purchase-Clearing-Scheme",
        "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer"]
    assert all(i["message_kind"] == "financial" and i["root_tick_id"] == 1 for i in spend_intents)
    assert "authorized_txn_count" not in spend_intents[0]
    debit = next(d for d in _stage_events(events, tick=1)
                 if d["_event"] == "value_transfer_event" and d["trigger_id"] == "Purchase-Clearing-Issuer")
    assert abs(_amount(debit["amount"]) - _amount(spend["successful_total_amount"])) < 0.01
    for vid, pid in [QR_CHANNEL, ACQUIRER, SCHEME, PROCESSOR, ISSUER]:
        prod = _product_snap(eng, (vid, pid))
        assert prod["successful_transact_count"] == spend["successful_txn_count"]
        assert prod["authorized_transact_count"] == 0
    assert _product_snap(eng, ISSUER)["held_amount"]["amount"] == "0.00"
    qr = _product_snap(eng, QR_CHANNEL)
    assert qr["message_pattern"] == "single_message"
    assert qr["open_authorization_count"] == 0


# ================================================================ authorization (5-8)

@pytest.mark.asyncio
async def test_dual_message_spend_is_authorized_not_cleared_in_its_tick(tmp_path):
    """Criterion 5."""
    f = 0.2
    data = _dual_world()
    _product(data, *ISSUER)["transaction_friction"] = {"min": f, "max": f}
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    n, a = _demand(eng)
    assert n > 0
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "success" and spend["message_pattern"] == "dual_message"
    assert spend["successful_txn_count"] == round(n * (1 - f))
    assert abs(_amount(spend["successful_total_amount"]) - a * (1 - f)) < 0.01
    for key in ROUTE:
        prod = _product_snap(eng, key)
        assert prod["authorized_transact_count"] == spend["successful_txn_count"], key
        assert abs(_amount(prod["authorized_transact_amount"]) - a * (1 - f)) < 0.01, key
        assert prod["successful_transact_count"] == 0, key
        assert _amount(prod["successful_transact_amount"]) == 0.0, key
    assert [d for d in _stage_events(events, tick=1) if d["trigger_id"] in CLEARING_TRIGGERS] == []
    assert _stage_events(events, tick=1) == [], "no rule is triggered by an authorization id in the fixture"
    assert abs(_amount(_product_snap(eng, ISSUER)["held_amount"]) - a * (1 - f)) < 0.01
    opens = _channel(eng).open_authorizations
    assert len(opens) == 1
    assert opens[0].capture_due_tick == 1 + 1
    assert abs(opens[0].authorized_amount - a * (1 - f)) < 0.01
    channel = _product_snap(eng, CHANNEL)
    assert channel["open_authorization_count"] == spend["successful_txn_count"]
    assert abs(_amount(channel["open_authorization_amount"]) - a * (1 - f)) < 0.01


@pytest.mark.asyncio
async def test_authorization_chain_emits_five_events_with_one_root(tmp_path):
    """Criterion 6."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 1)
    auth = _intents(events, tick=1, root_kind="Spend")
    assert [i["intent_id"] for i in auth] == AUTH_CHAIN
    assert all(i["message_kind"] == "authorization" for i in auth)
    assert len({i["root_intent_id"] for i in auth}) == 1
    assert auth[0]["intent_stage"] == "original_incoming" and auth[0]["parent_intent_id"] is None
    assert all(i["intent_stage"] == "routed_outgoing" for i in auth[1:])
    assert auth[1]["parent_intent_id"] == "Spend-Authorization"
    assert [(i["product_id"], i["destination_product_id"]) for i in auth[1:]] == [
        (ROUTE[k][1], ROUTE[k + 1][1]) for k in range(4)]
    assert all(i["status"] == "executed" for i in auth)


@pytest.mark.asyncio
@pytest.mark.parametrize("closed", ROUTE, ids=[p for _, p in ROUTE])
async def test_closed_gate_fails_authorization_at_channel_and_records_nothing(tmp_path, closed):
    """Criterion 7. The Pop starts onboarded and funded with no onboarding or
    funding traffic (Stage 3 routes those through the processor and the
    issuer too), so the closed gate meets the authorization alone."""
    data = _dual_world()
    _pop(data)["daily_onboard"] = 0.0
    _pop(data)["product_links"][0].update({"onboarded_count": 1000, "loads_per_month": 0,
                                           "opening_balance": 1_000_000.0})
    eng = _engine_for(_write(tmp_path, data))
    eng.model.vendors[closed[0]].products[closed[1]].close_transacting()
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "failure" and spend["successful_txn_count"] == 0
    expected = "TRANSACT_CLOSED" if closed == CHANNEL else "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
    assert spend["reason_code"] == expected
    assert _outcomes(events, "Return") == []
    for key in ROUTE:
        prod = _product_snap(eng, key)
        assert prod["authorized_transact_count"] == 0 and prod["successful_transact_count"] == 0
    assert _amount(_product_snap(eng, ISSUER)["held_amount"]) == 0.0
    assert _channel(eng).open_authorizations == []
    assert all(i["status"] == "rejected" for i in _intents(events) if i["root_kind"] in SPEND_ROOTS)


@pytest.mark.asyncio
async def test_dual_message_spend_draws_like_a_stage1_spend(tmp_path):
    """Criterion 8: same pseudo-random draws, same order. With friction on
    the channel and on the issuer, the dual-message and single-message worlds
    leave the RNG in the same state and give the Pop the same quantity."""
    base = _dual_world()
    _product(base, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    _product(base, *CHANNEL)["transaction_friction"] = {"min": 0.01, "max": 0.05}
    single = copy.deepcopy(base)
    ch = _product(single, *CHANNEL)
    ch["message_pattern"] = "single_message"
    ch.pop("capture_delay_days"); ch.pop("capture_rate")
    eng_dual = _engine_for(_write(tmp_path, base, "dual.yaml"))
    eng_single = _engine_for(_write(tmp_path, single, "single.yaml"))
    ev_dual = await _run_ticks(eng_dual, 1)
    ev_single = await _run_ticks(eng_single, 1)
    assert eng_dual.model.random.getstate() == eng_single.model.random.getstate()
    for kind in ("Spend", "Return"):
        d = _outcomes(ev_dual, kind, tick=1)[0]
        s = _outcomes(ev_single, kind, tick=1)[0]
        assert d["successful_txn_count"] == s["successful_txn_count"]
        assert d["successful_total_amount"] == s["successful_total_amount"]


# ================================================================ clearing (9-15)

@pytest.mark.asyncio
async def test_clearing_runs_next_tick_before_pops_and_moves_the_money(tmp_path):
    """Criterion 9."""
    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    auth = _intents(events, tick=1, root_kind="Spend", intent_stage="original_incoming")[0]
    held_before = _amount(_product_snap(eng, ISSUER)["held_amount"])
    assert held_before > 0
    events2 = await _run_ticks(eng, 1)
    tick2 = [e for e in events2 if e["event"] not in ("tick_intake_window_opened",
                                                     "tick_intake_window_closed",
                                                     "tick_user_inputs_processed")]
    # The clearing chain is on the stream before the tick's root events.
    first_root = next(k for k, e in enumerate(tick2) if e["event"] == "transaction_intent_event"
                      and e["data"].get("message_kind") == "authorization")
    clearing_idx = [k for k, e in enumerate(tick2) if e["event"] == "transaction_intent_event"
                    and e["data"].get("message_kind") == "clearing"]
    assert clearing_idx and max(clearing_idx) < first_root
    clearing = _intents(events2, tick=2, message_kind="clearing")
    assert [i["intent_id"] for i in clearing] == CLEARING_CHAIN
    assert all(i["txn_count"] == auth["txn_count"] and i["amount"] == auth["amount"] for i in clearing)
    for key in ROUTE:
        prod = _product_snap(eng, key)
        assert prod["successful_transact_count"] == auth["txn_count"], key
        assert prod["authorized_transact_count"] == auth["txn_count"] + _outcomes(
            events2, "Spend", tick=2)[0]["successful_txn_count"], key
    stages = _stage_events(events2, tick=2)
    triggers = {d["trigger_id"] for d in stages}
    assert {"Purchase-Clearing-Issuer", "Purchase-Clearing-Scheme", "Purchase-Clearing-Processor"} <= triggers
    clearing_date = _commits(events2)[2]["simulation_date"]
    assert clearing_date != _commits(events)[1]["simulation_date"]
    assert all(d["simulation_date"] == clearing_date for d in stages)
    for d in stages:
        if d["_event"] in ("fee_accrual_event", "settlement_demand_event"):
            assert d["accrual_date"] == clearing_date, "accrual dates follow the clearing tick"
    debit = next(d for d in stages if d["_event"] == "value_transfer_event"
                 and d["trigger_id"] == "Purchase-Clearing-Issuer")
    assert _amount(debit["amount"]) == _amount(auth["amount"])
    spend2 = _outcomes(events2, "Spend", tick=2)[0]
    held_after = _amount(_product_snap(eng, ISSUER)["held_amount"])
    assert abs(held_after - _amount(spend2["successful_total_amount"])) < 0.01, "only tick 2's hold remains"
    assert all(a.ctx.root_tick_id == 2 for a in _channel(eng).open_authorizations)


@pytest.mark.asyncio
async def test_clearing_events_correlate_with_their_authorization(tmp_path):
    """Criterion 10."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 2)
    auth = _intents(events, tick=1, root_kind="Spend")
    clearing = _intents(events, tick=2, root_kind="Spend", message_kind="clearing")
    assert len(clearing) == 5
    assert clearing[0]["intent_stage"] == "original_incoming" and clearing[0]["intent_id"] == "Spend-Clearing"
    assert clearing[1]["parent_intent_id"] == "Spend-Clearing"
    assert {i["root_intent_id"] for i in clearing} == {auth[0]["root_intent_id"]}
    assert all(i["root_tick_id"] == 1 and i["tick_id"] == 2 for i in clearing)
    assert all(i["authorized_txn_count"] == auth[0]["txn_count"] for i in clearing)
    assert all(i["authorized_amount"] == auth[0]["amount"] for i in clearing)
    outcomes = [o for o in _outcomes(events, tick=2) if o["intent_kind"] in SPEND_ROOTS]
    assert len(outcomes) == 2 and {o["intent_kind"] for o in outcomes} == {"Spend", "Return"}


@pytest.mark.asyncio
async def test_capture_rate_scales_the_clearing_but_releases_the_whole_hold(tmp_path):
    """Criterion 11."""
    data = _dual_world(capture_rate=0.8)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    auth = _intents(events, tick=1, root_kind="Spend", intent_stage="original_incoming")[0]
    issuer = _issuer(eng)
    assert abs(issuer.held_amount - _amount(auth["amount"])) < 0.01
    events2 = await _run_ticks(eng, 1)
    clearing = _intents(events2, tick=2, message_kind="clearing")
    assert clearing[0]["txn_count"] == round(auth["txn_count"] * 0.8)
    assert abs(_amount(clearing[0]["amount"]) - _amount(auth["amount"]) * 0.8) < 0.01
    assert clearing[0]["authorized_txn_count"] == auth["txn_count"]
    prod = _product_snap(eng, ISSUER)
    assert prod["successful_transact_count"] == round(auth["txn_count"] * 0.8)
    spend2 = _outcomes(events2, "Spend", tick=2)[0]
    assert abs(issuer.held_amount - _amount(spend2["successful_total_amount"])) < 0.01
    assert _channel(eng).open_authorizations[0].ctx.root_tick_id == 2


@pytest.mark.asyncio
async def test_capture_rate_zero_releases_hold_and_runs_nothing(tmp_path):
    """Criterion 12."""
    data = _dual_world(capture_rate=0.0)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng, 1)
    assert _issuer(eng).held_amount > 0
    held_t1 = _issuer(eng).held_amount
    events2 = await _run_ticks(eng, 1)
    clearing = _intents(events2, tick=2, message_kind="clearing")
    assert len(clearing) == 5 and all(i["status"] == "executed" for i in clearing)
    assert all(i["txn_count"] == 0 and _amount(i["amount"]) == 0.0 for i in clearing)
    assert _stage_events(events2, tick=2) == []
    for key in ROUTE:
        assert _product_snap(eng, key)["successful_transact_count"] == 0
    spend2 = _outcomes(events2, "Spend", tick=2)[0]
    # Only tick 2's hold remains: tick 1's was released in full by the zero
    # clearing (Stage 5 demand is sized by pop_count, so the two holds are
    # equal in amount; the open authorization proves which one it is).
    assert abs(_issuer(eng).held_amount - _amount(spend2["successful_total_amount"])) < 0.01
    assert abs(_issuer(eng).held_amount - held_t1) < 0.01
    assert [a.ctx.root_tick_id for a in _channel(eng).open_authorizations] == [2]


@pytest.mark.asyncio
@pytest.mark.parametrize("closed", [ACQUIRER, ISSUER, CHANNEL], ids=["acquirer", "issuer", "channel"])
async def test_closed_gate_defers_the_clearing_until_reopened(tmp_path, closed):
    """Criteria 13 and 15: a clearing stopped by a closed gate commits nothing,
    stays open and is resubmitted every tick; it clears exactly once after
    the gate reopens. Closing the channel itself holds its submissions back
    the same way."""
    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    _pop(data)["daily_onboard"] = 0.0
    _pop(data)["product_links"][0]["onboarded_count"] = 1000
    eng = _engine_for(_write(tmp_path, data))
    events1 = await _run_ticks(eng, 1)
    auth = _intents(events1, tick=1, root_kind="Spend", intent_stage="original_incoming")[0]
    product = eng.model.vendors[closed[0]].products[closed[1]]
    product.close_transacting()
    events_closed = await _run_ticks(eng, 2)   # ticks 2 and 3
    for tick in (2, 3):
        rejected = _intents(events_closed, tick=tick, message_kind="clearing")
        assert rejected and all(i["status"] == "rejected" for i in rejected)
        assert rejected[0]["intent_id"] == "Spend-Clearing"
        assert rejected[0]["root_intent_id"] == auth["root_intent_id"]
        expected = "TRANSACT_CLOSED" if closed == CHANNEL else "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
        assert rejected[0]["reason_code"] == expected
        assert all(d["trigger_id"] not in CLEARING_TRIGGERS for d in _stage_events(events_closed, tick=tick))
    for key in ROUTE:
        assert _product_snap(eng, key)["successful_transact_count"] == 0
    assert auth["root_intent_id"] in {a.root_intent_id for a in _channel(eng).open_authorizations}
    assert abs(_issuer(eng).held_for_pop("pop_main") - sum(
        a.authorized_amount for a in _channel(eng).open_authorizations)) < 0.01
    product.open_transacting()
    events_open = await _run_ticks(eng, 2)   # ticks 4 and 5
    cleared = [i for i in _intents(events_open, message_kind="clearing", intent_stage="original_incoming")
               if i["root_intent_id"] == auth["root_intent_id"]]
    assert len(cleared) == 1 and cleared[0]["status"] == "executed" and cleared[0]["tick_id"] == 4
    assert auth["root_intent_id"] not in {a.root_intent_id for a in _channel(eng).open_authorizations}
    # After tick 5 only tick 5's authorization is open (tick 4's cleared in 5).
    assert [a.ctx.root_tick_id for a in _channel(eng).open_authorizations] == [5]


@pytest.mark.asyncio
async def test_capture_parameters_do_not_change_the_authorization_series(tmp_path):
    """Criterion 14."""
    a = _dual_world()
    _product(a, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    b = copy.deepcopy(a)
    _product(b, *CHANNEL).update({"capture_rate": 0.4, "capture_delay_days": 3})

    async def auth_series(data, name):
        eng = _engine_for(_write(tmp_path, data, name))
        events = await _run_ticks(eng, 5)
        return [(i["tick_id"], i["intent_id"], i["txn_count"], i["amount"]["amount"], i["status"])
                for i in _intents(events, message_kind="authorization")], eng.model.random.getstate()

    series_a, state_a = await auth_series(a, "a.yaml")
    series_b, state_b = await auth_series(b, "b.yaml")
    assert series_a == series_b and len(series_a) >= 5 * 10
    assert state_a == state_b, "a clearing makes no pseudo-random draw"


# ================================================================ returns and correlation (16-20)

@pytest.mark.asyncio
async def test_return_is_authorized_in_the_spend_tick_without_hold_or_counter(tmp_path):
    """Criterion 16."""
    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend", tick=1)[0]
    ret = _outcomes(events, "Return", tick=1)[0]
    assert ret["status"] == "success" and ret["message_pattern"] == "dual_message"
    assert ret["successful_txn_count"] == round(spend["successful_txn_count"] * 0.05)
    assert abs(_amount(ret["successful_total_amount"]) - _amount(spend["successful_total_amount"]) * 0.05) < 0.01
    refund = _intents(events, tick=1, root_kind="Return")
    assert [i["intent_id"] for i in refund] == REFUND_AUTH_CHAIN
    assert all(i["message_kind"] == "authorization" for i in refund)
    assert abs(_amount(_product_snap(eng, ISSUER)["held_amount"]) - _amount(spend["successful_total_amount"])) < 0.01
    for key in ROUTE:
        prod = _product_snap(eng, key)
        assert prod["successful_transact_count"] == 0
        assert prod["authorized_transact_count"] == spend["successful_txn_count"]
    assert _stage_events(events, tick=1) == []
    channel = _product_snap(eng, CHANNEL)
    assert channel["open_refund_authorization_count"] == ret["successful_txn_count"]
    assert abs(_amount(channel["open_refund_authorization_amount"]) - _amount(ret["successful_total_amount"])) < 0.01


@pytest.mark.asyncio
async def test_refund_clears_in_full_after_the_delay_and_is_deferred_by_gates(tmp_path):
    """Criterion 17."""
    data = _dual_world(capture_rate=0.5)
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    ret_auth = _intents(events, tick=1, root_kind="Return", intent_stage="original_incoming")[0]
    events2 = await _run_ticks(eng, 1)
    refund_clearing = _intents(events2, tick=2, root_kind="Return", message_kind="clearing")
    assert [i["intent_id"] for i in refund_clearing] == REFUND_CLEARING_CHAIN
    assert all(i["txn_count"] == ret_auth["txn_count"] and i["amount"] == ret_auth["amount"]
               for i in refund_clearing), "capture_rate does not apply to refunds"
    spend_clearing = _intents(events2, tick=2, root_kind="Spend", message_kind="clearing")[0]
    assert spend_clearing["txn_count"] == round(spend_clearing["authorized_txn_count"] * 0.5)
    stages = _stage_events(events2, tick=2)
    assert {"Refund-Clearing-Issuer", "Refund-Clearing-Scheme"} <= {d["trigger_id"] for d in stages}
    credit = next(d for d in stages if d["_event"] == "value_transfer_event"
                  and d["trigger_id"] == "Refund-Clearing-Issuer")
    assert credit["destination_container_ref"] == "customer_funds_container"
    assert _amount(credit["amount"]) == _amount(ret_auth["amount"])
    assert all(a.is_purchase or a.ctx.root_tick_id == 2 for a in _channel(eng).open_authorizations)

    # A closed gate defers the refund clearing as it defers a purchase clearing.
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    await _run_ticks(eng2, 1)
    eng2.model.vendors[SCHEME[0]].products[SCHEME[1]].close_transacting()
    ev = await _run_ticks(eng2, 1)
    rejected = _intents(ev, tick=2, root_kind="Return", message_kind="clearing")
    assert rejected and all(i["status"] == "rejected" for i in rejected)
    assert any(not a.is_purchase and a.ctx.root_tick_id == 1 for a in _channel(eng2).open_authorizations)


@pytest.mark.asyncio
async def test_refund_authorization_ignores_friction_and_is_declined_only_by_gates(tmp_path):
    """Criterion 18."""
    f = 0.25
    data = _dual_world()
    _product(data, *ISSUER)["transaction_friction"] = {"min": f, "max": f}
    _pop(data)["refund_to_purchase_ratio"] = 0.1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend", tick=1)[0]
    ret = _outcomes(events, "Return", tick=1)[0]
    assert ret["failed_txn_count"] == 0
    assert abs(_amount(ret["successful_total_amount"]) - 0.1 * _amount(spend["successful_total_amount"])) < 0.01

    # Route the refund authorization through a second acquirer that is closed:
    # the Spend is authorized, the Return is rejected in the same tick, the
    # Pop sees the failure and no refund clearing follows.
    data2 = _dual_world()
    _pop(data2)["refund_to_purchase_ratio"] = 0.1
    acq = copy.deepcopy(_product(data2, *ACQUIRER))
    acq["product_id"] = "prod_refund_acquiring"
    acq["pipeline_role_bindings"]["entity_roles"]["self_product"] = {"product_id": "prod_refund_acquiring"}
    _vendor(data2, ACQUIRER[0])["products"].append(acq)
    _product(data2, *CHANNEL)["pipeline_role_bindings"]["entity_roles"]["refund_acquirer_product"] = {
        "product_id": "prod_refund_acquiring"}
    ret_auth = next(i for i in _profile(data2, "card_acceptance_pipeline")["transaction_intents"]
                    if i["intent_id"] == "Return-Authorization")
    ret_auth["destinations"][0]["destination_role"] = "refund_acquirer_product"
    eng2 = _engine_for(_write(tmp_path, data2, "b.yaml"))
    eng2.model.vendors[ACQUIRER[0]].products["prod_refund_acquiring"].close_transacting()
    ev = await _run_ticks(eng2, 2)
    assert _outcomes(ev, "Spend", tick=1)[0]["status"] == "success"
    ret2 = _outcomes(ev, "Return", tick=1)[0]
    assert ret2["status"] == "failure" and ret2["reason_code"] == "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
    assert _intents(ev, tick=2, root_kind="Return", message_kind="clearing") == [], \
        "no refund clearing follows a declined refund"
    assert all(a.is_purchase for a in _channel(eng2).open_authorizations)

    # The instrument included: a closed card declines the refund authorization.
    eng3 = _engine_for(_write(tmp_path, data, "c.yaml"))
    await _run_ticks(eng3, 1)
    open_before = {a.root_intent_id for a in _channel(eng3).open_authorizations}
    _issuer(eng3).close_transacting()
    channel_vendor = eng3.model.vendors[CHANNEL[0]]
    result = channel_vendor.handle_transact_from_pop("pop_main", CHANNEL[1], "Return", ISSUER, 1.0, 10.0, 100.0)
    assert result.successful_txn_count == 0 and result.reason_code == "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
    assert result.message_pattern == "dual_message"
    assert {a.root_intent_id for a in _channel(eng3).open_authorizations} == open_before


@pytest.mark.asyncio
async def test_single_message_return_is_one_financial_chain(tmp_path):
    """Criterion 19."""
    data = _single_world()
    _pop(data, "pop_qr")["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    refund = _intents(events, tick=1, root_kind="Return")
    assert [i["intent_id"] for i in refund] == ["Return", "Refund-Presentment", "Refund-Clearing-Scheme",
                                                "Refund-Clearing-Processor", "Refund-Clearing-Issuer"]
    assert all(i["message_kind"] == "financial" and i["status"] == "executed" for i in refund)
    assert any(d["trigger_id"] == "Refund-Clearing-Issuer" for d in _stage_events(events, tick=1))
    assert eng.model.vendors[QR_CHANNEL[0]].products[QR_CHANNEL[1]].open_authorizations == []
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    _issuer(eng2).close_transacting()
    ev = await _run_ticks(eng2, 1)
    assert _outcomes(ev, "Spend", tick=1)[0]["status"] == "failure"
    assert _outcomes(ev, "Return", tick=1) == []


@pytest.mark.asyncio
async def test_root_intent_ids_are_unique_per_root_instance(tmp_path):
    """Criterion 20."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 3)
    roots = {(i["tick_id"], i["root_kind"]): i["root_intent_id"]
             for i in _intents(events, intent_stage="original_incoming", message_kind="authorization")}
    assert len(set(roots.values())) == len(roots) == 6
    for tick in (1, 2):
        for kind in ("Spend", "Return"):
            clearing = _intents(events, tick=tick + 1, root_kind=kind, message_kind="clearing")
            assert {i["root_intent_id"] for i in clearing} == {roots[(tick, kind)]}


# ================================================================ determinism and observability (21-24)

@pytest.mark.asyncio
async def test_determinism_two_pops_two_patterns_capture_delay_two(tmp_path):
    """Criterion 21."""
    data = _fixture_data()
    _product(data, *CHANNEL)["capture_delay_days"] = 2
    _product(data, *CHANNEL)["capture_rate"] = 0.9
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.02, "max": 0.2}
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.0, "max": 0.3}
    path = _write(tmp_path, data)

    async def signature() -> list[tuple]:
        eng = _engine_for(path)
        events = await _run_ticks(eng, 5)
        sig = []
        for e in events:
            if e["event"] == "tick_committed":
                sig.append(("commit", tuple(sorted((k, str(v)) for k, v in e["data"].items()
                                                   if k != "committed_at"))))
            elif e["event"] in ("transaction_intent_event", "action_outcome") or e["event"] in STAGE_EVENTS:
                sig.append((e["event"], tuple(sorted((k, str(v)) for k, v in e["data"].items()))))
        return sig

    a = await signature()
    b = await signature()
    assert a == b
    assert any(s[0] == "transaction_intent_event" and ("message_kind", "clearing") in s[1] for s in a)
    assert any(s[0] == "transaction_intent_event" and ("message_kind", "financial") in s[1] for s in a)


@pytest.mark.asyncio
async def test_open_authorizations_and_holds_survive_pause_and_next_day_but_not_reload(tmp_path):
    """Criterion 22."""
    data = _dual_world(capture_delay_days=3)
    path = _write(tmp_path, data)
    eng = _engine_for(path)
    await _run_ticks(eng, 1)
    opens = {a.root_intent_id for a in _channel(eng).open_authorizations}
    held = _issuer(eng).held_amount
    assert opens and held > 0
    # Pause then resume through the control plane; then a next-day step.
    await eng.resume()
    await eng.pause()
    from engine.simulation.engine import EngineState
    deadline = asyncio.get_event_loop().time() + 2.0
    while eng.state != EngineState.PAUSED and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert eng.state == EngineState.PAUSED
    assert opens <= {a.root_intent_id for a in _channel(eng).open_authorizations}
    assert _issuer(eng).held_amount >= held
    await eng.next_day()
    assert opens <= {a.root_intent_id for a in _channel(eng).open_authorizations}
    assert _issuer(eng).held_amount >= held
    result = await eng.reload_config(path)
    assert result.get("accepted", True)
    assert _channel(eng).open_authorizations == []
    assert _issuer(eng).held_amount == 0.0
    assert _product_snap(eng, ISSUER)["held_amount"]["amount"] == "0.00"


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_stage2_fields(tmp_path):
    """Criterion 23 (spec 52 §Stage 2)."""
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    events = await _run_ticks(eng, 2)
    for i in _intents(events):
        if i["root_kind"] not in SPEND_ROOTS:
            continue
        assert i["message_kind"] in ("financial", "authorization", "clearing")
        assert isinstance(i["root_tick_id"], int) and i["root_tick_id"] <= i["tick_id"]
        if i["message_kind"] == "clearing":
            assert "authorized_txn_count" in i and "authorized_amount" in i
            assert i["intent_id"] in CLEARING_CHAIN + REFUND_CLEARING_CHAIN
            assert i["root_tick_id"] == i["tick_id"] - 1
        else:
            assert "authorized_txn_count" not in i
    originals = {i["intent_id"] for i in _intents(events, tick=2, intent_stage="original_incoming")}
    assert originals >= {"Spend", "Return", "Spend-Clearing", "Return-Clearing"}
    for o in _outcomes(events):
        if o["intent_kind"] not in SPEND_ROOTS:
            continue
        assert o["message_pattern"] in ("single_message", "dual_message")
        if o["product_id"] == CHANNEL[1]:
            assert o["message_pattern"] == "dual_message"
    assert all(o["message_pattern"] is None for e in events if e["event"] == "action_outcome"
               for o in [e["data"]] if o["action_type"] == "Onboard")
    snap = eng.build_snapshot()
    for v in snap["vendors"].values():
        for p in v["products"].values():
            assert "authorized_transact_count" in p and "authorized_transact_amount" in p
            if p["product_class"] == "SinkChannelProduct":
                for key in ("message_pattern", "open_authorization_count", "open_authorization_amount",
                            "open_refund_authorization_count", "open_refund_authorization_amount"):
                    assert key in p, key
            if p["product_class"] == "RetailPayment-Card-Prepaid":
                assert "held_amount" in p
    commits = _commits(events)
    for key in ("spend_authorized_count", "spend_authorized_amount", "spend_cleared_count",
                "spend_cleared_amount", "return_authorized_count", "return_authorized_amount",
                "return_cleared_count", "return_cleared_amount"):
        assert key in commits[1] and key in commits[2], key
    assert commits[1]["spend_cleared_count"] == _outcomes(events, "Spend", tick=1)[0]["successful_txn_count"] \
        if _outcomes(events, "Spend", tick=1)[0]["product_id"] == QR_CHANNEL[1] else True
    pop_main_t1 = next(o for o in _outcomes(events, "Spend", tick=1) if o["pop_id"] == "pop_main")
    pop_qr_t1 = next(o for o in _outcomes(events, "Spend", tick=1) if o["pop_id"] == "pop_qr")
    assert commits[1]["spend_authorized_count"] == pop_main_t1["successful_txn_count"]
    assert commits[1]["spend_cleared_count"] == pop_qr_t1["successful_txn_count"]
    pop_qr_t2 = next(o for o in _outcomes(events, "Spend", tick=2) if o["pop_id"] == "pop_qr")
    assert commits[2]["spend_cleared_count"] == pop_main_t1["successful_txn_count"] + pop_qr_t2["successful_txn_count"]
    assert commits[2]["return_cleared_count"] >= next(
        o for o in _outcomes(events, "Return", tick=1) if o["pop_id"] == "pop_main")["successful_txn_count"]


@pytest.mark.asyncio
async def test_counts_are_integers_and_amounts_at_scale_on_every_stage2_field(tmp_path):
    """Criterion 24."""
    data = _fixture_data()
    _product(data, *CHANNEL)["capture_rate"] = 0.83
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.07, "max": 0.13}
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)

    def at_scale(v) -> bool:
        return isinstance(v, dict) and len(v["amount"].split(".")[1]) == 2

    for i in _intents(events, message_kind="clearing"):
        assert isinstance(i["authorized_txn_count"], int) and at_scale(i["authorized_amount"])
        assert isinstance(i["root_tick_id"], int)
    snap = eng.build_snapshot()
    for v in snap["vendors"].values():
        for p in v["products"].values():
            assert isinstance(p["authorized_transact_count"], int) and at_scale(p["authorized_transact_amount"])
            for key in ("open_authorization_count", "open_refund_authorization_count"):
                if key in p:
                    assert isinstance(p[key], int)
            for key in ("open_authorization_amount", "open_refund_authorization_amount", "held_amount"):
                if key in p:
                    assert at_scale(p[key]), key
    for commit in _commits(events).values():
        for key, value in commit.items():
            if key.endswith("_count"):
                assert isinstance(value, int), key
            elif key.endswith("_amount"):
                assert at_scale(value), key


# ================================================================ delivery (27, 29)

def test_no_shipped_file_depends_on_retired_behavior():
    """Criterion 27 (static part): every shipped channel declares a pattern;
    the default world triggers money movement and charges on clearing ids only."""
    for path in (DEFAULT_CONFIG, FIXTURE, ROOT / "configs" / "prototype_v0.yaml",
                 ROOT / "configs" / "prototype_v2_foundations_example.yaml"):
        data = yamlio.load(path.read_text(encoding="utf-8"))
        for v in data["world"]["vendor_agents"]:
            for p in v["products"]:
                if p["product_class"] == "SinkChannelProduct":
                    assert p.get("message_pattern") in ("single_message", "dual_message"), path
    cfg, _ = load_config(DEFAULT_CONFIG)
    authorization_ids = {d.outgoing_intent_id for prof in cfg.pipeline.pipeline_profiles
                         for i in prof.transaction_intents for d in i.destinations
                         if "Authorization" in d.outgoing_intent_id} | {"Spend-Authorization", "Return-Authorization"}
    for prof in cfg.pipeline.pipeline_profiles:
        for seq in prof.fee_sequences:
            for fee in seq.fees:
                assert not (set(fee.trigger_ids) & authorization_ids), fee.fee_id
        for seq in prof.settlement_demand_sequences:
            for d in seq.settlement_demands:
                assert not (set(d.trigger_ids) & authorization_ids), d.settlement_demand_id
        for rule in prof.posting_rules + prof.asset_transfer_rules:
            assert rule.trigger_id not in authorization_ids, rule.trigger_id


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=["default_config", "fixture"])
def test_world_builder_validate_normalize_analyze_on_stage2_configs(path):
    """Criterion 29."""
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    body = path.read_text(encoding="utf-8")
    validation = validate_yaml_string(body).to_dict()
    assert validation["errors"] == [], validation["errors"]
    normalized = normalize_yaml_string(body).to_dict()
    from engine.config.loader import load_config_from_string
    cfg, _ = load_config_from_string(normalized["normalized_yaml"])
    assert any(p.message_pattern == "dual_message" for v in cfg.world.vendor_agents for p in v.products)
    report = analyze_yaml_string(body)
    assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]
    channel_view = next(v for v in report.pipeline_views if v.profile_id == "card_acceptance_pipeline")
    labels = {n.label for n in channel_view.nodes if n.kind == "pv_intent"}
    assert {"Spend-Authorization", "Spend-Clearing", "Return-Authorization", "Return-Clearing"} <= labels
