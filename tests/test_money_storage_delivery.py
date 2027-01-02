"""Money storage, handoff 92: the delivery-review fixes (ADR-0008 decisions
72-99 and 104, criteria 16-19, 21, 23, 26, 28, 29, 32, 34). Criteria 20, 22
and 31 are in `tests/test_money_storage.py`; the load-time criteria 24, 25,
27, 30, 33, 35 and 36 are in `tests/test_money_storage_validation.py`.

- 16, 32: an accepted `Spend` posts the Pop's `customer_funds` ledger to
  `settlement_funds` in its tick, also when the correspondent cannot act;
  available balance is that ledger row minus open authorization holds, and
  no clearing, single-message `Spend` or `Withdraw` places a hold
  (decision 93).
- 23: an accepted `Withdraw` posts `customer_funds` to `settlement_funds`
  in its tick and on to `withdrawn_funds` when the rail is paid (decision
  94); an unpaid payment to the rail is retried and nothing is returned
  (decision 95); a `Withdraw` the available balance cannot cover with the
  fees it takes from the same row is rejected whole (decision 97).
  The Pop leaves room for those fees when it sizes its request (decision
  105, `tests/test_withdraw_room_for_fees.py`), so the requests above the
  cover are put to the issuer's vendor here (`_put_withdraw`,
  `_put_withdraw_in_the_tick`).
- 32, 34: a clearing posts even when it drives the row below zero, and
  available balance stays at zero (decision 98); snapshot `ledgers[]` is
  one entry per ledger row, with the opening amount (decision 99).
- 17: on a custodian, the counterparty of an issuer's claim is the issuer
  vendor (decision 72).
- 18: on the default world, a payment the Pop's claim covers leaves
  `pop_cash` unchanged (decisions 29, 58, 73).
- 19, 26: asset-transfer ids name the owning product and always carry the
  per-tick serial, a lone transfer included; each backing-cash event names
  exactly one transfer (decision 74, spec 52).
- 21: fee invoices and netted settlement-demand invoices are per product
  (decision 77).
- 28: demands whose creditor and debtor are the same vendor are not netted
  (decision 87).
- 29: the non-payment aggregate, the penalty and sequence `disable_tx` are
  per debtor product; a fixed penalty fires once per unpaid episode, and
  again for the same amount on each recurrence date when it recurs
  (decisions 88 and 104, ADR-0007 decision 19).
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
    _cardholder_fee_paid_by_the_instrument, _name_own_product,
    _row, _run_ticks, _second_instrument, _store, _sync_vault, _unpaid, _vendor, _write,
    QR_CHANNEL,
)

POP = "pop_main"
CLEARING_RULE = "Purchase-Clearing-Issuer"
WITHDRAW_DEMAND = "sd_withdraw_issuer_to_rail"
WITHDRAW_FEE = "fee_withdraw_cardholder"
LEDGER_CUSTOMER = "customer_funds"
LEDGER_SETTLEMENT = "settlement_funds"
LEDGER_WITHDRAWN = "withdrawn_funds"
LEDGER_FEE_INCOME = "fee_income"


def _issuer(eng: SimulationEngine, product_id: str = ISSUER[1]):
    return eng.model.vendors[ISSUER[0]].products[product_id]


def _bank(eng: SimulationEngine):
    return eng.model.vendors[BANK[0]].products[BANK[1]]


def _authorized(events: list[dict], tick: int) -> float:
    return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Spend", tick=tick))


def _snapshot_product(eng: SimulationEngine, product_id: str = ISSUER[1]) -> dict:
    return eng.build_snapshot()["vendors"][ISSUER[0]]["products"][product_id]


# ================================================================ criteria 16, 23, 32

def _ledger(eng: SimulationEngine, ref: str = LEDGER_CUSTOMER, pop_id: str | None = POP,
            product_id: str = ISSUER[1]) -> float:
    """A ledger row of the issuer: the holder's `customer_funds` row, or a
    product-wide ledger (`pop_id` None)."""
    return eng._pipeline_executor.ledger_store.balance(product_id, ref, pop_id)


def _postings(events: list[dict], tick: int | None = None, **match) -> list[dict]:
    return _events(events, "posting_entry_event", tick=tick, **match)


def _posted(events: list[dict], tick: int, trigger_id: str) -> float:
    return sum(_amount(p["amount"]) for p in _postings(events, tick, trigger_id=trigger_id))


def _withdrawn(events, tick):
    return sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", tick=tick))


@pytest.mark.asyncio
async def test_a_cleared_spend_leaves_the_ledger_while_the_correspondent_is_closed(tmp_path):
    """Criterion 16 (decision 93), dual message. The accepted clearing posts
    the cleared amount from the Pop's `customer_funds` ledger to
    `settlement_funds` in that tick although the correspondent is closed and
    the asset transfer waits. The authorization hold ends with the clearing
    and no other hold replaces it. The cleared amount cannot be spent again.
    The waiting transfer runs once when the correspondent reopens."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # asks for 4,000 a day
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    settlement_before = _claim(eng, ISSUER[1], "settlement")
    assert _ledger(eng) == 6000.0 == _row(eng), "the link's opening balance opens the ledger row"

    events = await _run_ticks(eng)                          # tick 1: authorization
    assert _authorized(events, 1) == 4000.0
    assert _postings(events, 1, trigger_id=CLEARING_RULE) == []
    assert _ledger(eng) == 6000.0, "an authorization moves no ledger"
    assert issuer.held_for_pop(POP) == 4000.0 and issuer.available_balance(POP) == 2000.0

    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: the clearing is accepted
    refused = _legs(events, tick=2, trigger_id=CLEARING_RULE)
    assert {(t["status"], t["reason_code"]) for t in refused} == {("failed", "TRANSACT_CLOSED")}
    assert sum(_amount(t["amount"]) for t in refused) == 4000.0
    assert _row(eng) == 6000.0, "the asset transfer waits: the container row is unchanged"
    posted = _postings(events, 2, trigger_id=CLEARING_RULE)
    assert sum(_amount(p["amount"]) for p in posted) == 4000.0
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in posted} == {
        (LEDGER_CUSTOMER, LEDGER_SETTLEMENT)}
    assert all(POP in p["source_ledger_path"] for p in posted)
    # The cleared 4,000 has left the ledger, so today's Spend got the other
    # 2,000 and no more.
    assert _authorized(events, 2) == 2000.0
    assert _ledger(eng) == 2000.0
    # Only today's authorization is held: the clearing ended yesterday's
    # hold and placed none of its own.
    assert issuer.held_for_pop(POP) == 2000.0 and issuer.available_balance(POP) == 0.0
    assert _amount(_snapshot_product(eng)["held_amount"]) == 2000.0

    events = await _run_ticks(eng)                          # tick 3: still closed
    assert _authorized(events, 3) == 0.0, "nothing is available: no Spend is approved"
    assert _posted(events, 3, CLEARING_RULE) == 2000.0
    assert _ledger(eng) == 0.0 and issuer.held_for_pop(POP) == 0.0
    assert _row(eng) == 6000.0 and issuer.available_balance(POP) == 0.0
    waiting = [t["transfer_id"] for t in refused] + [
        t["transfer_id"] for t in _legs(events, tick=3, trigger_id=CLEARING_RULE)]
    assert len(set(waiting)) == len(waiting) == len(eng._pipeline_executor._pending_transfers)

    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)                          # tick 4: every waiting transfer runs once
    done = _legs(events, tick=4, trigger_id=CLEARING_RULE)
    assert [(t["transfer_id"], t["status"]) for t in done] == [(i, "executed") for i in waiting]
    assert sum(_amount(t["amount"]) for t in done) == 6000.0
    assert _postings(events, 4, trigger_id=CLEARING_RULE) == [], "the ledger was posted at acceptance"
    assert _row(eng) == 0.0 == _ledger(eng) and issuer.held_for_pop(POP) == 0.0
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(settlement_before + 6000.0, abs=0.01)
    assert eng._pipeline_executor._pending_transfers == []
    assert _authorized(events, 4) == 0.0
    events = await _run_ticks(eng)                          # tick 5: nothing runs again
    assert _legs(events, tick=5, trigger_id=CLEARING_RULE) == []
    assert _row(eng) == 0.0 == _ledger(eng)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_single_message_spend_leaves_the_ledger_while_the_correspondent_is_closed(tmp_path):
    """Criterion 16, single message: the accepted financial message posts
    the Pop's `customer_funds` to `settlement_funds` in its own tick and
    places no hold. With the correspondent closed the asset transfer waits,
    and the next day's `Spend` is sized on what the ledger has left."""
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
    assert _posted(events, 1, CLEARING_RULE) == 4000.0
    assert _ledger(eng, pop_id=qr) == 2000.0 == issuer.available_balance(qr)
    assert issuer.held_for_pop(qr) == 0.0 == issuer.held_amount
    events = await _run_ticks(eng)
    assert spent(events, 2) == 2000.0, "only what the first Spend left"
    assert _ledger(eng, pop_id=qr) == 0.0 and issuer.held_for_pop(qr) == 0.0
    events = await _run_ticks(eng)
    assert spent(events, 3) == 0.0
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    done = _legs(events, tick=4, trigger_id=CLEARING_RULE)
    assert {t["status"] for t in done} == {"executed"}
    assert sum(_amount(t["amount"]) for t in done) == 6000.0
    assert len({t["transfer_id"] for t in done}) == len(done)
    assert _row(eng, qr) == 0.0 == _ledger(eng, pop_id=qr)
    assert eng._pipeline_executor._pending_transfers == []
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_withdraw_cannot_use_what_a_cleared_spend_took(tmp_path):
    """Criterion 16: a later `Withdraw` cannot use the amount of an accepted
    `Spend` whose asset transfer still waits. It is sized on the ledger."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)                                   # tick 1: authorization of 4,000
    eng.model.pops[POP].daily_active = 0.0                  # no further spend
    eng.model.pops[POP].products[ISSUER[0]][ISSUER[1]].withdraws_per_month = 30.0  # all that is available
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: clearing, then the Withdraw
    assert _posted(events, 2, CLEARING_RULE) == 4000.0
    assert _row(eng) == 6000.0, "neither transfer has run"
    assert _withdrawn(events, 2) == 2000.0, "the container row still shows 6,000; the ledger gives 2,000"
    assert _ledger(eng) == 0.0 and _issuer(eng).available_balance(POP) == 0.0


@pytest.mark.asyncio
async def test_an_accepted_withdraw_leaves_the_ledger_in_its_tick_and_is_posted_on_when_paid(tmp_path):
    """Criterion 23 (decision 94). An accepted `Withdraw` posts the Pop's
    `customer_funds` to `settlement_funds` in the acceptance tick and places
    no hold. While the issuer cannot pay the rail (closed correspondent) the
    posting stays and `settlement_funds` keeps the amount; the next
    `Withdraw` is sized on what the ledger has left. When the demand is paid
    the amount is posted from `settlement_funds` to `withdrawn_funds`."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15                 # half of the available balance a tick
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    customer_cash_before = _store(eng).balance(ISSUER[1], CUSTOMER_CASH)
    assert _ledger(eng, LEDGER_WITHDRAWN, None) == 0.0, "withdrawn_funds opens at 0"
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted

    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    acceptance, = _postings(events, 1, trigger_id="Withdraw")
    assert (acceptance["source_ledger_ref"], acceptance["destination_ledger_ref"],
            _amount(acceptance["amount"])) == (LEDGER_CUSTOMER, LEDGER_SETTLEMENT, 5000.0)
    assert POP in acceptance["source_ledger_path"]
    assert _unpaid(events) == [(WITHDRAW_DEMAND, "failed")]
    assert _row(eng) == 10000.0, "the container row moves when the rail is paid"
    assert _ledger(eng) == 5000.0 == issuer.available_balance(POP)
    assert issuer.held_for_pop(POP) == 0.0 == _amount(_snapshot_product(eng)["held_amount"])
    assert _ledger(eng, LEDGER_SETTLEMENT, None) == 5000.0
    events = await _run_ticks(eng)
    assert _withdrawn(events, 2) == 2500.0, "half of what the first Withdraw left"
    assert _ledger(eng) == 2500.0 and _ledger(eng, LEDGER_SETTLEMENT, None) == 7500.0
    assert _ledger(eng, LEDGER_WITHDRAWN, None) == 0.0
    assert _postings(events, 2, trigger_id=WITHDRAW_DEMAND) == []
    assert _store(eng).balance(POP, POP_CASH) == 0.0
    # A closed correspondent reverses nothing: the payment is retried each
    # tick and the acceptance postings stay (decision 95).
    assert not [p for p in _postings(events) if p["destination_ledger_ref"] == LEDGER_CUSTOMER]
    assert Counter((r["settlement_demand_id"], r["final_status"])
                   for r in _events(events, "settlement_resolution_event", tick=2)) == {
        (WITHDRAW_DEMAND, "failed"): 2}, "the first unpaid payment is attempted again beside the second"

    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    assert _withdrawn(events, 3) == 1250.0
    onward = _postings(events, 3, trigger_id=WITHDRAW_DEMAND)
    assert sorted(_amount(p["amount"]) for p in onward) == [1250.0, 2500.0, 5000.0]
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in onward} == {
        (LEDGER_SETTLEMENT, LEDGER_WITHDRAWN)}
    assert _ledger(eng, LEDGER_WITHDRAWN, None) == 8750.0
    assert _ledger(eng, LEDGER_SETTLEMENT, None) == 0.0
    debits = _legs(events, tick=3, trigger_id=WITHDRAW_DEMAND)
    assert sorted(_amount(t["amount"]) for t in debits) == [1250.0, 2500.0, 5000.0]
    assert {t["status"] for t in debits} == {"executed"}
    assert len({t["transfer_id"] for t in debits}) == 3
    assert _unpaid(events) == []
    assert _row(eng) == 1250.0 == _ledger(eng)
    assert _store(eng).balance(POP, POP_CASH) == pytest.approx(8750.0, abs=0.01)
    assert customer_cash_before - _store(eng).balance(ISSUER[1], CUSTOMER_CASH) == pytest.approx(
        8750.0, abs=0.01), "the cash behind the row left with it, once"
    assert _store(eng).balance(RAIL[1], RAIL_VAULT) == pytest.approx(0.0, abs=0.01)
    _bank_is_whole(eng)


def _cardholder_fee(data: dict, fee_id: str, trigger_id: str, source_ledger_ref: str | None,
                    **driver) -> None:
    """A cardholder fee the issuer charges on `trigger_id` as a non-payable
    statement. With `source_ledger_ref` the profile posts the fee from that
    ledger to fee income when it is taken."""
    profile = _profile(data, "prepaid_card_pipeline")
    profile["fee_sequences"][0]["fees"].append(dict({
        "fee_id": fee_id, "trigger_ids": [trigger_id],
        "beneficiary_role": "self_agent", "beneficiary_product_role": "product_role",
        "payer_role": "cardholder_counterparty", "non_payable_statement": True,
        "invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
        "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0,
        "settlement_value_date_policy": "same_day", "settlement_value_date_offset_days": 0,
        "settlement_trigger_event": "invoice_transaction_event"}, **driver))
    if source_ledger_ref is None:
        return
    if LEDGER_FEE_INCOME not in {l["ledger_ref"] for l in profile["ledger_construction"]}:
        profile["ledger_construction"].append({
            "ledger_ref": LEDGER_FEE_INCOME, "path_pattern": "[Funds][{product_role}][FeeIncome]"})
    profile["posting_rules"].append({
        "trigger_id": fee_id, "source_ledger_ref": source_ledger_ref,
        "destination_ledger_ref": LEDGER_FEE_INCOME, "amount_basis": "fee_amount",
        "value_date_policy": "same_day"})


def _withdraw_fee_from_customer_funds(data: dict, rate: float = 0.01) -> None:
    """A cardholder fee of `rate` the issuer takes from the holder's
    customer funds when a `Withdraw` is accepted."""
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=rate)


@pytest.mark.asyncio
async def test_a_withdraw_fee_leaves_the_ledger_when_it_is_taken(tmp_path):
    """Criterion 23: a fee the `Withdraw` takes from the holder's customer
    funds leaves that ledger in the tick the fee is taken."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    _withdraw_fee_from_customer_funds(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    fee, = _postings(events, 1, trigger_id=WITHDRAW_FEE)
    assert (fee["source_ledger_ref"], _amount(fee["amount"])) == (LEDGER_CUSTOMER, 50.0)
    assert _ledger(eng) == 10000.0 - 5000.0 - 50.0
    assert _ledger(eng, LEDGER_FEE_INCOME, None) == 50.0
    assert _unpaid(events) == []


@pytest.mark.asyncio
async def test_an_unpaid_payment_to_the_rail_is_retried_and_the_withdraw_is_never_reversed(tmp_path):
    """Criterion 23 (decision 95): this delivery has no payment that fails
    for good. While `sd_withdraw_issuer_to_rail` is unpaid the payment is
    attempted on every tick, `settlement_funds` keeps the amount, and neither
    the acceptance posting nor the fee of the `Withdraw` returns. The engine
    has no entry point that ends a payment."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    _withdraw_fee_from_customer_funds(data)
    eng = _engine_for(_write(tmp_path, data))
    ex = eng._pipeline_executor
    assert not hasattr(ex, "payment_failed_for_good")
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    eng.model.pops[POP].products[ISSUER[0]][ISSUER[1]].withdraws_per_month = 0.0  # one Withdraw is enough
    invoice_id, = [o["invoice_id"] for o in eng.build_snapshot()["obligations"]
                   if o.get("settlement_demand_id") == WITHDRAW_DEMAND]
    for tick in range(2, 8):
        events = await _run_ticks(eng)
        attempts = [r for r in _events(events, "settlement_resolution_event", tick=tick)
                    if r["invoice_id"] == invoice_id]
        assert [r["final_status"] for r in attempts] == ["failed"], f"retried in tick {tick}"
        assert _postings(events, tick) == [], "nothing is posted back"
        assert _ledger(eng) == 4950.0 and _ledger(eng, LEDGER_SETTLEMENT, None) == 5000.0
        assert _ledger(eng, LEDGER_FEE_INCOME, None) == 50.0
        assert _ledger(eng, LEDGER_WITHDRAWN, None) == 0.0
    assert not [p["posting_id"] for p in _postings(events) if "reversal" in p["posting_id"]]

    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)                          # tick 8: paid at last
    paid = [r for r in _events(events, "settlement_resolution_event", tick=8)
            if r["invoice_id"] == invoice_id]
    assert [r["final_status"] for r in paid] == ["paid"]
    assert _posted(events, 8, WITHDRAW_DEMAND) == 5000.0
    assert _ledger(eng) == 4950.0
    assert _ledger(eng, LEDGER_WITHDRAWN, None) == 5000.0 and _ledger(eng, LEDGER_SETTLEMENT, None) == 0.0
    assert _store(eng).balance(POP, POP_CASH) == 5000.0


def _withdraw_outcome(events: list[dict], tick: int) -> dict:
    outcome, = _outcomes(events, "Withdraw", tick=tick)
    return outcome


def _put_withdraw(eng: SimulationEngine, count: float, amount: float):
    """Put a `Withdraw` of a count and an amount the test chooses to the
    issuer's vendor, the way a Pop does (`HandleTransactFromPop`). A Pop
    sizes its own request to leave room for the fees (ADR-0008 decision
    105), so a request that exceeds the cover is put here. Returns the
    decision and the pipeline events the call emitted."""
    executor = eng.model.pipeline_executor
    emitted: list[dict] = []
    emit = executor.emit

    def record(name: str, data: dict) -> None:
        emitted.append({"event": name, "data": data})
        emit(name, data)

    executor.emit = record
    try:
        result = eng.model.vendors[ISSUER[0]].handle_transact_from_pop(
            POP, ISSUER[1], "Withdraw", ISSUER, count, count, amount)
    finally:
        executor.emit = emit
    return result, emitted


async def _put_withdraw_in_the_tick(eng: SimulationEngine, count: float, amount: float):
    """Run one tick in which the request is put to the issuer's vendor at the
    place of the Pop's Withdraw pass, so the settlement pass of the same
    tick runs after it. Returns the decision and the tick's events."""
    pop, vendor, decisions = eng.model.pops[POP], eng.model.vendors[ISSUER[0]], []
    pop._withdraw_pass = lambda: decisions.append(
        vendor.handle_transact_from_pop(POP, ISSUER[1], "Withdraw", ISSUER, count, count, amount))
    try:
        events = await _run_ticks(eng)
    finally:
        del pop._withdraw_pass
    return decisions[0], events


def _rejected_whole(eng: SimulationEngine, count: float, amount: float) -> None:
    """The `Withdraw` put to the vendor is rejected with
    `INSUFFICIENT_BALANCE` and leaves nothing behind: the one event is the
    rejected root, and the instrument forwards nothing."""
    result, emitted = _put_withdraw(eng, count, amount)
    assert (result.successful_txn_count, result.successful_total_amount) == (0.0, 0.0)
    assert (result.failed_txn_count, result.failed_total_amount) == (count, amount)
    assert result.reason_code == "INSUFFICIENT_BALANCE"
    assert [(e["event"], e["data"]["intent_id"], e["data"]["status"], e["data"]["reason_code"])
            for e in emitted] == [("transaction_intent_event", "Withdraw", "rejected",
                                   "INSUFFICIENT_BALANCE")]


@pytest.mark.asyncio
@pytest.mark.parametrize("rate,accepted", [(0.25, True), (0.26, False)])
async def test_a_withdraw_must_cover_its_amount_and_the_fee_taken_from_the_same_row(tmp_path, rate, accepted):
    """Criterion 23 (decision 97). A `Withdraw` of 8,000 from an available
    balance of 10,000, with a fee the issuer takes from the holder's
    `customer_funds` row: a fee of 2,000 is covered exactly and the
    `Withdraw` is accepted in full; a fee of 2,080 is not, and the
    `Withdraw` is rejected with `INSUFFICIENT_BALANCE`. The instrument does
    not reduce the amount to leave room for the fee, and a rejected
    `Withdraw` posts nothing, accrues nothing and moves no money.

    The Pop leaves that room itself when it sizes the request (decision
    105), so the request that exceeds the cover is put to the vendor
    directly."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    # Covered: the Pop asks for 80% of the available balance. Not covered:
    # the Pop sends nothing, and 8,000 is put to the vendor.
    _link(data)["withdraws_per_month"] = 24 if accepted else 0
    _own_funds(data, 0.0, 0.0)
    _withdraw_fee_from_customer_funds(data, rate)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    events = await _run_ticks(eng)
    if accepted:
        outcome = _withdraw_outcome(events, 1)
        assert (outcome["status"], _amount(outcome["successful_total_amount"])) == ("success", 8000.0)
        assert _amount(outcome["failed_total_amount"]) == 0.0
        assert _posted(events, 1, "Withdraw") == 8000.0 and _posted(events, 1, WITHDRAW_FEE) == 2000.0
        assert _ledger(eng) == 0.0 == issuer.available_balance(POP)
        assert _store(eng).balance(POP, POP_CASH) == 8000.0
        return
    assert _outcomes(events, "Withdraw") == []
    # Tick 2: the request is put where the Pop's Withdraw pass runs, so the
    # settlement pass of the same tick sees whatever it left. It left nothing.
    decision, events = await _put_withdraw_in_the_tick(eng, 400.0, 8000.0)
    assert (decision.successful_total_amount, decision.failed_total_amount, decision.reason_code) == (
        0.0, 8000.0, "INSUFFICIENT_BALANCE")
    assert _postings(events, 2) == []
    assert _events(events, "fee_accrual_event", tick=2, fee_id=WITHDRAW_FEE) == []
    assert not [e for e in _events(events, "fee_accrual_event", tick=2) if e.get("trigger_id") == "Withdraw"]
    assert _events(events, "settlement_demand_event", tick=2) == []
    assert not [i for i in _events(events, "invoice_transaction_event", tick=2)
                if i.get("settlement_demand_id") or i.get("fee_id") == WITHDRAW_FEE]
    assert _legs(events, tick=2) == []
    assert eng.build_snapshot()["obligations"] == []
    for _ in range(2):      # a rejection before acceptance, each time, not a reduced amount
        _rejected_whole(eng, 400.0, 8000.0)
        assert _ledger(eng) == 10000.0 == _row(eng) == issuer.available_balance(POP)
        assert _ledger(eng, LEDGER_SETTLEMENT, None) == 0.0 == _ledger(eng, LEDGER_FEE_INCOME, None)
        assert _store(eng).balance(POP, POP_CASH) == 0.0


@pytest.mark.asyncio
async def test_a_withdraw_covers_a_fee_charged_per_withdrawal(tmp_path):
    """Decision 97 with a fee priced per transaction: the cover is worked out
    from the count of the `Withdraw` as well as its amount. The requests are
    put to the vendor, with a count the test chooses."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _own_funds(data, 0.0, 0.0)
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER,
                    count_cost={"amount": 6.0, "currency": "USD"})
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    # 8,000 in 334 withdrawals costs 2,004 from a row with 2,000 left.
    _rejected_whole(eng, 334.0, 8000.0)
    assert _ledger(eng) == 10000.0
    # In 333 withdrawals it costs 1,998 and is covered.
    result, emitted = _put_withdraw(eng, 333.0, 8000.0)
    assert (result.successful_total_amount, result.reason_code) == (8000.0, "OK")
    assert _posted(emitted, 1, WITHDRAW_FEE) == 1998.0 and _ledger(eng) == 2.0


@pytest.mark.asyncio
@pytest.mark.parametrize("fee", ["from_another_ledger", "not_posted", "payable_invoice",
                                 "credited_to_the_row", "on_an_asynchronous_leg"])
async def test_a_withdraw_fee_that_does_not_come_from_the_row_needs_no_cover(tmp_path, fee):
    """Decision 97 counts the fees the acceptance takes from the same
    `customer_funds` row. A fee posted from another ledger, a fee with no
    posting, a fee invoiced to the Pop, a fee whose posting credits the row,
    and a fee keyed on an asynchronous leg (not charged at acceptance) leave
    the row alone: a `Withdraw` of the whole available balance is
    accepted."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 30                 # the whole available balance
    _own_funds(data, 0.0, 0.0)
    if fee == "from_another_ledger":
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_SETTLEMENT, amount_percentage=0.5)
    elif fee == "not_posted":
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", None, amount_percentage=0.5)
    elif fee == "credited_to_the_row":
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_SETTLEMENT, amount_percentage=0.5)
        _profile(data, "prepaid_card_pipeline")["posting_rules"][-1][
            "destination_ledger_ref"] = LEDGER_CUSTOMER
    elif fee == "on_an_asynchronous_leg":
        intent = _withdraw_intent(data)
        intent["destinations"].append(dict(intent["destinations"][0],
                                           outgoing_intent_id="Withdraw-Advice",
                                           routing_completion_mode="asynchronous"))
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw-Advice", LEDGER_CUSTOMER, amount_percentage=0.5)
    else:
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", None, amount_percentage=0.5)
        charged = _fee_cfg(data, "prepaid_card_pipeline", WITHDRAW_FEE)
        charged.update({"payer_role": "ctx.pop", "non_payable_statement": False})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"])) == ("success", 10000.0)
    assert _posted(events, 1, "Withdraw") == 10000.0
    if fee == "credited_to_the_row":
        assert _ledger(eng) == 5000.0, "the row was credited with the fee posting"
    else:
        assert _ledger(eng) == 0.0
    if fee == "on_an_asynchronous_leg":
        assert _events(events, "fee_accrual_event", tick=1, fee_id=WITHDRAW_FEE) == []


@pytest.mark.asyncio
async def test_a_withdraw_fee_cover_is_judged_on_the_balance_less_open_holds(tmp_path):
    """Decision 97 speaks of available balance: the ledger row minus open
    authorization holds. Row 6,000, held 4,000, a fee of 25% from the row:
    a `Withdraw` of 1,600 with its fee of 400 is covered exactly; one cent
    more is not, although the row itself could pay it."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # authorizes 4,000 in tick 1
    _own_funds(data, 0.0, 0.0)
    _withdraw_fee_from_customer_funds(data, 0.25)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    vendor, issuer = eng.model.vendors[ISSUER[0]], _issuer(eng)
    assert (_ledger(eng), issuer.held_for_pop(POP), issuer.available_balance(POP)) == (6000.0, 4000.0, 2000.0)
    short = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 1600.01)
    assert (short.successful_total_amount, short.reason_code) == (0.0, "INSUFFICIENT_BALANCE")
    assert _ledger(eng) == 6000.0
    exact = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 1600.0)
    assert (exact.successful_total_amount, exact.reason_code) == (1600.0, "OK")
    assert _ledger(eng) == 4000.0 and issuer.available_balance(POP) == 0.0


def _withdraw_intent(data: dict) -> dict:
    return next(i for i in _profile(data, "prepaid_card_pipeline")["transaction_intents"]
                if i["intent_id"] == "Withdraw")


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", ["on_the_outgoing_leg", "fee_on_fee"])
async def test_a_withdraw_covers_every_fee_its_acceptance_takes_from_the_row(tmp_path, shape):
    """Decision 97: "every fee that acceptance will take". A fee keyed on the
    synchronous leg the instrument forwards, and a fee charged on another
    fee, are taken in the same acceptance and are covered with it. A
    `Withdraw` of 8,000 from 10,000 with 2,080 of such fees is rejected;
    with 2,000 it is accepted and the row ends at zero."""
    leg_id = _withdraw_intent(_fixture_data())["destinations"][0]["outgoing_intent_id"]

    def world(short: bool) -> dict:
        data = _one_pop(opening_balance=10000.0, loads_per_month=0)
        # Covered: the Pop asks for 8,000. Short: the Pop sends nothing and
        # 8,000 is put to the vendor (the Pop would leave room, decision 105).
        _link(data)["withdraws_per_month"] = 0 if short else 24
        _own_funds(data, 0.0, 0.0)
        if shape == "on_the_outgoing_leg":
            _cardholder_fee(data, WITHDRAW_FEE, leg_id, LEDGER_CUSTOMER,
                            amount_percentage=0.26 if short else 0.25)
        else:
            # 20% of the amount, then 25% (or 30%) of that fee: 2,000 (2,080).
            _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.2)
            _cardholder_fee(data, "fee_on_withdraw_fee", WITHDRAW_FEE, LEDGER_CUSTOMER,
                            amount_percentage=0.3 if short else 0.25)
        return data

    eng = _engine_for(_write(tmp_path, world(short=False), "covered.yaml"))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"])) == ("success", 8000.0)
    from_the_row = [p for p in _postings(events, 1) if p["source_ledger_ref"] == LEDGER_CUSTOMER]
    assert sum(_amount(p["amount"]) for p in from_the_row) == 10000.0
    assert _ledger(eng) == 0.0

    eng = _engine_for(_write(tmp_path, world(short=True), "short.yaml"))
    await _run_ticks(eng)
    _rejected_whole(eng, 400.0, 8000.0)      # the instrument forwards nothing for it
    assert _ledger(eng) == 10000.0


@pytest.mark.asyncio
async def test_a_fee_on_a_leg_the_instrument_does_not_forward_needs_no_cover(tmp_path):
    """Decision 97 counts the fees the acceptance takes. A destination that
    resolves to the product itself forwards nothing, so a fee keyed on its
    outgoing id is never charged and a `Withdraw` of the whole available
    balance is accepted."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 30
    _own_funds(data, 0.0, 0.0)
    _product(data, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["booked_here"] = {"local": True}
    intent = _withdraw_intent(data)
    intent["destinations"].append(dict(intent["destinations"][0], destination_role="booked_here",
                                       outgoing_intent_id="Withdraw-Booked"))
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw-Booked", LEDGER_CUSTOMER, amount_percentage=0.5)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"])) == ("success", 10000.0)
    assert _postings(events, 1, trigger_id=WITHDRAW_FEE) == [] and _ledger(eng) == 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize("second_fee,accepted", [(0.10, True), (0.11, False)])
async def test_a_withdraw_whose_route_returns_to_the_instrument_is_covered_once(
        tmp_path, second_fee, accepted):
    """Decision 97 is one decision for the `Withdraw`. When its synchronous
    route comes back to the instrument (the rail confirms the payout to the
    card), the fees of both visits are added before the balance is compared.
    8,000 from 10,000 with 15% at acceptance and 10% at the confirmation is
    covered exactly; 15% and 11% is rejected, and the row never goes below
    zero on an accepted `Withdraw`."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    # Not covered: the Pop sends nothing and 8,000 is put to the vendor.
    _link(data)["withdraws_per_month"] = 24 if accepted else 0
    _own_funds(data, 0.0, 0.0)
    leg = dict(_withdraw_intent(data)["destinations"][0])
    payout_id = leg["outgoing_intent_id"]
    leg.update({"destination_role": "ctx.instrument", "outgoing_intent_id": "Withdraw-Confirm"})
    _profile(data, "funding_rail_pipeline")["transaction_intents"].append(
        {"intent_id": payout_id, "destinations": [leg]})
    _profile(data, "prepaid_card_pipeline")["transaction_intents"].append(
        {"intent_id": "Withdraw-Confirm", "destinations": []})
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.15)
    _cardholder_fee(data, "fee_withdraw_confirmation", "Withdraw-Confirm", LEDGER_CUSTOMER,
                    amount_percentage=second_fee)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    if accepted:
        outcome = _withdraw_outcome(events, 1)
        assert (outcome["status"], _amount(outcome["successful_total_amount"])) == ("success", 8000.0)
        assert _posted(events, 1, WITHDRAW_FEE) == 1200.0
        assert _posted(events, 1, "fee_withdraw_confirmation") == 800.0
        assert _ledger(eng) == 0.0
        return
    _rejected_whole(eng, 400.0, 8000.0)      # no payout and no confirmation is forwarded
    assert _ledger(eng) == 10000.0


@pytest.mark.asyncio
async def test_a_withdraw_for_more_than_the_available_balance_is_rejected_whole(tmp_path):
    """Spec 33 §Issuer-directed roots: the ratio of a `Withdraw` is `0` when
    the available balance is less than the requested amount (plus its fees,
    here none). The Pop never asks for more than it has, so the request is
    put to the issuer directly."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    vendor, issuer = eng.model.vendors[ISSUER[0]], _issuer(eng)
    over = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 10000.01)
    assert (over.successful_total_amount, over.reason_code) == (0.0, "INSUFFICIENT_BALANCE")
    assert _ledger(eng) == 10000.0
    exact = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 10000.0)
    assert (exact.successful_total_amount, exact.reason_code) == (10000.0, "OK")
    assert _ledger(eng) == 0.0


@pytest.mark.asyncio
async def test_a_withdraw_is_rejected_whole_on_the_ledger_less_open_holds(tmp_path):
    """The same rule with no fee, where the three stocks differ. The balance
    a `Withdraw` is compared with is the ledger row less open authorization
    holds: not the row alone while a hold is open, and not the container
    row while a cleared amount still waits to leave it."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # authorizes 4,000 in tick 1
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    vendor, issuer = eng.model.vendors[ISSUER[0]], _issuer(eng)
    assert (_ledger(eng), issuer.held_for_pop(POP), issuer.available_balance(POP)) == (6000.0, 4000.0, 2000.0)
    over = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 2000.01)
    assert (over.successful_total_amount, over.reason_code) == (0.0, "INSUFFICIENT_BALANCE")
    assert _ledger(eng) == 6000.0

    # Tick 2: the clearing posts while the correspondent is closed, so the
    # ledger row is 2,000 and the container row still 6,000.
    eng.model.pops[POP].daily_active = 0.0
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    await _run_ticks(eng)
    assert (_ledger(eng), _row(eng), issuer.held_for_pop(POP)) == (2000.0, 6000.0, 0.0)
    over = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 2000.01)
    assert (over.successful_total_amount, over.reason_code) == (0.0, "INSUFFICIENT_BALANCE")
    assert _ledger(eng) == 2000.0
    exact = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 2000.0)
    assert (exact.successful_total_amount, exact.reason_code) == (2000.0, "OK")
    assert _ledger(eng) == 0.0


AUTHORIZATION_RULE = "Purchase-Authorization-Issuer"
AUTHORIZATION_FEE = "fee_authorization_cardholder"


@pytest.mark.asyncio
async def test_a_clearing_posts_even_when_it_drives_the_ledger_row_below_zero(tmp_path):
    """Criteria 32 and 34 (decisions 98, 99). The Pop authorizes its whole
    balance and the issuer takes a fee from the same `customer_funds` row at
    authorization. The clearing is not refused for the shortfall: it posts
    the cleared amount and the row ends below zero. Available balance for a
    later `Spend` or `Withdraw` is `0`, not the negative row. The snapshot
    shows the negative row with its holder."""
    data = _one_pop(opening_balance=3000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # asks for 4,000 a day
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    _cardholder_fee(data, AUTHORIZATION_FEE, AUTHORIZATION_RULE, LEDGER_CUSTOMER, amount_percentage=0.01)
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)

    events = await _run_ticks(eng)                          # tick 1: all it can use is authorized
    authorized, fee = _authorized(events, 1), _posted(events, 1, AUTHORIZATION_FEE)
    fee_postings = len(_postings(events, 1, trigger_id=AUTHORIZATION_FEE))
    assert fee > 0 and authorized > 3000.0 - fee, "the holds are more than the fee left on the row"
    assert _ledger(eng) == pytest.approx(3000.0 - fee) and issuer.held_for_pop(POP) == authorized
    assert issuer.available_balance(POP) == 0.0, "not below zero"
    assert _outcomes(events, "Withdraw", tick=1) == [], "nothing is available to withdraw"

    events = await _run_ticks(eng)                          # tick 2: the clearings
    clearings = _postings(events, 2, trigger_id=CLEARING_RULE)
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in clearings} == {
        (LEDGER_CUSTOMER, LEDGER_SETTLEMENT)}
    assert sum(_amount(p["amount"]) for p in clearings) == pytest.approx(authorized), "cleared in full"
    below = 3000.0 - fee - authorized
    assert below < 0 and _ledger(eng) == pytest.approx(below)
    assert issuer.held_for_pop(POP) == 0.0 and issuer.available_balance(POP) == 0.0
    assert eng.model.pops[POP].available_balance(*ISSUER) == 0.0
    assert _authorized(events, 2) == 0.0 and _outcomes(events, "Withdraw", tick=2) == []
    assert _row(eng) == pytest.approx(3000.0 - authorized) and _row(eng) >= 0.0, \
        "the container row is not below zero"
    row, = [l for l in eng.build_snapshot()["ledgers"]
            if (l["product_id"], l["ledger_ref"]) == (ISSUER[1], LEDGER_CUSTOMER)]
    assert (row["holder_id"], _amount(row["net_amount"])) == (POP, pytest.approx(below, abs=0.005))
    assert row["net_amount"]["amount"].startswith("-")
    assert row["posting_count"] == len(clearings) + fee_postings

    # A later request is judged on zero, not on the negative row.
    vendor = eng.model.vendors[ISSUER[0]]
    late = vendor._route_issuer_root(POP, issuer, "Withdraw", 1.0, 0.01)
    assert (late.successful_total_amount, late.reason_code) == (0.0, "INSUFFICIENT_BALANCE")
    assert _ledger(eng) == pytest.approx(below)


@pytest.mark.asyncio
async def test_a_load_after_the_row_went_below_zero_is_sized_on_zero_and_refills_the_row(tmp_path):
    """Criterion 32 (decision 98; spec 31 Load pass: the gap is the target
    minus available balance). After a clearing left the row below zero the
    Pop's next `Load` asks for the target, with nothing added for the
    negative row. The load credit lands on the negative row, and available
    balance is the row less open holds, not below zero."""
    data = _one_pop(opening_balance=3000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    _cardholder_fee(data, AUTHORIZATION_FEE, AUTHORIZATION_RULE, LEDGER_CUSTOMER, amount_percentage=0.01)
    eng = _engine_for(_write(tmp_path, data))
    issuer, pop = _issuer(eng), eng.model.pops[POP]
    await _run_ticks(eng, 2)
    below = _ledger(eng)
    assert below < 0 and issuer.held_for_pop(POP) == 0.0
    # From tick 3 the Pop has cash, stops spending and closes the whole gap
    # to its target in one load.
    link = pop.products[ISSUER[0]][ISSUER[1]]
    link.load_target_amount = 0.5
    link.loads_per_month = 30.0
    pop.daily_active = 0.0
    _store(eng).adjust(POP, POP_CASH, 10000.0)
    events = await _run_ticks(eng)
    target = link.onboarded_count * link.load_target_amount
    load, = _outcomes(events, "Load", tick=3)
    assert _amount(load["successful_total_amount"]) == target, \
        "the gap is the target less an available balance of zero"
    assert _posted(events, 3, "sd_load_rail_to_issuer") == target
    assert _ledger(eng) == pytest.approx(below + target)
    assert issuer.available_balance(POP) == pytest.approx(max(0.0, below + target))
    assert issuer.available_balance(POP) < target


@pytest.mark.asyncio
async def test_snapshot_ledgers_have_one_entry_per_row_with_the_opening_amount(tmp_path):
    """Criterion 34 (decision 99, spec 52 §Snapshot additions). On a card two
    Pops hold, `ledgers[]` has one `customer_funds` entry per holder, each
    with `holder_id`, its own path and a `net_amount` that starts at the
    link's `opening_balance`; a product-wide ledger is one entry with
    `holder_id` null. The state snapshot event and `build_snapshot` agree."""
    path = _write(tmp_path, _fixture_data())
    cfg, _ = load_config(path)
    opening = {pop.pop_id: float(pop.product_links[0].opening_balance) for pop in cfg.world.pops}
    assert len(opening) == 2 and all(v > 0 for v in opening.values())
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()

    def rows(snapshot: dict) -> dict:
        return {(l["ledger_ref"], l["holder_id"]): l for l in snapshot["ledgers"]
                if l["product_id"] == ISSUER[1]}

    # Before any tick: the opened rows only, at their opening amounts.
    before = rows(eng.build_snapshot())
    assert set(before) == {(LEDGER_CUSTOMER, pop_id) for pop_id in opening}
    for pop_id, amount in opening.items():
        row = before[(LEDGER_CUSTOMER, pop_id)]
        assert (_amount(row["net_amount"]), row["posting_count"]) == (amount, 0)
        assert pop_id in row["path"] and row["currency"] == "USD"
        assert set(row) == {"product_id", "ledger_ref", "holder_id", "path", "currency",
                            "net_amount", "posting_count"}

    events = await _run_ticks(eng, 3)
    snapshot = eng.build_snapshot()
    streamed = [e["data"] for e in events if e["event"] == "state_snapshot"][-1]
    assert streamed["ledgers"] == snapshot["ledgers"]
    after = rows(snapshot)
    net, count = Counter(), Counter()
    for p in _postings(events):
        if p["product_id"] != ISSUER[1]:
            continue
        for side, sign in (("source", -1.0), ("destination", 1.0)):
            if p[f"{side}_ledger_ref"] == LEDGER_CUSTOMER:
                holder, = [pop_id for pop_id in opening if pop_id in p[f"{side}_ledger_path"]]
                net[holder] += sign * _amount(p["amount"])
                count[holder] += 1
    assert all(net[pop_id] < 0 for pop_id in opening), "each Pop spent from its row"
    for pop_id, amount in opening.items():
        row = after[(LEDGER_CUSTOMER, pop_id)]
        assert _amount(row["net_amount"]) == pytest.approx(amount + net[pop_id], abs=0.005)
        assert _amount(row["net_amount"]) == pytest.approx(_ledger(eng, pop_id=pop_id), abs=0.005)
        assert row["posting_count"] == count[pop_id]
    settlement = after[(LEDGER_SETTLEMENT, None)]
    assert _amount(settlement["net_amount"]) == pytest.approx(-sum(net.values()), abs=0.005)
    assert {holder for ref, holder in after if ref != LEDGER_CUSTOMER} == {None}
    assert len(snapshot["ledgers"]) == len({(l["product_id"], l["ledger_ref"], l["holder_id"])
                                            for l in snapshot["ledgers"]})


@pytest.mark.asyncio
async def test_a_base_class_instrument_reads_the_ledger_too(tmp_path):
    """The ledger rule is that of every instrument with a balance container,
    not of the prepaid card class: a `GenericProduct` instrument posts an
    accepted `Withdraw`, sizes the next one on the ledger, and holds nothing."""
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
    events = await _run_ticks(eng)
    assert _withdrawn(events, 1) == 5000.0
    events = await _run_ticks(eng)
    assert _withdrawn(events, 2) == 2500.0
    assert _row(eng) == 10000.0 and _ledger(eng) == 2500.0 == issuer.available_balance(POP)
    assert issuer.held_for_pop(POP) == 0.0 == _amount(_snapshot_product(eng)["held_amount"])


@pytest.mark.asyncio
async def test_a_withdraw_whose_demand_is_invoiced_later_has_left_the_ledger(tmp_path):
    """The issuer's demand to pay the rail is invoiced two days later. No
    invoice of the chain exists yet and no transfer waits; the accepted
    `Withdraw` has left the ledger all the same."""
    data = _one_pop(opening_balance=10000.0, loads_per_month=0)
    _link(data)["withdraws_per_month"] = 15
    _own_funds(data, 0.0, 0.0)
    _demand_cfg(data, "prepaid_card_pipeline", WITHDRAW_DEMAND).update({
        "invoice_issue_date_policy": "next_day_plus_x", "invoice_issue_date_offset_days": 2,
        "payment_due_date_policy": "next_day_plus_x", "payment_due_date_offset_days": 2})
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    expected = [(5000.0, 5000.0), (2500.0, 2500.0)]
    for tick, (withdrawn, left) in enumerate(expected, start=1):
        events = await _run_ticks(eng)
        assert _events(events, "invoice_transaction_event", tick=tick,
                       settlement_demand_id=WITHDRAW_DEMAND) == []
        assert _withdrawn(events, tick) == withdrawn
        assert _ledger(eng) == left == issuer.available_balance(POP)
        assert issuer.held_for_pop(POP) == 0.0 and _row(eng) == 10000.0


@pytest.mark.asyncio
async def test_the_customer_funds_ledger_is_kept_per_holder_and_follows_the_container_row(tmp_path):
    """Criterion 32. The issuer's `customer_funds` ledger has one row per
    holder, opened by the link's `opening_balance`. With every custodian
    open each transfer runs in the tick of its posting, so each holder's
    ledger row equals its balance-container row, and available balance is
    the ledger row minus the open authorization holds."""
    data = _fixture_data()                                  # pop_main: dual message; pop_qr: single message
    for pop in data["world"]["pops"]:
        pop["product_links"][0]["withdraws_per_month"] = 3
    eng = _engine_for(_write(tmp_path, data))
    issuer = _issuer(eng)
    pops = ("pop_main", "pop_qr")
    opening = {p["pop_id"]: float(p["product_links"][0]["opening_balance"]) for p in data["world"]["pops"]}
    for pop_id in pops:
        assert opening[pop_id] > 0.0
        assert _ledger(eng, pop_id=pop_id) == opening[pop_id] == _row(eng, pop_id)
    seen = set()
    for tick in range(1, 6):
        events = await _run_ticks(eng)
        assert _outcomes(events, "Withdraw") and _unpaid(events) == []
        for posting in _postings(events, tick):
            for side in ("source", "destination"):
                if posting[f"{side}_ledger_ref"] == LEDGER_CUSTOMER:
                    holders = [p for p in pops if p in posting[f"{side}_ledger_path"]]
                    assert len(holders) == 1, "a customer_funds path names one holder"
                    seen.add((holders[0], posting["trigger_id"]))
        for pop_id in pops:
            assert _ledger(eng, pop_id=pop_id) == pytest.approx(_row(eng, pop_id), abs=1e-6)
            assert issuer.available_balance(pop_id) == pytest.approx(
                max(0.0, _ledger(eng, pop_id=pop_id) - issuer.held_for_pop(pop_id)), abs=1e-9)
    # Purchases and withdrawals were posted for each holder (these Pops have
    # no own funds, so neither loads).
    for pop_id in pops:
        assert {(pop_id, CLEARING_RULE), (pop_id, "Withdraw")} <= seen
    # The single-message Pop holds nothing; the dual-message Pop holds its
    # open authorizations only.
    assert issuer.held_for_pop("pop_qr") == 0.0
    assert issuer.held_for_pop("pop_main") > 0.0
    snapshot = eng.build_snapshot()
    link, = [l for l in snapshot["pops"]["pop_main"]["product_links"] if l["product_id"] == ISSUER[1]]
    assert _amount(link["available_balance"]) == pytest.approx(
        _amount(link["instrument_balance"]) - _amount(link["held_amount"]), abs=0.01)


@pytest.mark.asyncio
async def test_default_world_ledger_rows_follow_the_container_rows():
    """Criterion 32 on the shipped world: both cards keep the Pop's
    `customer_funds` ledger row equal to its balance-container row."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg)
    ex = eng._pipeline_executor
    cards = [(v.vendor_id, p.product_id) for v in cfg.world.vendor_agents for p in v.products
             if p.balance_container_ref]
    assert len(cards) == 2
    load_credits = []
    for _ in range(12):
        events = await _run_ticks(eng)
        load_credits += _postings(events, trigger_id="sd_load_rail_to_issuer")
        for _vendor_id, product_id in cards:
            for pop in cfg.world.pops:
                container = ex.balance_store.balance(
                    product_id, CUSTOMER_FUNDS, holder_id=pop.pop_id)
                assert ex.ledger_store.balance(product_id, LEDGER_CUSTOMER, pop.pop_id) == pytest.approx(
                    container, abs=1e-6)
    assert any(ex.ledger_store.balance(pid, LEDGER_CUSTOMER, cfg.world.pops[0].pop_id) > 0.0
               for _v, pid in cards)
    # The load credit is posted to the holder's row when the rail has paid.
    assert {p["product_id"] for p in load_credits} == {pid for _v, pid in cards}
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in load_credits} == {
        (LEDGER_SETTLEMENT, LEDGER_CUSTOMER)}
    assert all(cfg.world.pops[0].pop_id in p["destination_ledger_path"] for p in load_credits)


@pytest.mark.asyncio
async def test_default_world_withdrawals_keep_the_ledger_rows_with_the_container_rows():
    """Criteria 23 and 32 on the shipped issuer profile. The default world
    authors no withdrawals; with them turned on, each accepted `Withdraw`
    is posted out of the Pop's `customer_funds` row and on to
    `withdrawn_funds`, and the row ends each tick equal to the container
    row."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    for pop in cfg.world.pops:
        for link in pop.product_links:
            link.withdraws_per_month = 6
    eng = SimulationEngine(cfg)
    ex = eng._pipeline_executor
    cards = [p.product_id for v in cfg.world.vendor_agents for p in v.products
             if p.balance_container_ref]
    accepted, paid_on, withdrawn = [], [], 0.0
    for _ in range(12):
        events = await _run_ticks(eng)
        accepted += _postings(events, trigger_id="Withdraw")
        paid_on += _postings(events, trigger_id=WITHDRAW_DEMAND)
        withdrawn += sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw"))
        for product_id in cards:
            for pop in cfg.world.pops:
                assert ex.ledger_store.balance(product_id, LEDGER_CUSTOMER, pop.pop_id) == pytest.approx(
                    ex.balance_store.balance(product_id, CUSTOMER_FUNDS, holder_id=pop.pop_id), abs=1e-6)
    assert withdrawn > 0
    assert {p["product_id"] for p in accepted} == {p["product_id"] for p in paid_on} == set(cards)
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in accepted} == {
        (LEDGER_CUSTOMER, LEDGER_SETTLEMENT)}
    assert {(p["source_ledger_ref"], p["destination_ledger_ref"]) for p in paid_on} == {
        (LEDGER_SETTLEMENT, LEDGER_WITHDRAWN)}
    assert sum(_amount(p["amount"]) for p in accepted) == pytest.approx(withdrawn, abs=0.01)
    assert sum(ex.ledger_store.balance(c, LEDGER_WITHDRAWN, None) for c in cards) == pytest.approx(
        withdrawn, abs=0.01)


@pytest.mark.asyncio
async def test_a_posting_rule_alone_on_a_demand_id_runs_when_the_demand_is_paid(tmp_path):
    """Spec 40 `posting_rules`: a posting rule may be triggered by a
    settlement demand id and runs when the demand is `paid`, also in a
    profile that authors nothing else on that id (here the rail, for the
    issuer's `sd_load_rail_to_issuer`)."""
    data = _one_pop(opening_balance=0.0, loads_per_month=15)
    _own_funds(data, 50.0, 0.0)
    rail = _profile(data, "funding_rail_pipeline")
    demand_id = "sd_load_rail_to_issuer"
    assert not [r for r in rail.get("asset_transfer_rules", []) if r["trigger_id"] == demand_id]
    rail.setdefault("ledger_construction", []).extend([
        {"ledger_ref": "paid_in", "path_pattern": "[Funds][Rail][PaidIn]"},
        {"ledger_ref": "paid_out", "path_pattern": "[Funds][Rail][PaidOut]"}])
    rail.setdefault("posting_rules", []).append({
        "trigger_id": demand_id, "source_ledger_ref": "paid_in", "destination_ledger_ref": "paid_out",
        "amount_basis": "transaction_intent_amount", "value_date_policy": "same_day"})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    paid, = [r for r in _events(events, "settlement_resolution_event", tick=1)
             if r["settlement_demand_id"] == demand_id and r["final_status"] == "paid"]
    posting, = [p for p in _postings(events, 1, trigger_id=demand_id) if p["product_id"] == RAIL[1]]
    assert (posting["source_ledger_ref"], posting["destination_ledger_ref"]) == ("paid_in", "paid_out")
    assert _amount(posting["amount"]) == _amount(paid["settled_amount"]) > 0
    assert _ledger(eng, "paid_out", None, RAIL[1]) == _amount(paid["settled_amount"])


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
    # The cleared amount left the Pop's ledger all the same; nothing is held
    # for the waiting transfer.
    assert _row(eng) - _ledger(eng) == pytest.approx(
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
    assert _row(eng) == pytest.approx(_ledger(eng), abs=1e-6)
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
    # Criterion 26: the serial is on every id, also on a transfer that is
    # the only one of its product, trigger, tick and Pop.
    alone = [group[0]["transfer_id"] for group in groups.values() if len(group) == 1]
    assert alone and all(i.rsplit("_", 1)[1] == "1" for i in alone)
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

SECOND = ISSUER[1] + "_2"


def _two_cards(opening_balance: float, daily_active: float = 0.0) -> dict:
    """`pop_main` holds two cards of one vendor. That vendor owns two
    products, so every side of a fee or a demand names its product
    (decision 86)."""
    data = _one_pop(opening_balance=opening_balance, loads_per_month=0, daily_active=daily_active)
    assert _second_instrument(data, opening_balance=opening_balance) == SECOND
    for card in (ISSUER[1], SECOND):
        _name_own_product(data, ISSUER[0], card)
    _cardholder_fee_paid_by_the_instrument(data)
    return data


@pytest.mark.asyncio
async def test_one_vendor_with_two_instruments_is_invoiced_and_pays_per_instrument(tmp_path):
    """Decision 77: fee invoices and netted settlement-demand invoices are
    per product. Two cards of one vendor do not share an invoice, their
    demands do not net together, and each invoice is paid from the claim of
    the card it names."""
    data = _two_cards(opening_balance=30000.0, daily_active=0.4)
    second = SECOND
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
async def test_a_side_bound_to_a_product_or_to_local_names_its_vendor_and_product(tmp_path):
    """Decision 86 asks a vendor with two products to name the product on
    every side. A role bound `{ product_id }` names the party through the
    product's owner; a role bound `{ local: true }` is the product that
    accrues the item. Both give an invoice with a vendor and a product on
    that side, paid by and to that product."""
    data = _two_cards(opening_balance=0.0)
    for card in (ISSUER[1], SECOND):
        roles = _product(data, ISSUER[0], card)["pipeline_role_bindings"]["entity_roles"]
        roles["local_self"] = {"local": True}
    profile_id = "prepaid_card_pipeline"
    _demand_cfg(data, profile_id, "sd_load_rail_to_issuer")["creditor_role"] = "local_self"
    _demand_cfg(data, profile_id, WITHDRAW_DEMAND)["debtor_role"] = "local_self"
    # The processor names the payer of its card-issue fee by a role bound to
    # a product.
    processor = _product(data, "vendor_processor", "prod_processor_services")
    processor["pipeline_role_bindings"]["entity_roles"]["first_card"] = {"product_id": ISSUER[1]}
    fee = next(f for seq in _profile(data, "processor_services_pipeline")["fee_sequences"]
               for f in seq["fees"] if f["fee_id"] == "fee_processor_card_issue")
    fee.update({"payer_role": "first_card",
                "invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
    for link in _pop(data)["product_links"]:
        link.update(loads_per_month=3, withdraws_per_month=3, load_target_amount=4.0)
    _own_funds(data, 5.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)

    invoices = [i for i in _events(events, "invoice_transaction_event") if i["payable"]]
    paid = {r["invoice_id"] for r in _events(events, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    loads = [i for i in invoices if i["settlement_demand_id"] == "sd_load_rail_to_issuer"]
    withdraws = [i for i in invoices if i["settlement_demand_id"] == WITHDRAW_DEMAND]
    assert {(i["creditor_agent_id"], i["creditor_product_id"]) for i in loads} == {
        ISSUER, (ISSUER[0], SECOND)}
    assert {(i["debtor_agent_id"], i["debtor_product_id"]) for i in withdraws} == {
        ISSUER, (ISSUER[0], SECOND)}
    card_issue = [i for i in invoices if i["fee_id"] == "fee_processor_card_issue"]
    assert card_issue and {(i["debtor_agent_id"], i["debtor_product_id"], i["payer_agent_id"])
                           for i in card_issue} == {(ISSUER[0], ISSUER[1], ISSUER[0])}
    assert {i["invoice_id"] for i in loads + withdraws + card_issue} <= paid
    assert [m["message_type"] for m in _events(events, "operator_message_event")] == []
    for card in (ISSUER[1], SECOND):
        assert _store(eng).balance(card, CUSTOMER_FUNDS, holder_id=POP) == _ledger(eng, product_id=card) > 0


SAME_DAY = {"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
            "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0}


@pytest.mark.asyncio
async def test_two_cards_of_one_vendor_each_receive_their_own_fee_invoice(tmp_path):
    """Criterion 21, the receiving side (decision 77): each card charges the
    Pop the same payable fee. The fee is invoiced per creditor card and each
    invoice lands on that card's own fee claim."""
    data = _two_cards(opening_balance=30000.0)
    for link in _pop(data)["product_links"]:
        link["withdraws_per_month"] = 15
    _own_funds(data, 1.0, 0.0)
    fee_id = "fee_withdraw_service"
    _profile(data, "prepaid_card_pipeline")["fee_sequences"][0]["fees"].append(dict({
        "fee_id": fee_id, "trigger_ids": ["Withdraw"], "beneficiary_role": "self_agent",
        "beneficiary_product_role": "product_role", "payer_role": "ctx.pop",
        "settlement_value_date_policy": "same_day", "settlement_value_date_offset_days": 0,
        "settlement_trigger_event": "invoice_transaction_event", "amount_percentage": 0.01}, **SAME_DAY))
    eng = _engine_for(_write(tmp_path, data))
    cards = (ISSUER[1], SECOND)
    before = {card: _claim(eng, card, "fees") for card in cards}
    events = await _run_ticks(eng)
    invoices = [i for i in _events(events, "invoice_transaction_event", tick=1) if i["fee_id"] == fee_id]
    assert sorted((i["creditor_product_id"], i["debtor_agent_id"], _amount(i["amount"])) for i in invoices) == [
        (ISSUER[1], POP, 150.0), (SECOND, POP, 150.0)]
    assert len({i["invoice_id"] for i in invoices}) == 2
    for accrual in _events(events, "fee_accrual_event", tick=1, fee_id=fee_id):
        assert accrual["beneficiary_product_id"] == accrual["product_id"] and accrual["payer_product_id"] is None
    assert {card: _claim(eng, card, "fees") - before[card] for card in cards} == {
        ISSUER[1]: 150.0, SECOND: 150.0}


@pytest.mark.asyncio
async def test_a_payer_with_no_payment_mapping_is_reported_once_and_stays_unpaid(tmp_path):
    """Spec 40 §Payment action binding: a payable whose payer has no
    payer-side mapping for the category stays in the unpaid queue and the
    operator is told, once per invoice."""
    data = _one_pop(opening_balance=0.0, loads_per_month=0)
    _own_funds(data, 0.0, 0.0)
    _fee_cfg(data, "processor_services_pipeline", CARD_ISSUE_FEE).update(SAME_DAY)
    issuer = _profile(data, "prepaid_card_pipeline")
    kept = [p for p in issuer["settlement_payment_policies"] if p["applies_to_category"] != "fee"]
    assert len(kept) < len(issuer["settlement_payment_policies"])
    issuer["settlement_payment_policies"] = kept
    eng = _engine_for(_write(tmp_path, data))
    fees_before = _claim(eng, ISSUER[1], "fees")
    events = await _run_ticks(eng, 3)
    invoices = [i["invoice_id"] for i in _events(events, "invoice_transaction_event")
                if i["fee_id"] == CARD_ISSUE_FEE and i["payable"]]
    assert len(invoices) == 3
    messages = [m for m in _events(events, "operator_message_event")]
    assert sorted(m["invoice_id"] for m in messages) == sorted(invoices)
    assert {(m["message_type"], m["severity"]) for m in messages} == {("missing_container_mapping", "warning")}
    assert set(invoices) <= {o["invoice_id"] for o in eng.build_snapshot()["obligations"]}
    assert _claim(eng, ISSUER[1], "fees") == fees_before


SCHEME = ("vendor_scheme", "prod_scheme_access")
PURCHASES, REFUNDS = "sd_scheme_purchase_clearing", "sd_scheme_refund_clearing"


def _scheme_world(same_vendor: bool) -> dict:
    """One card spending 400 a day with a quarter refunded. With
    `same_vendor` the scheme product belongs to the issuer's vendor, and
    each product names itself on its sides (decision 86)."""
    data = _one_pop(opening_balance=30000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 0.1
    _pop(data)["refund_to_purchase_ratio"] = 0.25
    _own_funds(data, 0.0, 0.0)
    if same_vendor:
        scheme = _product(data, *SCHEME)
        data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                          if v["vendor_id"] != SCHEME[0]]
        _vendor(data, ISSUER[0])["products"].append(scheme)
        scheme["pipeline_role_bindings"]["entity_roles"]["self_agent"] = {"product_id": SCHEME[1]}
        _name_own_product(data, ISSUER[0], ISSUER[1])
        _cardholder_fee_paid_by_the_instrument(data)
    for demand_id in (PURCHASES, REFUNDS):
        assert _demand_cfg(data, "scheme_access_pipeline", demand_id).get("netting", True) is True
    return data


def _scheme_invoices(events: list[dict]) -> list[dict]:
    return [i for i in _events(events, "invoice_transaction_event", tick=3)
            if i["invoice_category"] == "settlement_demand"]


@pytest.mark.asyncio
async def test_demands_between_two_products_of_one_vendor_are_not_netted(tmp_path):
    """Criterion 28 (decision 87): the scheme's purchase and refund demands
    have `netting` true. Between two vendors they net into one invoice.
    When the scheme and the issuer are one vendor each demand is invoiced
    and paid for its own amount, in its own direction."""
    eng = _engine_for(_write(tmp_path, _scheme_world(same_vendor=False), "two_vendors.yaml"))
    events = await _run_ticks(eng, 5)
    netted, = _scheme_invoices(events)
    assert _amount(netted["amount"]) == 300.0, "two vendors: purchases less refunds"

    eng = _engine_for(_write(tmp_path, _scheme_world(same_vendor=True), "one_vendor.yaml"))
    events = await _run_ticks(eng, 5)
    accrued = {d: sum(_amount(e["amount"]) for e in _events(
        events, "settlement_demand_event", tick=2, settlement_demand_id=d)) for d in (PURCHASES, REFUNDS)}
    assert accrued == {PURCHASES: 400.0, REFUNDS: 100.0}
    # As with `netting` false, each accrued demand (one per need) is an
    # invoice of its own: none carries a purchase and a refund together.
    invoices = _scheme_invoices(events)
    assert len({i["invoice_id"] for i in invoices}) == len(invoices) == len(
        _events(events, "settlement_demand_event", tick=2, pipeline_profile_id="scheme_access_pipeline"))
    assert {i["creditor_agent_id"] for i in invoices} == {i["debtor_agent_id"] for i in invoices} == {ISSUER[0]}
    paid = {r["invoice_id"]: r for r in _events(events, "settlement_resolution_event")
            if r["final_status"] == "paid"}
    transfers = {t["transfer_id"]: t for t in _events(events, "value_transfer_event")}
    invoiced = Counter()
    for invoice in invoices:
        demand_id = invoice["settlement_demand_id"]
        assert invoice["component_count"] == 1 and demand_id in (PURCHASES, REFUNDS)
        # A purchase is owed by the card to the scheme, a refund by the
        # scheme to the card.
        sides = (SCHEME[1], ISSUER[1]) if demand_id == PURCHASES else (ISSUER[1], SCHEME[1])
        assert (invoice["creditor_product_id"], invoice["debtor_product_id"]) == sides
        invoiced[demand_id] += _amount(invoice["amount"])
        resolution = paid[invoice["invoice_id"]]
        assert _amount(resolution["settled_amount"]) == _amount(invoice["amount"])
        leg, = [transfers[i] for i in resolution["transfer_ids"]]
        assert _amount(leg["amount"]) == _amount(invoice["amount"])
        # The card pays its purchases from, and is paid its refunds on, its
        # own settlement claim.
        side = "source" if demand_id == PURCHASES else "destination"
        assert (leg[f"{side}_holder_id"], leg[f"{side}_claim_ref"]) == (ISSUER[1], "settlement")
    assert invoiced == accrued
    assert [m["message_type"] for m in _events(events, "operator_message_event")] == []


# ================================================================ criterion 29
PROCESSOR = ("vendor_processor", "prod_processor_services")
CARD_ISSUE_FEE = "fee_processor_card_issue"
LATE_FEE = "fee_processor_late"
DISABLED = "COUNTERPARTY_TX_DISABLED"


def _fee_cfg(data: dict, profile_id: str, fee_id: str) -> dict:
    return next(f for seq in _profile(data, profile_id)["fee_sequences"]
                for f in seq["fees"] if f["fee_id"] == fee_id)


def _late_cards(sequence: list[dict], fee_claims: dict[str, float]) -> dict:
    """Two cards of one vendor on one processor. Each tick people onboard to
    each card and the processor invoices that card its card-issue fee, due
    that day. `fee_claims` sets what each card's fee claim opens with."""
    data = _two_cards(opening_balance=0.0)
    _own_funds(data, 0.0, 0.0)
    fee = _fee_cfg(data, "processor_services_pipeline", CARD_ISSUE_FEE)
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0,
                "non_payment_sequence": copy.deepcopy(sequence)})
    for row in _product(data, *BANK)["deposit_opening_balances"]:
        if row["claim_ref"] == "fees" and row["holder_id"] in fee_claims:
            row["opening_amount"] = fee_claims[row["holder_id"]]
    _sync_vault(data)
    return data


def _onboard_reasons(events: list[dict], tick: int) -> dict[str, str]:
    return {o["product_id"]: o["reason_code"] for o in _outcomes(events, "Onboard", tick=tick)}


def _fund_fee_claim(eng: SimulationEngine, card: str, amount: float) -> None:
    store = _store(eng)
    store.adjust(BANK[1], "accounts", amount, holder_id=card, claim_ref="fees")
    store.adjust(BANK[1], "vault", amount)


@pytest.mark.asyncio
async def test_non_payment_consequences_are_per_debtor_product(tmp_path):
    """Criterion 29 (decision 88, ADR-0007 decision 19). One vendor owns two
    cards; one card's fee claim cannot pay the processor. Only that card is
    warned, charged and stopped. The fixed penalty is charged once for the
    unpaid episode, however many invoices are overdue, and again in a later
    episode. The other card of the vendor goes on."""
    sequence = [
        {"event_type": "warning", "date_policy": "same_day", "text": "Card-issue fees are past due."},
        {"event_type": "penalty", "date_policy": "same_day", "text": "Late-payment charge.",
         "penalty_fee_id": LATE_FEE, "fixed_amount": {"amount": 7.0, "currency": "USD"}},
        {"event_type": "disable_tx", "date_policy": "next_day_plus_x", "date_offset_days": 0,
         "text": "Processing stops for this card."},
    ]
    eng = _engine_for(_write(tmp_path, _late_cards(sequence, {ISSUER[1]: 1.0})))
    processor = eng.model.vendors[PROCESSOR[0]].products[PROCESSOR[1]]
    events = await _run_ticks(eng, 4)

    fee_invoices = [i for i in _events(events, "invoice_transaction_event") if i["fee_id"] == CARD_ISSUE_FEE]
    per_card = Counter(i["debtor_product_id"] for i in fee_invoices)
    assert per_card[ISSUER[1]] >= 2 and per_card[SECOND] == 4, per_card
    unpaid = {r["invoice_id"] for r in _events(events, "settlement_resolution_event")
              if r["final_status"] != "paid"}
    late = {i["invoice_id"] for i in fee_invoices if i["invoice_id"] in unpaid}
    assert len(late) >= 2 and all(ISSUER[1] in i and SECOND not in i for i in late)

    warning, = [m for m in _events(events, "operator_message_event")
                if m["message_type"] == "non_payment_warning"]
    assert (warning["debtor_agent_id"], warning["debtor_product_id"]) == ISSUER
    first_fee = next(i for i in fee_invoices if i["debtor_product_id"] == ISSUER[1])
    assert _amount(warning["unpaid_aggregate"]) == _amount(first_fee["amount"]), (
        "the aggregate holds that card's overdue invoice only")
    # One fixed charge for the episode although several invoices are overdue.
    penalty, = [i for i in _events(events, "invoice_transaction_event") if i["fee_id"] == LATE_FEE]
    assert (penalty["tick_id"], _amount(penalty["amount"])) == (1, 7.0)
    assert (penalty["debtor_agent_id"], penalty["debtor_product_id"], penalty["payer_product_id"]) == (
        ISSUER[0], ISSUER[1], ISSUER[1])
    assert ISSUER[1] in penalty["invoice_id"] and SECOND not in penalty["invoice_id"]

    # The processor is closed for the late card only.
    assert processor.is_tx_disabled(ISSUER[0], ISSUER[1])
    assert not processor.is_tx_disabled(ISSUER[0], SECOND)
    for tick in (3, 4):
        assert _onboard_reasons(events, tick) == {
            ISSUER[1]: f"SYNC_SUBDEP_FAILED:{DISABLED}", SECOND: "OK"}, tick
    assert eng.build_snapshot()["vendors"][PROCESSOR[0]]["products"][PROCESSOR[1]][
        "disabled_counterparties"] == [ISSUER[0]]

    # Paying that card's aggregate ends the episode and reopens the card.
    _fund_fee_claim(eng, ISSUER[1], 100000.0)
    events = await _run_ticks(eng, 2)                       # ticks 5, 6
    assert not processor.is_tx_disabled(ISSUER[0], ISSUER[1])
    assert _onboard_reasons(events, 6) == {ISSUER[1]: "OK", SECOND: "OK"}
    assert [i for i in _events(events, "invoice_transaction_event") if i["fee_id"] == LATE_FEE] == []
    assert eng._pipeline_executor._non_payment_episodes == {}

    # A later unpaid episode of the same card is charged once more.
    store = _store(eng)
    drained = _claim(eng, ISSUER[1], "fees")
    _fund_fee_claim(eng, ISSUER[1], -drained)
    assert _claim(eng, ISSUER[1], "fees") == 0.0 and store.balance(BANK[1], "vault") >= 0.0
    events = await _run_ticks(eng, 2)                       # ticks 7, 8
    again = [i for i in _events(events, "invoice_transaction_event") if i["fee_id"] == LATE_FEE]
    assert [(i["debtor_product_id"], _amount(i["amount"])) for i in again] == [(ISSUER[1], 7.0)]

    # The operator's `DisableTx` still names the vendor: both cards stop.
    assert (await eng.submit_command(_cmd("DisableTx", PROCESSOR, ISSUER[0]))).accepted
    events = await _run_ticks(eng)                          # tick 9
    assert set(_onboard_reasons(events, 9).values()) == {f"SYNC_SUBDEP_FAILED:{DISABLED}"}


@pytest.mark.asyncio
async def test_a_fixed_penalty_is_charged_once_or_again_on_each_recurrence_date():
    """Decision 104 (spec 33 §Non-payment consequences). A penalty with a
    fixed amount and `continue_while_unpaid` false is charged once per
    unpaid episode. With the flag true the same fixed amount is charged
    again on each recurrence date, although the unpaid aggregate grows; a
    new episode starts the series again."""
    from tests import test_non_payment_consequences as npc
    fixed = {"amount": 40.0, "currency": "USD"}

    once = npc._engine(npc._world([npc._penalty(amount_percentage=None, fixed_amount=fixed)]))
    events = await npc._run(once, 5)
    assert [(i["tick_id"], _amount(i["amount"])) for i in npc._penalties(events)] == [(1, 40.0)]
    npc._fund_alpha(once)
    events = await npc._run(once)                           # paid: the episode ends
    assert npc._penalties(events) == [] and once._pipeline_executor._non_payment_episodes == {}

    recurring = npc._engine(npc._world([npc._penalty(
        amount_percentage=None, fixed_amount=fixed, continue_while_unpaid=True,
        recurrence_date_policy="next_day_plus_x", recurrence_date_offset_days=1,
        recurrence_anchor="previous_fire")]))
    events = await npc._run(recurring, 5)
    charged = npc._penalties(events)
    assert [(i["tick_id"], _amount(i["amount"])) for i in charged] == [(1, 40.0), (3, 40.0), (5, 40.0)]
    assert len({i["invoice_id"] for i in charged}) == 3
    originating = [o for o in recurring.build_snapshot()["obligations"]
                   if o.get("fee_id") == npc.FEE and o["debtor_agent_id"] == npc.ALPHA[0]]
    assert sum(_amount(o["amount"]) for o in originating) == 5 * 250.0, \
        "the unpaid aggregate grew each tick; the charge did not"
    npc._fund_alpha(recurring)
    assert npc._penalties(await npc._run(recurring, 4)) == [], "paid: the recurrence stops"

    # A recurring step with both drivers charges the percentage of the
    # aggregate at each fire plus the same fixed amount.
    both = npc._engine(npc._world([npc._penalty(
        amount_percentage=0.1, fixed_amount=fixed, continue_while_unpaid=True,
        recurrence_date_policy="next_day_plus_x", recurrence_date_offset_days=1,
        recurrence_anchor="previous_fire")]))
    events = await npc._run(both, 5)
    assert [(i["tick_id"], _amount(i["amount"])) for i in npc._penalties(events)] == [
        (1, 65.0), (3, 115.0), (5, 165.0)]


@pytest.mark.asyncio
async def test_overdue_invoices_of_one_card_do_not_enter_the_other_cards_aggregate(tmp_path):
    """Criterion 29: both cards of one vendor are late. A step with
    `overdue_amount` fires for each card when that card's own overdue
    invoices pass the amount, not when the vendor's invoices together do."""
    data = _late_cards([{"event_type": "warning", "date_policy": "same_day",
                         "text": "Card-issue fees are past due.",
                         "overdue_amount": {"amount": 1.0, "currency": "USD"}}],
                       {ISSUER[1]: 0.0, SECOND: 0.0})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    per_card = {i["debtor_product_id"]: _amount(i["amount"]) for i in _events(
        events, "invoice_transaction_event", tick=1) if i["fee_id"] == CARD_ISSUE_FEE}
    assert set(per_card) == {ISSUER[1], SECOND} and min(per_card.values()) > 0
    threshold = 1.5 * max(per_card.values())               # more than one card's day, less than both
    assert sum(per_card.values()) > threshold

    step = _fee_cfg(data, "processor_services_pipeline", CARD_ISSUE_FEE)["non_payment_sequence"][0]
    step["overdue_amount"] = {"amount": threshold, "currency": "USD"}
    eng = _engine_for(_write(tmp_path, data, "threshold.yaml"))
    events = await _run_ticks(eng, 2)

    def warnings(tick):
        return [m for m in _events(events, "operator_message_event", tick=tick)
                if m["message_type"] == "non_payment_warning"]

    assert warnings(1) == [], "the two cards together pass the amount; neither card does"
    second_day = warnings(2)
    assert {m["debtor_product_id"] for m in second_day} == {ISSUER[1], SECOND}
    assert len({m["message_id"] for m in second_day}) == len(second_day) == 2
    for m in second_day:
        assert _amount(m["unpaid_aggregate"]) == 2 * per_card[m["debtor_product_id"]]


@pytest.mark.asyncio
async def test_a_custodian_creditor_closes_its_claims_for_the_late_card_only(tmp_path):
    """Criterion 29 where the creditor is the custodian. The bank charges
    each card a fee per banked `Load` and its sequence closes the bank for a
    card that does not pay. That card's claim movements are refused and the
    other card's are not. The overdue fee itself passes the closed gate, and
    paying it reopens the card."""
    bank_fee = "fee_bank_load_service"
    data = _two_cards(opening_balance=0.0)
    for link in _pop(data)["product_links"]:
        link.update(loads_per_month=3, load_target_amount=10.0)
    _bank_pop(data, opening=100.0, income=0.0, cash_share=0.0)
    _profile(data, "bank_pipeline")["fee_sequences"] = [{"sequence_id": "bank_fees", "fees": [dict({
        "fee_id": bank_fee, "trigger_ids": ["Load"], "beneficiary_role": "self_agent",
        "beneficiary_product_role": "self_product", "payer_role": "ctx.instrument",
        "settlement_value_date_policy": "same_day", "settlement_value_date_offset_days": 0,
        "settlement_trigger_event": "invoice_transaction_event",
        "count_cost": {"amount": 5.0, "currency": "USD"},
        "non_payment_sequence": [{"event_type": "disable_tx", "date_policy": "same_day",
                                  "text": "Account blocked."}]}, **SAME_DAY)]}]
    for row in _product(data, *BANK)["deposit_opening_balances"]:
        if (row["holder_id"], row["claim_ref"]) == (ISSUER[1], "fees"):
            row["opening_amount"] = 0.0
    _sync_vault(data)
    eng = _engine_for(_write(tmp_path, data))
    bank = _bank(eng)
    events = await _run_ticks(eng, 2)

    assert bank.is_tx_disabled(ISSUER[0], ISSUER[1]) and not bank.is_tx_disabled(ISSUER[0], SECOND)
    # Tick 2: the rail cannot credit the late card's settlement claim; the
    # other card of the vendor is credited.
    credits = {r["beneficiary_product_id"]: r["final_status"]
               for r in _events(events, "settlement_resolution_event", tick=2)
               if r["settlement_demand_id"] == "sd_load_rail_to_issuer"}
    assert credits == {ISSUER[1]: "failed", SECOND: "paid"}
    # The credited load reaches the other card's row; the late card's waits.
    assert _row(eng) < _store(eng).balance(SECOND, CUSTOMER_FUNDS, holder_id=POP)

    # The overdue fee is paid through the gate its own contract closed.
    _fund_fee_claim(eng, ISSUER[1], 1000000.0)
    events = await _run_ticks(eng, 2)                       # ticks 3, 4
    late_fees = [r for r in _events(events, "settlement_resolution_event", tick=3)
                 if r["fee_id"] == bank_fee and r["payer_product_id"] == ISSUER[1]]
    assert late_fees and {r["final_status"] for r in late_fees} == {"paid"}
    assert not bank.is_tx_disabled(ISSUER[0], ISSUER[1])
    assert eng._pipeline_executor._non_payment_episodes == {}
    assert _unpaid(_events_of_tick(events, 4)) == []

    # `EnableTx` naming the vendor lifts a closure made for one product.
    bank.sequence_disable_tx(ISSUER[0], ("probe",), ISSUER[1])
    assert bank.is_tx_disabled(ISSUER[0], ISSUER[1])
    assert (await eng.submit_command(_cmd("EnableTx", BANK, ISSUER[0]))).accepted
    await _run_ticks(eng)
    assert not bank.is_tx_disabled(ISSUER[0], ISSUER[1])


def _events_of_tick(events: list[dict], tick: int) -> list[dict]:
    return [e for e in events if e["data"].get("tick_id") == tick]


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
    assert _ledger(eng) == 5000.0 and _issuer(eng).held_for_pop(POP) == 0.0
    assert (await eng.submit_command(_cmd("EnableTx", BANK, ISSUER[0], command_id="c2"))).accepted
    events = await _run_ticks(eng)
    late, = [r for r in _events(events, "settlement_resolution_event", tick=2)
             if r["invoice_id"] == refused["invoice_id"]]
    assert late["final_status"] == "paid"
    assert _unpaid(events) == []
    assert _store(eng).balance(POP, POP_CASH) == 5000.0 + _withdrawn(events, 2)
    assert _row(eng) == _ledger(eng) == 10000.0 - 5000.0 - _withdrawn(events, 2)
    _bank_is_whole(eng)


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
