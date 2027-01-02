"""Money storage, handoff 92 criterion 37 (ADR-0008 decision 105): the Pop
sizes its `Withdraw` request so that the amount and the fees its acceptance
takes from the same `customer_funds` row fit in available balance.

- The Pop asks the issuer's vendor for a quote of those fees
  (`VendorAgent.quote_withdraw_fees`, spec 31 `QuoteWithdrawFees`) and
  requests the largest amount, in whole units of `amount_scale_dp`, that
  fits. The instrument accepts that request whole, the ledger row does not
  go below zero, and one more unit would be rejected.
- Covered for a percentage fee, a per-withdrawal fee, a fee on a fee, a fee
  on a synchronous leg, and fees on a synchronous route that returns to the
  instrument.
- A request that already leaves room is unchanged; the count never changes.
- When no positive amount fits, the Pop emits no `Withdraw`.
- The quote emits no event, changes no state and makes no draw; it reads
  the synchronous route as if every gate on it were open.
- The Pop chooses the amount; the instrument still accepts or rejects a
  request whole. A request put to the vendor that exceeds the cover is
  rejected with `INSUFFICIENT_BALANCE` (also in
  `tests/test_money_storage_delivery.py`, decision 97).

Fixture: tests/fixtures/v3_pipeline_full.yaml, through the helpers of
`tests/test_money_storage.py` and `tests/test_money_storage_delivery.py`.
"""

from __future__ import annotations

import copy

import pytest

from engine.config.loader import load_config
from engine.simulation.engine import SimulationEngine

from tests.test_money_storage import (
    DEFAULT_CONFIG, ISSUER, POP_CASH, RAIL, _amount, _cmd, _engine_for, _events, _fixture_data,
    _link, _one_pop, _outcomes, _own_funds, _pop, _profile, _run_ticks, _store, _write,
)
from tests.test_money_storage_delivery import (
    LEDGER_CUSTOMER, LEDGER_SETTLEMENT, POP, WITHDRAW_FEE, _cardholder_fee, _issuer, _ledger,
    _postings, _put_withdraw, _rejected_whole, _withdraw_intent, _withdraw_outcome,
)

OPENING = 10000.0
SECOND_FEE = "fee_withdraw_second"
CONFIRMATION = "Withdraw-Confirm"
PAYOUT = _withdraw_intent(_fixture_data())["destinations"][0]["outgoing_intent_id"]


# ---------------------------------------------------------------- worlds

def _world(withdraws_per_month: float = 30, opening: float = OPENING) -> dict:
    """One Pop whose card opens with `opening` and never loads or spends.
    With `withdraws_per_month` 30 the Pop withdraws its whole available
    balance each tick; with 0 it sends no `Withdraw`."""
    data = _one_pop(opening_balance=opening, loads_per_month=0)
    _link(data)["withdraws_per_month"] = withdraws_per_month
    _own_funds(data, 0.0, 0.0)
    return data


def _percentage(data: dict) -> None:
    """26% of the withdrawn amount, from the holder's row."""
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.26)


def _per_withdrawal(data: dict) -> None:
    """Six per withdrawal, from the holder's row."""
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER,
                    count_cost={"amount": 6.0, "currency": "USD"})


def _fee_on_a_fee(data: dict) -> None:
    """20% of the amount, then 30% of that fee, both from the holder's row."""
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.2)
    _cardholder_fee(data, SECOND_FEE, WITHDRAW_FEE, LEDGER_CUSTOMER, amount_percentage=0.3)


def _on_a_synchronous_leg(data: dict) -> None:
    """26% keyed on the payout leg the instrument forwards synchronously."""
    _cardholder_fee(data, WITHDRAW_FEE, PAYOUT, LEDGER_CUSTOMER, amount_percentage=0.26)


def _on_a_route_that_returns(data: dict, back_to: str = "ctx.instrument") -> None:
    """The rail confirms the payout back to the card on the synchronous
    route: 15% at acceptance and 11% at the confirmation, both from the
    holder's row."""
    leg = dict(_withdraw_intent(data)["destinations"][0])
    leg.update({"destination_role": back_to, "outgoing_intent_id": CONFIRMATION})
    _profile(data, "funding_rail_pipeline")["transaction_intents"].append(
        {"intent_id": PAYOUT, "destinations": [leg]})
    _profile(data, "prepaid_card_pipeline")["transaction_intents"].append(
        {"intent_id": CONFIRMATION, "destinations": []})
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.15)
    _cardholder_fee(data, SECOND_FEE, CONFIRMATION, LEDGER_CUSTOMER, amount_percentage=0.11)


def _on_a_route_that_returns_to_the_origin(data: dict) -> None:
    """The same route, with the confirmation addressed to `ctx.origin`: for
    an issuer-directed root the origin is the instrument."""
    _on_a_route_that_returns(data, back_to="ctx.origin")


RAIL_FEE = "fee_rail_from_holder"


def _rail_fee_from_a_holder_ledger(data: dict, trigger_id: str) -> None:
    """The rail keeps a per-holder ledger it too calls `customer_funds` and
    posts a fee of 50% from it on `trigger_id`. It is a fee of another
    product: it does not come from the Pop's row at the instrument."""
    rail = _profile(data, "funding_rail_pipeline")
    rail["ledger_construction"].append(
        {"ledger_ref": LEDGER_CUSTOMER, "path_pattern": "[Rail][{self_product}][Customer][{ctx.holder}]"})
    template = next(f for f in rail["fee_sequences"][0]["fees"] if f["fee_id"] == "fee_funding_rail_withdraw")
    fee = {k: v for k, v in template.items() if k not in ("count_cost", "amount_percentage")}
    fee.update({"fee_id": RAIL_FEE, "trigger_ids": [trigger_id], "amount_percentage": 0.5})
    rail["fee_sequences"][0]["fees"].append(fee)
    rail["posting_rules"].append({
        "trigger_id": RAIL_FEE, "source_ledger_ref": LEDGER_CUSTOMER,
        "destination_ledger_ref": "rail_fee_receivable", "amount_basis": "fee_amount",
        "value_date_policy": "same_day"})


# Shape -> (fees authored, the largest amount whose fees still fit in 10,000,
# those fees). Worked by hand, fees rounded half up to the cent:
#   percentage        7,936.51 + 2,063.49                       = 10,000.00
#                     7,936.52 + 2,063.50                       = 10,000.02
#   per withdrawal    7,000.00 + 500 x 6                        = 10,000.00
#   fee on a fee      7,936.51 + 1,587.30 + 476.19              = 10,000.00
#                     7,936.52 + 1,587.30 + 476.19              = 10,000.01
#   synchronous leg   as the percentage
#   route returns     7,936.50 + 1,190.48 + 873.02              = 10,000.00
#                     7,936.51 + 1,190.48 + 873.02              = 10,000.01
#   to the origin     as the route that returns
SHAPES = {
    "percentage": (_percentage, 7936.51, 2063.49),
    "per_withdrawal": (_per_withdrawal, 7000.00, 3000.00),
    "fee_on_a_fee": (_fee_on_a_fee, 7936.51, 2063.49),
    "on_a_synchronous_leg": (_on_a_synchronous_leg, 7936.51, 2063.49),
    "on_a_route_that_returns": (_on_a_route_that_returns, 7936.50, 2063.50),
    "on_a_route_that_returns_to_the_origin": (_on_a_route_that_returns_to_the_origin, 7936.50, 2063.50),
}


# ---------------------------------------------------------------- helpers

def _quote(eng: SimulationEngine, count: float, amount: float) -> float:
    return eng.model.vendors[ISSUER[0]].quote_withdraw_fees(POP, ISSUER[1], count, amount)


def _from_the_row(events: list[dict], tick: int = 1) -> float:
    """What the postings of `tick` took from the holder's `customer_funds`."""
    return round(sum(_amount(p["amount"]) for p in _postings(events, tick)
                     if p["source_ledger_ref"] == LEDGER_CUSTOMER), 2)


def _withdraw_roots(events: list[dict]) -> list[dict]:
    return _events(events, "transaction_intent_event", intent_id="Withdraw")


def _snapshot_row(eng: SimulationEngine) -> dict:
    row, = [l for l in eng.build_snapshot()["ledgers"]
            if (l["product_id"], l["ledger_ref"], l["holder_id"]) == (ISSUER[1], LEDGER_CUSTOMER, POP)]
    return row


async def _active_count(tmp_path, withdraws_per_month: float = 30) -> float:
    """The count a fee-free `Withdraw` of the same world carries: the Pop's
    `active_count` times the withdrawing share."""
    eng = _engine_for(_write(tmp_path, _world(withdraws_per_month), "no_fee.yaml"))
    outcome = _withdraw_outcome(await _run_ticks(eng), 1)
    assert outcome["status"] == "success" and outcome["failed_txn_count"] == 0
    return float(outcome["successful_txn_count"])


# ---------------------------------------------------------------- the sized request

@pytest.mark.asyncio
@pytest.mark.parametrize("shape", sorted(SHAPES))
async def test_the_pop_requests_the_largest_amount_that_leaves_room_for_the_fees(tmp_path, shape):
    """Criterion 37. A Pop that withdraws its whole available balance
    (`withdraws_per_month` 30) from a row of 10,000, with fees the issuer
    takes from the same row. The Pop requests the largest amount, in cents,
    for which amount plus fees fit; the instrument accepts it whole; the
    row does not go below zero; the count is the one of a fee-free
    `Withdraw`. Put to the vendor in a twin world, that amount is accepted
    and one cent more is rejected with `INSUFFICIENT_BALANCE`."""
    author, expected, fees = SHAPES[shape]
    count = await _active_count(tmp_path)

    data = _world()
    author(data)
    eng = _engine_for(_write(tmp_path, data, "sized.yaml"))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], outcome["reason_code"]) == ("success", "OK")
    assert _amount(outcome["successful_total_amount"]) == expected
    assert _amount(outcome["failed_total_amount"]) == 0.0, "accepted whole"
    assert (outcome["successful_txn_count"], outcome["failed_txn_count"]) == (count, 0), \
        "the count is unchanged"
    root, = _withdraw_roots(events)
    assert (root["status"], _amount(root["amount"]), root["txn_count"]) == ("executed", expected, count)
    # The row paid the amount and the fees, and is not below zero.
    assert _from_the_row(events) == round(expected + fees, 2) <= OPENING
    assert _ledger(eng) == pytest.approx(OPENING - expected - fees, abs=1e-6)
    row = _snapshot_row(eng)
    assert _amount(row["net_amount"]) == round(OPENING - expected - fees, 2) >= 0.0
    assert not str(row["net_amount"]["amount"]).startswith("-")
    assert _issuer(eng).available_balance(POP) == pytest.approx(OPENING - expected - fees, abs=1e-6)
    assert _store(eng).balance(POP, POP_CASH) == expected, "the Pop received what it asked for"

    # The same world, the Pop silent: the vendor is asked directly.
    data = _world(withdraws_per_month=0)
    author(data)
    twin = _engine_for(_write(tmp_path, data, "twin.yaml"))
    assert _outcomes(await _run_ticks(twin), "Withdraw") == []
    assert _quote(twin, count, expected) == fees, "the quote is what the acceptance took"
    _rejected_whole(twin, count, round(expected + 0.01, 2))      # one more unit does not fit
    assert _ledger(twin) == OPENING
    result, emitted = _put_withdraw(twin, count, expected)
    assert (result.successful_total_amount, result.failed_total_amount, result.reason_code) == (
        expected, 0.0, "OK")
    assert _from_the_row(emitted) == round(expected + fees, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraws_per_month,author,expected,fees", [
    (24, _per_withdrawal, 7600.00, 2400.00),    # 400 withdrawals x 6; 8,000 + 2,400 does not fit
    (27, _percentage, 7936.51, 2063.49),        # 9,000 + 2,340 does not fit
])
async def test_a_partial_withdrawal_that_does_not_fit_is_sized_with_its_own_count(
        tmp_path, withdraws_per_month, author, expected, fees):
    """Spec 31 §Withdraw pass: the rule holds for every link that
    withdraws, not only for a Pop that takes its whole balance. The fees
    are quoted for the count the Pop will send, `active_count × withdrawing
    share`: 400 withdrawals at six each leave room for 7,600."""
    count = await _active_count(tmp_path, withdraws_per_month)
    data = _world(withdraws_per_month)
    author(data)
    eng = _engine_for(_write(tmp_path, data))
    outcome = _withdraw_outcome(await _run_ticks(eng), 1)
    assert (outcome["status"], outcome["reason_code"]) == ("success", "OK")
    assert (_amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == (expected, 0.0)
    assert (outcome["successful_txn_count"], outcome["failed_txn_count"]) == (count, 0)
    assert _ledger(eng) == pytest.approx(OPENING - expected - fees, abs=1e-6)


@pytest.mark.asyncio
@pytest.mark.parametrize("opening,rate,expected", [
    (1.13, 0.26, 0.90),     # 0.90 + 0.23 is the row exactly, and 1.1300000000000001 in floats
    (0.29, 0.02, 0.28),     # 0.29 x 100 is 28.999999999999996: one unit below is 0.28
    (0.30, 0.50, 0.20),     # 0.2 + 0.1 is 0.30000000000000004 in floats
])
async def test_the_largest_amount_is_found_whatever_the_float_sum(tmp_path, opening, rate, expected):
    """The whole units are exact: a sum that equals the row at the amount
    scale fits, whatever its float representation, and the unit just below
    the usual request is tried."""
    data = _world(opening=opening)
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=rate)
    eng = _engine_for(_write(tmp_path, data))
    outcome = _withdraw_outcome(await _run_ticks(eng), 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", expected, 0.0)
    assert _ledger(eng) == pytest.approx(0.0, abs=1e-6)


@pytest.mark.asyncio
async def test_the_room_is_left_in_thousandths_with_a_scale_of_three(tmp_path):
    """A scale of 3: 7,936.508 + 2,063.492 is the row exactly."""
    data = _world()
    data["simulation"]["amount_scale_dp"] = 3
    _percentage(data)
    eng = _engine_for(_write(tmp_path, data))
    outcome = _withdraw_outcome(await _run_ticks(eng), 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", 7936.508, 0.0)
    assert _ledger(eng) == pytest.approx(0.0, abs=1e-6)


@pytest.mark.asyncio
async def test_the_cover_is_judged_on_available_balance_floored_to_the_scale(tmp_path):
    """Spec 31 §Withdraw pass and spec 33 §Available balance: available
    balance in the comparison is floored to `amount_scale_dp`. A row that
    holds part of a cent (agents keep float precision internally) covers
    100.00, not 100.005."""
    eng = _engine_for(_write(tmp_path, _world(withdraws_per_month=0, opening=100.0)))
    await _run_ticks(eng)
    eng.model.pipeline_executor.ledger_store._rows[(ISSUER[1], LEDGER_CUSTOMER, POP)].balance = 100.009
    assert _ledger(eng) == 100.009
    _rejected_whole(eng, 1.0, 100.005)
    result, _ = _put_withdraw(eng, 1.0, 100.0)
    assert (result.successful_total_amount, result.reason_code) == (100.0, "OK")


@pytest.mark.asyncio
async def test_the_pop_sizes_its_request_on_the_floored_balance(tmp_path):
    """The Pop's own comparison uses the same floor. A row a hair below
    100.01 has 100.00 available: 80.00 + 20.00 fits, 80.01 + 20.00 does
    not, so the Pop asks for 80.00 and is accepted."""
    data = _world(withdraws_per_month=0, opening=100.0)
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.25)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    eng.model.pipeline_executor.ledger_store._rows[(ISSUER[1], LEDGER_CUSTOMER, POP)].balance = 100.0099999995
    eng.model.pops[POP].products[ISSUER[0]][ISSUER[1]].withdraws_per_month = 30.0
    outcome = _withdraw_outcome(await _run_ticks(eng), 2)
    assert (outcome["status"], outcome["reason_code"]) == ("success", "OK")
    assert (_amount(outcome["successful_total_amount"]), _amount(outcome["failed_total_amount"])) == (80.0, 0.0)
    assert _ledger(eng) == pytest.approx(0.0099999995, abs=1e-9)


@pytest.mark.asyncio
async def test_a_fee_of_another_product_on_the_route_takes_no_room(tmp_path):
    """Spec 33 §Available balance: a fee of another product is not counted.
    The rail charges half the payout from a per-holder ledger of its own;
    the Pop still withdraws its whole balance at the instrument."""
    data = _world()
    _rail_fee_from_a_holder_ledger(data, PAYOUT)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", OPENING, 0.0)
    assert _events(events, "fee_accrual_event", tick=1, fee_id=RAIL_FEE), "the rail did charge it"


@pytest.mark.asyncio
async def test_sizing_the_request_makes_no_draw(tmp_path):
    """Determinism: the Pop's search makes no draw. A world in which the
    request is cut leaves the random source where a fee-free world does."""
    states = {}
    for name, author in (("no_fee", None), ("fee", _percentage)):
        data = _world()
        if author is not None:
            author(data)
        eng = _engine_for(_write(tmp_path, data, f"{name}.yaml"))
        outcome = _withdraw_outcome(await _run_ticks(eng), 1)
        assert outcome["status"] == "success"
        states[name] = eng.model.random.getstate()
    assert states["fee"] == states["no_fee"]


@pytest.mark.asyncio
async def test_the_room_is_left_in_whole_units_of_the_amount_scale(tmp_path):
    """The unit is `amount_scale_dp`. With a scale of 0 the Pop requests
    whole currency units: 7,936 with its fee of 2,063 fits in 10,000, and
    7,937 with 2,064 does not. The row keeps the unit that no request can
    use."""
    count = await _active_count(tmp_path)

    def world(withdraws_per_month: float) -> dict:
        data = _world(withdraws_per_month)
        data["simulation"]["amount_scale_dp"] = 0
        _percentage(data)
        return data

    eng = _engine_for(_write(tmp_path, world(30), "sized.yaml"))
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", 7936.0, 0.0)
    assert _from_the_row(events) == 9999.0 and _ledger(eng) == 1.0

    twin = _engine_for(_write(tmp_path, world(0), "twin.yaml"))
    await _run_ticks(twin)
    assert (_quote(twin, count, 7936.0), _quote(twin, count, 7937.0)) == (2063.0, 2064.0)
    _rejected_whole(twin, count, 7937.0)
    result, _ = _put_withdraw(twin, count, 7936.0)
    assert (result.successful_total_amount, result.reason_code) == (7936.0, "OK")


@pytest.mark.asyncio
async def test_the_room_is_sized_on_the_balance_less_open_holds(tmp_path):
    """Available balance is the ledger row minus open authorization holds,
    floored to the amount scale, as in the acceptance check. Row 6,000,
    held 4,000, a fee of 25% from the row: the Pop asks for 1,600, which
    with its fee of 400 uses the 2,000 that are free."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # authorizes 4,000 before the Withdraw pass
    _link(data)["withdraws_per_month"] = 30
    _own_funds(data, 0.0, 0.0)
    _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=0.25)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    issuer = _issuer(eng)
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", 1600.0, 0.0)
    assert (_ledger(eng), issuer.held_for_pop(POP), issuer.available_balance(POP)) == (4000.0, 4000.0, 0.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraws_per_month,rate,expected", [
    (24, 0.25, 8000.0),       # 8,000 + 2,000 fits exactly
    (15, 0.26, 5000.0),       # 5,000 + 1,300 leaves room to spare
    (30, None, 10000.0),      # no fee from the row: the whole balance
])
async def test_a_request_that_already_leaves_room_is_unchanged(
        tmp_path, withdraws_per_month, rate, expected):
    """Decision 105: the request is available balance × withdrawing share,
    floored to the amount scale, as before. It changes only when it and its
    fees exceed available balance."""
    count = await _active_count(tmp_path, withdraws_per_month)
    data = _world(withdraws_per_month)
    if rate is None:
        # A fee the issuer takes from another ledger is no fee of the row.
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_SETTLEMENT, amount_percentage=0.5)
    else:
        _cardholder_fee(data, WITHDRAW_FEE, "Withdraw", LEDGER_CUSTOMER, amount_percentage=rate)
    eng = _engine_for(_write(tmp_path, data))
    outcome = _withdraw_outcome(await _run_ticks(eng), 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", expected, 0.0)
    assert outcome["successful_txn_count"] == count
    assert _ledger(eng) == pytest.approx(OPENING - expected * (1 + (rate or 0.0)), abs=1e-6)


@pytest.mark.asyncio
async def test_the_pop_keeps_withdrawing_a_row_whose_fee_it_leaves_room_for(tmp_path):
    """The case behind decision 105: with `withdraws_per_month` 30 and a fee
    from the row, a Pop that asked for its whole balance was rejected every
    tick. It now withdraws each tick what fits, and is never rejected."""
    data = _world(opening=0.0)
    _link(data).update({"loads_per_month": 30, "load_target_amount": 40.0})
    _own_funds(data, 100.0, 5.0)
    _percentage(data)
    eng = _engine_for(_write(tmp_path, data))
    withdrawn = []
    for tick in range(1, 7):
        events = await _run_ticks(eng)
        for outcome in _outcomes(events, "Withdraw", tick=tick):
            assert (outcome["status"], outcome["reason_code"]) == ("success", "OK")
            assert _amount(outcome["failed_total_amount"]) == 0.0
            withdrawn.append(_amount(outcome["successful_total_amount"]))
        assert _ledger(eng) > -1e-6
    assert len(withdrawn) >= 4 and all(a > 0 for a in withdrawn)


# ---------------------------------------------------------------- nothing fits

@pytest.mark.asyncio
@pytest.mark.parametrize("opening,requested", [(3000.00, None), (3000.01, 0.01)])
async def test_the_pop_emits_no_withdraw_when_no_positive_amount_fits(tmp_path, opening, requested):
    """Criterion 37. Six per withdrawal on 500 withdrawals is 3,000. From a
    row of 3,000 no positive amount leaves room for it: the Pop emits no
    `Withdraw`, so there is no outcome, no root and no rejection. From a
    row of 3,000.01 one cent fits, and the Pop asks for that cent."""
    data = _world(opening=opening)
    _per_withdrawal(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    if requested is None:
        assert _outcomes(events, "Withdraw") == []
        assert _withdraw_roots(events) == []
        assert _postings(events) == [] and _events(events, "fee_accrual_event", fee_id=WITHDRAW_FEE) == []
        assert _ledger(eng) == opening
        return
    outcome = _withdraw_outcome(events, 1)
    assert (outcome["status"], _amount(outcome["successful_total_amount"]),
            _amount(outcome["failed_total_amount"])) == ("success", requested, 0.0)
    assert _ledger(eng) == pytest.approx(0.0, abs=1e-6)
    assert _outcomes(events, "Withdraw", tick=2) == [], "the row is empty"


# ---------------------------------------------------------------- the quote

def _stable(value):
    """An event payload or snapshot without its wall-clock fields."""
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items()
                if k not in ("committed_at", "inter_tick_wait_ms", "server_time", "emitted_at")}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    return value


def _state(eng: SimulationEngine) -> dict:
    """Everything a quote could disturb: the snapshot (balances, ledger
    rows, holds, obligations, counters), the event sequence, the random
    state, and the executor's own stores."""
    executor = eng.model.pipeline_executor
    return {
        "snapshot": _stable(eng.build_snapshot()),
        "seq": eng._seq,
        "random": eng.model.random.getstate(),
        "ledger_rows": copy.deepcopy(executor.ledger_store.rows()),
        "balances": copy.deepcopy(executor.balance_store.snapshot()),
        "executor": {name: copy.deepcopy(value) for name, value in vars(executor).items()
                     if isinstance(value, (dict, list, set, int, float, str, tuple))},
    }


def _quoted_world(withdraws_per_month: float) -> dict:
    """Spend with open holds, a load, and fees on both visits of a route
    that returns to the instrument."""
    data = _one_pop(opening_balance=6000.0, loads_per_month=3, daily_active=0.2)
    _pop(data)["daily_transact_amount"] = 1.0
    _link(data)["withdraws_per_month"] = withdraws_per_month
    _own_funds(data, 50.0, 1.0)
    _on_a_route_that_returns(data)
    return data


@pytest.mark.asyncio
async def test_the_fee_quote_emits_no_event_and_changes_no_state(tmp_path):
    """Criterion 37, spec 31 `QuoteWithdrawFees`: the quote changes no
    state, emits no event and makes no draw. It returns a fee total."""
    eng = _engine_for(_write(tmp_path, _quoted_world(0)))
    await _run_ticks(eng, 2)
    executor = eng.model.pipeline_executor
    emitted: list = []
    emit, executor.emit = executor.emit, lambda name, data: emitted.append(name)
    before = _state(eng)
    try:
        quotes = [_quote(eng, count, amount) for count, amount in
                  [(100.0, 1000.0), (100.0, 1000.0), (1.0, 0.01), (500.0, 999999.0), (0.0, 0.0)]]
    finally:
        executor.emit = emit
    assert emitted == []
    assert _state(eng) == before
    assert all(isinstance(q, float) for q in quotes)
    # 15% and 11% of 1,000; of one cent nothing; priced also above the balance.
    assert quotes == [260.0, 260.0, 0.0, 259999.74, 0.0]


@pytest.mark.asyncio
async def test_quotes_between_ticks_leave_the_trajectory_unchanged(tmp_path):
    """Determinism: a world in which quotes are asked between ticks emits
    the same events as the same world left alone."""
    path = _write(tmp_path, _quoted_world(12))
    quiet, asked = _engine_for(path), _engine_for(path)
    for _ in range(5):
        for amount in (0.01, 250.0, 6000.0):
            _quote(asked, 40.0, amount)
        a, b = await _run_ticks(quiet), await _run_ticks(asked)
        assert _stable(a) == _stable(b)
    assert any(_outcomes(a, "Withdraw")), "the world does withdraw"


@pytest.mark.asyncio
@pytest.mark.parametrize("gate,reason", [
    ("issuer_transact_closed", "TRANSACT_CLOSED"),
    ("issuer_not_operational", "VENDOR_NOT_OPERATIONAL"),
    ("issuer_closed_for_the_pop", "COUNTERPARTY_TX_DISABLED"),
    ("rail_transact_closed", "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"),
    ("rail_not_operational", "SYNC_SUBDEP_FAILED:VENDOR_NOT_OPERATIONAL"),
    ("rail_closed_for_the_issuer", "SYNC_SUBDEP_FAILED:COUNTERPARTY_TX_DISABLED"),
])
async def test_the_quote_reads_the_route_as_if_every_gate_were_open(tmp_path, gate, reason):
    """Spec 31 `QuoteWithdrawFees`: the quote reads the synchronous route
    as if every gate on it were open; a closed gate still rejects the
    `Withdraw` when it is sent. The fee is keyed on the leg to the rail, so
    a quote that stopped at a closed gate would price nothing. The Pop
    sizes its request as with open gates, and the closed gate rejects it."""
    data = _world(withdraws_per_month=0)
    _on_a_synchronous_leg(data)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)                                   # the Pop onboards with every gate open
    eng.model.pops[POP].products[ISSUER[0]][ISSUER[1]].withdraws_per_month = 30.0
    if gate == "issuer_not_operational":
        eng.model.vendors[ISSUER[0]].operational = False
    elif gate == "rail_not_operational":
        eng.model.vendors[RAIL[0]].operational = False
    else:
        command = {"issuer_transact_closed": _cmd("CloseTransacting", ISSUER),
                   "issuer_closed_for_the_pop": _cmd("DisableTx", ISSUER, POP),
                   "rail_transact_closed": _cmd("CloseTransacting", RAIL),
                   "rail_closed_for_the_issuer": _cmd("DisableTx", RAIL, ISSUER[0])}[gate]
        assert (await eng.submit_command(command)).accepted
    events = await _run_ticks(eng)
    outcome = _withdraw_outcome(events, 2)
    assert (outcome["status"], outcome["reason_code"]) == ("failure", reason)
    assert _amount(outcome["failed_total_amount"]) == 7936.51, "sized as with open gates"
    assert _amount(outcome["successful_total_amount"]) == 0.0
    assert _postings(events, 2) == [] and _ledger(eng) == OPENING
    assert _quote(eng, float(outcome["failed_txn_count"]), 7936.51) == 2063.49


@pytest.mark.asyncio
async def test_a_product_that_takes_no_withdraw_quotes_no_fee(tmp_path):
    """The quote is the fees of an acceptance. A product the vendor does not
    own, and a product that takes no `Withdraw` from a Pop, accept none."""
    data = _world(withdraws_per_month=0)
    _percentage(data)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    assert _quote(eng, 10.0, 100.0) == 26.0
    assert eng.model.vendors[ISSUER[0]].quote_withdraw_fees(POP, "no_such_product", 10.0, 100.0) == 0.0
    assert eng.model.vendors[RAIL[0]].quote_withdraw_fees(POP, RAIL[1], 10.0, 100.0) == 0.0

    # Also when its own profile would price a fee from a holder's ledger on `Withdraw`.
    data = _world(withdraws_per_month=0)
    _rail_fee_from_a_holder_ledger(data, "Withdraw")
    eng = _engine_for(_write(tmp_path, data, "rail_fee.yaml"))
    await _run_ticks(eng)
    assert eng.model.vendors[RAIL[0]].quote_withdraw_fees(POP, RAIL[1], 10.0, 100.0) == 0.0


@pytest.mark.asyncio
async def test_a_route_that_cannot_complete_whatever_the_gates_quotes_no_fee(tmp_path):
    """The quote is the fees of an acceptance. When the route cannot be
    completed with every gate open (here the product the payout leg names is
    gone, a state no loaded config has), nothing can be accepted and the
    quote is `0`. The Pop sends its usual request and the route rejects it
    with its own reason."""
    data = _world(withdraws_per_month=0)
    _percentage(data)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    count = 500.0
    assert _quote(eng, count, 1000.0) == 260.0
    del eng.model.vendors[RAIL[0]].products[RAIL[1]]
    assert _quote(eng, count, 1000.0) == 0.0
    eng.model.pops[POP].products[ISSUER[0]][ISSUER[1]].withdraws_per_month = 30.0
    outcome = _withdraw_outcome(await _run_ticks(eng), 2)
    assert (outcome["status"], outcome["reason_code"]) == ("failure", "SYNC_SUBDEP_FAILED:PRODUCT_NOT_FOUND")
    assert _amount(outcome["failed_total_amount"]) == OPENING and _ledger(eng) == OPENING


# ---------------------------------------------------------------- the default world

@pytest.mark.asyncio
async def test_default_world_withdrawals_leave_room_for_a_fee_from_the_row():
    """The shipped world with withdrawals of the whole balance turned on and
    a cardholder fee the issuers take from the holder's row. No `Withdraw`
    of a Pop is rejected for want of balance, and each is accepted whole."""
    from engine import yamlio
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    profile_ids = set()
    for vendor in data["world"]["vendor_agents"]:
        for product in vendor["products"]:
            if product.get("balance_container_ref"):
                profile_ids.add(product["pipeline_profile_id"])
    for pop in data["world"]["pops"]:
        for link in pop["product_links"]:
            link["withdraws_per_month"] = 30
    for profile in data["pipeline"]["pipeline_profiles"]:
        if profile["pipeline_profile_id"] not in profile_ids:
            continue
        template = next(f for seq in profile["fee_sequences"] for f in seq["fees"]
                        if f.get("non_payable_statement"))
        fee = {k: v for k, v in template.items() if k not in ("count_cost", "amount_percentage")}
        fee.update({"fee_id": WITHDRAW_FEE, "trigger_ids": ["Withdraw"], "amount_percentage": 0.03})
        profile["fee_sequences"][0]["fees"].append(fee)
        profile["posting_rules"].append({
            "trigger_id": WITHDRAW_FEE, "source_ledger_ref": LEDGER_CUSTOMER,
            "destination_ledger_ref": LEDGER_SETTLEMENT, "amount_basis": "fee_amount",
            "value_date_policy": "same_day"})
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "default_with_withdraw_fee.yaml"
        path.write_text(yamlio.dump(data), encoding="utf-8")
        cfg, _ = load_config(path)
        eng = SimulationEngine(cfg, config_path=path)
        eng.state_from_idle()
        withdrawals = []
        for _ in range(10):
            events = await _run_ticks(eng)
            withdrawals += _outcomes(events, "Withdraw")
            taken = _postings(events, trigger_id=WITHDRAW_FEE)
            assert all(p["source_ledger_ref"] == LEDGER_CUSTOMER for p in taken)
    assert len(withdrawals) >= 10
    assert {(o["status"], o["reason_code"]) for o in withdrawals} == {("success", "OK")}
    assert all(_amount(o["failed_total_amount"]) == 0.0 for o in withdrawals)
