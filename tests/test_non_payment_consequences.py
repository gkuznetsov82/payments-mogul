"""Non-payment consequences, handoff 91 (ADR-0007; spec 31 / 33 / 40 / 50 / 51
/ 52 §Non-payment consequences).

- A fee or settlement-demand contract may author `non_payment_sequence`:
  `warning`, `penalty` and `disable_tx` steps dated from the `payment_due_date`
  of the oldest unpaid invoice, with an optional `overdue_amount`.
- The sequence is evaluated after the post-step settlement pass, against the
  unpaid aggregate per creditor product, contract and debtor. Penalty
  invoices are outside that aggregate.
- `disable_tx` closes the creditor product's gate for that debtor only;
  `DisableTx` / `EnableTx` change the same gate for one counterparty.

World: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing) with a
second issuer and Pop, and the processor's card-issue fee invoiced and due the
same day. Issuer Alpha cannot pay it (own funds 1.00); issuer Beta can.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import httpx
import pytest

from engine import yamlio
from engine.api import server
from engine.config.loader import ConfigValidationError, load_config, load_config_from_string
from engine.simulation.engine import ControlCommand, SimulationEngine
from engine.world_builder.analyze import analyze_yaml_string
from engine.world_builder.normalize import normalize_yaml_string
from engine.world_builder.validation import validate_yaml_string


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"

ALPHA = ("vendor_alpha", "prod_prepaid_alpha")
BETA = ("vendor_beta", "prod_prepaid_beta")
PROCESSOR = ("vendor_processor", "prod_processor_services")
CHANNEL = ("vendor_merchants_row", "prod_card_acceptance")
# ADR-0008: an issuer pays its fees from its `fees` claim at the bank.
OWN_FUNDS = "fees"
BANK = ("vendor_bank", "prod_bank_deposits")
BANK_DEPOSITS = "accounts"
BANK_CASH = "vault"
FEE = "fee_processor_card_issue"
PENALTY = "fee_processor_late"
DISABLED = "COUNTERPARTY_TX_DISABLED"

WARNING = {"event_type": "warning", "date_policy": "same_day",
           "text": "Card-issue fees are past due."}
DISABLE_NEXT_DAY = {"event_type": "disable_tx", "date_policy": "next_day_plus_x",
                    "date_offset_days": 0, "text": "Processing stops for this issuer."}


def _penalty(**over) -> dict:
    step = {"event_type": "penalty", "date_policy": "same_day", "text": "Late-payment charge.",
            "penalty_fee_id": PENALTY, "amount_percentage": 0.1}
    step.update(over)
    return {k: v for k, v in step.items() if v is not None}


# ---------------------------------------------------------------- world

def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def _fee(data: dict, fee_id: str = FEE, profile_id: str = "processor_services_pipeline") -> dict:
    return next(f for seq in _profile(data, profile_id)["fee_sequences"]
                for f in seq["fees"] if f["fee_id"] == fee_id)


def _world(sequence: list[dict] | None, alpha_own_funds: float = 1.0,
           loads: bool = False) -> dict:
    """Two issuers on one processor. Each tick 500 people onboard to each
    card, so each issuer is invoiced 250.00 of card-issue fee, due that day.
    With `loads` the Pops open with own funds and empty cards, so they load
    through the funding rail; otherwise the cards open full and nobody loads."""
    data = yamlio.load(FIXTURE.read_text(encoding="utf-8"))
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != "vendor_qr_row"]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    alpha = _vendor(data, ALPHA[0])
    beta = copy.deepcopy(alpha)
    beta.update(vendor_id=BETA[0], vendor_label="Vendor Beta")
    product = beta["products"][0]
    product.update(product_id=BETA[1], product_label="Beta Prepaid Card")
    roles = product["pipeline_role_bindings"]["entity_roles"]
    roles["product_role"] = {"product_id": BETA[1]}
    roles["self_agent"] = {"agent_id": BETA[0]}
    roles["cardholder_counterparty"] = {"agent_id": BETA[0]}
    data["world"]["vendor_agents"].append(beta)
    pop_beta = copy.deepcopy(data["world"]["pops"][0])
    pop_beta.update(pop_id="pop_beta", pop_label="Beta Pop Segment")
    pop_beta["product_links"][0].update(vendor_id=BETA[0], product_id=BETA[1])
    data["world"]["pops"].append(pop_beta)
    bank = _vendor(data, BANK[0])["products"][0]
    rows = bank["deposit_opening_balances"]
    rows.extend(dict(copy.deepcopy(row), holder_id=BETA[1]) for row in list(rows))
    for row in rows:
        if (row["holder_id"], row["claim_ref"]) == (ALPHA[1], OWN_FUNDS):
            row["opening_amount"] = alpha_own_funds
    bank["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = sum(
        row["opening_amount"] for row in rows)
    fee = _fee(data)
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
    if sequence is not None:
        fee["non_payment_sequence"] = copy.deepcopy(sequence)
    if loads:
        for pop in data["world"]["pops"]:
            pop["own_funds"] = {"opening_amount": 50.0, "daily_income": 0.0}
            pop["product_links"][0]["opening_balance"] = 0.0
    return data


def _engine(data: dict) -> SimulationEngine:
    cfg, _ = load_config_from_string(yamlio.dump(data))
    eng = SimulationEngine(cfg)
    eng.state_from_idle()
    return eng


async def _run(eng: SimulationEngine, n: int = 1) -> list[dict]:
    q = eng.subscribe()
    for _ in range(n):
        await eng._run_one_tick(next_day_mode=True)
    out: list[dict] = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            eng.unsubscribe(q)
            return out


def _events(events: list[dict], name: str, **where) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == name]
    for k, v in where.items():
        out = [d for d in out if d.get(k) == v]
    return out


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _warnings(events: list[dict]) -> list[dict]:
    return _events(events, "operator_message_event", message_type="non_payment_warning")


def _penalties(events: list[dict]) -> list[dict]:
    return _events(events, "invoice_transaction_event", fee_id=PENALTY)


def _roots(events: list[dict], issuer: str) -> dict[str, set[str]]:
    """Per chain id (`Spend`, `Spend-Clearing`, `Onboard`, ...) the reason
    codes of the chains of one issuer's instrument."""
    out: dict[str, set[str]] = {}
    for d in _events(events, "transaction_intent_event", intent_stage="original_incoming",
                     instrument_vendor_id=issuer):
        out.setdefault(d["intent_id"], set()).add(d["reason_code"])
    return out


def _disabled(eng: SimulationEngine, key=PROCESSOR) -> list[str]:
    return eng.build_snapshot()["vendors"][key[0]]["products"][key[1]]["disabled_counterparties"]


def _product(eng: SimulationEngine, key):
    return eng.model.vendors[key[0]].products[key[1]]


def _stop_onboarding(eng: SimulationEngine) -> None:
    """No new card-issue fee accrues: the unpaid aggregate stays as it is."""
    for key in (ALPHA, BETA):
        _product(eng, key).close_onboarding()


def _fund_alpha(eng: SimulationEngine, amount: float = 100000.0) -> None:
    store = eng._pipeline_executor.balance_store
    store.adjust(BANK[1], BANK_DEPOSITS, amount, holder_id=ALPHA[1], claim_ref=OWN_FUNDS)
    store.adjust(BANK[1], BANK_CASH, amount)


def _cmd(command_type: str, key, counterparty: str | None, command_id: str = "c1") -> ControlCommand:
    return ControlCommand(command_id=command_id, command_type=command_type,
                          vendor_id=key[0], product_id=key[1], counterparty_id=counterparty)


# ================================================================ criterion 1

@pytest.mark.asyncio
async def test_contract_without_sequence_has_no_consequences():
    """Criterion 1: unpaid, overdue, and nothing happens beyond handoff 88."""
    eng = _engine(_world(sequence=None))
    events = await _run(eng, 4)
    assert eng._pipeline_executor._non_payment_contracts == []
    assert _warnings(events) == []
    assert _penalties(events) == []
    assert _events(events, "operator_message_event", message_type="insufficient_funds"), \
        "the fee is unpaid; only the sequence is absent"
    snap = eng.build_snapshot()
    assert all(p["disabled_counterparties"] == []
               for v in snap["vendors"].values() for p in v["products"].values())
    assert DISABLED not in {d["reason_code"] for d in _events(events, "transaction_intent_event")}


def test_pipeline_fixture_authors_no_sequence():
    """Criterion 10: the fixture still loads and authors no sequence."""
    cfg, _ = load_config(FIXTURE)
    for prof in cfg.pipeline.pipeline_profiles:
        for seq in prof.fee_sequences:
            assert all(f.non_payment_sequence is None for f in seq.fees)
        for seq in prof.settlement_demand_sequences:
            assert all(d.non_payment_sequence is None for d in seq.settlement_demands)
    eng = SimulationEngine(cfg)
    assert eng._pipeline_executor._non_payment_contracts == []


def test_shipped_default_authors_late_payment_terms():
    """Owner instruction, 2026-12-27 (after handoff 91): the default world
    ships late-payment terms on processor and scheme contracts. Every
    authored sequence is indexed and carries a penalty and a disable_tx."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    authored = []
    for prof in cfg.pipeline.pipeline_profiles:
        for seq in prof.fee_sequences:
            authored += [f for f in seq.fees if f.non_payment_sequence]
        for seq in prof.settlement_demand_sequences:
            authored += [d for d in seq.settlement_demands if d.non_payment_sequence]
    contracts = SimulationEngine(cfg)._pipeline_executor._non_payment_contracts
    assert authored and len(contracts) == len(authored)
    assert {c.category for c in contracts} == {"fee", "settlement_demand"}
    for contract in authored:
        kinds = [s.event_type for s in contract.non_payment_sequence]
        assert "penalty" in kinds and "disable_tx" in kinds


# ================================================================ criterion 2

@pytest.mark.asyncio
async def test_warning_fires_once_per_unpaid_episode():
    eng = _engine(_world([WARNING]))
    ev1 = await _run(eng)
    warned = _warnings(ev1)
    assert len(warned) == 1
    w = warned[0]
    assert (w["severity"], w["agent_id"], w["tick_id"]) == ("warning", ALPHA[0], 1)
    assert w["text"] == WARNING["text"] and w["body"] == WARNING["text"]
    assert w["unpaid_aggregate"] == {"amount": "250.00", "currency": "USD"}
    assert (w["creditor_agent_id"], w["creditor_product_id"]) == PROCESSOR
    assert w["fee_id"] == FEE
    # The aggregate grows and stays unpaid: no second message.
    assert _warnings(await _run(eng, 3)) == []
    # Paid, then unpaid again: a later episode fires the step again.
    _fund_alpha(eng, 1250.0)             # pays the invoices of ticks 1-5, no more
    ev_paid = await _run(eng)
    assert _warnings(ev_paid) == []
    assert eng._pipeline_executor._non_payment_episodes == {}
    again = _warnings(await _run(eng))
    assert len(again) == 1 and again[0]["unpaid_aggregate"]["amount"] == "250.00"


# ================================================================ criterion 3

@pytest.mark.asyncio
async def test_step_with_date_and_amount_needs_both():
    amount_step = dict(WARNING, text="amount", overdue_amount=600.0)
    date_step = {"event_type": "warning", "date_policy": "next_day_plus_x", "date_offset_days": 4,
                 "text": "date", "overdue_amount": 100.0}
    eng = _engine(_world([amount_step, date_step]))
    # Ticks 1 and 2: the date of `amount` has been reached, the aggregate
    # (250, 500) is not above 600. The amount of `date` holds, its date does not.
    assert _warnings(await _run(eng, 2)) == []
    ev3 = _warnings(await _run(eng))
    assert [(w["text"], w["unpaid_aggregate"]["amount"]) for w in ev3] == [("amount", "750.00")]
    assert _warnings(await _run(eng, 2)) == []      # ticks 4, 5: due + 5 days is tick 6
    ev6 = _warnings(await _run(eng))
    assert [w["text"] for w in ev6] == ["date"]


# ================================================================ criterion 4

@pytest.mark.parametrize("percentage, fixed, expected", [
    (0.1, None, 25.0),
    (None, 40.0, 40.0),
    (0.1, 40.0, 65.0),
])
@pytest.mark.asyncio
async def test_penalty_issues_one_distinct_fee_invoice(percentage, fixed, expected):
    step = _penalty(amount_percentage=percentage,
                    fixed_amount={"amount": fixed, "currency": "USD"} if fixed else None)
    late_warning = {"event_type": "warning", "date_policy": "next_day_plus_x",
                    "date_offset_days": 1, "text": "still unpaid"}
    eng = _engine(_world([step, late_warning]))
    ev1 = await _run(eng)
    invoices = _penalties(ev1)
    assert len(invoices) == 1
    inv = invoices[0]
    assert inv["invoice_category"] == "fee" and inv["payable"] is True
    assert _amount(inv["amount"]) == pytest.approx(expected, abs=0.005)
    assert (inv["creditor_agent_id"], inv["creditor_product_id"]) == PROCESSOR
    assert inv["debtor_agent_id"] == ALPHA[0]
    assert inv["invoice_issue_date"] == inv["simulation_date"]
    assert inv["payment_due_date"] == inv["simulation_date"], "the contract's due policy: same day"
    # One penalty per unpaid episode; the penalty invoice is unpaid too and
    # neither enters the aggregate nor starts a sequence of its own.
    ev = await _run(eng, 2)
    assert _penalties(ev) == []
    warned = _warnings(ev)
    assert [w["unpaid_aggregate"]["amount"] for w in warned] == ["750.00"], \
        "three card-issue invoices; the penalty invoice is not in the aggregate"
    obligations = {o["invoice_id"] for o in eng.build_snapshot()["obligations"]}
    assert inv["invoice_id"] in obligations, "the penalty is an ordinary open fee invoice"


@pytest.mark.asyncio
async def test_unpaid_penalty_keeps_no_episode_open():
    """Criterion 4: a penalty invoice does not start or advance a sequence.
    The originating invoices are paid while the penalty is held unpaid: the
    episode ends and the gate opens."""
    eng = _engine(_world([_penalty(), dict(DISABLE_NEXT_DAY, date_policy="same_day",
                                           date_offset_days=None)]))
    ev1 = await _run(eng)
    penalty_id = _penalties(ev1)[0]["invoice_id"]
    assert _disabled(eng) == [ALPHA[0]]
    assert eng._pipeline_executor.request_hold("invoice", penalty_id)["accepted"]
    _fund_alpha(eng)
    await _run(eng)
    open_ids = {o["invoice_id"] for o in eng.build_snapshot()["obligations"]}
    assert open_ids == {penalty_id}, "only the held penalty is still unpaid"
    assert _disabled(eng) == []
    assert eng._pipeline_executor._non_payment_episodes == {}


# ================================================================ criterion 5

@pytest.mark.parametrize("anchor, first_policy, expected_ticks", [
    # Fires on the due date (tick 1), then every second day from the last fire.
    ("previous_fire", ("same_day", None), [1, 3, 5]),
    # Fires the day after the due date (tick 2). The series from the due date
    # is every second day: ticks 3, 5.
    ("payment_due_date", ("next_day_plus_x", 0), [2, 3, 5]),
])
@pytest.mark.asyncio
async def test_continuing_penalty_recurs_while_unpaid_and_stops_when_paid(
        anchor, first_policy, expected_ticks):
    step = _penalty(date_policy=first_policy[0], date_offset_days=first_policy[1],
                    continue_while_unpaid=True, recurrence_date_policy="next_day_plus_x",
                    recurrence_date_offset_days=1, recurrence_anchor=anchor)
    eng = _engine(_world([step]))
    events = await _run(eng)
    _stop_onboarding(eng)                 # the originating aggregate stays 250.00
    events += await _run(eng, 4)
    assert [i["tick_id"] for i in _penalties(events)] == expected_ticks
    assert all(_amount(i["amount"]) == pytest.approx(25.0) for i in _penalties(events))
    # Paid: recurrence stops, though later recurrence dates come.
    _fund_alpha(eng)
    assert _penalties(await _run(eng, 4)) == []


@pytest.mark.parametrize("flag", [None, False])
@pytest.mark.asyncio
async def test_penalty_without_continue_fires_once_per_episode(flag):
    eng = _engine(_world([_penalty(continue_while_unpaid=flag)]))
    events = await _run(eng, 5)
    assert [i["tick_id"] for i in _penalties(events)] == [1]


# ================================================================ criteria 6, 7

@pytest.mark.asyncio
async def test_disable_tx_stops_the_late_debtor_only():
    eng = _engine(_world([DISABLE_NEXT_DAY]))
    ev = await _run(eng, 2)               # due tick 1; the step's date is tick 2
    assert DISABLED not in {d["reason_code"] for d in _events(ev, "transaction_intent_event")}
    assert _disabled(eng) == [ALPHA[0]]
    processor = _product(eng, PROCESSOR)
    assert processor.accepting_transact is True
    open_before = {a.root_intent_id for a in _product(eng, CHANNEL).open_authorizations
                   if a.ctx.instrument == ALPHA}
    assert open_before

    ev3 = await _run(eng)
    alpha, beta = _roots(ev3, ALPHA[0]), _roots(ev3, BETA[0])
    wrapped = f"SYNC_SUBDEP_FAILED:{DISABLED}"
    # Criterion 7: everything that routes through the processor for Alpha.
    for chain in ("Spend", "Spend-Clearing", "Return-Clearing", "Onboard"):
        assert alpha[chain] == {wrapped}, chain
        assert beta[chain] == {"OK"}, chain
    # A Pop returns part of what it has just spent, so with every Spend
    # refused it emits no Return. One submitted directly is refused the same way.
    assert "Return" not in alpha and beta["Return"] == {"OK"}
    need = ("domestic", "grocery", "in_person")
    channel_vendor = eng.model.vendors[CHANNEL[0]]
    refused = channel_vendor.handle_transact_from_pop(
        "pop_main", CHANNEL[1], "Return", ALPHA, 1.0, 1.0, 10.0, need=need)
    assert (refused.successful_txn_count, refused.reason_code) == (0.0, wrapped)
    accepted = channel_vendor.handle_transact_from_pop(
        "pop_beta", CHANNEL[1], "Return", BETA, 1.0, 1.0, 10.0, need=need)
    assert (accepted.successful_txn_count, accepted.reason_code) == (1.0, "OK")
    at_processor = [d for d in _events(ev3, "transaction_intent_event",
                                       destination_product_id=PROCESSOR[1],
                                       instrument_vendor_id=ALPHA[0])]
    assert at_processor and {d["reason_code"] for d in at_processor} == {DISABLED}
    assert {d["status"] for d in at_processor} == {"rejected"}
    outcomes = [o for o in _events(ev3, "action_outcome") if o.get("vendor_id") == CHANNEL[0]
                and o.get("instrument_vendor_id") == ALPHA[0]]
    assert outcomes and all(DISABLED in o["reason_code"] for o in outcomes)
    # Criterion 6: the product-wide gate is as the operator left it.
    assert processor.accepting_transact is True and _disabled(eng) == [ALPHA[0]]
    # A refused clearing stays open and is retried on the next tick.
    still_open = {a.root_intent_id for a in _product(eng, CHANNEL).open_authorizations
                  if a.ctx.instrument == ALPHA}
    assert open_before <= still_open
    ev4 = await _run(eng)
    retried = {d["root_intent_id"] for d in _events(ev4, "transaction_intent_event",
                                                   intent_stage="original_incoming",
                                                   status="rejected")
               if d["intent_id"].endswith("-Clearing")}
    assert open_before <= retried


# ================================================================ criterion 8

@pytest.mark.asyncio
async def test_paying_the_aggregate_lifts_the_sequence_disable():
    eng = _engine(_world([DISABLE_NEXT_DAY]))
    await _run(eng, 3)
    assert _disabled(eng) == [ALPHA[0]]
    open_before = {a.root_intent_id for a in _product(eng, CHANNEL).open_authorizations
                   if a.ctx.instrument == ALPHA}
    _fund_alpha(eng)
    ev4 = await _run(eng)                 # paid in this tick's pass; routing ran before it
    assert _roots(ev4, ALPHA[0])["Spend"] == {f"SYNC_SUBDEP_FAILED:{DISABLED}"}
    assert _disabled(eng) == []
    ev5 = await _run(eng)
    alpha = _roots(ev5, ALPHA[0])
    assert alpha["Spend"] == {"OK"} and alpha["Onboard"] == {"OK"}
    cleared = {d["root_intent_id"] for d in _events(ev5, "transaction_intent_event",
                                                   intent_stage="original_incoming",
                                                   status="executed")
               if d["intent_id"].endswith("-Clearing")}
    assert open_before <= cleared, "the clearings refused while disabled were retried and cleared"


@pytest.mark.asyncio
async def test_enable_tx_lifts_and_the_sequence_disables_again():
    eng = _engine(_world([DISABLE_NEXT_DAY]))
    await _run(eng, 3)
    assert _disabled(eng) == [ALPHA[0]]
    ack = await eng.submit_command(_cmd("EnableTx", PROCESSOR, ALPHA[0]))
    assert ack.accepted and ack.target_tick == eng.tick_id + 1
    ev4 = await _run(eng)
    assert _roots(ev4, ALPHA[0])["Spend"] == {"OK"}, "lifted for the tick the command applies in"
    # Still unpaid and past the step's date: closed again after that tick's pass.
    assert _disabled(eng) == [ALPHA[0]]
    ev5 = await _run(eng)
    assert _roots(ev5, ALPHA[0])["Spend"] == {f"SYNC_SUBDEP_FAILED:{DISABLED}"}


# ================================================================ criterion 9

@pytest.mark.asyncio
async def test_disable_and_enable_tx_commands_follow_intake_timing():
    eng = _engine(_world(sequence=None, alpha_own_funds=15000.0))
    await _run(eng)
    issuer = _product(eng, ALPHA)
    # Intake is closed between ticks: the command applies in the next tick.
    ack = await eng.submit_command(_cmd("DisableTx", PROCESSOR, BETA[0]))
    assert (ack.accepted, ack.target_tick, ack.rejection_reason) == (True, 2, None)
    assert _disabled(eng) == [], "not applied before tick 2 processes its inputs"
    ev2 = await _run(eng)
    processed = _events(ev2, "tick_user_inputs_processed")[0]
    assert [(c["type"], c["processed_in_tick"]) for c in processed["commands"]] == [("DisableTx", 2)]
    assert _disabled(eng) == [BETA[0]]
    assert _product(eng, PROCESSOR).accepting_transact is True
    assert _roots(ev2, BETA[0])["Spend"] == {f"SYNC_SUBDEP_FAILED:{DISABLED}"}
    assert _roots(ev2, ALPHA[0])["Spend"] == {"OK"}
    # No sequence closed it, so nothing but EnableTx opens it.
    await _run(eng)
    assert _disabled(eng) == [BETA[0]]
    await eng.submit_command(_cmd("EnableTx", PROCESSOR, BETA[0], "c2"))
    ev4 = await _run(eng)
    assert _disabled(eng) == [] and _roots(ev4, BETA[0])["Spend"] == {"OK"}



@pytest.mark.asyncio
async def test_disable_tx_for_a_pop_at_the_instrument():
    """Spec 31: on an issuer instrument the counterparty of `Onboard` and
    `Load` is the Pop. The other issuer's Pop is not affected."""
    eng = _engine(_world(sequence=None, alpha_own_funds=15000.0, loads=True))
    issuer = _product(eng, ALPHA)
    await eng.submit_command(_cmd("DisableTx", ALPHA, "pop_main"))
    await _run(eng)                        # tick 1 runs with the gate closed
    assert _disabled(eng, ALPHA) == ["pop_main"]
    assert issuer.accepting_transact is True and issuer.accepting_onboard is True
    assert issuer.onboarded_pop_count == 0
    # Mass that is already onboarded asks to load: put it there, then tick 2.
    link = eng.model.pops["pop_main"].products[ALPHA[0]][ALPHA[1]]
    link.onboarded_count = link.active_count = 500.0
    ev2 = await _run(eng)
    assert _roots(ev2, ALPHA[0])["Onboard"] == {DISABLED}
    assert _roots(ev2, BETA[0])["Onboard"] == {"OK"}
    loads = {o["pop_id"]: o["reason_code"] for o in _events(ev2, "action_outcome")
             if o.get("intent_kind") == "Load"}
    assert loads == {"pop_main": DISABLED, "pop_beta": "OK"}


@pytest.mark.asyncio
async def test_commands_naming_mal_or_an_unknown_party_are_rejected():
    eng = _engine(_world(sequence=None))
    mal_id = eng.model.mal.mal_id
    q = eng.subscribe()
    for i, (key, counterparty, reason) in enumerate([
            (PROCESSOR, mal_id, "unknown_counterparty"),
            (PROCESSOR, "nobody", "unknown_counterparty"),
            (PROCESSOR, None, "counterparty_required"),
            ((mal_id, mal_id), ALPHA[0], "unknown_product"),
            (("vendor_processor", "no_such_product"), ALPHA[0], "unknown_product")]):
        for command_type in ("DisableTx", "EnableTx"):
            ack = await eng.submit_command(_cmd(command_type, key, counterparty, f"r{i}"))
            assert (ack.accepted, ack.rejection_reason, ack.target_tick) == (False, reason, None)
    acks = []
    while not q.empty():
        acks.append(q.get_nowait())
    assert len(acks) == 10 and all(a["event"] == "command_ack" and not a["data"]["accepted"]
                                   for a in acks)
    ev = await _run(eng)
    assert _events(ev, "tick_user_inputs_processed")[0]["command_count"] == 0
    snap = eng.build_snapshot()
    assert all(p["disabled_counterparties"] == []
               for v in snap["vendors"].values() for p in v["products"].values())


@pytest.mark.asyncio
async def test_post_command_carries_the_counterparty():
    eng = _engine(_world(sequence=None))
    server._engine = eng
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                 base_url="http://test") as client:
        ok = await client.post("/command", json={
            "command_type": "DisableTx", "vendor_id": PROCESSOR[0], "product_id": PROCESSOR[1],
            "counterparty_id": ALPHA[0]})
        assert ok.status_code == 200 and ok.json()["accepted"] is True
        assert ok.json()["target_tick"] == 1
        bad = await client.post("/command", json={
            "command_type": "DisableTx", "vendor_id": PROCESSOR[0], "product_id": PROCESSOR[1],
            "counterparty_id": eng.model.mal.mal_id})
        assert bad.status_code == 200
        assert (bad.json()["accepted"], bad.json()["rejection_reason"]) == (False, "unknown_counterparty")
        await _run(eng)
        snap = (await client.get("/snapshot")).json()
        product = snap["vendors"][PROCESSOR[0]]["products"][PROCESSOR[1]]
        assert product["disabled_counterparties"] == [ALPHA[0]]
        assert product["accepting_transact"] is True


# ================================================================ settlement-demand contract

@pytest.mark.asyncio
async def test_sequence_on_a_settlement_demand_contract():
    """The same step contract on a settlement demand: the rail warns the Pop
    that owes it a load, and stops loading for that Pop only."""
    data = _world(sequence=None, alpha_own_funds=15000.0, loads=True)
    demand = next(d for seq in _profile(data, "funding_rail_pipeline")["settlement_demand_sequences"]
                  for d in seq["settlement_demands"]
                  if d["settlement_demand_id"] == "sd_load_pop_to_rail")
    demand["non_payment_sequence"] = [
        dict(WARNING, text="Your load is unpaid."),
        dict(DISABLE_NEXT_DAY, date_policy="same_day", date_offset_days=None)]
    eng = _engine(data)
    executor = eng._pipeline_executor
    store = executor.balance_store
    rail = ("vendor_funding_row", "prod_bank_transfer")
    # A load demand pop_main cannot pay: its own funds are taken away after
    # the Load is accepted and before the settlement pass of tick 1.
    original = executor.run_post_adjudication

    def starve(tick_id, simulation_date):
        store.adjust("pop_main", "pop_cash", -store.balance("pop_main", "pop_cash"))
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = starve
    ev1 = await _run(eng)
    executor.run_post_adjudication = original
    warned = _warnings(ev1)
    assert [(w["agent_id"], w["settlement_demand_id"], w["text"]) for w in warned] == \
        [("pop_main", "sd_load_pop_to_rail", "Your load is unpaid.")]
    assert (warned[0]["creditor_agent_id"], warned[0]["creditor_product_id"]) == rail
    assert _disabled(eng, rail) == ["pop_main"]
    # Tick 2: pop_main has money again and asks to load; the rail refuses it
    # and serves the other Pop. The old demand is then paid in the pass.
    store.adjust("pop_main", "pop_cash", 400000.0)
    ev2 = await _run(eng)
    loads = {o["pop_id"]: o["reason_code"] for o in _events(ev2, "action_outcome")
             if o.get("intent_kind") == "Load"}
    assert loads == {"pop_main": DISABLED, "pop_beta": "OK"}
    assert _disabled(eng, rail) == [], "paying the load demand lifts the disable"
    ev3 = await _run(eng)
    loads = {o["pop_id"]: o["reason_code"] for o in _events(ev3, "action_outcome")
             if o.get("intent_kind") == "Load"}
    assert loads["pop_main"] == "OK"


# ================================================================ validation codes (criterion 10)

@pytest.mark.parametrize("step, code", [
    ({"date_policy": "same_day", "text": "x"}, "E_NON_PAYMENT_EVENT_TYPE_INVALID"),
    (dict(WARNING, event_type="suspend"), "E_NON_PAYMENT_EVENT_TYPE_INVALID"),
    ({"event_type": "warning", "date_policy": "same_day"}, "E_NON_PAYMENT_STEP_INVALID"),
    (dict(WARNING, text="  "), "E_NON_PAYMENT_STEP_INVALID"),
    (dict(WARNING, date_policy="in_a_while"), "E_NON_PAYMENT_STEP_INVALID"),
    ({"event_type": "warning", "text": "x"}, "E_NON_PAYMENT_STEP_INVALID"),
    (dict(WARNING, date_policy="next_working_day_plus_x"), "E_NON_PAYMENT_STEP_INVALID"),
    (dict(WARNING, overdue_amount=0), "E_NON_PAYMENT_STEP_INVALID"),
    (dict(WARNING, overdue_amount=-5), "E_NON_PAYMENT_STEP_INVALID"),
    (_penalty(amount_percentage=None), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(amount_percentage=0), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(fixed_amount={"amount": -1, "currency": "USD"}), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(fixed_amount={"amount": 5, "currency": "EUR"}), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(continue_while_unpaid=True), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(continue_while_unpaid=True, recurrence_date_policy="next_day_plus_x",
              recurrence_date_offset_days=1), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(continue_while_unpaid=True, recurrence_date_policy="next_day_plus_x",
              recurrence_date_offset_days=1, recurrence_anchor="first_fire"),
     "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(recurrence_anchor="previous_fire"), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(continue_while_unpaid=False, recurrence_date_policy="same_day"),
     "E_NON_PAYMENT_PENALTY_INVALID"),
    (dict(WARNING, amount_percentage=0.1), "E_NON_PAYMENT_PENALTY_INVALID"),
    (dict(DISABLE_NEXT_DAY, penalty_fee_id="fee_x"), "E_NON_PAYMENT_PENALTY_INVALID"),
    (_penalty(penalty_fee_id=None), "E_NON_PAYMENT_PENALTY_ID_INVALID"),
    (_penalty(penalty_fee_id=FEE), "E_NON_PAYMENT_PENALTY_ID_INVALID"),
    (_penalty(penalty_fee_id="fee_processor_services"), "E_NON_PAYMENT_PENALTY_ID_INVALID"),
])
def test_validation_codes_are_returned_exactly(step, code):
    with pytest.raises(ConfigValidationError) as exc:
        load_config_from_string(yamlio.dump(_world([step])))
    assert exc.value.code == code


def test_penalty_id_collides_with_a_settlement_demand_id_of_the_profile():
    data = _world(sequence=None)
    fee = _fee(data, "fee_funding_rail_load", "funding_rail_pipeline")
    fee["non_payment_sequence"] = [_penalty(penalty_fee_id="sd_load_pop_to_rail")]
    with pytest.raises(ConfigValidationError) as exc:
        load_config_from_string(yamlio.dump(data))
    assert exc.value.code == "E_NON_PAYMENT_PENALTY_ID_INVALID"


# ================================================================ criterion 11

FULL_SEQUENCE = [
    WARNING,
    _penalty(date_policy="next_day_plus_x", date_offset_days=0, overdue_amount=100.0,
             fixed_amount={"amount": 5, "currency": "USD"}, continue_while_unpaid=True,
             recurrence_date_policy="next_month_day_plus_x", recurrence_date_offset_days=0,
             recurrence_anchor="previous_fire"),
    DISABLE_NEXT_DAY,
]


def _graph_nodes(obj) -> list[dict]:
    """Every graph node of an analysis report, wherever the report nests it."""
    found: list[dict] = []
    if isinstance(obj, dict):
        if "kind" in obj and "attrs" in obj and "label" in obj:
            found.append(obj)
        for value in obj.values():
            found += _graph_nodes(value)
    elif isinstance(obj, list):
        for value in obj:
            found += _graph_nodes(value)
    return found


@pytest.mark.parametrize("source", ["default", "sequence"])
def test_world_builder_accepts_default_config_and_a_sequence(source):
    if source == "default":
        text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    else:
        text = yamlio.dump(_world(FULL_SEQUENCE))
    validated = validate_yaml_string(text)
    assert validated.valid, validated.errors
    normalized = normalize_yaml_string(text)
    assert normalized.valid and normalized.revalidates
    analyzed = analyze_yaml_string(text)
    assert analyzed.to_dict()["valid"] is True
    if source == "sequence":
        cfg, _ = load_config_from_string(normalized.normalized_yaml)
        steps = next(f for prof in cfg.pipeline.pipeline_profiles for seq in prof.fee_sequences
                     for f in seq.fees if f.fee_id == FEE).non_payment_sequence
        assert [s.event_type for s in steps] == ["warning", "penalty", "disable_tx"]
        assert steps[1].continues and steps[1].overdue_amount == 100.0
        fee_nodes = [n for n in _graph_nodes(analyzed.to_dict())
                     if n.get("kind") == "pv_fee" and n.get("label") == FEE]
        assert fee_nodes and all(
            [st["event_type"] for st in n["attrs"]["non_payment_sequence"]]
            == ["warning", "penalty", "disable_tx"] for n in fee_nodes)
        # Normalizing twice changes nothing.
        assert normalize_yaml_string(normalized.normalized_yaml).normalized_yaml == \
            normalized.normalized_yaml


# ================================================================ determinism

@pytest.mark.asyncio
async def test_sequences_keep_the_run_deterministic():
    async def trajectory() -> list:
        eng = _engine(_world(FULL_SEQUENCE))
        events = await _run(eng, 6)
        return [(e["event"], e["seq"],
                 {k: v for k, v in e["data"].items() if k != "committed_at"})
                for e in events if e["event"] != "state_snapshot"]
    assert await trajectory() == await trajectory()
