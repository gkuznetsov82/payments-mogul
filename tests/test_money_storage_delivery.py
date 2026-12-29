"""Money storage, handoff 92: the delivery-review fixes (ADR-0008 decisions
71-81, criteria 16-19 and 21). Criteria 20 and 22 are in
`tests/test_money_storage.py` beside the other validation cases.

- 16: an accepted `Spend` or `Withdraw` reduces available balance until its
  customer-funds debit executes or is terminally rejected (decision 71).
- 17: on a custodian, the counterparty of an issuer's claim is the issuer
  vendor (decision 72).
- 18: on the default world, a payment the Pop's claim covers leaves
  `pop_cash` unchanged (decisions 29, 58, 73).
- 19: asset-transfer ids name the owning product and carry a per-tick
  serial; each backing-cash event names exactly one transfer (decision 74).
- 21: fee invoices and netted settlement-demand invoices are per product
  (decision 77).
- Decision 79: the same demand id of two Pops paid in different rounds of
  one pass is not a cycle.

Fixture: tests/fixtures/v3_pipeline_full.yaml, through the helpers of
`tests/test_money_storage.py`.
"""

from __future__ import annotations

import copy
from collections import Counter

from engine import yamlio

import pytest

from engine.config.loader import load_config
from engine.simulation.engine import SimulationEngine

from tests.test_money_storage import (
    BANK, CUSTOMER_CASH, CUSTOMER_FUNDS, DEFAULT_CONFIG, ISSUER, POP_CASH, RAIL, RAIL_VAULT,
    _amount, _backing, _bank_is_whole, _bank_pop, _claim, _cmd, _engine_for, _events, _legs,
    _demand_cfg, _fixture_data, _link, _one_pop, _outcomes, _own_funds, _pop, _product, _profile,
    _row, _run_ticks, _second_instrument, _store, _sync_vault, _unpaid, _vendor, _write,
    QR_CHANNEL,
)

POP = "pop_main"
CLEARING_RULE = "Purchase-Clearing-Issuer"
WITHDRAW_DEMAND = "sd_withdraw_issuer_to_rail"


def _issuer(eng: SimulationEngine, product_id: str = ISSUER[1]):
    return eng.model.vendors[ISSUER[0]].products[product_id]


def _bank(eng: SimulationEngine):
    return eng.model.vendors[BANK[0]].products[BANK[1]]


def _authorized(events: list[dict], tick: int) -> float:
    return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Spend", tick=tick))


def _snapshot_product(eng: SimulationEngine, product_id: str = ISSUER[1]) -> dict:
    return eng.build_snapshot()["vendors"][ISSUER[0]]["products"][product_id]


# ================================================================ criterion 16

@pytest.mark.asyncio
async def test_a_cleared_spend_stays_held_while_the_correspondent_is_closed(tmp_path):
    """Decision 71: the clearing replaces the authorization hold with a hold
    of the cleared amount. While the correspondent cannot act the debit of
    the cardholder's row waits, so the row is unchanged, and the cleared
    amount still cannot be spent again. The waiting debit executes once when
    the correspondent reopens."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # asks for 4,000 a day
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    settlement_before = _claim(eng, ISSUER[1], "settlement")

    events = await _run_ticks(eng)                          # tick 1: authorization
    assert _authorized(events, 1) == 4000.0
    assert issuer.held_for_pop(POP) == 4000.0 and issuer.available_balance(POP) == 2000.0

    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: the clearing is refused
    refused = _legs(events, tick=2, trigger_id=CLEARING_RULE)
    assert {(t["status"], t["reason_code"]) for t in refused} == {("failed", "TRANSACT_CLOSED")}
    assert sum(_amount(t["amount"]) for t in refused) == 4000.0
    assert _row(eng) == 6000.0, "the debit waits: the row is unchanged"
    # The cleared 4,000 is still held, so today's Spend got the other 2,000
    # and no more. Without the hold it would have been approved for 4,000
    # against a row that owes 4,000 already.
    assert _authorized(events, 2) == 2000.0
    assert issuer.held_for_pop(POP) == 6000.0 and issuer.available_balance(POP) == 0.0
    assert issuer.pending_debit_for_pop(POP) == 4000.0
    assert _amount(_snapshot_product(eng)["held_amount"]) == 6000.0

    events = await _run_ticks(eng)                          # tick 3: still closed
    assert _authorized(events, 3) == 0.0, "nothing is available: no Spend is approved"
    assert issuer.pending_debit_for_pop(POP) == 6000.0, "the second clearing waits too"
    assert _row(eng) == 6000.0 and issuer.available_balance(POP) == 0.0
    waiting = [t["transfer_id"] for t in refused] + [
        t["transfer_id"] for t in _legs(events, tick=3, trigger_id=CLEARING_RULE)]
    assert len(set(waiting)) == len(waiting) == len(eng._pipeline_executor._pending_transfers)

    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)                          # tick 4: every waiting debit runs once
    done = _legs(events, tick=4, trigger_id=CLEARING_RULE)
    assert [(t["transfer_id"], t["status"]) for t in done] == [(i, "executed") for i in waiting]
    assert sum(_amount(t["amount"]) for t in done) == 6000.0
    assert _row(eng) == 0.0 and issuer.held_for_pop(POP) == 0.0
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(settlement_before + 6000.0, abs=0.01)
    assert eng._pipeline_executor._pending_transfers == []
    assert _authorized(events, 4) == 0.0
    events = await _run_ticks(eng)                          # tick 5: nothing runs again
    assert _legs(events, tick=5, trigger_id=CLEARING_RULE) == []
    assert _row(eng) == 0.0 and issuer.held_for_pop(POP) == 0.0
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_an_accepted_withdraw_stays_held_until_its_debit_executes(tmp_path):
    """Decision 71: a `Withdraw` adds its accepted amount to the holds. The
    issuer cannot pay the rail while its correspondent is closed, so the
    debit of the row has not run; the next `Withdraw` is sized on what is
    left, and the Pop is never paid out more than the row held."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15                 # half of the available balance a tick
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    customer_cash_before = _store(eng).balance(ISSUER[1], CUSTOMER_CASH)
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted

    def withdrawn(events, tick):
        return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", tick=tick))

    events = await _run_ticks(eng)
    assert withdrawn(events, 1) == 5000.0
    assert _unpaid(events) == [(WITHDRAW_DEMAND, "failed")]
    assert _row(eng) == 10000.0 and issuer.held_for_pop(POP) == 5000.0
    assert issuer.available_balance(POP) == 5000.0
    events = await _run_ticks(eng)
    assert withdrawn(events, 2) == 2500.0, "half of what the first Withdraw left"
    assert _row(eng) == 10000.0 and issuer.held_for_pop(POP) == 7500.0
    assert _store(eng).balance(POP, POP_CASH) == 0.0

    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    assert withdrawn(events, 3) == 1250.0
    debits = _legs(events, tick=3, trigger_id=WITHDRAW_DEMAND)
    assert sorted(_amount(t["amount"]) for t in debits) == [1250.0, 2500.0, 5000.0]
    assert {t["status"] for t in debits} == {"executed"}
    assert len({t["transfer_id"] for t in debits}) == 3
    assert _unpaid(events) == []
    assert _row(eng) == 1250.0 and issuer.held_for_pop(POP) == 0.0
    assert _store(eng).balance(POP, POP_CASH) == pytest.approx(8750.0, abs=0.01)
    assert customer_cash_before - _store(eng).balance(ISSUER[1], CUSTOMER_CASH) == pytest.approx(
        8750.0, abs=0.01), "the cash behind the row left with it, once"
    assert _store(eng).balance(RAIL[1], RAIL_VAULT) == pytest.approx(0.0, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_terminally_rejected_debit_ends_the_hold(tmp_path):
    """Decision 71: the hold ends when the debit is terminally rejected. A
    waiting debit whose row has since fallen short fails for good when the
    correspondent reopens: the hold goes and the transfer is not retried."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    await _run_ticks(eng)                                   # tick 1: authorization of 4,000
    eng.model.pops[POP].daily_active = 0.0                  # no further spend
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: clearing refused, 4,000 held
    refused = _legs(events, tick=2, trigger_id=CLEARING_RULE)
    assert issuer.pending_debit_for_pop(POP) == 4000.0
    # The row loses its money by other means (a test intervention).
    _store(eng).adjust(ISSUER[1], CUSTOMER_FUNDS, -5500.0, holder_id=POP)
    assert _row(eng) == 500.0
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)                          # tick 3: the first debit that is short fails for good
    today = _legs(events, tick=3, trigger_id=CLEARING_RULE)
    assert [t["transfer_id"] for t in today] == [t["transfer_id"] for t in refused]
    assert "failed" in {t["status"] for t in today}
    assert all(t["reason_code"] != "TRANSACT_CLOSED" for t in today)
    assert eng._pipeline_executor._pending_transfers == []
    assert issuer.held_for_pop(POP) == 0.0, "terminal rejection ends the hold"
    events = await _run_ticks(eng)
    assert _legs(events, tick=4, trigger_id=CLEARING_RULE) == []


@pytest.mark.asyncio
async def test_holds_last_no_longer_than_the_tick_when_the_debit_runs(tmp_path):
    """With the correspondent open the debit executes in the tick of the
    clearing or of the `Withdraw`: no pending-debit hold outlives the tick,
    on either message pattern."""
    from tests.test_money_storage import _fixture_data
    data = _fixture_data()                                  # both Pops: dual-message and single-message
    for pop in data["world"]["pops"]:
        pop["product_links"][0]["withdraws_per_month"] = 3
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    for _ in range(4):
        events = await _run_ticks(eng)
        for pop_id in ("pop_main", "pop_qr"):
            assert issuer.pending_debit_for_pop(pop_id) == 0.0
        assert _outcomes(events, "Withdraw") and _unpaid(events) == []
    # The single-message Pop holds nothing; the dual-message Pop holds its
    # open authorizations only.
    assert issuer.held_for_pop("pop_qr") == 0.0
    assert issuer.held_for_pop("pop_main") > 0.0


@pytest.mark.asyncio
async def test_a_single_message_spend_stays_held_while_the_correspondent_is_closed(tmp_path):
    """Spec 31 §Holds: an accepted single-message `Spend` adds its accepted
    amount and stays held until its debit executes. With the correspondent
    closed the financial message is accepted, its debit waits, and the next
    day's `Spend` is sized on what is left."""
    data = _fixture_data()
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_qr"]
    pop = data["world"]["pops"][0]
    pop["refund_to_purchase_ratio"] = 0.0
    pop["product_links"][0].update({"opening_balance": 6000.0, "loads_per_month": 0})
    pop["daily_transact_amount"] = 5.0                      # 2000 x 0.4 x 5 = 4,000 a day
    cash = _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]
    cash["opening_amount"] = 6000.0
    eng = _engine_for(_write(tmp_path, data))
    issuer, qr = _issuer(eng), "pop_qr"
    assert eng.model.vendors[QR_CHANNEL[0]].products[QR_CHANNEL[1]].message_pattern == "single_message"
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted

    def spent(events, tick):
        return sum(_amount(o["successful_total_amount"])
                   for o in _outcomes(events, "Spend", tick=tick) if o["pop_id"] == qr)

    events = await _run_ticks(eng)
    assert spent(events, 1) == 4000.0
    refused = _legs(events, tick=1, trigger_id=CLEARING_RULE)
    assert {(t["status"], t["reason_code"]) for t in refused} == {("failed", "TRANSACT_CLOSED")}
    assert _row(eng, qr) == 6000.0
    assert issuer.pending_debit_for_pop(qr) == 4000.0 == issuer.held_for_pop(qr)
    events = await _run_ticks(eng)
    assert spent(events, 2) == 2000.0, "only what the first Spend left"
    assert issuer.held_for_pop(qr) == 6000.0 and issuer.available_balance(qr) == 0.0
    events = await _run_ticks(eng)
    assert spent(events, 3) == 0.0
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    done = _legs(events, tick=4, trigger_id=CLEARING_RULE)
    assert {t["status"] for t in done} == {"executed"}
    assert sum(_amount(t["amount"]) for t in done) == 6000.0
    assert _row(eng, qr) == 0.0 and issuer.held_for_pop(qr) == 0.0
    assert eng._pipeline_executor._pending_transfers == []
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_fee_taken_from_the_row_does_not_end_the_hold_of_the_withdraw(tmp_path):
    """The hold stands for the accepted amount. A cardholder fee debited
    from the same row at acceptance is not the debit of that amount: the
    `Withdraw` stays held until the issuer has paid the rail and the
    principal leaves the row. Here the issuer cannot pay (its settlement
    claim is empty), so every later `Withdraw` is sized on what is left."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    profile = _profile(data, "prepaid_card_pipeline")
    profile["fee_sequences"][0]["fees"].append({
        "fee_id": "fee_withdraw_cardholder", "trigger_ids": ["Withdraw"],
        "beneficiary_role": "self_agent", "beneficiary_product_role": "product_role",
        "payer_role": "cardholder_counterparty", "non_payable_statement": True,
        "invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
        "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0,
        "settlement_value_date_policy": "same_day", "settlement_value_date_offset_days": 0,
        "settlement_trigger_event": "invoice_transaction_event", "amount_percentage": 0.01})
    profile["asset_transfer_rules"].append({
        "trigger_id": "fee_withdraw_cardholder", "source_container_ref": CUSTOMER_FUNDS,
        "destination_claim": {"custodian_role": "correspondent_product", "claim_ref": "fees"},
        "amount_basis": "fee_amount", "value_date_policy": "same_day"})
    for row in _product(data, *BANK)["deposit_opening_balances"]:
        if row["claim_ref"] == "settlement":
            row["opening_amount"] = 0.0
    _sync_vault(data)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    accepted = fees = 0.0
    for tick in range(1, 6):
        events = await _run_ticks(eng)
        accepted += sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", tick=tick))
        fee_legs = _legs(events, tick=tick, trigger_id="fee_withdraw_cardholder")
        assert fee_legs and {t["status"] for t in fee_legs} == {"executed"}
        fees += sum(_amount(t["amount"]) for t in fee_legs)
        assert _unpaid(events) and {d for d, _ in _unpaid(events)} == {WITHDRAW_DEMAND}
        # The row has lost the fees only; every accepted amount is still held.
        assert _row(eng) == pytest.approx(10000.0 - fees, abs=0.01)
        assert issuer.held_for_pop(POP) == pytest.approx(accepted, abs=0.01)
        assert issuer.available_balance(POP) == pytest.approx(10000.0 - fees - accepted, abs=0.01)
    assert 9000.0 < accepted < 10000.0 - fees + 0.01


@pytest.mark.asyncio
async def test_no_hold_where_the_profile_authors_no_debit_of_the_row(tmp_path):
    """A hold waits for a debit of the Pop's row. A profile with no rule
    that draws the row for the cleared amount gives the clearing nothing to
    wait for, so it places no hold; one left with nothing outstanding ends
    with the settlement pass."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    profile = _profile(data, "prepaid_card_pipeline")
    before = len(profile["asset_transfer_rules"])
    profile["asset_transfer_rules"] = [
        r for r in profile["asset_transfer_rules"]
        if not (r["trigger_id"] == CLEARING_RULE and r.get("source_container_ref") == CUSTOMER_FUNDS)]
    assert len(profile["asset_transfer_rules"]) == before - 1
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    await _run_ticks(eng)
    events = await _run_ticks(eng)                          # tick 2: the clearing
    assert _legs(events, tick=2, trigger_id=CLEARING_RULE) == []
    assert issuer.pending_debit_for_pop(POP) == 0.0
    # A hold nothing stands behind ends with the pass; one whose chain still
    # has a demand to be invoiced (the scheme's, here) stays.
    ex = eng._pipeline_executor
    open_chain = next(ex._instruction_key(c.ctx) for g in ex._demand_invoice_groups.values()
                      for c in g.components if c.ctx is not None)
    issuer.hold_pending_debit(POP, ("Withdraw", POP, "nothing behind it"), 10.0)
    issuer.hold_pending_debit(POP, open_chain, 5.0)
    eng.model.pops[POP].daily_active = 0.0
    await _run_ticks(eng)                                   # tick 3: that demand is invoiced, not yet due
    assert issuer.pending_debit_instructions() == [(POP, open_chain)]


def test_a_debit_ends_its_own_part_of_the_hold(tmp_path):
    """One instruction may be debited by more than one rule. Each debit ends
    its own amount of the hold, a rounding remainder goes with the last one,
    and holds of other instructions and other Pops are not touched."""
    eng = _engine_for(_write(tmp_path, _one_pop(opening_balance=1000.0)))
    issuer = _issuer(eng)
    first, second = ("Withdraw", POP, 1), ("Withdraw", POP, 2)
    issuer.hold_pending_debit(POP, first, 100.004)
    issuer.hold_pending_debit(POP, second, 50.0)
    issuer.hold_pending_debit("pop_other", first, 7.0)
    assert issuer.held_for_pop(POP) == pytest.approx(150.004)
    assert issuer.available_balance(POP) == pytest.approx(1000.0 - 150.004)
    issuer.reduce_pending_debit(POP, first, 30.0, tolerance=0.005)
    assert issuer.pending_debit_for_pop(POP) == pytest.approx(120.004)
    issuer.reduce_pending_debit(POP, first, 70.0, tolerance=0.005)       # 0.004 left: within rounding
    assert issuer.pending_debit_for_pop(POP) == 50.0
    assert sorted(issuer.pending_debit_instructions()) == [(POP, second), ("pop_other", first)]
    issuer.hold_pending_debit_at_least(POP, second, 40.0)                # never lowers a hold
    assert issuer.pending_debit_for_pop(POP) == 50.0
    issuer.hold_pending_debit_at_least(POP, second, 50.01)
    assert issuer.pending_debit_for_pop(POP) == 50.01
    issuer.reduce_pending_debit(POP, ("Withdraw", POP, 3), 10.0)         # unknown instruction: nothing
    assert issuer.held_amount == pytest.approx(57.01)
    assert issuer.release_pending_debit(POP, second) == 50.01
    assert issuer.held_for_pop(POP) == 0.0 and issuer.held_for_pop("pop_other") == 7.0


# ================================================================ criterion 17

@pytest.mark.asyncio
async def test_disable_tx_on_the_correspondent_names_the_issuer_vendor(tmp_path):
    """Decision 72: on a custodian the counterparty of an issuer's claim is
    the issuer vendor. `DisableTx` naming that vendor refuses every movement
    of the issuer's claims, payments and asset-transfer ends alike, and
    leaves a Pop's claim alone; `EnableTx` lifts it. The instrument's
    `product_id` is the key of the row, not a counterparty."""
    data = _one_pop(opening_balance=4000.0, loads_per_month=30, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 0.5               # 2,000 a day
    _link(data)["load_target_amount"] = 20.0                # 500 onboard a tick: the target grows by 10,000
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    issuer, bank = _issuer(eng), _bank(eng)
    await _run_ticks(eng)                                   # tick 1: a load settles, a spend is authorized
    row_after_load = _row(eng)
    assert row_after_load > 4000.0

    # The row key is not a counterparty: nothing is refused.
    refused = await eng.submit_command(_cmd("DisableTx", BANK, ISSUER[1]))
    assert not refused.accepted
    bank.disable_tx(ISSUER[1])
    ex = eng._pipeline_executor
    assert ex._custodian_gate_reason(
        ex._claim_part(ex._custodians[BANK[1]], ISSUER[1], "settlement")) is None
    bank.enable_tx(ISSUER[1])

    assert (await eng.submit_command(_cmd("DisableTx", BANK, ISSUER[0], command_id="c2"))).accepted
    claim_before = _claim(eng, POP, "own_funds")
    events = await _run_ticks(eng)                          # tick 2
    # The clearing's debit ends on the issuer's settlement claim: refused.
    clearing = _legs(events, tick=2, trigger_id=CLEARING_RULE)
    assert clearing and {(t["status"], t["reason_code"]) for t in clearing} == {
        ("failed", "COUNTERPARTY_TX_DISABLED")}
    # Each waiting debit is held for the amount its transfer will draw.
    assert issuer.pending_debit_for_pop(POP) == pytest.approx(
        sum(_amount(t["amount"]) for t in clearing), abs=1e-9)
    # The Pop's own claim still moves: the bank paid the rail for its load.
    loads = _outcomes(events, "Load", tick=2)
    paid = {r["settlement_demand_id"]: r["final_status"]
            for r in _events(events, "settlement_resolution_event", tick=2)}
    assert _amount(loads[0]["successful_total_amount"]) > 0
    assert paid["sd_load_pop_to_rail"] == "paid"
    assert paid["sd_load_rail_to_issuer"] == "failed", "the credit to the issuer's claim is refused"
    assert _claim(eng, POP, "own_funds") < claim_before
    assert _row(eng) == row_after_load

    assert (await eng.submit_command(_cmd("EnableTx", BANK, ISSUER[0], command_id="c3"))).accepted
    events = await _run_ticks(eng)                          # tick 3: everything that waited runs
    assert _unpaid(events) == []
    done = _legs(events, tick=3, trigger_id=CLEARING_RULE)
    assert {t["status"] for t in done} == {"executed"}
    assert [t["transfer_id"] for t in done[:len(clearing)]] == [t["transfer_id"] for t in clearing]
    assert eng._pipeline_executor._pending_transfers == []
    assert issuer.pending_debit_for_pop(POP) == 0.0
    _bank_is_whole(eng)


# ================================================================ criterion 18

@pytest.mark.asyncio
async def test_default_world_a_payment_the_claim_covers_leaves_pop_cash_unchanged():
    """Decisions 29 and 58, with the wire names of decision 73, on the shipped
    world: a Pop's payment draws its claim first. When the claim covers the
    amount, one transfer is named and `pop_cash` is not touched; cash is
    drawn only for what the claim could not give, and then the claim is left
    empty."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg, config_path=DEFAULT_CONFIG)
    eng.state_from_idle()
    ex = eng._pipeline_executor
    store = ex.balance_store
    pop_ids = sorted(eng.model.pops)
    claims = {pop_id: ex._pop_claims[pop_id] for pop_id in pop_ids if pop_id in ex._pop_claims}
    assert claims, "the shipped Pop is banked"

    def stocks(pop_id):
        part = claims[pop_id]
        return (store.balance(part.product_id, part.container_ref,
                              holder_id=part.holder_id, claim_ref=part.claim_ref),
                store.balance(pop_id, POP_CASH))

    seen = Counter()
    original = ex._execute_payment

    def watched(payable, *args, **kwargs):
        before = {pop_id: stocks(pop_id) for pop_id in claims}
        paid = original(payable, *args, **kwargs)
        for pop_id in claims:
            claim_before, cash_before = before[pop_id]
            claim_after, cash_after = stocks(pop_id)
            drawn = (claim_before - claim_after) + (cash_before - cash_after)
            if not paid or drawn <= 0.0:
                assert cash_after >= cash_before, "an unpaid invoice draws nothing"
                continue
            if claim_before >= drawn - 1e-9:
                assert cash_after == cash_before, (payable.invoice_id, claim_before, drawn)
                seen["claim_covered"] += 1
            else:
                assert claim_after == pytest.approx(0.0, abs=1e-6), payable.invoice_id
                assert cash_before - cash_after == pytest.approx(drawn - claim_before, abs=1e-6)
                seen["claim_then_cash"] += 1
        return paid

    ex._execute_payment = watched
    events = await _run_ticks(eng, 20)
    assert seen["claim_covered"] > 0

    # The same on the wire: a resolution names the claim transfer first and
    # `pop_cash` second; a payment with one transfer from the claim has no
    # `pop_cash` transfer at all.
    transfers = {t["transfer_id"]: t for t in _events(events, "value_transfer_event")}
    one_stock = 0
    for res in _events(events, "settlement_resolution_event"):
        if res["final_status"] != "paid":
            continue
        legs = [transfers[i] for i in res["transfer_ids"]]
        assert all(t["backing_of_transfer_id"] is None for t in legs)
        if legs and legs[0].get("source_holder_id") in claims and legs[0].get("source_claim_ref"):
            assert legs[0]["source_container_ref"] != POP_CASH
            if len(legs) == 1:
                one_stock += 1
            else:
                assert [t["source_container_ref"] for t in legs[1:]] == [POP_CASH]
                assert legs[1]["source_holder_id"] is None and legs[1]["source_claim_ref"] is None
    assert one_stock > 0


# ================================================================ criterion 19

@pytest.mark.asyncio
async def test_default_world_asset_transfer_ids_are_unique_and_backing_names_one():
    """Decision 74: an asset-transfer id names the owning product and
    carries a per-tick serial among the transfers of that product, trigger
    and Pop. The shipped world clears several needs of one Pop at one card
    in one tick, and its two issuers share a profile: every transfer has its
    own id, and each backing-cash event names exactly one transfer."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg, config_path=DEFAULT_CONFIG)
    eng.state_from_idle()
    events = await _run_ticks(eng, 6)
    transfers = _events(events, "value_transfer_event")
    rule_transfers = [t for t in transfers if t["backing_of_transfer_id"] is None
                      and not t["trigger_id"].startswith("inv_")]
    assert rule_transfers
    ids = Counter(t["transfer_id"] for t in transfers)
    assert [i for i, n in ids.items() if n > 1] == [], "every transfer event has its own id"

    groups: dict[tuple, list[dict]] = {}
    for t in rule_transfers:
        pop_id = t.get("source_holder_id") or t.get("destination_holder_id")
        if pop_id not in eng.model.pops:
            pop_id = next((p for p in eng.model.pops if f"_{p}_" in t["transfer_id"]), None)
        groups.setdefault((t["product_id"], t["trigger_id"], t["tick_id"], pop_id), []).append(t)
    shared = {k: v for k, v in groups.items() if len(v) > 1}
    assert shared, "the shipped world emits several transfers per product, trigger, tick and Pop"
    for (product_id, trigger_id, tick_id, pop_id), group in groups.items():
        stem = f"xfer_{product_id}_{trigger_id}_{tick_id}" + (f"_{pop_id}" if pop_id else "")
        assert [t["transfer_id"] for t in group] == [f"{stem}_{n}" for n in range(1, len(group) + 1)]
    # Two issuers on one profile no longer share an id.
    profiles = {p.product_id: p.cfg_profile_id for v in eng.model.vendors.values()
                for p in v.products.values()}
    by_profile = Counter(profiles[t["product_id"]] for t in rule_transfers)
    assert any(n > 1 for n in Counter(profiles.values()).values()) and by_profile

    backing = [t for t in transfers if t["backing_of_transfer_id"] is not None]
    assert backing
    for cash in backing:
        assert ids[cash["backing_of_transfer_id"]] == 1
        assert cash["transfer_id"] == cash["backing_of_transfer_id"] + "_cash"
    for t in rule_transfers:
        assert len(_backing(events, t)) <= 1


# ================================================================ criterion 21

@pytest.mark.asyncio
async def test_one_vendor_with_two_instruments_is_invoiced_and_pays_per_instrument(tmp_path):
    """Decision 77: fee invoices and netted settlement-demand invoices are
    per product. Two cards of one vendor do not share an invoice, their
    demands do not net together, and each invoice is paid from the claim of
    the card it names."""
    data = _one_pop(opening_balance=30000.0, loads_per_month=0, daily_active=0.4)
    second = _second_instrument(data, opening_balance=30000.0)
    _pop(data)["product_links"][1]["opening_balance"] = 10000.0      # a quarter of the wallet
    _pop(data)["daily_transact_amount"] = 0.1
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    cards = (ISSUER[1], second)
    fees_before = {card: _claim(eng, card, "fees") for card in cards}
    events = await _run_ticks(eng, 37)

    invoices = [i for i in _events(events, "invoice_transaction_event")
                if i["payable"] and i["debtor_agent_id"] == ISSUER[0]]
    transfers = {t["transfer_id"]: t for t in _events(events, "value_transfer_event")}
    resolutions = {r["invoice_id"]: r for r in _events(events, "settlement_resolution_event")
                   if r["final_status"] == "paid"}
    assert {i["invoice_category"] for i in invoices} == {"fee", "settlement_demand"}

    paid_from: dict[str, Counter] = {"fee": Counter(), "settlement_demand": Counter()}
    for inv in invoices:
        card = inv["debtor_product_id"]
        assert card in cards and inv["payer_product_id"] == card, inv["invoice_id"]
        assert card in inv["invoice_id"]
        res = resolutions.get(inv["invoice_id"])
        if res is None:
            continue                                         # not yet due
        leg, = [transfers[i] for i in res["transfer_ids"]]
        claim_ref = "fees" if inv["invoice_category"] == "fee" else "settlement"
        assert (leg["source_holder_id"], leg["source_claim_ref"]) == (card, claim_ref), inv["invoice_id"]
        assert _amount(leg["amount"]) == _amount(inv["amount"])
        paid_from[inv["invoice_category"]][card] += _amount(leg["amount"])

    # One invoice per card for each fee and issue date, and for each day's
    # netted scheme settlement.
    per_key: dict[tuple, set] = {}
    for inv in invoices:
        key = (inv["invoice_category"], inv["fee_id"], inv["creditor_product_id"], inv["invoice_issue_date"])
        per_key.setdefault(key, set()).add(inv["debtor_product_id"])
    assert all(v == set(cards) for v in per_key.values()), per_key
    assert len(invoices) == 2 * len(per_key)

    # Each card's netted invoice is its own purchases less its own refunds.
    for card in cards:
        cleared = sum(_amount(t["amount"]) for t in _legs(events, trigger_id=CLEARING_RULE)
                      if t["product_id"] == card and t["tick_id"] == 2)
        first = next(i for i in invoices if i["invoice_category"] == "settlement_demand"
                     and i["debtor_product_id"] == card)
        assert 0 < _amount(first["amount"]) <= cleared
    amounts = {card: next(_amount(i["amount"]) for i in invoices
                          if i["invoice_category"] == "settlement_demand" and i["debtor_product_id"] == card)
               for card in cards}
    assert amounts[cards[0]] == pytest.approx(3 * amounts[cards[1]], rel=0.01)

    # Fees left each card's own fee claim, and only that.
    for card in cards:
        assert paid_from["fee"][card] > 0 and paid_from["settlement_demand"][card] > 0
        assert fees_before[card] - _claim(eng, card, "fees") == pytest.approx(paid_from["fee"][card], abs=0.01)
    assert paid_from["fee"][cards[0]] != paid_from["fee"][cards[1]]
    assert _unpaid(events) == []
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_fee_to_a_vendor_named_by_agent_only_is_received_by_a_product_of_that_vendor(tmp_path):
    """Decision 77 names the product of a vendor side when there is one. A
    fee whose beneficiary is named by agent only, and owns several products,
    carries no creditor product: it is not labelled with the product that
    accrued it (the payer's), and it is received where that vendor receives
    fees."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    processor = ("vendor_processor", "prod_processor_services")
    _profile(data, "prepaid_card_pipeline")["fee_sequences"][0]["fees"].append({
        "fee_id": "fee_issuer_to_processor", "trigger_ids": [CLEARING_RULE],
        "beneficiary_role": "processor_agent", "payer_role": "ctx.instrument",
        "invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
        "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0,
        "settlement_value_date_policy": "same_day", "settlement_value_date_offset_days": 0,
        "settlement_trigger_event": "invoice_transaction_event", "amount_percentage": 0.01})
    _product(data, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["processor_agent"] = {
        "agent_id": processor[0]}
    twin = copy.deepcopy(_product(data, *processor))
    twin["product_id"] = processor[1] + "_b"
    twin["pipeline_role_bindings"]["entity_roles"]["self_product"] = {"product_id": twin["product_id"]}
    _vendor(data, processor[0])["products"].append(twin)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    invoices = [i for i in _events(events, "invoice_transaction_event")
                if i["fee_id"] == "fee_issuer_to_processor"]
    assert [_amount(i["amount"]) for i in invoices] == [40.0, 20.0]
    for inv in invoices:
        assert inv["creditor_agent_id"] == processor[0] and inv["creditor_product_id"] is None
        assert (inv["debtor_agent_id"], inv["debtor_product_id"]) == ISSUER
    paid = {r["invoice_id"]: r for r in _events(events, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    assert set(paid) >= {i["invoice_id"] for i in invoices}
    legs = [t for t in _legs(events) if t["trigger_id"] in {i["invoice_id"] for i in invoices}]
    assert {(t["source_holder_id"], t["source_claim_ref"], t["destination_product_id"]) for t in legs} == {
        (ISSUER[1], "fees", processor[1])}
    assert [m["message_type"] for m in _events(events, "operator_message_event")] == []


@pytest.mark.asyncio
async def test_purchases_and_refunds_net_when_scheme_and_issuer_are_one_vendor(tmp_path):
    """Spec 40 §Refund/purchase netting direction rule with decision 77: the
    canonical side is fixed by agent id, then product id, so the purchase
    and refund demands between two products of one vendor net into one
    invoice, as they do between two vendors."""
    data = _one_pop(opening_balance=30000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 0.1
    _pop(data)["refund_to_purchase_ratio"] = 0.25
    _own_funds(data, 0.0, 0.0)
    scheme = _product(data, "vendor_scheme", "prod_scheme_access")
    scheme["pipeline_role_bindings"]["entity_roles"]["self_agent"] = {"agent_id": ISSUER[0]}
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != "vendor_scheme"]
    _vendor(data, ISSUER[0])["products"].append(scheme)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 5)

    def accrued(demand_id):
        return sum(_amount(d["amount"]) for d in _events(
            events, "settlement_demand_event", tick=2, settlement_demand_id=demand_id))

    purchases, refunds = accrued("sd_scheme_purchase_clearing"), accrued("sd_scheme_refund_clearing")
    assert (purchases, refunds) == (400.0, 100.0)
    issued = [i for i in _events(events, "invoice_transaction_event", tick=3)
              if i["invoice_category"] == "settlement_demand"]
    invoice, = issued
    assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == (
        "prod_scheme_access", ISSUER[1])
    assert _amount(invoice["amount"]) == purchases - refunds
    resolution, = [r for r in _events(events, "settlement_resolution_event")
                   if r["invoice_id"] == invoice["invoice_id"]]
    assert resolution["final_status"] == "paid"
    assert _amount(resolution["settled_amount"]) == 300.0


def _withdrawn(events, tick):
    return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", tick=tick))


def _authorized(events, tick):
    return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Spend", tick=tick))


@pytest.mark.asyncio
async def test_disable_tx_naming_the_issuer_vendor_refuses_a_payment_from_its_claim(tmp_path):
    """Criterion 17, the paying side: with the correspondent's gate closed
    for the issuer vendor, the issuer's payment of the rail out of its
    settlement claim is refused, nothing leaves the claim and the Pop is not
    paid out. `EnableTx` lets the same invoice be paid."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    claim_before = _claim(eng, ISSUER[1], "settlement")
    assert (await eng.submit_command(_cmd("DisableTx", BANK, ISSUER[0]))).accepted
    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    assert _unpaid(events) == [(WITHDRAW_DEMAND, "failed")]
    refused, = _events(events, "invoice_transaction_event", tick=1, settlement_demand_id=WITHDRAW_DEMAND)
    message, = [m for m in _events(events, "operator_message_event")
                if m["message_type"] == "insufficient_funds" or "COUNTERPARTY_TX_DISABLED" in m["body"]]
    assert "COUNTERPARTY_TX_DISABLED" in message["body"]
    assert _claim(eng, ISSUER[1], "settlement") == claim_before
    assert _store(eng).balance(POP, POP_CASH) == 0.0 and _row(eng) == 10000.0
    assert _issuer(eng).held_for_pop(POP) == 5000.0
    assert (await eng.submit_command(_cmd("EnableTx", BANK, ISSUER[0], command_id="c2"))).accepted
    events = await _run_ticks(eng)
    late, = [r for r in _events(events, "settlement_resolution_event", tick=2)
             if r["invoice_id"] == refused["invoice_id"]]
    assert late["final_status"] == "paid"
    assert _unpaid(events) == []
    assert _store(eng).balance(POP, POP_CASH) == 5000.0 + _withdrawn(events, 2)
    assert _issuer(eng).held_for_pop(POP) == 0.0
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_fee_payer_named_by_agent_only_is_invoiced_per_card(tmp_path):
    """Criterion 21 where the role does not name the product: the scheme's
    fee names its payer by agent only. The product of that side is the
    chain's instrument, so each card gets its own invoice and pays it from
    its own fee claim."""
    data = _one_pop(opening_balance=30000.0, loads_per_month=0, daily_active=0.4)
    second = _second_instrument(data, opening_balance=30000.0)
    _pop(data)["daily_transact_amount"] = 0.1
    _own_funds(data, 0.0, 0.0)
    scheme = ("vendor_scheme", "prod_scheme_access")
    _product(data, *scheme)["pipeline_role_bindings"]["entity_roles"]["issuer_agent"] = {
        "agent_id": ISSUER[0]}
    fee = next(f for seq in _profile(data, "scheme_access_pipeline")["fee_sequences"]
               for f in seq["fees"] if f["fee_id"] == "fee_scheme_access")
    fee["payer_role"] = "issuer_agent"
    fee.pop("payer_product_role", None)
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
    eng = _engine_for(_write(tmp_path, data))
    cards = (ISSUER[1], second)
    before = {card: _claim(eng, card, "fees") for card in cards}
    events = await _run_ticks(eng, 3)
    invoices = [i for i in _events(events, "invoice_transaction_event")
                if i["fee_id"] == "fee_scheme_access"]
    assert invoices
    by_tick = Counter((i["tick_id"], i["payer_product_id"]) for i in invoices)
    assert set(by_tick.values()) == {1}, "one invoice per card and day"
    assert {card for _tick, card in by_tick} == set(cards)
    for card in cards:
        billed = sum(_amount(i["amount"]) for i in invoices if i["payer_product_id"] == card)
        assert billed > 0.0
        assert before[card] - _claim(eng, card, "fees") == pytest.approx(billed, abs=0.005)
        assert all(card in i["invoice_id"] for i in invoices if i["payer_product_id"] == card)
    assert _unpaid(events) == []


@pytest.mark.asyncio
async def test_a_base_class_instrument_holds_an_accepted_withdraw(tmp_path):
    """The pending-debit hold is state of every instrument with a balance
    container, not of the prepaid card class: a `GenericProduct` instrument
    holds an accepted `Withdraw`, sizes the next one on the remainder and
    reports `held_amount` in its snapshot."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    product = _product(data, *ISSUER)
    product["product_class"] = "GenericProduct"
    for key in ("transaction_friction", "onboarding_friction"):
        product.pop(key, None)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    assert type(issuer).__name__ == "GenericProduct"
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted

    def snapshot_held():
        return _amount(eng.build_snapshot()["vendors"][ISSUER[0]]["products"][ISSUER[1]]["held_amount"])

    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    assert issuer.held_for_pop(POP) == 5000.0 == snapshot_held()
    events = await _run_ticks(eng)
    assert _withdrawn(events, 2) == 2500.0
    assert issuer.held_for_pop(POP) == 7500.0 == snapshot_held()
    assert _row(eng) == 10000.0 and issuer.available_balance(POP) == 2500.0


@pytest.mark.asyncio
async def test_a_waiting_debit_alone_keeps_its_hold(tmp_path):
    """A debit a custodian refused keeps the hold by itself. Here the chain
    accrues no settlement demand, so no invoice of the chain is open: the
    cleared `Spend` stays held only because its debit waits."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    _profile(data, "scheme_access_pipeline")["settlement_demand_sequences"] = []
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    events = await _run_ticks(eng)
    assert _authorized(events, 1) == 4000.0
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)
    assert _events(events, "settlement_demand_event", tick=2) == []
    assert len(eng._pipeline_executor._pending_transfers) >= 1
    assert issuer.pending_debit_for_pop(POP) == 4000.0
    assert _row(eng) == 6000.0
    assert _authorized(events, 2) == 2000.0, "sized on what the first authorization left"
    events = await _run_ticks(eng)
    assert _authorized(events, 3) == 0.0
    assert issuer.held_for_pop(POP) == 6000.0 and issuer.available_balance(POP) == 0.0


@pytest.mark.asyncio
async def test_a_demand_not_yet_invoiced_keeps_the_hold_of_its_withdraw(tmp_path):
    """The issuer's demand to pay the rail is invoiced two days later. Until
    then no invoice of the chain exists and no debit waits, and the accepted
    `Withdraw` is still held: its debit has not executed."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    _demand_cfg(data, "prepaid_card_pipeline", WITHDRAW_DEMAND).update({
        "invoice_issue_date_policy": "next_day_plus_x", "invoice_issue_date_offset_days": 2,
        "payment_due_date_policy": "next_day_plus_x", "payment_due_date_offset_days": 2})
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    expected = [(5000.0, 5000.0), (2500.0, 7500.0)]
    for tick, (withdrawn, held) in enumerate(expected, start=1):
        events = await _run_ticks(eng)
        assert _events(events, "invoice_transaction_event", tick=tick,
                       settlement_demand_id=WITHDRAW_DEMAND) == []
        assert _withdrawn(events, tick) == withdrawn
        assert issuer.held_for_pop(POP) == held and _row(eng) == 10000.0


@pytest.mark.asyncio
async def test_the_transfer_serial_counts_per_pop(tmp_path):
    """Spec 52: the serial counts the transfers of one product, trigger,
    tick and Pop. Two Pops on one card each start at 1."""
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    events = await _run_ticks(eng, 3)
    legs = [t for t in _legs(events, tick=2, trigger_id=CLEARING_RULE)
            if t["source_container_ref"] == CUSTOMER_FUNDS]
    serials = {}
    for leg in legs:
        stem, _, serial = leg["transfer_id"].rpartition("_")
        assert stem == f"xfer_{ISSUER[1]}_{CLEARING_RULE}_2_{leg['source_holder_id']}"
        serials.setdefault(leg["source_holder_id"], []).append(int(serial))
    assert set(serials) == {"pop_main", "pop_qr"}
    for pop_id, numbers in serials.items():
        assert numbers == list(range(1, len(numbers) + 1)), pop_id


@pytest.mark.asyncio
async def test_the_same_demand_of_two_pops_paid_in_different_rounds_is_not_a_cycle(tmp_path):
    """Decision 79: the cycle rule is keyed by demand id and chain, and the
    chain carries the Pop. Two Pops load one card in one tick; the banked
    Pop's custodian opens only before round 2 of the pass, so its
    `sd_load_pop_to_rail` is paid a round after the other Pop's. That is
    another chain, not a repeat: no cycle is reported and both loads settle
    in the tick."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    for pop in data["world"]["pops"]:
        pop["daily_active"] = 0.0
        pop["refund_to_purchase_ratio"] = 0.0
        pop["product_links"][0].update({"opening_balance": 0.0, "loads_per_month": 30})
        pop["channel_links"] = [link for link in pop.get("channel_links", [])
                                if link["vendor_id"] != QR_CHANNEL[0]]
    _own_funds(data, 10.0, 0.0, "pop_qr")
    # A second bank for `pop_main` only, so the issuer's correspondent stays open.
    second = ("vendor_bank_2", "prod_bank_deposits_2")
    vendor = yamlio.load(yamlio.dump(_vendor(data, BANK[0]))
                         .replace(BANK[1], second[1]).replace(BANK[0], second[0]))
    vendor["products"][0]["deposit_opening_balances"] = []
    vendor["products"][0]["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    data["world"]["vendor_agents"].append(vendor)
    _pop(data)["own_funds"] = {
        "opening_amount": 10.0, "daily_income": 0.0, "cash_share": 1.0,
        "custodian_product": {"vendor_id": second[0], "product_id": second[1]}}
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "load_payer"
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    ex = eng._pipeline_executor
    bank = eng.model.vendors[second[0]].products[second[1]]
    run_pass, autopay = ex.run_post_adjudication, ex._attempt_autopay
    rounds = []

    def shut_then_run(tick_id, simulation_date):
        bank.accepting_transact = False
        return run_pass(tick_id=tick_id, simulation_date=simulation_date)

    def open_before_round_two(tick_id, simulation_date):
        rounds.append(tick_id)
        if len(rounds) == 2:
            bank.accepting_transact = True
        return autopay(tick_id, simulation_date)

    ex.run_post_adjudication, ex._attempt_autopay = shut_then_run, open_before_round_two
    events = await _run_ticks(eng)
    paid = Counter(r["settlement_demand_id"] for r in _events(events, "settlement_resolution_event", tick=1)
                   if r["final_status"] == "paid")
    assert paid["sd_load_pop_to_rail"] == 2 and paid["sd_load_rail_to_issuer"] == 2
    assert "settlement_cycle_detected" not in {
        m["message_type"] for m in _events(events, "operator_message_event")}
    assert _row(eng, "pop_main") > 0.0 and _row(eng, "pop_qr") > 0.0
    assert len(rounds) > 2
