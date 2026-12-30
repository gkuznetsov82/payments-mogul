"""Money storage, handoff 92 (ADR-0008; spec 31/32/33/40/50/52/60 §Money
storage). Criteria 1-12, and of the delivery-review fixes criterion 20, the
first two sentences of criterion 22 and the validation codes of decision 78.

Money is cash a holder keeps, or a claim on a custodian. A Pop holds
cash-in-hand (`pop_cash`) and, when it binds a custodian, a claim there. An
issuer holds its settlement and fee money as claims at its correspondent and
the cash behind customer balances in `customer_funds_cash_container`.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing). Its
bank is `vendor_bank` / `prod_bank_deposits` with containers `vault` and
`accounts`: none of the shipped default bank's names, on purpose. Its Pops
are unbanked; `_bank_pop` binds one to the bank.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import inspect
import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import ControlCommand, SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"

ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
RAIL = ("vendor_funding_row", "prod_bank_transfer")
BANK = ("vendor_bank", "prod_bank_deposits")
QR_CHANNEL = ("vendor_qr_row", "prod_qr_acceptance")
DEPOSITS = "accounts"
VAULT = "vault"
CUSTOMER_FUNDS = "customer_funds_container"
CUSTOMER_CASH = "customer_funds_cash_container"
RAIL_VAULT = "rail_settlement_container"
POP_CASH = "pop_cash"


# ---------------------------------------------------------------- world

def _fixture_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    return next(p for p in _vendor(data, vendor_id)["products"] if p["product_id"] == product_id)


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


def _demand_cfg(data: dict, profile_id: str, demand_id: str) -> dict:
    return next(d for seq in _profile(data, profile_id)["settlement_demand_sequences"]
                for d in seq["settlement_demands"] if d["settlement_demand_id"] == demand_id)


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _link(data: dict, pop_id: str = "pop_main") -> dict:
    return _pop(data, pop_id)["product_links"][0]


def _sync_vault(data: dict) -> None:
    """The bank's cash opens at the sum of the claims on it."""
    bank = _product(data, *BANK)
    bank["pipeline_role_bindings"]["value_container_balances"] = [{
        "container_ref": VAULT, "currency": "USD",
        "opening_amount": sum(r["opening_amount"] for r in bank["deposit_opening_balances"])}]


def _own_funds(data: dict, opening: float, income: float, pop_id: str = "pop_main") -> None:
    """An unbanked Pop: cash only."""
    _pop(data, pop_id)["own_funds"] = {"opening_amount": opening, "daily_income": income}


def _bank_pop(data: dict, opening: float, income: float, cash_share: float,
              pop_id: str = "pop_main", claim_ref: str = "own_funds") -> None:
    """Bind the Pop to the bank: `cash_share` of its opening amount is cash,
    the rest is authored as its claim row on the custodian. A Pop that keeps
    everything as cash (`cash_share` 1) opens with no claim and has no row
    (decision 80). The rail's load demand names `load_payer` once any Pop is
    banked."""
    pop = _pop(data, pop_id)
    pop["own_funds"] = {
        "opening_amount": opening, "daily_income": income,
        "custodian_product": {"vendor_id": BANK[0], "product_id": BANK[1]},
        "cash_share": cash_share, "claim_ref": claim_ref}
    rows = _product(data, *BANK)["deposit_opening_balances"]
    rows[:] = [r for r in rows if r["holder_id"] != pop_id]
    if cash_share < 1.0:
        rows.append({"holder_id": pop_id, "claim_ref": claim_ref, "currency": "USD",
                     "opening_amount": round((1.0 - cash_share) * opening * pop["pop_count"], 2)})
    _sync_vault(data)
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "load_payer"


def _one_pop(data: dict | None = None, opening_balance: float = 0.0,
             loads_per_month: float = 30, daily_active: float = 0.0) -> dict:
    """Only `pop_main`, on the dual-message card channel, with an empty card
    it fills in one load. `daily_active` 0 keeps spend and MAL out."""
    data = data or _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _pop(data)["daily_active"] = daily_active
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    _link(data).update({"opening_balance": opening_balance, "loads_per_month": loads_per_month})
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


def _error_code(tmp_path, data: dict) -> str:
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    return exc.value.code


def _name_own_product(data: dict, vendor_id: str, product_id: str) -> None:
    """Bind the product's `self_agent` role to the product itself. A vendor
    that owns more than one product is named with its product on every side
    of a fee or a settlement demand (ADR-0008 decision 86,
    `E_INVOICE_PARTY_PRODUCT_MISSING`)."""
    roles = _product(data, vendor_id, product_id)["pipeline_role_bindings"]["entity_roles"]
    roles["self_agent"] = {"product_id": product_id}


def _cardholder_fee_paid_by_the_instrument(data: dict, profile_id: str = "prepaid_card_pipeline") -> None:
    """The issuer's cardholder statement names its payer by the instrument
    of the chain, not by the issuer's vendor alone (decision 86)."""
    for seq in _profile(data, profile_id)["fee_sequences"]:
        for fee in seq["fees"]:
            if fee.get("payer_role") == "cardholder_counterparty":
                fee["payer_role"] = "ctx.instrument"


def _without_holder_container(data: dict, profile_id: str, container_ref: str) -> None:
    """Take a `{ctx.holder}` container, and the asset-transfer rules that
    move it, out of a profile."""
    prof = _profile(data, profile_id)
    prof["value_container_construction"] = [
        c for c in prof["value_container_construction"] if c["container_ref"] != container_ref]
    prof["asset_transfer_rules"] = [
        r for r in prof["asset_transfer_rules"]
        if container_ref not in (r.get("source_container_ref"), r.get("destination_container_ref"))]


async def _run_ticks(eng: SimulationEngine, n: int = 1) -> list[dict]:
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


def _events(events: list[dict], name: str, tick: int | None = None, **where) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == name]
    if tick is not None:
        out = [d for d in out if d["tick_id"] == tick]
    for k, v in where.items():
        out = [d for d in out if d.get(k) == v]
    return out


def _outcomes(events, kind: str, **where) -> list[dict]:
    return [o for o in _events(events, "action_outcome", **where) if o["intent_kind"] == kind]


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _store(eng: SimulationEngine):
    return eng._pipeline_executor.balance_store


def _claim(eng: SimulationEngine, holder: str, claim_ref: str) -> float:
    return _store(eng).balance(BANK[1], DEPOSITS, holder_id=holder, claim_ref=claim_ref)


def _pop_agent(eng: SimulationEngine, pop_id: str = "pop_main"):
    return eng.model.pops[pop_id]


def _row(eng: SimulationEngine, pop_id: str = "pop_main") -> float:
    return _store(eng).balance(ISSUER[1], CUSTOMER_FUNDS, holder_id=pop_id)


def _bank_is_whole(eng: SimulationEngine) -> None:
    """The custodian's cash equals the claims on it, to the cent."""
    store = _store(eng)
    assert store.balance(BANK[1], VAULT) == pytest.approx(
        sum(store.holder_balances(BANK[1], DEPOSITS).values()), abs=0.01)


def _payment_legs(events: list[dict], demand_id: str, tick: int | None = None) -> list[dict]:
    """The value transfers that paid the invoices of one settlement demand."""
    invoices = {r["invoice_id"] for r in _events(events, "settlement_resolution_event", tick,
                                                 settlement_demand_id=demand_id)
                if r["final_status"] == "paid"}
    return [t for t in _legs(events, tick)
            if t["trigger_id"] in invoices and t["status"] == "executed"]


def _legs(events: list[dict], tick: int | None = None, **where) -> list[dict]:
    """Transfers of rules and payments themselves, without the events for
    the cash that moves behind a row (spec 52 §Money storage)."""
    return [t for t in _events(events, "value_transfer_event", tick, **where)
            if t["backing_of_transfer_id"] is None]


def _backing(events: list[dict], leg: dict) -> list[dict]:
    """The backing-cash events of one transfer."""
    return _events(events, "value_transfer_event", backing_of_transfer_id=leg["transfer_id"])


# ================================================================ criterion 1

@pytest.mark.asyncio
async def test_unbanked_pop_holds_only_cash_and_loads_through_the_rail_from_cash(tmp_path):
    data = _one_pop()
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.custodian is None and pop.cash_share == 1.0
    assert pop.cash_in_hand == pop.own_funds == 100000.0 and pop.bank_claim == 0.0
    assert not _store(eng).exists(BANK[1], DEPOSITS, holder_id="pop_main", claim_ref="own_funds")
    events = await _run_ticks(eng)
    load = _outcomes(events, "Load", tick=1)[0]
    amt = _amount(load["successful_total_amount"])
    assert amt > 0 and (load["vendor_id"], load["product_id"]) == RAIL
    assert (load["instrument_vendor_id"], load["instrument_product_id"]) == ISSUER
    assert _events(events, "transaction_intent_event", tick=1, intent_id="Load-Funding") == []
    demand = _events(events, "settlement_demand_event", tick=1,
                     settlement_demand_id="sd_load_pop_to_rail")[0]
    assert demand["debtor_agent_id"] == "pop_main", "`ctx.pop` when no Pop binds a custodian"
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    assert [(t["source_product_id"], t["source_container_ref"]) for t in legs] == [("pop_main", POP_CASH)]
    assert pop.cash_in_hand == pytest.approx(100000.0 - amt, abs=0.01) and pop.own_funds == pop.cash_in_hand
    snap = eng.build_snapshot()["pops"]["pop_main"]
    assert _amount(snap["own_funds"]) == _amount(snap["cash_in_hand"]) and _amount(snap["bank_claim"]) == 0.0


# ================================================================ criterion 2

@pytest.mark.asyncio
async def test_banked_pop_opens_and_earns_20_percent_cash_80_percent_claim(tmp_path):
    data = _one_pop(loads_per_month=0)
    _bank_pop(data, opening=10.0, income=3.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.custodian == BANK
    assert pop.cash_in_hand == pytest.approx(20000.0) and pop.bank_claim == pytest.approx(80000.0)
    assert pop.own_funds == pytest.approx(100000.0)
    vault_before = _store(eng).balance(BANK[1], VAULT)
    _bank_is_whole(eng)
    events = await _run_ticks(eng)
    income = _amount(_events(events, "tick_committed", tick=1)[0]["income_amount"])
    assert income == 30000.0
    assert pop.cash_in_hand == pytest.approx(20000.0 + 6000.0)
    assert pop.bank_claim == pytest.approx(80000.0 + 24000.0)
    assert pop.own_funds == pytest.approx(pop.cash_in_hand + pop.bank_claim)
    # The claim share of income arrives as cash at the bank, from outside the model.
    assert _store(eng).balance(BANK[1], VAULT) == pytest.approx(vault_before + 24000.0)
    _bank_is_whole(eng)
    assert _events(events, "settlement_demand_event", tick=1) == [], "income is not a demand"


# ================================================================ criteria 3 and 6

@pytest.mark.asyncio
async def test_own_funds_pay_from_the_claim_first_then_from_cash(tmp_path):
    """MAL absorption larger than the claim: the bank pays the whole claim,
    cash pays the rest of the same invoice."""
    data = _one_pop(loads_per_month=0, daily_active=0.4)
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.90)   # claim 10,000 of 100,000
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    events = await _run_ticks(eng)
    absorbed = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Absorb", tick=1))
    assert absorbed > 10000.0, "the test needs an absorption larger than the claim"
    legs = _payment_legs(events, "sd_mal_absorb", tick=1)
    assert [(t["source_product_id"], t["source_container_ref"]) for t in legs] == \
        [(BANK[1], DEPOSITS), ("pop_main", POP_CASH)]
    assert [_amount(t["amount"]) for t in legs] == [10000.0, pytest.approx(absorbed - 10000.0, abs=0.01)]
    assert all(t["destination_agent_id"] == "MAL" and t["pop_id"] == "pop_main" for t in legs)
    resolutions = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_mal_absorb")
    assert [r["final_status"] for r in resolutions] == ["paid"], "one invoice, one resolution"
    assert _amount(resolutions[0]["settled_amount"]) == pytest.approx(absorbed, abs=0.01)
    assert pop.bank_claim == pytest.approx(0.0, abs=0.01)
    assert pop.cash_in_hand == pytest.approx(90000.0 - (absorbed - 10000.0), abs=0.01)
    assert _amount(eng.build_snapshot()["mal"]["container_balance"]) == pytest.approx(absorbed, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_claim_that_covers_the_payment_leaves_cash_alone(tmp_path):
    data = _one_pop(loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 5.0
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)   # claim 80,000
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    legs = _payment_legs(events, "sd_mal_absorb", tick=1)
    assert len(legs) == 1 and legs[0]["source_product_id"] == BANK[1]
    assert legs[0]["source_container_path"].endswith("[pop_main][own_funds]")
    assert _pop_agent(eng).cash_in_hand == 20000.0


# ================================================================ criterion 4

@pytest.mark.asyncio
async def test_banked_load_goes_to_the_bank_which_forwards_load_funding_and_pays_the_rail(tmp_path):
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    settlement_before = _claim(eng, ISSUER[1], "settlement")
    customer_cash_before = _store(eng).balance(ISSUER[1], CUSTOMER_CASH)
    events = await _run_ticks(eng)
    load = _outcomes(events, "Load", tick=1)[0]
    amt = _amount(load["successful_total_amount"])
    assert load["status"] == "success" and 0 < amt <= 80000.0
    # Spec 52 §Money storage: the outcome names the custodian and the instrument.
    assert (load["vendor_id"], load["product_id"]) == BANK
    assert (load["instrument_vendor_id"], load["instrument_product_id"]) == ISSUER
    root = _events(events, "transaction_intent_event", tick=1, root_kind="Load",
                   intent_stage="original_incoming")
    assert [(i["intent_id"], i["product_id"]) for i in root] == [("Load", BANK[1])]
    routed = _events(events, "transaction_intent_event", tick=1, root_kind="Load",
                     intent_stage="routed_outgoing")
    assert [(i["intent_id"], i["product_id"]) for i in routed] == [("Load-Funding", BANK[1])]
    # `load_payer` resolves to the custodian the Pop instructed.
    demand = _events(events, "settlement_demand_event", tick=1,
                     settlement_demand_id="sd_load_pop_to_rail")[0]
    assert (demand["creditor_agent_id"], demand["debtor_agent_id"]) == (RAIL[0], BANK[0])
    assert demand["pop_id"] == "pop_main" and _amount(demand["amount"]) == amt
    # The bank pays out of the Pop's claim; cash is untouched.
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    assert len(legs) == 1 and (legs[0]["source_product_id"], legs[0]["source_container_ref"]) == (BANK[1], DEPOSITS)
    assert legs[0]["source_container_path"].endswith("[pop_main][own_funds]")
    assert (legs[0]["destination_product_id"], legs[0]["destination_container_ref"]) == (RAIL[1], RAIL_VAULT)
    assert pop.bank_claim == pytest.approx(80000.0 - amt, abs=0.01) and pop.cash_in_hand == 20000.0
    # The rail pays the issuer by crediting its settlement claim ...
    rail_legs = _payment_legs(events, "sd_load_rail_to_issuer", tick=1)
    assert len(rail_legs) == 1 and rail_legs[0]["destination_product_id"] == BANK[1]
    assert rail_legs[0]["destination_container_path"].endswith(f"[{ISSUER[1]}][settlement]")
    # ... and only then does the issuer credit the row: cash moves from the
    # correspondent to the issuer's customer-funds cash, the claim falls back.
    credit = _legs(events, tick=1, trigger_id="sd_load_rail_to_issuer")
    assert len(credit) == 1 and credit[0]["status"] == "executed"
    assert credit[0]["source_container_path"].endswith(f"[{ISSUER[1]}][settlement]")
    assert credit[0]["destination_container_ref"] == CUSTOMER_FUNDS and credit[0]["pop_id"] == "pop_main"
    order = [e for e in events if e["event"] in ("settlement_resolution_event", "value_transfer_event")]
    paid_at = next(i for i, e in enumerate(order) if e["event"] == "settlement_resolution_event"
                   and e["data"]["settlement_demand_id"] == "sd_load_rail_to_issuer")
    credit_at = next(i for i, e in enumerate(order) if e["data"].get("trigger_id") == "sd_load_rail_to_issuer")
    assert paid_at < credit_at, "the instrument balance rises only when the rail has paid"
    assert _row(eng) == pytest.approx(amt, abs=0.01)
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(settlement_before, abs=0.01)
    assert _store(eng).balance(ISSUER[1], CUSTOMER_CASH) == pytest.approx(customer_cash_before + amt, abs=0.01)
    assert _store(eng).balance(RAIL[1], RAIL_VAULT) == pytest.approx(0.0, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_banked_load_larger_than_the_claim_takes_the_rest_from_cash_in_one_demand(tmp_path):
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.90)   # claim 10,000, cash 90,000
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    assert amt > 10000.0
    resolutions = _events(events, "settlement_resolution_event", tick=1,
                          settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in resolutions] == ["paid"]
    assert resolutions[0]["debtor_agent_id"] == BANK[0]
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    assert [(t["source_product_id"], t["source_container_ref"], _amount(t["amount"])) for t in legs] == \
        [(BANK[1], DEPOSITS, 10000.0), ("pop_main", POP_CASH, pytest.approx(amt - 10000.0, abs=0.01))]
    assert pop.bank_claim == pytest.approx(0.0, abs=0.01)
    assert pop.cash_in_hand == pytest.approx(90000.0 - (amt - 10000.0), abs=0.01)
    assert _row(eng) == pytest.approx(amt, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["closed", "non_operational", "counterparty_disabled"])
async def test_a_bank_that_cannot_act_fails_the_payment_and_the_demand_reserves_own_funds(tmp_path, how):
    """The Load is accepted while the bank is open; the bank's gate closes
    before the settlement pass. The payment fails, neither stock falls, the
    unpaid demand reserves the Pop's own funds, and nothing reaches the card."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    executor = eng._pipeline_executor
    bank_vendor = eng.model.vendors[BANK[0]]
    bank_product = bank_vendor.products[BANK[1]]
    original = executor.run_post_adjudication

    def shut(tick_id, simulation_date):
        if how == "closed":
            bank_product.accepting_transact = False
        elif how == "non_operational":
            bank_vendor.operational = False
        else:
            bank_product.disable_tx("pop_main")
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = shut
    events = await _run_ticks(eng)
    executor.run_post_adjudication = original
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    assert amt > 0
    resolutions = _events(events, "settlement_resolution_event", tick=1,
                          settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in resolutions] == ["failed"]
    assert _payment_legs(events, "sd_load_pop_to_rail", tick=1) == []
    assert pop.bank_claim == 80000.0 and pop.cash_in_hand == 20000.0, "neither stock falls"
    assert _row(eng) == 0.0
    assert _events(events, "settlement_demand_event", tick=1,
                   settlement_demand_id="sd_load_rail_to_issuer") == []
    # ADR-0008 decision 49: the debtor is the bank, the reservation is the Pop's.
    assert executor.reserved_for_pop("pop_main") == pytest.approx(amt, abs=0.01)
    # Decision 67: a claim the custodian cannot pay from is not in `F`; what
    # is left is cash less the reserved load.
    assert pop.own_funds == 100000.0
    assert pop.unreserved_own_funds() == pytest.approx(max(0.0, 20000.0 - amt), abs=0.01)
    obligations = eng.build_snapshot()["obligations"]
    assert [o["payer_agent_id"] for o in obligations if o["settlement_demand_id"] == "sd_load_pop_to_rail"] == [BANK[0]]


# ================================================================ criterion 5

@pytest.mark.asyncio
async def test_withdraw_credits_the_bank_claim_of_a_banked_pop_and_cash_of_an_unbanked_one(tmp_path):
    for banked in (True, False):
        data = _one_pop(opening_balance=50000.0, loads_per_month=0)
        _link(data)["withdraws_per_month"] = 30
        if banked:
            _bank_pop(data, opening=0.0, income=0.0, cash_share=0.20)
        else:
            _own_funds(data, 0.0, 0.0)
        eng = _engine_for(_write(tmp_path, data, f"w{int(banked)}.yaml"))
        pop = _pop_agent(eng)
        settlement_before = _claim(eng, ISSUER[1], "settlement")
        events = await _run_ticks(eng)
        withdrawn = _amount(_outcomes(events, "Withdraw", tick=1)[0]["successful_total_amount"])
        assert withdrawn > 0
        legs = _payment_legs(events, "sd_withdraw_rail_to_pop", tick=1)
        assert len(legs) == 1 and legs[0]["source_product_id"] == RAIL[1]
        if banked:
            assert (legs[0]["destination_product_id"], legs[0]["destination_container_ref"]) == (BANK[1], DEPOSITS)
            assert pop.bank_claim == pytest.approx(withdrawn, abs=0.01) and pop.cash_in_hand == 0.0
        else:
            assert (legs[0]["destination_product_id"], legs[0]["destination_container_ref"]) == ("pop_main", POP_CASH)
            assert pop.cash_in_hand == pytest.approx(withdrawn, abs=0.01) and pop.bank_claim == 0.0
        # The issuer paid the rail out of its settlement claim; the row's cash
        # then moved from customer-funds cash to the correspondent.
        issuer_legs = _payment_legs(events, "sd_withdraw_issuer_to_rail", tick=1)
        assert issuer_legs[0]["source_container_path"].endswith(f"[{ISSUER[1]}][settlement]")
        assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(settlement_before, abs=0.01)
        assert _row(eng) == pytest.approx(50000.0 - withdrawn, abs=0.01)
        _bank_is_whole(eng)


# ================================================================ criterion 7

def test_shipped_world_authors_claims_on_the_custodian_and_claim_ends_on_the_issuer():
    cfg, _ = load_config(DEFAULT_CONFIG)
    products = {p.product_id: p for v in cfg.world.vendor_agents for p in v.products}
    profiles = {p.pipeline_profile_id: p for p in cfg.pipeline.pipeline_profiles}
    bank = next(p for p in products.values() if p.product_class == "CustodianProduct")
    bank_profile = profiles[bank.pipeline_profile_id]
    assert len(bank_profile.holder_scoped_refs()) == 1
    assert bank_profile.cash_container_ref() not in bank_profile.holder_scoped_refs()
    rows = {(r.holder_id, r.claim_ref): r.opening_amount for r in bank.deposit_opening_balances}
    issuers = [p for p in products.values() if p.balance_container_ref is not None]
    assert len(issuers) == 2
    for issuer in issuers:
        assert issuer.bound_product_id("correspondent_product") == bank.product_id
        # `settlement_claim_ref` / `fee_claim_ref` are `{custodian_role,
        # claim_ref}` (decision 76), each an entry of `claims[]`.
        named = [issuer.settlement_claim_ref, issuer.fee_claim_ref]
        assert [(n.custodian_role, n.claim_ref) for n in named] == [
            ("correspondent_product", "settlement"), ("correspondent_product", "fees")]
        assert {(c.custodian_role, c.claim_ref) for c in issuer.claims} == {
            (n.custodian_role, n.claim_ref) for n in named}
        # The holder of an issuer claim is the instrument product id.
        assert rows[(issuer.product_id, issuer.settlement_claim_ref.claim_ref)] == 10000000.00
        assert rows[(issuer.product_id, issuer.fee_claim_ref.claim_ref)] == 15000.00
        profile = profiles[issuer.pipeline_profile_id]
        assert {c.container_ref for c in profile.value_container_construction} == {CUSTOMER_FUNDS, CUSTOMER_CASH}
        for policy in profile.settlement_payment_policies:
            assert policy.source_container_ref is None
            assert policy.source_claim == (
                issuer.fee_claim_ref if policy.applies_to_category == "fee" else issuer.settlement_claim_ref)
        ends = {r.trigger_id: (r.source_container_ref or r.source_claim.claim_ref,
                               r.destination_container_ref or r.destination_claim.claim_ref)
                for r in profile.asset_transfer_rules}
        assert ends == {
            "sd_load_rail_to_issuer": ("settlement", CUSTOMER_FUNDS),
            "sd_withdraw_issuer_to_rail": (CUSTOMER_FUNDS, "settlement"),
            "Purchase-Clearing-Issuer": (CUSTOMER_FUNDS, "settlement"),
            "Refund-Clearing-Issuer": ("settlement", CUSTOMER_FUNDS),
            "fee_issuer_cardholder_2pct": ("settlement", "fees"),
        }
        mapped = profile.ledger_value_container_map[0]
        # Spec 40 §Money storage: the settlement ledger maps to the claim
        # `settlement_claim_ref` names, role and ref.
        assert (mapped.custodian_role, mapped.claim_ref) == (
            issuer.settlement_claim_ref.custodian_role, issuer.settlement_claim_ref.claim_ref)
        opening = {ob.container_ref: ob.opening_amount
                   for ob in issuer.pipeline_role_bindings.value_container_balances}
        assert set(opening) == {CUSTOMER_CASH}
    pop = cfg.world.pops[0]
    assert pop.own_funds.cash_share == 0.20 and pop.own_funds.claim_ref == "own_funds"
    assert (pop.own_funds.opening_amount, pop.own_funds.daily_income) == (200.0, 30.0)
    assert rows[(pop.pop_id, "own_funds")] == pytest.approx(0.80 * 200.0 * pop.pop_count)
    cash = next(ob.opening_amount for ob in bank.pipeline_role_bindings.value_container_balances
                if ob.container_ref == bank_profile.cash_container_ref())
    assert cash == pytest.approx(sum(rows.values()))


@pytest.mark.asyncio
async def test_two_holders_may_reuse_a_claim_ref_and_one_holder_keeps_several_claims(tmp_path):
    """A claim row is keyed by holder and the holder's claim_ref: the Pop
    names its claim `settlement`, the ref the issuer also uses."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20, claim_ref="settlement")
    eng = _engine_for(_write(tmp_path, data))
    assert _claim(eng, "pop_main", "settlement") == 80000.0
    assert _claim(eng, ISSUER[1], "settlement") == 10000000.0
    assert _claim(eng, ISSUER[1], "fees") == 15000.0
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    assert _claim(eng, "pop_main", "settlement") == pytest.approx(80000.0 - amt, abs=0.01)
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(10000000.0, abs=0.01)
    rows = [c for c in eng.build_snapshot()["containers"] if c["container_ref"] == DEPOSITS]
    assert sorted((c["holder_id"], c["claim_ref"], c["pop_id"]) for c in rows) == [
        ("pop_main", "settlement", "pop_main"),
        (ISSUER[1], "fees", None), (ISSUER[1], "settlement", None)]
    assert len({c["path"] for c in rows}) == 3


@pytest.mark.asyncio
async def test_issuer_fees_and_settlement_are_paid_from_its_claims_at_the_correspondent(tmp_path):
    data = _fixture_data()
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 45)
    payments = [t for t in _legs(events)
                if t["status"] == "executed" and t["trigger_id"].startswith("inv_")
                and t["source_container_ref"] == DEPOSITS]
    fee_paid = [t for t in payments if t["trigger_id"].startswith("inv_fee_")]
    demand_paid = [t for t in payments if not t["trigger_id"].startswith("inv_fee_")]
    assert fee_paid and demand_paid
    assert all(t["source_container_path"].endswith(f"[{ISSUER[1]}][fees]") for t in fee_paid)
    assert all(t["source_container_path"].endswith(f"[{ISSUER[1]}][settlement]") for t in demand_paid)
    assert all(t["source_product_id"] == BANK[1] for t in payments)
    assert _claim(eng, ISSUER[1], "fees") < 15000.0
    _bank_is_whole(eng)


def test_opening_cash_short_compares_customer_funds_cash_to_link_opening_balances(tmp_path):
    data = _fixture_data()
    cash = _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]
    assert cash["container_ref"] == CUSTOMER_CASH
    cash["opening_amount"] = 5499999.99
    assert _error_code(tmp_path, data) == "E_OPENING_CASH_SHORT"
    cash["opening_amount"] = 5500000.00
    load_config(_write(tmp_path, data, "ok.yaml"))
    # The settlement claim does not count: a rich claim does not cover the rows.
    del _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]
    assert _error_code(tmp_path, data) == "E_OPENING_CASH_SHORT"


# ================================================================ criterion 8

@pytest.mark.asyncio
async def test_instrument_balance_is_the_pops_ctx_holder_row_and_ctx_pop_paths_are_rejected(tmp_path):
    data = _one_pop(opening_balance=1234.0, loads_per_month=0)
    eng = _engine_for(_write(tmp_path, data))
    row = _store(eng).get(ISSUER[1], CUSTOMER_FUNDS, holder_id="pop_main")
    assert row is not None and row.current_balance == 1234.0 and row.path.endswith("[Customer][pop_main]")
    assert eng.model.vendors[ISSUER[0]].products[ISSUER[1]].instrument_balance("pop_main") == 1234.0
    snap_row = next(c for c in eng.build_snapshot()["containers"]
                    if c["container_ref"] == CUSTOMER_FUNDS)
    assert (snap_row["holder_id"], snap_row["pop_id"], snap_row["claim_ref"]) == ("pop_main", "pop_main", None)

    data = _fixture_data()
    container = next(c for c in _profile(data, "prepaid_card_pipeline")["value_container_construction"]
                     if c["container_ref"] == CUSTOMER_FUNDS)
    container["path_pattern"] = "[Container][{product_role}][Customer][{ctx.pop}]"
    assert _error_code(tmp_path, data) == "E_BALANCE_CONTAINER_INVALID"
    for path in (DEFAULT_CONFIG, FIXTURE):
        assert "{ctx.pop}" not in path.read_text(encoding="utf-8")


# ================================================================ criterion 9

@pytest.mark.asyncio
async def test_cash_stocks_change_by_exactly_the_income_every_tick(tmp_path):
    """Both Pops load, spend (dual and single message), return, withdraw and
    are absorbed by MAL; one is banked, one is not."""
    data = _fixture_data()
    _bank_pop(data, opening=10.0, income=3.0, cash_share=0.20)
    _own_funds(data, 5.0, 2.0, "pop_qr")
    _link(data, "pop_main").update({"withdraws_per_month": 3, "opening_balance": 50000.0})
    _link(data, "pop_qr").update({"withdraws_per_month": 2, "opening_balance": 5000.0})
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 55000.0
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.2}
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    total = store.total_cash()
    seen: list[dict] = []
    for tick in range(1, 9):
        events = await _run_ticks(eng)
        seen.extend(events)
        income = _amount(_events(events, "tick_committed", tick=tick)[0]["income_amount"])
        assert income == 34000.0
        new_total = store.total_cash()
        assert new_total - total == pytest.approx(income, abs=0.01), f"tick {tick}"
        total = new_total
        # Claims are rows on cash already counted: each custodial stock equals its rows.
        _bank_is_whole(eng)
        assert store.balance(ISSUER[1], CUSTOMER_CASH) == pytest.approx(
            sum(store.holder_balances(ISSUER[1], CUSTOMER_FUNDS).values()), abs=0.01)
    for kind in ("Load", "Spend", "Return", "Withdraw", "Absorb"):
        assert any(o["status"] == "success" for o in _outcomes(seen, kind)), kind
    # The cash stocks are exactly those the spec lists.
    cash_rows = {(c.product_id, c.container_ref) for c in store.iter_containers() if c.holder_id is None}
    assert cash_rows == {
        ("pop_main", POP_CASH), ("pop_qr", POP_CASH), (BANK[1], VAULT), (ISSUER[1], CUSTOMER_CASH),
        (RAIL[1], RAIL_VAULT), ("prod_scheme_access", "scheme_settlement_container"),
        ("prod_processor_services", "processor_settlement_container"), ("MAL", "mal_sink_container")}


# ================================================================ criterion 10

@pytest.mark.asyncio
async def test_default_world_runs_with_the_bank_renamed_and_no_engine_code_names_it(tmp_path):
    text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    assert "vendor_proto_bank" in text and "prod_proto_bank_deposits" in text
    renamed = (text.replace("vendor_proto_bank", "vendor_some_other_bank")
               .replace("prod_proto_bank_deposits", "prod_giro_accounts")
               .replace("custodian_cash_container", "strongroom")
               .replace("deposit_container", "passbooks"))
    data = yamlio.load(renamed)
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 5)
    loads = _outcomes(events, "Load")
    assert loads and all(o["vendor_id"] == "vendor_some_other_bank" and o["status"] == "success" for o in loads)
    assert _events(events, "operator_message_event") == []
    store = _store(eng)
    assert store.balance("prod_giro_accounts", "strongroom") == pytest.approx(
        sum(store.holder_balances("prod_giro_accounts", "passbooks").values()), abs=0.01)

    import client
    import engine
    for package in (engine, client):
        for source in Path(package.__file__).parent.rglob("*.py"):
            code = source.read_text(encoding="utf-8")
            for name in ("proto_bank", "custodian_cash_container", "deposit_container",
                         "settlement_deposit", "fee_deposit"):
                assert name not in code, (source.name, name)


# ================================================================ criterion 11

@pytest.mark.asyncio
async def test_snapshot_and_tui_show_cash_bank_claim_own_funds_and_the_custody_rows(tmp_path):
    from textual.widgets import Select, Static
    from client.tui import MogulApp

    data = _one_pop()
    _bank_pop(data, opening=10.0, income=3.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    await _run_ticks(eng)
    snap = eng.build_snapshot()
    pop = snap["pops"]["pop_main"]
    assert _amount(pop["own_funds"]) == pytest.approx(_amount(pop["cash_in_hand"]) + _amount(pop["bank_claim"]))
    assert _amount(pop["cash_in_hand"]) == 26000.0 and _amount(pop["bank_claim"]) > 0
    by_ref = {(c["product_id"], c["container_ref"], c["holder_id"], c["claim_ref"]): c
              for c in snap["containers"]}
    for key in [("pop_main", POP_CASH, None, None), (BANK[1], VAULT, None, None),
                (ISSUER[1], CUSTOMER_CASH, None, None),
                (BANK[1], DEPOSITS, "pop_main", "own_funds"),
                (BANK[1], DEPOSITS, ISSUER[1], "settlement"), (BANK[1], DEPOSITS, ISSUER[1], "fees")]:
        assert key in by_ref, key
    assert by_ref[(BANK[1], DEPOSITS, "pop_main", "own_funds")]["pop_id"] == "pop_main"
    assert by_ref[(BANK[1], DEPOSITS, ISSUER[1], "fees")]["pop_id"] is None

    app = MogulApp(base_url="http://127.0.0.1:0")
    async with app.run_test(size=(160, 50)) as pilot:
        await pilot.pause()
        app._apply_snapshot(snap)
        await pilot.pause()
        pops = str(app.query_one("#pop-info", Static).render())
        assert "cash_in_hand=26,000.00 USD" in pops
        assert f"bank_claim@{BANK[1]}=" in pops and "own_funds=" in pops
        app.query_one("#accounts-scope-select", Select).value = "__all__"
        await pilot.pause()
        accounts = str(app.query_one("#accounts-tree", Static).render())
        assert f"ref={VAULT}" in accounts and f"ref={CUSTOMER_CASH}" in accounts
        assert accounts.count(f"ref={DEPOSITS}") == 3, "one deposit row per holder and claim"
        assert "pop=pop_main claim=own_funds" in accounts
        assert f"holder={ISSUER[1]} claim=settlement" in accounts
        assert f"holder={ISSUER[1]} claim=fees" in accounts


# ================================================================ criterion 12

def test_shipped_configs_and_the_fixture_load():
    for path in (DEFAULT_CONFIG, FIXTURE, ROOT / "configs" / "prototype_v0.yaml",
                 ROOT / "configs" / "prototype_v2_foundations_example.yaml"):
        cfg, _ = load_config(path)
        assert cfg.world.pops
        text = path.read_text(encoding="utf-8")
        assert "pop_own_funds" not in text


def _case_class_unknown(d):
    _product(d, *BANK)["product_class"] = "BankProduct"


def _case_pop_custodian_missing(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["custodian_product"]["product_id"] = "no_such_product"


def _case_pop_custodian_not_a_custodian(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["custodian_product"] = {"vendor_id": RAIL[0], "product_id": RAIL[1]}


def _case_correspondent_not_a_custodian(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["correspondent_product"] = {
        "product_id": RAIL[1]}


def _case_cash_share_missing(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    del _pop(d)["own_funds"]["cash_share"]


def _case_cash_share_out_of_range(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["cash_share"] = 1.2


def _case_cash_share_without_custodian(d):
    _pop(d)["own_funds"]["cash_share"] = 0.5


def _case_correspondent_unbound(d):
    # Only the binding goes: the claims the issuer declares at it stay.
    del _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["correspondent_product"]


def _case_correspondent_missing_product(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["correspondent_product"] = {
        "product_id": "no_such_product"}


def _second_role_for_the_same_bank(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["second_bank"] = {
        "product_id": BANK[1]}


def _case_duplicate_claim_ref_through_two_roles(d):
    """One holder, one custodian, one claim_ref, declared under two roles."""
    _second_role_for_the_same_bank(d)
    _product(d, *ISSUER)["claims"].append({"claim_ref": "fees", "custodian_role": "second_bank"})


def _case_claim_role_of_claims_not_a_custodian(d):
    """The role is bound, to a product of another class."""
    _extra_claim(d, "funding_rail_product")


def _extra_claim(d, custodian_role: str) -> None:
    """One more claim of the issuer, at `custodian_role`. The claims its
    settlement and fee claim refs name stay as they are."""
    _product(d, *ISSUER)["claims"].append({"claim_ref": "reserves", "custodian_role": custodian_role})


def _case_claim_role_of_claims_unbound(d):
    _extra_claim(d, "no_such_role")


def _case_claim_role_of_claims_bound_to_a_missing_product(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["reserve_bank"] = {
        "product_id": "no_such_product"}
    _extra_claim(d, "reserve_bank")


def _case_claim_role_of_claims_bound_to_an_agent_only(d):
    """An agent is not a product: the role names no CustodianProduct."""
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["reserve_bank"] = {
        "agent_id": BANK[0]}
    _extra_claim(d, "reserve_bank")


def _case_claim_role_of_claims_bound_to_the_bank_of_another_vendor_id(d):
    """`{agent_id, product_id}` names one product; no such pair exists."""
    _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["reserve_bank"] = {
        "agent_id": RAIL[0], "product_id": BANK[1]}
    _extra_claim(d, "reserve_bank")


def _case_ledger_map_claim_not_declared(d):
    _profile(d, "prepaid_card_pipeline")["ledger_value_container_map"][0]["claim_ref"] = "reserves"


def _case_duplicate_opening_row(d):
    rows = _product(d, *BANK)["deposit_opening_balances"]
    rows.append(dict(rows[0]))


def _case_cash_share_negative(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["cash_share"] = -0.1


def _case_both_ends_on_a_transfer_side(d):
    _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]["source_container_ref"] = CUSTOMER_CASH


def _case_neither_source_on_a_payment_policy(d):
    del _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]["source_claim"]


def _rail_fee(d) -> dict:
    return _profile(d, "funding_rail_pipeline")["fee_sequences"][0]["fees"][0]


def _case_load_payer_as_a_fee_payer(d):
    _rail_fee(d)["payer_role"] = "load_payer"


def _case_load_payer_as_a_creditor(d):
    _demand_cfg(d, "prepaid_card_pipeline", "sd_load_rail_to_issuer")["creditor_role"] = "load_payer"


def _case_load_payer_as_the_debtor_of_another_demand(d):
    _demand_cfg(d, "prepaid_card_pipeline", "sd_withdraw_issuer_to_rail")["debtor_role"] = "load_payer"


def _case_load_payer_as_a_role_the_product_binds(d):
    """Binding the name in `entity_roles` does not make it a role."""
    _rail_fee(d)["payer_role"] = "load_payer"
    _product(d, *RAIL)["pipeline_role_bindings"]["entity_roles"]["load_payer"] = {"agent_id": ISSUER[0]}


def _case_load_payer_as_a_destination(d):
    _profile(d, "bank_pipeline")["transaction_intents"][0]["destinations"][0]["destination_role"] = "load_payer"


def _case_load_payer_as_the_custodian_of_a_claim_end(d):
    _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]["source_claim"][
        "custodian_role"] = "load_payer"


def _case_load_payer_in_a_path(d):
    _profile(d, "funding_rail_pipeline")["ledger_construction"][0][
        "path_pattern"] = "[Receivables][{self_product}][From-{load_payer}]"


def _case_ctx_holder_as_a_role(d):
    _rail_fee(d)["payer_role"] = "ctx.holder"


def _case_ctx_holder_as_the_custodian_of_a_claim_end(d):
    _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]["source_claim"][
        "custodian_role"] = "ctx.holder"


def _case_custodian_without_a_cash_container(d):
    """Only the deposit container is left: nothing the bank could pay from."""
    prof = _profile(d, "bank_pipeline")
    prof["value_container_construction"] = [c for c in prof["value_container_construction"]
                                            if c["container_ref"] != VAULT]
    prof["settlement_payment_policies"] = []
    _product(d, *BANK)["pipeline_role_bindings"]["value_container_balances"] = []


def _case_custodian_pays_from_its_deposit_container(d):
    for policy in _profile(d, "bank_pipeline")["settlement_payment_policies"]:
        policy["source_container_ref"] = DEPOSITS


def _pop_row(d, pop_id: str = "pop_main") -> dict:
    """The Pop's opening claim row on the bank."""
    return next(r for r in _product(d, *BANK)["deposit_opening_balances"] if r["holder_id"] == pop_id)


def _case_pop_opening_row_missing(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _product(d, *BANK)["deposit_opening_balances"].remove(_pop_row(d))
    _sync_vault(d)


def _case_pop_opening_row_amount_wrong(d):
    _bank_pop(d, 10.0, 0.0, 0.2)   # the claim opens at 0.8 x 10 x 10,000 = 80,000
    _pop_row(d)["opening_amount"] = 79999.99


def _case_pop_opening_row_in_another_currency(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop_row(d)["currency"] = "EUR"


def _case_pop_opening_row_without_a_currency(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    del _pop_row(d)["currency"]


def _issuer_row(d) -> dict:
    return next(r for r in _product(d, *BANK)["deposit_opening_balances"]
                if r["holder_id"] == ISSUER[1])


def _case_issuer_opening_row_without_a_currency(d):
    del _issuer_row(d)["currency"]


def _case_issuer_opening_row_with_a_null_currency(d):
    _issuer_row(d)["currency"] = None


def _case_issuer_opening_row_in_another_currency(d):
    _issuer_row(d)["currency"] = "EUR"


def _case_issuer_opening_row_in_lower_case(d):
    """`usd` is not `USD`: the currency differs from `money.default_currency`."""
    _issuer_row(d)["currency"] = "usd"


def _case_issuer_opening_row_currency_not_a_code(d):
    _issuer_row(d)["currency"] = "US dollars"


def _case_issuer_opening_row_currency_not_a_string(d):
    _issuer_row(d)["currency"] = 840


def _case_issuer_opening_row_currency_a_money_object(d):
    _issuer_row(d)["currency"] = {"currency": "USD"}


def _case_zero_opening_row_without_a_currency(d):
    """A row that opens at zero is a row: it carries its currency."""
    row = _issuer_row(d)
    row["opening_amount"] = 0.0
    del row["currency"]
    _sync_vault(d)


def _case_rail_demand_not_triggered_by_load_funding(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _demand_cfg(d, "funding_rail_pipeline", "sd_load_pop_to_rail")["trigger_ids"] = ["Load"]


def _case_rail_fee_not_triggered_by_load_funding(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    assert _rail_fee(d)["fee_id"] == "fee_funding_rail_load"
    _rail_fee(d)["trigger_ids"] = ["Load"]


def _case_opening_rows_nested_in_the_bindings(d):
    """The rows are authored on the custodian product, beside the bindings."""
    bank = _product(d, *BANK)
    bank["pipeline_role_bindings"]["deposit_opening_balances"] = bank.pop("deposit_opening_balances")


def _case_opening_rows_nested_in_the_bindings_as_well(d):
    """Authoring them in both places does not make the nested ones right."""
    bank = _product(d, *BANK)
    bank["pipeline_role_bindings"]["deposit_opening_balances"] = copy.deepcopy(
        bank["deposit_opening_balances"])


def _case_empty_opening_rows_nested_in_the_bindings(d):
    _product(d, *BANK)["pipeline_role_bindings"]["deposit_opening_balances"] = []


def _case_opening_rows_nested_in_the_bindings_of_a_non_custodian(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["deposit_opening_balances"] = [
        {"holder_id": ISSUER[1], "claim_ref": "settlement", "opening_amount": 0.0, "currency": "USD"}]


def _case_custodian_cash_short(d):
    _product(d, *BANK)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 10014999.99


def _case_claim_and_container_on_one_side(d):
    _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]["source_container_ref"] = CUSTOMER_CASH


def _case_neither_claim_nor_container(d):
    del _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]["source_claim"]


def _case_claim_role_not_a_custodian(d):
    _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]["source_claim"][
        "custodian_role"] = "funding_rail_product"


def _case_claim_ref_not_declared(d):
    _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]["source_claim"]["claim_ref"] = "reserves"


def _case_duplicate_claim_ref(d):
    _product(d, *ISSUER)["claims"].append({"claim_ref": "fees", "custodian_role": "correspondent_product"})


def _case_settlement_claim_ref_not_in_claims(d):
    _product(d, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "reserves"}


def _case_fee_claim_ref_not_in_claims(d):
    _product(d, *ISSUER)["fee_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "reserves"}


def _case_settlement_claim_ref_under_another_role_than_claims(d):
    """The claim is declared at `correspondent_product`; another role bound
    to the same bank is another entry, and `claims[]` has none for it."""
    _second_role_for_the_same_bank(d)
    _product(d, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "second_bank", "claim_ref": "settlement"}


def _case_fee_claim_ref_with_no_claims_declared(d):
    """A product that declares no claims names none."""
    _product(d, *RAIL)["fee_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": "fees"}


# Decision 76: the bare-string form is retired, and nothing but an object
# `{custodian_role, claim_ref}` of two strings names a claim.

def _case_settlement_claim_ref_bare_string(d):
    assert any(c["claim_ref"] == "settlement" for c in _product(d, *ISSUER)["claims"])
    _product(d, *ISSUER)["settlement_claim_ref"] = "settlement"


def _case_fee_claim_ref_bare_string(d):
    assert any(c["claim_ref"] == "fees" for c in _product(d, *ISSUER)["claims"])
    _product(d, *ISSUER)["fee_claim_ref"] = "fees"


def _case_settlement_claim_ref_a_list(d):
    _product(d, *ISSUER)["settlement_claim_ref"] = ["correspondent_product", "settlement"]


def _case_fee_claim_ref_a_number(d):
    _product(d, *ISSUER)["fee_claim_ref"] = 7


def _case_settlement_claim_ref_without_custodian_role(d):
    _product(d, *ISSUER)["settlement_claim_ref"] = {"claim_ref": "settlement"}


def _case_fee_claim_ref_without_claim_ref(d):
    _product(d, *ISSUER)["fee_claim_ref"] = {"custodian_role": "correspondent_product"}


def _case_settlement_claim_ref_with_a_claim_ref_that_is_not_a_string(d):
    _product(d, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "correspondent_product", "claim_ref": ["settlement"]}


def _case_fee_claim_ref_an_empty_object(d):
    _product(d, *ISSUER)["fee_claim_ref"] = {}


def _case_pop_claim_ref_empty(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["claim_ref"] = ""


def _case_opening_row_for_undeclared_claim(d):
    _product(d, *BANK)["deposit_opening_balances"].append(
        {"holder_id": ISSUER[1], "claim_ref": "reserves", "opening_amount": 0.0, "currency": "USD"})


def _case_opening_row_for_unknown_holder(d):
    _product(d, *BANK)["deposit_opening_balances"].append(
        {"holder_id": "pop_main", "claim_ref": "own_funds", "opening_amount": 0.0, "currency": "USD"})


def _case_opening_rows_on_a_non_custodian(d):
    _product(d, *RAIL)["deposit_opening_balances"] = [
        {"holder_id": ISSUER[1], "claim_ref": "settlement", "opening_amount": 0.0, "currency": "USD"}]


def _case_opening_rows_on_an_issuer_instrument(d):
    """The holder of a claim does not author its opening row."""
    _product(d, *ISSUER)["deposit_opening_balances"] = [
        {"holder_id": ISSUER[1], "claim_ref": "fees", "opening_amount": 15000.0, "currency": "USD"}]


def _case_opening_rows_on_a_channel(d):
    _product(d, *QR_CHANNEL)["deposit_opening_balances"] = [
        {"holder_id": "pop_main", "claim_ref": "own_funds", "opening_amount": 1.0, "currency": "USD"}]


def _case_debtor_ctx_pop_with_a_banked_pop(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _demand_cfg(d, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "ctx.pop"


def _case_debtor_load_payer_with_no_banked_pop(d):
    _demand_cfg(d, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "load_payer"


def _case_load_not_forwarded(d):
    _profile(d, "bank_pipeline")["transaction_intents"] = []


def _case_load_forwarded_under_another_id(d):
    _profile(d, "bank_pipeline")["transaction_intents"][0]["destinations"][0]["outgoing_intent_id"] = "Load-Out"
    _profile(d, "funding_rail_pipeline")["transaction_intents"].append(
        {"intent_id": "Load-Out", "destinations": []})


def _case_customer_funds_cash_missing(d):
    prof = _profile(d, "prepaid_card_pipeline")
    prof["value_container_construction"] = [c for c in prof["value_container_construction"]
                                            if c["container_ref"] != CUSTOMER_CASH]
    _product(d, *ISSUER)["pipeline_role_bindings"]["value_container_balances"] = []
    for pop in d["world"]["pops"]:
        pop["product_links"][0]["opening_balance"] = 0.0


def _case_no_deposit_container(d):
    prof = _profile(d, "bank_pipeline")
    prof["value_container_construction"] = [c for c in prof["value_container_construction"]
                                            if c["container_ref"] != DEPOSITS]


def _case_two_deposit_containers(d):
    _profile(d, "bank_pipeline")["value_container_construction"].append(
        {"container_ref": "more_accounts", "path_pattern": "[Container][{self_product}][More][{ctx.holder}]"})


def _case_ctx_pop_in_a_container_path(d):
    _profile(d, "bank_pipeline")["value_container_construction"][1][
        "path_pattern"] = "[Container][{self_product}][Deposit][{ctx.pop}]"


# Spec 50 §Money storage, validation order: `E_CORRESPONDENT_UNBOUND` is
# reported even when `E_CLAIM_REF_INVALID` also holds. Each case below adds
# the unbound correspondent to a case that alone returns `E_CLAIM_REF_INVALID`.

def _case_correspondent_unbound_and_settlement_claim_ref_not_in_claims(d):
    _case_correspondent_unbound(d)
    _case_settlement_claim_ref_not_in_claims(d)


def _case_correspondent_unbound_and_fee_claim_ref_not_in_claims(d):
    _case_correspondent_unbound(d)
    _case_fee_claim_ref_not_in_claims(d)


def _case_correspondent_unbound_and_duplicate_claim_ref(d):
    _case_correspondent_unbound(d)
    _case_duplicate_claim_ref(d)


def _case_correspondent_unbound_and_pop_claim_ref_empty(d):
    _case_correspondent_unbound(d)
    _case_pop_claim_ref_empty(d)


def _case_correspondent_unbound_and_pop_claim_ref_null(d):
    _case_correspondent_unbound(d)
    _case_pop_claim_ref_null(d)


def _case_correspondent_unbound_and_duplicate_opening_row(d):
    _case_correspondent_unbound(d)
    _case_duplicate_opening_row(d)


def _case_correspondent_unbound_and_opening_rows_on_a_non_custodian(d):
    _case_correspondent_unbound(d)
    _case_opening_rows_on_a_non_custodian(d)


def _case_correspondent_unbound_and_claim_ref_of_claims_empty(d):
    _case_correspondent_unbound(d)
    _case_claim_ref_of_claims_empty(d)


def _case_claim_ref_of_claims_empty(d):
    _product(d, *ISSUER)["claims"].append({"claim_ref": " ", "custodian_role": "correspondent_product"})


def _case_correspondent_unbound_and_settlement_claim_ref_bare_string(d):
    _case_correspondent_unbound(d)
    _case_settlement_claim_ref_bare_string(d)


def _case_correspondent_unbound_and_fee_claim_ref_a_number(d):
    _case_correspondent_unbound(d)
    _case_fee_claim_ref_a_number(d)


def _case_claims_at_an_unbound_correspondent_role_of_a_product_without_balances(d):
    """`E_CORRESPONDENT_UNBOUND` is about an instrument that holds balances.
    Any other product whose claim names a role it does not bind has a claim
    with no custodian."""
    _product(d, *RAIL)["claims"] = [{"claim_ref": "ops", "custodian_role": "correspondent_product"}]


def _case_pop_claim_ref_null(d):
    """`claim_ref:` with nothing after it is an empty claim ref."""
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop(d)["own_funds"]["claim_ref"] = None


def _cash_only_banked_pop_with_a_row(d, opening_amount: float) -> None:
    _bank_pop(d, 10.0, 0.0, 1.0)
    rows = _product(d, *BANK)["deposit_opening_balances"]
    assert all(r["holder_id"] != "pop_main" for r in rows)
    rows.append({"holder_id": "pop_main", "claim_ref": "own_funds", "currency": "USD",
                 "opening_amount": opening_amount})
    _sync_vault(d)


def _case_cash_only_banked_pop_with_an_opening_row(d):
    """Decision 80: `cash_share` 1 opens with no claim, so a row for the
    Pop's `(pop_id, claim_ref)` is wrong, also when it opens at zero."""
    _cash_only_banked_pop_with_a_row(d, 0.0)


def _case_cash_only_banked_pop_with_a_funded_opening_row(d):
    _cash_only_banked_pop_with_a_row(d, 500.0)


def _case_cash_only_banked_pop_with_an_opening_row_under_its_own_claim_ref(d):
    _bank_pop(d, 10.0, 0.0, 1.0, claim_ref="savings")
    _product(d, *BANK)["deposit_opening_balances"].append(
        {"holder_id": "pop_main", "claim_ref": "savings", "currency": "USD", "opening_amount": 0.0})


def _case_cash_only_banked_pop_with_a_row_for_a_claim_it_does_not_hold(d):
    """A row under another `claim_ref` is not the Pop's row: it names a claim
    no holder declares."""
    _bank_pop(d, 10.0, 0.0, 1.0)
    _product(d, *BANK)["deposit_opening_balances"].append(
        {"holder_id": "pop_main", "claim_ref": "savings", "currency": "USD", "opening_amount": 0.0})


# E_HOLDER_CONTAINER_INVALID: a `{ctx.holder}` container is the deposit
# container of a custodian or the balance container of an instrument.

def _holder_container(d, profile_id: str, ref: str = "per_holder") -> None:
    role = "product_role" if profile_id == "prepaid_card_pipeline" else "self_product"
    _profile(d, profile_id).setdefault("value_container_construction", []).append(
        {"container_ref": ref, "path_pattern": f"[Container][{{{role}}}][Held][{{ctx.holder}}]"})


def _case_holder_container_on_the_rail(d):
    _holder_container(d, "funding_rail_pipeline")


def _case_holder_container_on_the_scheme(d):
    _holder_container(d, "scheme_access_pipeline")


def _case_holder_container_on_a_channel(d):
    _holder_container(d, "card_acceptance_pipeline")


def _case_second_holder_container_on_the_instrument(d):
    """The instrument's balance container is one container; a second
    `{ctx.holder}` container beside it is neither that nor a deposit."""
    _holder_container(d, "prepaid_card_pipeline")


def _case_rail_settlement_container_made_holder_scoped_and_unused(d):
    """An existing container turned context-scoped, with nothing left that
    would name it as a payment source or an opening balance."""
    prof = _profile(d, "funding_rail_pipeline")
    prof["settlement_payment_policies"] = []
    _product(d, *RAIL)["pipeline_role_bindings"].pop("value_container_balances", None)
    container = next(c for c in prof["value_container_construction"]
                     if c["container_ref"] == RAIL_VAULT)
    container["path_pattern"] = "[Container][{self_product}][Settlement][{ctx.holder}]"


def _case_pop_opening_row_amount_nan(d):
    _bank_pop(d, 10.0, 0.0, 0.2)
    _pop_row(d)["opening_amount"] = float("nan")


def _case_issuer_opening_row_amount_nan(d):
    row = next(r for r in _product(d, *BANK)["deposit_opening_balances"]
               if r["holder_id"] == ISSUER[1])
    row["opening_amount"] = float("nan")


ERROR_CASES = [
    ("E_INVALID_PRODUCT_CLASS", _case_class_unknown),
    ("E_CUSTODIAN_INVALID", _case_pop_custodian_missing),
    ("E_CUSTODIAN_INVALID", _case_pop_custodian_not_a_custodian),
    ("E_CUSTODIAN_INVALID", _case_correspondent_not_a_custodian),
    ("E_CASH_SHARE_INVALID", _case_cash_share_missing),
    ("E_CASH_SHARE_INVALID", _case_cash_share_out_of_range),
    ("E_CASH_SHARE_INVALID", _case_cash_share_without_custodian),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound),
    ("E_CUSTODIAN_INVALID", _case_correspondent_missing_product),
    ("E_CLAIM_REF_INVALID", _case_duplicate_claim_ref_through_two_roles),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claim_role_of_claims_not_a_custodian),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claim_role_of_claims_unbound),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claim_role_of_claims_bound_to_a_missing_product),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claim_role_of_claims_bound_to_an_agent_only),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claim_role_of_claims_bound_to_the_bank_of_another_vendor_id),
    ("E_CLAIM_SOURCE_INVALID", _case_ledger_map_claim_not_declared),
    ("E_CLAIM_REF_INVALID", _case_duplicate_opening_row),
    ("E_CASH_SHARE_INVALID", _case_cash_share_negative),
    ("E_CLAIM_SOURCE_INVALID", _case_both_ends_on_a_transfer_side),
    ("E_CLAIM_SOURCE_INVALID", _case_neither_source_on_a_payment_policy),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_a_fee_payer),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_a_creditor),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_the_debtor_of_another_demand),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_a_role_the_product_binds),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_a_destination),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_as_the_custodian_of_a_claim_end),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_load_payer_in_a_path),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_ctx_holder_as_a_role),
    ("E_PIPELINE_CONTEXT_REF_INVALID", _case_ctx_holder_as_the_custodian_of_a_claim_end),
    ("E_CUSTODIAN_CASH_MISSING", _case_custodian_without_a_cash_container),
    ("E_CUSTODIAN_CASH_MISSING", _case_custodian_pays_from_its_deposit_container),
    ("E_POP_CLAIM_OPENING_INVALID", _case_pop_opening_row_missing),
    ("E_POP_CLAIM_OPENING_INVALID", _case_pop_opening_row_amount_wrong),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_pop_opening_row_in_another_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_pop_opening_row_without_a_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_without_a_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_with_a_null_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_in_another_currency),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_in_lower_case),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_currency_not_a_code),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_currency_not_a_string),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_issuer_opening_row_currency_a_money_object),
    ("E_CLAIM_OPENING_CURRENCY_INVALID", _case_zero_opening_row_without_a_currency),
    ("E_LOAD_FUNDING_UNTRIGGERED", _case_rail_demand_not_triggered_by_load_funding),
    ("E_LOAD_FUNDING_UNTRIGGERED", _case_rail_fee_not_triggered_by_load_funding),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_nested_in_the_bindings),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_nested_in_the_bindings_as_well),
    ("E_DEPOSIT_OPENING_INVALID", _case_empty_opening_rows_nested_in_the_bindings),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_nested_in_the_bindings_of_a_non_custodian),
    ("E_CUSTODIAN_CASH_SHORT", _case_custodian_cash_short),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_and_container_on_one_side),
    ("E_CLAIM_SOURCE_INVALID", _case_neither_claim_nor_container),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_role_not_a_custodian),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_ref_not_declared),
    ("E_CLAIM_REF_INVALID", _case_duplicate_claim_ref),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_not_in_claims),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_not_in_claims),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_under_another_role_than_claims),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_with_no_claims_declared),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_bare_string),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_bare_string),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_a_list),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_a_number),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_without_custodian_role),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_without_claim_ref),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_with_a_claim_ref_that_is_not_a_string),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_an_empty_object),
    ("E_CLAIM_REF_INVALID", _case_pop_claim_ref_empty),
    ("E_CLAIM_REF_INVALID", _case_opening_row_for_undeclared_claim),
    ("E_CLAIM_REF_INVALID", _case_opening_row_for_unknown_holder),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_on_a_non_custodian),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_on_an_issuer_instrument),
    ("E_DEPOSIT_OPENING_INVALID", _case_opening_rows_on_a_channel),
    ("E_POP_SETTLEMENT_INVALID", _case_debtor_ctx_pop_with_a_banked_pop),
    ("E_POP_SETTLEMENT_INVALID", _case_debtor_load_payer_with_no_banked_pop),
    ("E_LOAD_FUNDING_UNFORWARDED", _case_load_not_forwarded),
    ("E_LOAD_FUNDING_UNFORWARDED", _case_load_forwarded_under_another_id),
    ("E_CUSTOMER_FUNDS_CASH_MISSING", _case_customer_funds_cash_missing),
    ("E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", _case_no_deposit_container),
    ("E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", _case_two_deposit_containers),
    ("E_BALANCE_CONTAINER_INVALID", _case_ctx_pop_in_a_container_path),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_settlement_claim_ref_not_in_claims),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_fee_claim_ref_not_in_claims),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_duplicate_claim_ref),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_pop_claim_ref_empty),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_pop_claim_ref_null),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_duplicate_opening_row),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_opening_rows_on_a_non_custodian),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_claim_ref_of_claims_empty),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_settlement_claim_ref_bare_string),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound_and_fee_claim_ref_a_number),
    ("E_CLAIM_CUSTODIAN_INVALID", _case_claims_at_an_unbound_correspondent_role_of_a_product_without_balances),
    ("E_CLAIM_REF_INVALID", _case_claim_ref_of_claims_empty),
    ("E_CLAIM_REF_INVALID", _case_pop_claim_ref_null),
    ("E_POP_CLAIM_OPENING_INVALID", _case_cash_only_banked_pop_with_an_opening_row),
    ("E_POP_CLAIM_OPENING_INVALID", _case_cash_only_banked_pop_with_a_funded_opening_row),
    ("E_POP_CLAIM_OPENING_INVALID", _case_cash_only_banked_pop_with_an_opening_row_under_its_own_claim_ref),
    ("E_CLAIM_REF_INVALID", _case_cash_only_banked_pop_with_a_row_for_a_claim_it_does_not_hold),
    ("E_HOLDER_CONTAINER_INVALID", _case_holder_container_on_the_rail),
    ("E_HOLDER_CONTAINER_INVALID", _case_holder_container_on_the_scheme),
    ("E_HOLDER_CONTAINER_INVALID", _case_holder_container_on_a_channel),
    ("E_HOLDER_CONTAINER_INVALID", _case_second_holder_container_on_the_instrument),
    ("E_HOLDER_CONTAINER_INVALID", _case_rail_settlement_container_made_holder_scoped_and_unused),
    ("E_POP_CLAIM_OPENING_INVALID", _case_pop_opening_row_amount_nan),
    ("E_CUSTODIAN_CASH_SHORT", _case_issuer_opening_row_amount_nan),
]


@pytest.mark.parametrize("code,mutate", ERROR_CASES, ids=[f"{c}:{m.__name__}" for c, m in ERROR_CASES])
def test_adr_0008_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    data = _fixture_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == code, exc.value.message


def test_ctx_holder_is_a_placeholder_of_any_path_pattern(tmp_path):
    """Spec 40 §Context role references: `{ctx.holder}` is allowed in a
    ledger path as in a container path; the static walk expands it."""
    data = _fixture_data()
    _profile(data, "funding_rail_pipeline")["ledger_construction"][0][
        "path_pattern"] = "[Receivables][{self_product}][From-{ctx.holder}]"
    load_config(_write(tmp_path, data, "unbanked.yaml"))
    _bank_pop(data, 10.0, 0.0, 0.2)
    load_config(_write(tmp_path, data, "banked.yaml"))


def test_a_banked_pop_that_keeps_everything_as_cash_has_no_opening_row(tmp_path):
    """Criterion 22, decision 80: with `cash_share` 1 the Pop opens with no
    claim. The world loads without a row for it and is rejected with one."""
    data = _fixture_data()
    _bank_pop(data, 10.0, 0.0, 1.0)
    cfg, _ = load_config(_write(tmp_path, data, "no_row.yaml"))
    bank = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == BANK[1])
    assert all(r.holder_id != "pop_main" for r in bank.deposit_opening_balances)
    eng = _engine_for(_write(tmp_path, data, "no_row.yaml"))
    assert _claim(eng, "pop_main", "own_funds") == 0.0
    assert _store(eng).balance("pop_main", POP_CASH) == 100000.0

    _product(data, *BANK)["deposit_opening_balances"].append(
        {"holder_id": "pop_main", "claim_ref": "own_funds", "currency": "USD", "opening_amount": 0.0})
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data, "row.yaml"))
    assert exc.value.code == "E_POP_CLAIM_OPENING_INVALID"
    assert "pop_main" in exc.value.message and "cash_share 1" in exc.value.message
    # The same row is what a `cash_share` below 1 requires.
    _pop(data)["own_funds"]["opening_amount"] = 0.0
    _pop(data)["own_funds"]["cash_share"] = 0.999
    load_config(_write(tmp_path, data, "below_one.yaml"))


def test_a_banked_pop_with_no_opening_amount_still_authors_its_row(tmp_path):
    """`cash_share` below 1 makes the row required, also when it opens at 0."""
    data = _fixture_data()
    _bank_pop(data, 0.0, 3.0, 0.2)
    assert _pop_row(data)["opening_amount"] == 0.0
    load_config(_write(tmp_path, data, "ok.yaml"))
    _product(data, *BANK)["deposit_opening_balances"].remove(_pop_row(data))
    assert _error_code(tmp_path, data) == "E_POP_CLAIM_OPENING_INVALID"


def test_pop_opening_row_is_the_non_cash_share_to_half_an_amount_unit(tmp_path):
    data = _fixture_data()
    _bank_pop(data, 0.0123, 0.0, 0.123)   # 0.877 x 0.0123 x 10,000 = 107.871
    assert _pop_row(data)["opening_amount"] == 107.87
    load_config(_write(tmp_path, data, "rounded.yaml"))
    # `own_funds.opening_amount` may be a money object.
    _pop(data)["own_funds"]["opening_amount"] = {"amount": 0.0123, "currency": "USD"}
    load_config(_write(tmp_path, data, "money_object.yaml"))
    _pop_row(data)["opening_amount"] = 107.88
    _sync_vault(data)
    assert _error_code(tmp_path, data) == "E_POP_CLAIM_OPENING_INVALID"


def test_load_funding_is_not_a_reserved_outgoing_id_and_the_load_walk_starts_at_the_custodian(tmp_path):
    from engine.config.models import RESERVED_INTENT_IDS
    assert "Load-Funding" not in RESERVED_INTENT_IDS
    # A banked Pop's Load walk starts at its custodian: a forward the walk
    # cannot resolve is a load-time error at the bank's profile.
    data = _one_pop()
    _bank_pop(data, 10.0, 0.0, 0.2)
    load_config(_write(tmp_path, data, "ok.yaml"))
    _profile(data, "bank_pipeline")["transaction_intents"][0]["destinations"].append({
        "destination_role": "ctx.instrument.no_such_role", "outgoing_intent_id": "Load-Elsewhere",
        "value_date_policy": "same_day", "amount_basis": "transaction_intent_amount",
        "currency_mode": "inherit", "routing_completion_mode": "synchronous"})
    assert _error_code(tmp_path, data) == "E_PIPELINE_CONTEXT_REF_UNRESOLVED"


@pytest.mark.asyncio
async def test_one_rail_serves_a_banked_pop_and_an_unbanked_pop(tmp_path):
    data = _fixture_data()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    _own_funds(data, 10.0, 0.0, "pop_qr")
    for pop_id in ("pop_main", "pop_qr"):
        _link(data, pop_id).update({"opening_balance": 0.0, "loads_per_month": 30})
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    loads = {o["pop_id"]: o for o in _outcomes(events, "Load", tick=1)}
    assert (loads["pop_main"]["vendor_id"], loads["pop_main"]["product_id"]) == BANK
    assert (loads["pop_qr"]["vendor_id"], loads["pop_qr"]["product_id"]) == RAIL
    assert all(o["status"] == "success" for o in loads.values())
    demands = {d["pop_id"]: d for d in _events(events, "settlement_demand_event", tick=1,
                                              settlement_demand_id="sd_load_pop_to_rail")}
    # `load_payer`: the bank for the banked Load, the Pop for the other.
    assert demands["pop_main"]["debtor_agent_id"] == BANK[0]
    assert demands["pop_qr"]["debtor_agent_id"] == "pop_qr"
    resolutions = _events(events, "settlement_resolution_event", tick=1,
                          settlement_demand_id="sd_load_pop_to_rail")
    assert sorted(r["final_status"] for r in resolutions) == ["paid", "paid"]
    # Both loads bill the rail's fee once each, whichever intent carried them.
    fees = _events(events, "fee_accrual_event", tick=1, fee_id="fee_funding_rail_load")
    assert len(fees) == 2 and all(_amount(f["fee_amount"]) > 0 for f in fees)
    for pop_id in ("pop_main", "pop_qr"):
        assert _row(eng, pop_id) == pytest.approx(
            _amount(loads[pop_id]["successful_total_amount"]), abs=0.01)
    assert _pop_agent(eng, "pop_qr").bank_claim == 0.0
    _bank_is_whole(eng)


def test_engine_requires_no_custodian_container_names(tmp_path):
    """The custodian names its own containers: any two names load, and the
    engine finds the cash container as the source of the custodian's payment
    policies, the deposit container as its one `{ctx.holder}` container."""
    data = _fixture_data()
    text = yamlio.dump(data).replace(f'"{VAULT}"', '"k1"').replace(f"{VAULT}\n", "k1\n")
    data = yamlio.load(text.replace("container_ref: vault", "container_ref: k1")
                       .replace("container_ref: accounts", "container_ref: k2"))
    cfg, _ = load_config(_write(tmp_path, data))
    profile = next(p for p in cfg.pipeline.pipeline_profiles if p.pipeline_profile_id == "bank_pipeline")
    assert {c.container_ref for c in profile.value_container_construction} == {"k1", "k2"}
    assert profile.cash_container_ref() == "k1" and profile.holder_scoped_refs() == ["k2"]
    eng = SimulationEngine(cfg)
    assert eng._pipeline_executor.balance_store.balance(
        BANK[1], "k2", holder_id=ISSUER[1], claim_ref="settlement") == 10000000.0
    import engine.pipeline.executor as executor_module
    import engine.config.loader as loader_module
    for module in (executor_module, loader_module):
        source = inspect.getsource(module)
        assert "settlement_deposit_container" not in source and "fee_deposit_container" not in source


def test_a_rail_no_load_funding_can_reach_needs_no_load_funding_trigger(tmp_path):
    """Spec 50 `E_LOAD_FUNDING_UNTRIGGERED` names a rail that can receive
    `Load-Funding`. A card without a balance container rejects every Load
    (`NO_BALANCE_CONTAINER`) before it reaches a rail, so the rail it binds
    is not such a rail, also when a banked Pop links to the card.

    The issuer and the rail vendor each own two products here, so every
    contract side names its product (ADR-0008 decision 86). The card without
    a balance container is on a profile that declares no `{ctx.holder}`
    container (decision 84)."""
    data = _one_pop()
    _bank_pop(data, 10.0, 0.0, 0.2)
    balance_ref = _product(data, *ISSUER)["balance_container_ref"]
    _cardholder_fee_paid_by_the_instrument(data)
    # A second rail whose load demand and load fee trigger on `Load` only.
    second_rail, second_profile, plain_card = "prod_second_rail", "second_rail_pipeline", ISSUER[1] + "_plain"
    profile = copy.deepcopy(_profile(data, "funding_rail_pipeline"))
    profile["pipeline_profile_id"] = second_profile
    data["pipeline"]["pipeline_profiles"].append(profile)
    _demand_cfg(data, second_profile, "sd_load_pop_to_rail")["trigger_ids"] = ["Load"]
    fee = _profile(data, second_profile)["fee_sequences"][0]["fees"][0]
    assert fee["fee_id"] == "fee_funding_rail_load"
    fee["trigger_ids"] = ["Load"]
    rail = yamlio.load(yamlio.dump(_product(data, *RAIL)).replace(RAIL[1], second_rail))
    rail["pipeline_profile_id"] = second_profile
    _vendor(data, RAIL[0])["products"].append(rail)
    # A second card of the issuer, on that rail, without a balance container,
    # on a copy of the card profile that declares no holder container.
    card_profile, plain_profile = _product(data, *ISSUER)["pipeline_profile_id"], "plain_card_pipeline"
    profile = copy.deepcopy(_profile(data, card_profile))
    profile["pipeline_profile_id"] = plain_profile
    data["pipeline"]["pipeline_profiles"].append(profile)
    _without_holder_container(data, plain_profile, balance_ref)
    card = yamlio.load(yamlio.dump(_product(data, *ISSUER)).replace(ISSUER[1], plain_card))
    del card["balance_container_ref"]
    card["pipeline_profile_id"] = plain_profile
    card["pipeline_role_bindings"]["entity_roles"]["funding_rail_product"] = {"product_id": second_rail}
    card["pipeline_role_bindings"]["value_container_balances"] = []
    _vendor(data, ISSUER[0])["products"].append(card)
    for vendor_id, product_id in (ISSUER, (ISSUER[0], plain_card), RAIL, (RAIL[0], second_rail)):
        _name_own_product(data, vendor_id, product_id)
    _pop(data)["product_links"].append(dict(_link(data), product_id=plain_card, opening_balance=0.0))
    cfg, warnings = load_config(_write(tmp_path, data, "plain_card.yaml"))
    assert any(w.code == "W_INSTRUMENT_NO_BALANCE_CONTAINER" and plain_card in w.message for w in warnings)
    # The same rail behind a card that holds balances can receive it.
    card["pipeline_profile_id"] = card_profile
    card["balance_container_ref"] = balance_ref
    assert _error_code(tmp_path, data) == "E_LOAD_FUNDING_UNTRIGGERED"


# ================================================================ review of the first delivery
#
# Each test below pins a defect found in the review of the first delivery of
# this handoff (release notes, "Money storage, review fixes").

def _cmd(command_type: str, key, counterparty: str | None = None,
         command_id: str = "c1") -> ControlCommand:
    return ControlCommand(command_id=command_id, command_type=command_type,
                          vendor_id=key[0], product_id=key[1], counterparty_id=counterparty)


def _unpaid(events: list[dict]) -> list[tuple]:
    return [(r["settlement_demand_id"], r["final_status"])
            for r in _events(events, "settlement_resolution_event") if r["final_status"] != "paid"]


def _transfer_ids(events: list[dict]) -> list[str]:
    return [t["transfer_id"] for t in _events(events, "value_transfer_event")]


def _assert_resolutions_name_an_emitted_transfer(events: list[dict]) -> None:
    """Spec 52 §Money storage: a paid resolution names the transfers that
    made the payment, one per stock drawn; a failed one names none."""
    ids = _transfer_ids(events)
    payments = [i for i in ids if i.startswith("xfer_pay_")]
    assert len(payments) == len(set(payments)), "payment transfer ids are unique"
    legs_of: dict[str, list[str]] = {}
    for t in _legs(events):
        if t["status"] == "executed" and t["transfer_id"].startswith("xfer_pay_"):
            legs_of.setdefault(t["trigger_id"], []).append(t["transfer_id"])
    for r in _events(events, "settlement_resolution_event"):
        if r["final_status"] == "paid":
            assert r["transfer_ids"] == legs_of[r["invoice_id"]], r["invoice_id"]
        else:
            assert r["transfer_ids"] == []
        assert "transfer_id" not in r, "the singular id is retired (spec 52)"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["sub_cent_load", "sub_cent_absorb", "large_claim", "large_claim_and_cash"])
async def test_claim_and_cash_that_cover_a_payment_pay_it_whatever_the_split(tmp_path, case):
    """Spec 33 §Money storage: the payment fails only when claim plus cash
    cannot cover it. A claim holding a fraction of a cent, or an amount a
    float floor would shorten by a cent, must not fail a covered payment."""
    if case == "sub_cent_load":
        data = _one_pop()
        _bank_pop(data, opening=0.0, income=0.000123, cash_share=0.2)     # 0.984 claim, 0.246 cash a tick
    elif case == "sub_cent_absorb":
        data = _one_pop(loads_per_month=0, daily_active=1.0)
        _pop(data)["daily_transact_amount"] = 1000.0
        _bank_pop(data, opening=0.0, income=0.000123, cash_share=0.2)
    else:
        data = _one_pop(loads_per_month=0, daily_active=1.0)
        _pop(data)["daily_transact_amount"] = 1000.0                      # MAL takes all own funds
        _bank_pop(data, opening=31.660204, income=0.0, cash_share=0.0)    # claim 316,602.04
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    if case == "large_claim":
        assert (pop.bank_claim, pop.cash_in_hand) == (316602.04, 0.0)
    if case == "large_claim_and_cash":
        _store(eng).get("pop_main", POP_CASH).current_balance = 5.0
    events = await _run_ticks(eng, 3)
    assert _unpaid(events) == []
    assert _events(events, "operator_message_event") == []
    assert [r for r in _events(events, "settlement_resolution_event")], "the case pays something"
    assert pop.own_funds == pytest.approx(0.0, abs=0.005) and eng._pipeline_executor.reserved_for_pop("pop_main") == 0.0
    _assert_resolutions_name_an_emitted_transfer(events)
    _bank_is_whole(eng)
    if case == "large_claim_and_cash":
        legs = _payment_legs(events, "sd_mal_absorb", tick=1)
        assert [(t["source_container_ref"], _amount(t["amount"])) for t in legs] == [
            (DEPOSITS, 316602.04), (POP_CASH, 5.0)]


@pytest.mark.asyncio
async def test_a_two_stock_payment_emits_legs_that_add_up_and_the_resolution_names_the_first(tmp_path):
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.90)   # claim 10,000, cash 90,000
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    resolution = _events(events, "settlement_resolution_event", tick=1,
                         settlement_demand_id="sd_load_pop_to_rail")[0]
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    assert len(legs) == 2
    # Spec 52 §Money storage: claim first, then `pop_cash`.
    assert resolution["transfer_ids"] == [t["transfer_id"] for t in legs]
    assert [(t["source_container_ref"], t["source_holder_id"], t["source_claim_ref"]) for t in legs] == [
        (DEPOSITS, "pop_main", "own_funds"), (POP_CASH, None, None)]
    assert legs[1]["transfer_id"] != legs[0]["transfer_id"]
    assert sum(_amount(t["amount"]) for t in legs) == pytest.approx(_amount(resolution["settled_amount"]), abs=1e-9)
    _assert_resolutions_name_an_emitted_transfer(events)


@pytest.mark.asyncio
async def test_transfer_events_name_the_owner_of_each_row_they_move(tmp_path):
    """Spec 52 §value_transfer_event: ownership context for Accounts. Each
    side's `(product_id, agent_id)` is the product of the row and the agent
    that owns that product, also when the row is a holder's claim."""
    data = _fixture_data()
    _bank_pop(data, opening=10.0, income=3.0, cash_share=0.20)
    _own_funds(data, 5.0, 2.0, "pop_qr")
    _link(data, "pop_main").update({"withdraws_per_month": 3, "opening_balance": 50000.0})
    _link(data, "pop_qr").update({"withdraws_per_month": 2, "opening_balance": 5000.0})
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 55000.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    owner = {pid: vid for vid, vendor in eng.model.vendors.items() for pid in vendor.products}
    owner.update({pop_id: pop_id for pop_id in eng.model.pops})
    owner[eng.model.mal.mal_id] = eng.model.mal.mal_id
    rows = {(c["product_id"], c["path"]) for c in eng.build_snapshot()["containers"]}
    transfers = [t for t in _events(events, "value_transfer_event") if t["status"] == "executed"]
    assert any(t["destination_container_ref"] == DEPOSITS for t in transfers)
    assert any(t["source_container_ref"] == DEPOSITS for t in transfers)
    assert any(t["backing_of_transfer_id"] for t in transfers)
    for t in transfers:
        for side in ("source", "destination"):
            product_id, path = t[f"{side}_product_id"], t[f"{side}_container_path"]
            if t["backing_of_transfer_id"] is not None and path is None:
                # A backing-cash movement names only the side whose cash moved.
                assert product_id is None and t[f"{side}_agent_id"] is None
                continue
            assert t[f"{side}_agent_id"] == owner[product_id], (side, t["transfer_id"])
            assert (product_id, path) in rows, (side, t["transfer_id"], path)
    _assert_resolutions_name_an_emitted_transfer(events)


@pytest.mark.asyncio
async def test_starved_two_stock_payment_fails_whole_and_is_paid_when_cash_arrives(tmp_path):
    """All-or-nothing across claim and cash, and the retry rule over a source
    of two stocks: the payable is attempted again once claim plus cash rose."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.90)   # claim 10,000, cash 90,000; load 50,000
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    executor = eng._pipeline_executor
    cash_row = _store(eng).get("pop_main", POP_CASH)
    vault_before = _store(eng).balance(BANK[1], VAULT)
    original = executor.run_post_adjudication

    def starve(tick_id, simulation_date):
        if tick_id == 1:
            cash_row.current_balance = 30000.0          # 10,000 + 30,000 < 50,000
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = starve
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")
    assert [(r["final_status"], _amount(r["residual_amount"])) for r in load] == [("failed", 50000.0)]
    assert (pop.bank_claim, pop.cash_in_hand) == (10000.0, 30000.0), "neither stock falls"
    assert _store(eng).balance(BANK[1], VAULT) == vault_before, "nor does the cash behind the claim"
    assert _row(eng) == 0.0
    messages = _events(events, "operator_message_event", tick=1)
    assert [(m["message_type"], m["severity"]) for m in messages] == [("insufficient_funds", "critical")]
    # Tick 2: still short. Attempted again, failed again, no second message.
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=2, settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["failed"]
    assert _events(events, "operator_message_event", tick=2) == []
    assert (pop.bank_claim, pop.cash_in_hand) == (10000.0, 30000.0)
    # Tick 3: cash arrives, exactly what the unpaid demand reserves, so no
    # new Load is made. Claim first, then cash; the card is credited.
    cash_row.current_balance = 40000.0
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=3, settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["paid"]
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=3)
    assert [(t["source_container_ref"], _amount(t["amount"])) for t in legs] == [
        (DEPOSITS, 10000.0), (POP_CASH, 40000.0)]
    assert (pop.bank_claim, pop.cash_in_hand) == (0.0, 0.0)
    assert _row(eng) == pytest.approx(50000.0, abs=0.01)
    assert [(m["message_type"], m["severity"]) for m in _events(events, "operator_message_event", tick=3)] == [
        ("insufficient_funds", "info")]
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_same_pass_retry_reads_claim_and_cash_of_a_banked_pop(tmp_path):
    """Handoff 88 retry rule (decision 48) for a source of two stocks: a
    payable that failed in the pass is attempted again in a later round of
    the same pass when the cash part rose, although the claim did not."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.90)
    eng = _engine_for(_write(tmp_path, data))
    executor = eng._pipeline_executor
    cash_row = _store(eng).get("pop_main", POP_CASH)
    attempt = executor._attempt_autopay
    rounds = {"n": 0}

    def autopay(tick_id, simulation_date):
        rounds["n"] += 1
        if rounds["n"] == 1:
            cash_row.current_balance = 30000.0          # short in the first round
            paid = attempt(tick_id, simulation_date)
            cash_row.current_balance = 45000.0          # credited before the next round
            return paid | {"another_round"}             # a round that paid something repeats the pass
        return attempt(tick_id, simulation_date)

    executor._attempt_autopay = autopay
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["failed", "paid"]
    assert _row(eng) == pytest.approx(50000.0, abs=0.01)


@pytest.mark.asyncio
async def test_banked_load_is_sized_to_cash_plus_claim_and_the_wallet_counts_both(tmp_path):
    """`F` reads cash plus unreserved claims: a load gap above the cash and
    below cash plus claim is loaded in full."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)   # cash 20,000, claim 80,000
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.unreserved_own_funds() == 100000.0
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    assert amt == 50000.0 > 20000.0, "the gap, not the cash"
    # The wallet of tick 1 is read after the Load pass and before the rail is
    # paid: the card is still empty and `F` is own funds less the reserved
    # load, 50,000, of which only 20,000 is cash.
    snap = eng.build_snapshot()["pops"]["pop_main"]
    assert _amount(snap["wallet_funds_total"]) == 50000.0 and snap["mal_wallet_share"] == 1.0
    assert (_amount(snap["cash_in_hand"]), _amount(snap["bank_claim"])) == (20000.0, 30000.0)


# ---------------------------------------------------------------- the custodian's gate

@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["CloseTransacting", "DisableTx", "non_operational"])
async def test_a_bank_closed_by_command_refuses_the_load_at_the_route_and_no_demand_accrues(tmp_path, how):
    """The real path: the command applies before the step, so the banked
    `Load` is refused at the bank's own gate. No demand, no reservation."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    if how == "non_operational":
        eng.model.vendors[BANK[0]].operational = False
    else:
        ack = await eng.submit_command(_cmd(how, BANK, "pop_main" if how == "DisableTx" else None))
        assert ack.accepted is True
    events = await _run_ticks(eng)
    load = _outcomes(events, "Load", tick=1)[0]
    expected = {"CloseTransacting": "TRANSACT_CLOSED", "DisableTx": "COUNTERPARTY_TX_DISABLED",
                "non_operational": "VENDOR_NOT_OPERATIONAL"}[how]
    assert (load["status"], load["reason_code"]) == ("failure", expected)
    assert (load["vendor_id"], load["product_id"]) == BANK
    assert _events(events, "settlement_demand_event", tick=1) == []
    assert (pop.bank_claim, pop.cash_in_hand) == (80000.0, 20000.0)
    assert eng._pipeline_executor.reserved_for_pop("pop_main") == 0.0


@pytest.mark.asyncio
async def test_a_bank_that_closes_after_the_load_refuses_the_payment_until_it_reopens(tmp_path):
    """The claim covers the demand, so the failure can only be the bank's
    refusal: the resolution fails, the message carries the gate reason, the
    claim does not fall, and the first tick after reopening pays."""
    data = _one_pop()
    _bank_pop(data, opening=5.0, income=0.0, cash_share=0.20)   # claim 40,000 + cash 10,000 = the load
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    executor = eng._pipeline_executor
    bank_product = eng.model.vendors[BANK[0]].products[BANK[1]]
    original = executor.run_post_adjudication

    def shut(tick_id, simulation_date):
        # The engine applies commands before the step; a gate that closes
        # between the step and the settlement pass is set here by hand.
        if tick_id == 1:
            bank_product.accepting_transact = False
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = shut
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["failed"]
    bodies = [m["body"] for m in _events(events, "operator_message_event", tick=1)]
    assert len(bodies) == 1 and "TRANSACT_CLOSED" in bodies[0] and "INSUFFICIENT" not in bodies[0]
    assert (pop.bank_claim, pop.cash_in_hand) == (40000.0, 10000.0), "neither stock falls"
    assert executor.reserved_for_pop("pop_main") == 50000.0 and _row(eng) == 0.0
    await eng.submit_command(_cmd("OpenTransacting", BANK))
    events = await _run_ticks(eng)
    load = _events(events, "settlement_resolution_event", tick=2, settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["paid"]
    assert (pop.bank_claim, pop.cash_in_hand) == (0.0, 0.0) and _row(eng) == pytest.approx(50000.0, abs=0.01)
    _bank_is_whole(eng)


# ---------------------------------------------------------------- the rail's counterparty

@pytest.mark.asyncio
@pytest.mark.parametrize("banked", [False, True])
async def test_rail_gate_closed_for_a_pop_refuses_its_load_banked_or_not(tmp_path, banked):
    """Spec 31 §Non-payment consequences: on a funding-rail product the
    counterparty of a `Load` is the Pop, whether the Pop addressed the rail
    or instructed its bank."""
    data = _fixture_data()
    for pop_id in ("pop_main", "pop_qr"):
        _link(data, pop_id).update({"opening_balance": 0.0, "loads_per_month": 30})
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    _own_funds(data, 10.0, 0.0, "pop_qr")
    if banked:
        _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    else:
        _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    ack = await eng.submit_command(_cmd("DisableTx", RAIL, "pop_main"))
    assert ack.accepted is True
    events = await _run_ticks(eng)
    loads = {o["pop_id"]: o for o in _outcomes(events, "Load", tick=1)}
    assert loads["pop_main"]["status"] == "failure"
    assert loads["pop_main"]["reason_code"].endswith("COUNTERPARTY_TX_DISABLED")
    assert loads["pop_qr"]["status"] == "success", "the other Pop of the same rail goes on"
    assert _events(events, "settlement_demand_event", tick=1, pop_id="pop_main",
                   settlement_demand_id="sd_load_pop_to_rail") == []
    assert _row(eng) == 0.0 and _row(eng, "pop_qr") > 0.0
    # The issuer is the rail's counterparty of a Withdraw leg, not of a Load.
    await eng.submit_command(_cmd("EnableTx", RAIL, "pop_main", "c2"))
    await eng.submit_command(_cmd("DisableTx", RAIL, ISSUER[0], "c3"))
    events = await _run_ticks(eng)
    assert [o["status"] for o in _outcomes(events, "Load", tick=2) if o["pop_id"] == "pop_main"] == ["success"]


# ---------------------------------------------------------------- one vendor, two instruments

def _second_instrument(data: dict, opening_balance: float = 0.0) -> str:
    """A second card under the issuer's vendor, with its own claims at the
    bank and its own link from `pop_main`."""
    second = ISSUER[1] + "_2"
    product = yamlio.load(yamlio.dump(_product(data, *ISSUER)).replace(ISSUER[1], second))
    product["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    _vendor(data, ISSUER[0])["products"].append(product)
    rows = _product(data, *BANK)["deposit_opening_balances"]
    rows += [{"holder_id": second, "claim_ref": "settlement", "opening_amount": 10000000.0, "currency": "USD"},
             {"holder_id": second, "claim_ref": "fees", "opening_amount": 15000.0, "currency": "USD"}]
    _sync_vault(data)
    link = dict(_link(data), product_id=second, opening_balance=opening_balance)
    _pop(data)["product_links"].append(link)
    for product_id in (ISSUER[1], second):
        cash = _product(data, ISSUER[0], product_id)["pipeline_role_bindings"]["value_container_balances"][0]
        cash["opening_amount"] = opening_balance
    return second


@pytest.mark.asyncio
async def test_two_cards_of_one_vendor_are_each_paid_on_and_pay_from_their_own_claim(tmp_path):
    """Each card of a vendor with two cards is a party of its own demands:
    it is paid on, and pays from, its own claim, not the claim of the
    vendor's first product. The vendor owns two products, so each side
    names its product (ADR-0008 decision 86: a side naming that vendor by
    agent only is `E_INVOICE_PARTY_PRODUCT_MISSING`)."""
    data = _one_pop(opening_balance=20000.0)
    second = _second_instrument(data, opening_balance=20000.0)
    assert _error_code(tmp_path, data) == "E_INVOICE_PARTY_PRODUCT_MISSING"
    for card in (ISSUER[1], second):
        _name_own_product(data, ISSUER[0], card)
    _cardholder_fee_paid_by_the_instrument(data)
    _pop(data)["product_links"][0]["load_target_amount"] = 100.0
    _pop(data)["product_links"][1]["load_target_amount"] = 70.0
    _pop(data)["product_links"][0]["withdraws_per_month"] = 15
    _pop(data)["product_links"][1]["withdraws_per_month"] = 6
    _bank_pop(data, opening=20.0, income=0.0, cash_share=0.20)
    eng = _engine_for(_write(tmp_path, data))
    cards = (ISSUER[1], second)
    events = await _run_ticks(eng)
    loads = {o["instrument_product_id"]: _amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", tick=1)}
    withdrawn = {o["product_id"]: _amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", tick=1)}
    assert set(loads) == set(withdrawn) == set(cards)
    assert loads[cards[0]] != loads[cards[1]] and withdrawn[cards[0]] != withdrawn[cards[1]]
    assert all(v > 0 for v in list(loads.values()) + list(withdrawn.values()))
    # The rail pays each load to the settlement claim of the card it loads.
    paid_in = {(t["destination_container_path"].split("][")[-2], _amount(t["amount"]))
               for t in _payment_legs(events, "sd_load_rail_to_issuer", tick=1)}
    assert paid_in == {(card, loads[card]) for card in cards}
    # Each card pays the rail for its own withdrawals from its own claim.
    paid_out = {(t["source_container_path"].split("][")[-2], _amount(t["amount"]))
                for t in _payment_legs(events, "sd_withdraw_issuer_to_rail", tick=1)}
    assert paid_out == {(card, withdrawn[card]) for card in cards}
    assert _unpaid(events) == []
    for card in cards:
        assert _claim(eng, card, "settlement") == pytest.approx(10000000.0, abs=0.01), card
        assert _store(eng).balance(card, CUSTOMER_FUNDS, holder_id="pop_main") == pytest.approx(
            20000.0 + loads[card] - withdrawn[card], abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_settlement_payment_lands_on_the_claim_named_by_settlement_claim_ref(tmp_path):
    """The creditor's `settlement_claim_ref` / `fee_claim_ref` decide where
    a payment to the product lands, whatever claim its own policies pay from."""
    data = _one_pop()
    issuer = _product(data, *ISSUER)
    issuer["claims"] += [{"claim_ref": "inbound", "custodian_role": "correspondent_product"},
                         {"claim_ref": "fee_income", "custodian_role": "correspondent_product"}]
    issuer["settlement_claim_ref"] = {"custodian_role": "correspondent_product", "claim_ref": "inbound"}
    issuer["fee_claim_ref"] = {"custodian_role": "correspondent_product", "claim_ref": "fee_income"}
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    legs = _payment_legs(events, "sd_load_rail_to_issuer", tick=1)
    assert [t["destination_container_path"].endswith(f"[{ISSUER[1]}][inbound]") for t in legs] == [True]
    assert _claim(eng, ISSUER[1], "inbound") == pytest.approx(amt, abs=0.01)
    # The issuer's own rule still draws the load credit from `settlement`.
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(10000000.0 - amt, abs=0.01)
    fee_end = eng._pipeline_executor._resolve_creditor_destination(ISSUER[0], ISSUER[1], "fee", "USD")
    assert (fee_end.parts[0].holder_id, fee_end.parts[0].claim_ref) == (ISSUER[1], "fee_income")
    _bank_is_whole(eng)


# ---------------------------------------------------------------- a bank that runs the rail

@pytest.mark.asyncio
async def test_an_unpaid_banked_load_reserves_own_funds_when_bank_and_rail_share_a_vendor(tmp_path):
    """ADR-0008 decision 49 where the custodian and the rail belong to one
    vendor: the Load still reserves the Pop's funds, so MAL takes the rest
    only and every demand of the tick is paid."""
    data = _one_pop(daily_active=1.0)
    _pop(data)["daily_transact_amount"] = 1000.0     # MAL would take everything
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.2)
    bank_vendor, rail_vendor = _vendor(data, BANK[0]), _vendor(data, RAIL[0])
    rail_vendor["products"].append(bank_vendor["products"][0])
    data["world"]["vendor_agents"].remove(bank_vendor)
    data = yamlio.load(yamlio.dump(data).replace(BANK[0], RAIL[0]))
    # The vendor now owns the rail and the bank, so the rail's demands name
    # the rail product (ADR-0008 decision 86).
    _name_own_product(data, *RAIL)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    assert [_amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", tick=1)] == [50000.0]
    absorbed = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Absorb", tick=1))
    assert absorbed == pytest.approx(50000.0, abs=0.01), "own funds less the Load"
    assert _unpaid(events) == [] and _events(events, "operator_message_event") == []
    assert _row(eng) == pytest.approx(50000.0, abs=0.01)


# ---------------------------------------------------------------- config rules

def _second_bank(data: dict) -> tuple[str, str]:
    """A second custodian at which the issuer holds a claim named like one it
    already holds at its correspondent."""
    second = ("vendor_bank_2", "prod_bank_deposits_2")
    vendor = yamlio.load(yamlio.dump(_vendor(data, BANK[0]))
                         .replace(BANK[1], second[1]).replace(BANK[0], second[0]))
    vendor["products"][0]["deposit_opening_balances"] = [
        {"holder_id": ISSUER[1], "claim_ref": "settlement", "opening_amount": 700.0, "currency": "USD"}]
    vendor["products"][0]["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 700.0
    data["world"]["vendor_agents"].append(vendor)
    issuer = _product(data, *ISSUER)
    issuer["pipeline_role_bindings"]["entity_roles"]["second_bank"] = {"product_id": second[1]}
    issuer["claims"].append({"claim_ref": "settlement", "custodian_role": "second_bank"})
    return second


def test_one_holder_may_use_the_same_claim_ref_at_two_custodians(tmp_path):
    """Spec 40 §Money storage: `claim_ref` is unique for a product at one
    custodian. The same ref at another custodian is another claim."""
    data = _fixture_data()
    second = _second_bank(data)
    # A claim end may name the second custodian's claim of that ref.
    rule = _profile(data, "prepaid_card_pipeline")["asset_transfer_rules"][0]
    rule["source_claim"] = {"custodian_role": "second_bank", "claim_ref": "settlement"}
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    assert store.balance(second[1], DEPOSITS, holder_id=ISSUER[1], claim_ref="settlement") == 700.0
    assert _claim(eng, ISSUER[1], "settlement") == 10000000.0
    # A ref the holder declares at the first custodian only is not a claim at the second.
    rule["source_claim"] = {"custodian_role": "second_bank", "claim_ref": "fees"}
    assert _error_code(tmp_path, data) == "E_CLAIM_SOURCE_INVALID"


def test_a_claim_end_may_name_its_custodian_through_any_role_bound_to_it(tmp_path):
    data = _fixture_data()
    _second_role_for_the_same_bank(data)
    rule = _profile(data, "prepaid_card_pipeline")["asset_transfer_rules"][0]
    rule["source_claim"] = {"custodian_role": "second_bank", "claim_ref": "settlement"}
    load_config(_write(tmp_path, data))


def test_load_payer_stands_only_as_the_debtor_of_sd_load_pop_to_rail(tmp_path):
    """Spec 40 §Context role references: `load_payer` is that demand's
    `debtor_role` and nothing else, whatever `entity_roles` binds."""
    data = _fixture_data()
    _bank_pop(data, 10.0, 0.0, 0.2)
    assert _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] == "load_payer"
    load_config(_write(tmp_path, data, "ok.yaml"))
    _product(data, *RAIL)["pipeline_role_bindings"]["entity_roles"]["load_payer"] = {"agent_id": ISSUER[0]}
    _rail_fee(data)["payer_role"] = "load_payer"
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_CONTEXT_REF_INVALID"
    assert "fees[fee_funding_rail_load].payer_role" in exc.value.message


def test_opening_claim_rows_are_in_the_world_currency(tmp_path):
    """Spec 40 §Money storage: every opening row carries `currency`, and it
    is `money.default_currency`. The claim row opens in it."""
    data = _fixture_data()
    assert data["money"]["default_currency"] == "USD"
    row = _product(data, *BANK)["deposit_opening_balances"][1]
    assert (row["holder_id"], row["claim_ref"], row["currency"]) == (ISSUER[1], "fees", "USD")
    eng = _engine_for(_write(tmp_path, data, "ok.yaml"))
    for claim_ref in ("fees", "settlement"):
        assert _store(eng).get(BANK[1], DEPOSITS, holder_id=ISSUER[1], claim_ref=claim_ref).currency == "USD"
    row["currency"] = "EUR"
    assert _error_code(tmp_path, data) == "E_CLAIM_OPENING_CURRENCY_INVALID"


@pytest.mark.asyncio
async def test_rail_events_name_the_trigger_the_rail_received(tmp_path):
    """A fee or demand with several triggers reports the one that occurred:
    `Load-Funding` for a banked Load, `Load` for an unbanked one."""
    data = _fixture_data()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)
    _own_funds(data, 10.0, 0.0, "pop_qr")
    for pop_id in ("pop_main", "pop_qr"):
        _link(data, pop_id).update({"opening_balance": 0.0, "loads_per_month": 30})
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng)
    demands = {d["pop_id"]: d["trigger_id"] for d in _events(
        events, "settlement_demand_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")}
    assert demands == {"pop_main": "Load-Funding", "pop_qr": "Load"}
    fees = sorted(f["trigger_id"] for f in _events(events, "fee_accrual_event", tick=1,
                                                   fee_id="fee_funding_rail_load"))
    assert fees == ["Load", "Load-Funding"]


# ================================================================ decisions 58-70 (review rulings)

def _messages(events: list[dict], tick: int | None = None) -> list[tuple]:
    return [(m["message_type"], m["severity"]) for m in _events(events, "operator_message_event", tick)]


@pytest.mark.asyncio
async def test_a_closed_correspondent_leaves_the_rail_payment_unpaid_until_it_reopens(tmp_path):
    """Decision 63 and criterion 15: the rail's payment credits the issuer's
    settlement claim. A correspondent that cannot act cannot make that
    credit, so the payment is not `paid`, the rail keeps the money, the
    issuer's load credit does not run, and all of it happens on the tick the
    correspondent can act again."""
    data = _one_pop()
    _own_funds(data, 5.0, 0.0)                    # cash 50,000: exactly one load
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    settlement_before = _claim(eng, ISSUER[1], "settlement")
    bank_cash_before = store.balance(BANK[1], VAULT)
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    assert amt == 50000.0, "an unbanked Pop's Load does not pass the bank"
    resolutions = {r["settlement_demand_id"]: (r["final_status"], _amount(r["residual_amount"]))
                   for r in _events(events, "settlement_resolution_event", tick=1)}
    assert resolutions == {"sd_load_pop_to_rail": ("paid", 0.0),
                           "sd_load_rail_to_issuer": ("failed", amt)}
    assert store.balance(RAIL[1], RAIL_VAULT) == amt, "the rail keeps what it could not pay on"
    assert _claim(eng, ISSUER[1], "settlement") == settlement_before
    assert store.balance(BANK[1], VAULT) == bank_cash_before
    assert _row(eng) == 0.0 and _legs(events, trigger_id="sd_load_rail_to_issuer") == []
    # Spec 52: the existing payment-failure message, once, with the gate reason.
    messages = _events(events, "operator_message_event")
    assert _messages(events) == [("insufficient_funds", "critical")]
    assert "TRANSACT_CLOSED" in messages[0]["body"] and messages[0]["agent_id"] == RAIL[0]
    # Tick 2: still closed. Attempted again, refused again, no second message.
    events = await _run_ticks(eng)
    again = _events(events, "settlement_resolution_event", settlement_demand_id="sd_load_rail_to_issuer")
    assert [r["final_status"] for r in again] == ["failed"] and _messages(events) == []
    assert _row(eng) == 0.0
    # Tick 3: the correspondent reopens. The rail pays, then the issuer credits.
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    paid = _events(events, "settlement_resolution_event", settlement_demand_id="sd_load_rail_to_issuer")
    assert [r["final_status"] for r in paid] == ["paid"]
    credit = _legs(events, trigger_id="sd_load_rail_to_issuer")
    assert [t["status"] for t in credit] == ["executed"]
    assert _row(eng) == pytest.approx(amt, abs=0.01)
    assert _claim(eng, ISSUER[1], "settlement") == pytest.approx(settlement_before, abs=0.01)
    assert store.balance(RAIL[1], RAIL_VAULT) == pytest.approx(0.0, abs=0.01)
    assert _messages(events) == [("insufficient_funds", "info")]
    _bank_is_whole(eng)
    _assert_resolutions_name_an_emitted_transfer(events)


@pytest.mark.asyncio
async def test_a_transfer_rule_a_closed_custodian_refuses_waits_and_runs_when_it_reopens(tmp_path):
    """Decision 63: a claim end of an asset-transfer rule needs the custodian
    too. The clearing rule moves the cleared amount from the cardholder's row
    to the issuer's settlement claim; while the correspondent is closed
    nothing moves, the failed event is emitted once, and the same transfer
    executes when the correspondent can act."""
    data = _one_pop(opening_balance=40000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0              # spends a tenth of the balance a day
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    settlement_before = _claim(eng, ISSUER[1], "settlement")
    customer_cash_before = store.balance(ISSUER[1], CUSTOMER_CASH)
    await _run_ticks(eng)                                   # tick 1: authorization only
    assert _row(eng) == 40000.0
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: the clearing
    # One clearing per spending need: each is refused once.
    refused = _legs(events, tick=2, trigger_id="Purchase-Clearing-Issuer")
    assert refused and {(t["status"], t["reason_code"]) for t in refused} == {("failed", "TRANSACT_CLOSED")}
    cleared = sum(_amount(t["amount"]) for t in refused)
    assert cleared > 0 and all(_backing(events, t) == [] for t in refused)
    waiting = len(eng._pipeline_executor._pending_transfers)
    assert waiting == len(refused)
    assert _row(eng) == 40000.0 and _claim(eng, ISSUER[1], "settlement") == settlement_before
    row_before = _row(eng)
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)                          # tick 3: it runs
    today = _legs(events, tick=3, trigger_id="Purchase-Clearing-Issuer")
    assert {t["status"] for t in today} == {"executed"}
    # The waiting transfers went first, under the ids they were refused with;
    # then the second day's spend cleared.
    done = today[:waiting]
    assert [(t["transfer_id"], _amount(t["amount"])) for t in done] == \
        [(t["transfer_id"], _amount(t["amount"])) for t in refused]
    assert len(today) == 2 * waiting and all(t["transfer_id"] != refused[0]["transfer_id"] for t in today[waiting:])
    for t in done:
        cash, = [b for b in _events(events, "value_transfer_event", tick=3)
                 if b["backing_of_transfer_id"] == t["transfer_id"] and _amount(b["amount"]) == _amount(t["amount"])][:1]
        assert cash["source_container_ref"] == CUSTOMER_CASH and cash["destination_container_ref"] == VAULT
    cleared_today = sum(_amount(t["amount"]) for t in today)
    assert _row(eng) == pytest.approx(row_before - cleared_today, abs=0.01)
    assert _claim(eng, ISSUER[1], "settlement") > settlement_before
    assert eng._pipeline_executor._pending_transfers == []
    # The cash behind the row left the issuer with it.
    assert customer_cash_before - store.balance(ISSUER[1], CUSTOMER_CASH) == pytest.approx(
        40000.0 - _row(eng), abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_cash_behind_a_row_moves_in_an_event_of_its_own(tmp_path):
    """Decision 68: a backing-cash movement emits its own
    `value_transfer_event`. With these, a container's `movement_net` is the
    whole change of its balance (income apart)."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.20)   # claim 80,000 pays the load
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    before = {c["path"]: _amount(c["current_balance"]) for c in eng.build_snapshot()["containers"]}
    events = await _run_ticks(eng)
    amt = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    bank_cash = store.get(BANK[1], VAULT).path
    customer_cash = store.get(ISSUER[1], CUSTOMER_CASH).path

    def sides(t):
        return (t["source_container_path"], t["destination_container_path"], _amount(t["amount"]))

    # The bank pays the rail out of the Pop's claim: cash leaves the bank.
    pop_leg, = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    cash, = _backing(events, pop_leg)
    assert sides(cash) == (bank_cash, None, amt)
    assert (cash["source_product_id"], cash["source_agent_id"]) == BANK[::-1]
    assert (cash["destination_product_id"], cash["destination_agent_id"]) == (None, None)
    assert cash["transfer_id"] != pop_leg["transfer_id"] and cash["status"] == "executed"
    # The rail pays the issuer on its settlement claim: cash enters the bank.
    rail_leg, = _payment_legs(events, "sd_load_rail_to_issuer", tick=1)
    cash, = _backing(events, rail_leg)
    assert sides(cash) == (None, bank_cash, amt)

    def ends(t):
        return ((t["source_holder_id"], t["source_claim_ref"]),
                (t["destination_holder_id"], t["destination_claim_ref"]))

    # Spec 52 §Money storage: an end that is a holder row names the row.
    assert ends(pop_leg) == (("pop_main", "own_funds"), (None, None))
    assert ends(rail_leg) == ((None, None), (ISSUER[1], "settlement"))
    assert (rail_leg["destination_product_id"], rail_leg["destination_agent_id"]) == BANK[::-1]
    # The issuer credits the card: cash moves from the correspondent to the
    # issuer's customer-funds cash.
    credit, = _legs(events, tick=1, trigger_id="sd_load_rail_to_issuer")
    cash, = _backing(events, credit)
    assert sides(cash) == (bank_cash, customer_cash, amt)
    # The settlement claim to the cardholder's row: a holder and no claim ref.
    assert ends(credit) == ((ISSUER[1], "settlement"), ("pop_main", None))
    assert (credit["source_product_id"], credit["source_agent_id"]) == BANK[::-1]
    for backing in _events(events, "value_transfer_event", tick=1):
        if backing["backing_of_transfer_id"] is not None:
            assert ends(backing) == ((None, None), (None, None))
    assert (cash["destination_product_id"], cash["destination_agent_id"]) == ISSUER[::-1]
    # A resolution names the legs of its payment, not the cash behind them.
    for r in _events(events, "settlement_resolution_event", tick=1):
        assert not any(i.endswith("_cash") for i in r["transfer_ids"])
    _assert_resolutions_name_an_emitted_transfer(events)
    # Every stock: balance change == movement_net (no income in this world).
    for row in eng.build_snapshot()["containers"]:
        change = _amount(row["current_balance"]) - before.get(row["path"], 0.0)
        assert _amount(row["movement_net"]) == pytest.approx(change, abs=0.005), row["path"]


@pytest.mark.asyncio
async def test_a_claim_to_claim_transfer_at_one_custodian_moves_no_cash(tmp_path):
    """The default world's cardholder-fee sweep moves the settlement claim to
    the fee claim at the same correspondent: cash stays there, so there is
    no backing event."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"].update({"tick_wall_clock_base_ms": 0, "intake_window_ms": 1})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 4)
    custodians = {c.product_id: c for c in eng._pipeline_executor._custodians.values()}
    sweeps = [t for t in _legs(events) if t["status"] == "executed"
              and t["source_product_id"] in custodians
              and t["source_product_id"] == t["destination_product_id"]
              and t["source_container_ref"] == custodians[t["source_product_id"]].deposit_ref
              and t["destination_container_ref"] == t["source_container_ref"]]
    assert sweeps, "the default world sweeps the cardholder fee between two claims"
    assert all(_backing(events, t) == [] for t in sweeps)
    store = _store(eng)
    for custodian in custodians.values():
        assert store.balance(custodian.product_id, custodian.cash_ref) == pytest.approx(
            sum(store.holder_balances(custodian.product_id, custodian.deposit_ref).values()), abs=0.01)


@pytest.mark.asyncio
async def test_a_closed_bank_leaves_the_pops_cash_payable_and_the_claim_out_of_f(tmp_path):
    """Decision 67: `F` counts a claim only when its custodian can pay from
    it. With the bank closed the Pop still pays `MAL` from cash; the claim is
    untouched and is not offered to `MAL`."""
    data = _one_pop(loads_per_month=0, daily_active=0.4)
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.30)   # cash 30,000, claim 70,000
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.unreserved_own_funds() == 100000.0
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)
    absorbed = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Absorb", tick=1))
    assert 0 < absorbed <= 30000.0, "MAL is offered the cash, not the blocked claim"
    legs = _payment_legs(events, "sd_mal_absorb", tick=1)
    assert [(t["source_product_id"], t["source_container_ref"]) for t in legs] == [("pop_main", POP_CASH)]
    assert _unpaid(events) == [] and _messages(events) == []
    assert pop.bank_claim == 70000.0 and pop.cash_in_hand == pytest.approx(30000.0 - absorbed, abs=0.01)
    snap = eng.build_snapshot()["pops"]["pop_main"]
    assert _amount(snap["own_funds"]) == pytest.approx(100000.0 - absorbed, abs=0.01), "own funds still show the claim"
    assert pop.unreserved_own_funds() == pytest.approx(pop.cash_in_hand, abs=1e-9)
    # Open again: the claim is back in `F` and pays first.
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    assert pop.unreserved_own_funds() == pytest.approx(pop.own_funds, abs=1e-9)
    legs = _payment_legs(events, "sd_mal_absorb", tick=2)
    assert legs and legs[0]["source_container_ref"] == DEPOSITS
    _bank_is_whole(eng)


def _rail_sequence(data: dict, steps: list[dict]) -> None:
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["non_payment_sequence"] = steps


@pytest.mark.asyncio
async def test_non_payment_on_a_banked_load_is_per_pop(tmp_path):
    """Decision 65: for `sd_load_pop_to_rail` the non-payment debtor is the
    Pop of the demand although `load_payer` resolved to its bank. The
    warning, the penalty and `disable_tx` name the Pop; the penalty is paid
    from the Pop's own funds; the rail stops that Pop's banked Load."""
    data = _one_pop()
    _bank_pop(data, opening=5.0, income=0.0, cash_share=0.20)    # claim 40,000 + cash 10,000 = the load
    _rail_sequence(data, [
        {"event_type": "warning", "date_policy": "same_day", "text": "Your load is unpaid."},
        {"event_type": "penalty", "date_policy": "same_day", "text": "Late load.",
         "penalty_fee_id": "fee_rail_late_load", "fixed_amount": {"amount": 25.0, "currency": "USD"}},
        {"event_type": "disable_tx", "date_policy": "same_day", "text": "No more loads."}])
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    executor = eng._pipeline_executor
    store = _store(eng)
    rail_product = eng.model.vendors[RAIL[0]].products[RAIL[1]]
    claim_row = store.get(BANK[1], DEPOSITS, holder_id="pop_main", claim_ref="own_funds")
    vault = store.get(BANK[1], VAULT)
    original = executor.run_post_adjudication

    def starve(tick_id, simulation_date):
        if tick_id == 1:                      # the Pop's claim is gone before the pass
            vault.current_balance -= claim_row.current_balance
            claim_row.current_balance = 0.0
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = starve
    events = await _run_ticks(eng)
    executor.run_post_adjudication = original
    demand = _events(events, "settlement_demand_event", settlement_demand_id="sd_load_pop_to_rail")[0]
    assert demand["debtor_agent_id"] == BANK[0], "the invoice debtor is still the bank"
    warned = [m for m in _events(events, "operator_message_event") if m["message_type"] == "non_payment_warning"]
    assert [(m["agent_id"], m["debtor_agent_id"], _amount(m["unpaid_aggregate"])) for m in warned] == [
        ("pop_main", "pop_main", 50000.0)]
    penalty, = [i for i in _events(events, "invoice_transaction_event") if i["fee_id"] == "fee_rail_late_load"]
    assert (penalty["creditor_agent_id"], penalty["debtor_agent_id"], penalty["payer_agent_id"],
            penalty["payer_product_id"], _amount(penalty["amount"])) == (RAIL[0], "pop_main", "pop_main", None, 25.0)
    assert rail_product.disabled_counterparties == ["pop_main"]
    # Tick 2: the Pop's money is back at its bank. Its banked Load is refused
    # at the rail, for that Pop and not for the bank. Then the pass pays the
    # overdue load and the penalty, both from the Pop's own funds, claim
    # first, and the rail lifts its gate.
    vault.current_balance += 100000.0
    claim_row.current_balance = 100000.0
    assert not rail_product.is_tx_disabled(BANK[0])
    events = await _run_ticks(eng)
    refused = _outcomes(events, "Load", tick=2)
    assert len(refused) == 1 and _amount(refused[0]["successful_total_amount"]) == 0.0
    assert "COUNTERPARTY_TX_DISABLED" in refused[0]["reason_code"]
    paid = [r for r in _events(events, "settlement_resolution_event") if r["fee_id"] == "fee_rail_late_load"]
    assert [r["final_status"] for r in paid] == ["paid"]
    leg, = [t for t in _legs(events) if t["trigger_id"] == penalty["invoice_id"]]
    assert (leg["source_product_id"], leg["source_container_ref"], leg["source_holder_id"],
            leg["source_claim_ref"], _amount(leg["amount"])) == (BANK[1], DEPOSITS, "pop_main", "own_funds", 25.0)
    # The rail receives it in the cash container it uses for fee receipts.
    fee_receipts = executor._resolve_creditor_destination(RAIL[0], RAIL[1], "fee", "USD").parts[0]
    assert (leg["destination_product_id"], leg["destination_container_ref"]) == (
        fee_receipts.product_id, fee_receipts.container_ref) == (RAIL[1], RAIL_VAULT)
    load = _events(events, "settlement_resolution_event", settlement_demand_id="sd_load_pop_to_rail")
    assert [r["final_status"] for r in load] == ["paid"]
    assert pop.bank_claim == pytest.approx(100000.0 - 50000.0 - 25.0, abs=0.01)
    assert pop.cash_in_hand == 10000.0, "the claim covered both: cash is untouched"
    assert rail_product.disabled_counterparties == []
    assert _row(eng) == pytest.approx(50000.0, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
@pytest.mark.parametrize("operator_too", [False, True])
async def test_paying_the_overdue_aggregate_passes_the_gate_it_closed(tmp_path, operator_too):
    """Decision 66: the bank charges the Pop for each Load it instructs and
    stops serving a Pop that does not pay. The Pop's money is a claim at that
    same bank. The payment of the overdue charge is accepted through the
    gate that charge closed, so paying lifts it; every other instruction of
    the Pop stays refused meanwhile. A gate the operator closed is not
    passed: paying does not lift that one."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.0)     # all 100,000 at the bank
    _link(data)["load_target_amount"] = 2.0                        # one load of 20,000
    charge = copy.deepcopy(_demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail"))
    charge.update({
        "settlement_demand_id": "sd_bank_load_charge", "trigger_ids": ["Load"],
        "creditor_role": "self_agent", "debtor_role": "ctx.pop", "amount_percentage": 0.01,
        "non_payment_sequence": [
            {"event_type": "disable_tx", "date_policy": "same_day", "text": "Account blocked."}]})
    _profile(data, "bank_pipeline")["settlement_demand_sequences"] = [
        {"sequence_id": "bank_charges", "settlement_demands": [charge]}]
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    executor = eng._pipeline_executor
    store = _store(eng)
    bank_product = eng.model.vendors[BANK[0]].products[BANK[1]]
    claim_row = store.get(BANK[1], DEPOSITS, holder_id="pop_main", claim_ref="own_funds")
    vault = store.get(BANK[1], VAULT)
    original = executor.run_post_adjudication

    def starve(tick_id, simulation_date):
        if tick_id == 1:                      # the Pop's claim is gone before the pass
            vault.current_balance -= claim_row.current_balance
            claim_row.current_balance = 0.0
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = starve
    events = await _run_ticks(eng)
    executor.run_post_adjudication = original
    assert sorted(_unpaid(events)) == [("sd_bank_load_charge", "failed"), ("sd_load_pop_to_rail", "failed")]
    charge_due = _amount(_events(events, "settlement_demand_event",
                                 settlement_demand_id="sd_bank_load_charge")[0]["amount"])
    assert charge_due > 0
    assert bank_product.disabled_counterparties == ["pop_main"]
    # Only the overdue invoice of that contract passes the gate it closed.
    overdue = next(p for p in executor._open_payables.values()
                   if p.settlement_demand_id == "sd_bank_load_charge")
    claim_part = executor._pop_claims["pop_main"]
    assert executor._custodian_gate_reason(claim_part) == "COUNTERPARTY_TX_DISABLED"
    assert executor._custodian_gate_reason(claim_part, overdue) is None
    not_yet_due = dataclasses.replace(overdue, payment_due_date=overdue.payment_due_date + timedelta(days=5))
    assert executor._custodian_gate_reason(claim_part, not_yet_due) == "COUNTERPARTY_TX_DISABLED"
    # The money is back, at the bank that has blocked the Pop.
    vault.current_balance += 100000.0
    claim_row.current_balance = 100000.0
    if operator_too:
        bank_product.disable_tx("pop_main")
    assert pop.unreserved_own_funds() == 0.0, "a claim the bank will not pay from is not in F"
    events = await _run_ticks(eng)
    status = {r["settlement_demand_id"]: r["final_status"] for r in _events(events, "settlement_resolution_event")}
    assert _outcomes(events, "Load", tick=2) == [], "nothing to load with"
    if operator_too:
        assert status == {"sd_bank_load_charge": "failed", "sd_load_pop_to_rail": "failed"}
        assert bank_product.disabled_counterparties == ["pop_main"] and pop.bank_claim == 100000.0
        return
    # The overdue charge passes the gate it closed; the Load payment, another
    # instruction of the same Pop on the same tick, does not.
    assert status == {"sd_bank_load_charge": "paid", "sd_load_pop_to_rail": "failed"}
    assert pop.bank_claim == pytest.approx(100000.0 - charge_due, abs=0.01)
    refused = [m for m in _events(events, "operator_message_event") if m["severity"] != "info"]
    assert len(refused) == 1 and "COUNTERPARTY_TX_DISABLED" in refused[0]["body"]
    assert refused[0]["message_type"] == "insufficient_funds"
    assert bank_product.disabled_counterparties == [], "paid: the sequence lifts its gate"
    # Tick 3: the bank serves the Pop again.
    events = await _run_ticks(eng)
    load = [r for r in _events(events, "settlement_resolution_event", settlement_demand_id="sd_load_pop_to_rail")]
    assert load and all(r["final_status"] == "paid" for r in load)
    assert _row(eng) > 0.0
    # What the bank earned is its own cash: cash above the deposits it owes.
    earned = charge_due + sum(_amount(r["settled_amount"]) for r in _events(
        events, "settlement_resolution_event", settlement_demand_id="sd_bank_load_charge"))
    assert store.balance(BANK[1], VAULT) - sum(store.holder_balances(BANK[1], DEPOSITS).values()) == \
        pytest.approx(earned, abs=0.01)


@pytest.mark.asyncio
async def test_default_world_with_low_income_never_fails_a_claim_then_cash_payment():
    """Criterion 15: with `daily_income` 5 the Pop's claim runs dry and most
    payments take the rest of the claim and then cash. Over 120 ticks none of
    them fails and no operator message is raised."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    pop = data["world"]["pops"][0]
    pop["own_funds"]["daily_income"] = 5
    row = next(r for v in data["world"]["vendor_agents"] for p in v["products"]
               for r in p.get("deposit_opening_balances", []) if r["holder_id"] == pop["pop_id"])
    assert row["opening_amount"] > 0
    data["simulation"].update({"tick_wall_clock_base_ms": 0, "intake_window_ms": 1})
    with tempfile.TemporaryDirectory() as tmp:
        eng = _engine_for(_write(Path(tmp), data))
        events = await _run_ticks(eng, 120)
    resolutions = _events(events, "settlement_resolution_event")
    assert [r["invoice_id"] for r in resolutions if r["final_status"] != "paid"] == []
    # Every paid resolution names the transfers that paid it, a zero-amount
    # invoice included (one zero transfer, and no cash behind it).
    _assert_resolutions_name_an_emitted_transfer(events)
    assert all(r["transfer_ids"] for r in resolutions)
    zero = [r for r in resolutions if _amount(r["settled_amount"]) == 0.0]
    assert zero, "the default world invoices a month with no card issued"
    for r in zero:
        leg, = [t for t in _legs(events) if t["transfer_id"] in r["transfer_ids"]]
        assert _amount(leg["amount"]) == 0.0 and leg["status"] == "executed"
        assert _backing(events, leg) == []
    two_stock = [r for r in resolutions if len(r["transfer_ids"]) == 2]
    assert len(two_stock) > 50, "the scenario does pay from claim and cash together"
    assert _events(events, "operator_message_event") == []
    by_id = {t["transfer_id"]: t for t in _events(events, "value_transfer_event")}
    for r in two_stock:
        legs = [by_id[i] for i in r["transfer_ids"]]
        assert [t["source_container_ref"] for t in legs][1] == POP_CASH
        assert sum(_amount(t["amount"]) for t in legs) == pytest.approx(_amount(r["settled_amount"]), abs=1e-9)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["closed", "non_operational", "counterparty_disabled"])
async def test_a_banked_load_fails_with_the_bank_even_when_the_claim_is_empty(tmp_path, how):
    """Decision 67: a banked `Load` is the bank's instruction. It fails whole
    when the bank cannot act, also when the Pop's claim holds nothing and its
    cash alone would cover the load."""
    data = _one_pop()
    _bank_pop(data, opening=10.0, income=0.0, cash_share=1.0)      # all 100,000 in cash
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.bank_claim == 0.0 and pop.cash_in_hand == 100000.0
    executor = eng._pipeline_executor
    bank_vendor = eng.model.vendors[BANK[0]]
    bank_product = bank_vendor.products[BANK[1]]
    original = executor.run_post_adjudication

    def shut(tick_id, simulation_date):
        if how == "closed":
            bank_product.accepting_transact = False
        elif how == "non_operational":
            bank_vendor.operational = False
        else:
            bank_product.disable_tx("pop_main")
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = shut
    events = await _run_ticks(eng)
    executor.run_post_adjudication = original
    assert _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"]) == 50000.0
    assert _unpaid(events) == [("sd_load_pop_to_rail", "failed")]
    assert _payment_legs(events, "sd_load_pop_to_rail", tick=1) == []
    assert pop.cash_in_hand == 100000.0 and _store(eng).balance(RAIL[1], RAIL_VAULT) == 0.0
    message, = _events(events, "operator_message_event")
    reason = {"closed": "TRANSACT_CLOSED", "non_operational": "VENDOR_NOT_OPERATIONAL",
              "counterparty_disabled": "COUNTERPARTY_TX_DISABLED"}[how]
    assert message["message_type"] == "insufficient_funds" and reason in message["body"]
    # The bank acts again: the same invoice is paid, from cash.
    bank_product.accepting_transact = True
    bank_vendor.operational = True
    bank_product.enable_tx("pop_main")
    refused_invoice = _events(events, "settlement_resolution_event", tick=1,
                              settlement_demand_id="sd_load_pop_to_rail")[0]["invoice_id"]
    events = await _run_ticks(eng)
    late, = [t for t in _payment_legs(events, "sd_load_pop_to_rail", tick=2)
             if t["trigger_id"] == refused_invoice]
    assert (late["source_container_ref"], _amount(late["amount"])) == (POP_CASH, 50000.0)
    assert _unpaid(events) == [] and _row(eng) >= 50000.0


@pytest.mark.asyncio
async def test_a_correspondent_that_disabled_the_issuer_refuses_its_claim(tmp_path):
    """The counterparty of an issuer's claim is the vendor that owns the
    holding instrument (decision 72). `DisableTx(bank, issuer)` names that
    vendor: the credit to the issuer's settlement claim is refused until
    `EnableTx`."""
    data = _one_pop()
    _own_funds(data, 5.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    assert (await eng.submit_command(_cmd("DisableTx", BANK, ISSUER[0]))).accepted
    events = await _run_ticks(eng)
    assert _unpaid(events) == [("sd_load_rail_to_issuer", "failed")]
    message, = _events(events, "operator_message_event")
    assert "COUNTERPARTY_TX_DISABLED" in message["body"] and _row(eng) == 0.0
    assert (await eng.submit_command(_cmd("EnableTx", BANK, ISSUER[0], command_id="c2"))).accepted
    events = await _run_ticks(eng)
    assert _unpaid(events) == [] and _row(eng) == pytest.approx(50000.0, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_backlog_paid_when_the_correspondent_reopens_is_not_a_cycle(tmp_path):
    """The Pop loads on every tick while the correspondent is closed, so the
    rail's payments to the issuer pile up. On the reopening tick the pass
    pays the backlog and, a round later, today's payment of the same demand
    id. Those are different chains: no `settlement_cycle_detected`, and
    every payment is made (spec 33 §Money storage: a refused movement is
    retried under the settlement retry rule)."""
    data = _one_pop(loads_per_month=15)
    _own_funds(data, 50.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng, 2)
    backlog = [r for r in _events(events, "settlement_resolution_event",
                                  settlement_demand_id="sd_load_rail_to_issuer")]
    assert len({r["invoice_id"] for r in backlog}) == 2 and {r["final_status"] for r in backlog} == {"failed"}
    assert (await eng.submit_command(_cmd("OpenTransacting", BANK, command_id="c2"))).accepted
    events = await _run_ticks(eng)
    paid = [r for r in _events(events, "settlement_resolution_event", tick=3,
                               settlement_demand_id="sd_load_rail_to_issuer")]
    assert [r["final_status"] for r in paid] == ["paid", "paid", "paid"]
    assert len({r["invoice_id"] for r in paid}) == 3
    assert [m["message_type"] for m in _events(events, "operator_message_event")
            if m["severity"] != "info"] == []
    assert _store(eng).balance(RAIL[1], RAIL_VAULT) == pytest.approx(0.0, abs=0.01)
    loaded = sum(_amount(r["settled_amount"]) for r in paid)
    assert _row(eng) == pytest.approx(loaded, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_refused_payment_is_retried_in_a_later_round_once_the_custodian_can_act(tmp_path):
    """Spec 33 §Money storage: a claim movement a custodian refused is
    retried "in a later round of the same pass when the custodian can act
    again". A banked Load is refused on the bank's gate while the Pop's
    payment to `MAL` is made in round 1; the gate opens before round 2. The
    Pop's funds did not rise, so only the open gate brings the retry."""
    data = _one_pop(daily_active=0.4)
    _bank_pop(data, opening=10.0, income=0.0, cash_share=1.0)
    _pop(data)["daily_transact_amount"] = 1.0
    eng = _engine_for(_write(tmp_path, data))
    executor = eng._pipeline_executor
    bank_product = eng.model.vendors[BANK[0]].products[BANK[1]]
    original_pass = executor.run_post_adjudication

    def shut(tick_id, simulation_date):
        bank_product.accepting_transact = False
        return original_pass(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = shut
    events = await _run_ticks(eng)                          # tick 1: the Load's payment waits
    executor.run_post_adjudication = original_pass
    assert ("sd_load_pop_to_rail", "failed") in _unpaid(events)
    original = executor._attempt_autopay
    rounds, seen = [], []

    def autopay(tick_id, simulation_date):
        rounds.append(tick_id)
        if len(rounds) == 2:                                # before round 2
            bank_product.accepting_transact = True
            seen.extend((p.settlement_demand_id, p.failed_on_gate, executor._source_balance_rose(p))
                        for p in executor._open_payables.values()
                        if p.failed_in_pass and not p.resolved)
        return original(tick_id, simulation_date)

    executor._attempt_autopay = autopay
    events = await _run_ticks(eng)
    executor._attempt_autopay = original
    assert seen == [("sd_load_pop_to_rail", True, False)], "refused on the gate; its source has not risen"
    load = [r["final_status"] for r in _events(events, "settlement_resolution_event", tick=2,
                                               settlement_demand_id="sd_load_pop_to_rail")]
    assert load == ["failed", "paid"], "refused in round 1, made in round 2"
    assert not any(m["message_type"] == "settlement_cycle_detected"
                   for m in _events(events, "operator_message_event"))
    assert _row(eng) == pytest.approx(50000.0, abs=0.01)
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_waiting_transfer_runs_in_the_pass_when_the_custodian_reopens_after_tick_start(tmp_path):
    """The same rule for an asset transfer: still refused at the start of the
    tick, it runs in the settlement pass of that tick once the gate is open."""
    data = _one_pop(opening_balance=40000.0, loads_per_month=0, daily_active=0.4)
    _pop(data)["daily_transact_amount"] = 1.0
    _own_funds(data, 0.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    executor = eng._pipeline_executor
    bank_product = eng.model.vendors[BANK[0]].products[BANK[1]]
    await _run_ticks(eng)
    assert (await eng.submit_command(_cmd("CloseTransacting", BANK))).accepted
    events = await _run_ticks(eng)                          # tick 2: the clearing waits
    waiting = len(executor._pending_transfers)
    assert waiting > 0
    original = executor.run_post_adjudication

    def reopen(tick_id, simulation_date):
        bank_product.accepting_transact = True
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = reopen
    events = await _run_ticks(eng)                          # tick 3
    executor.run_post_adjudication = original
    assert executor._pending_transfers == []
    statuses = [t["status"] for t in _legs(events, tick=3, trigger_id="Purchase-Clearing-Issuer")]
    # Today's clearings were refused in `Transact()`, while the bank was
    # still closed; they and yesterday's all run in the pass.
    assert statuses.count("executed") == 2 * waiting and statuses.count("failed") == waiting
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_two_stock_legs_add_up_on_the_wire_at_three_decimal_places(tmp_path):
    """The emitted amounts are at `amount_scale_dp`: with 3 places and a
    claim that holds a fraction of the smallest unit, the two legs still add
    up to the settled amount as emitted."""
    data = _one_pop()
    data["simulation"]["amount_scale_dp"] = 3
    _bank_pop(data, opening=10.0, income=0.0, cash_share=0.60)
    eng = _engine_for(_write(tmp_path, data))
    store = _store(eng)
    claim_row = store.get(BANK[1], DEPOSITS, holder_id="pop_main", claim_ref="own_funds")
    store.get(BANK[1], VAULT).current_balance -= claim_row.current_balance - 12345.67849
    claim_row.current_balance = 12345.67849
    events = await _run_ticks(eng)
    resolution, = _events(events, "settlement_resolution_event", tick=1,
                          settlement_demand_id="sd_load_pop_to_rail")
    legs = _payment_legs(events, "sd_load_pop_to_rail", tick=1)
    assert [t["amount"]["amount"] for t in legs] == ["12345.678", "37654.322"]
    assert resolution["settled_amount"]["amount"] == "50000.000"
    assert resolution["transfer_ids"] == [t["transfer_id"] for t in legs]
    assert _claim(eng, "pop_main", "own_funds") == 0.0, "the claim gave all it held"


# ================================================================ criterion 14

def test_world_builder_validates_normalizes_and_analyzes_the_default_config():
    from fastapi.testclient import TestClient
    from engine.config.loader import load_config_from_string
    from engine.world_builder.service import app

    client = TestClient(app)
    body = DEFAULT_CONFIG.read_text(encoding="utf-8")
    validated = client.post("/validate", json={"yaml_text": body})
    assert validated.status_code == 200 and validated.json()["valid"] is True, validated.text
    normalized = client.post("/normalize", json={"yaml_text": body})
    assert normalized.status_code == 200 and normalized.json()["revalidates"] is True, normalized.text
    # The normalized text is itself a valid world with the same money storage.
    cfg, _ = load_config_from_string(normalized.json()["normalized_yaml"])
    bank = next(p for v in cfg.world.vendor_agents for p in v.products
                if p.product_class == "CustodianProduct")
    assert len(bank.deposit_opening_balances) == 5
    assert cfg.world.pops[0].own_funds.custodian_product.product_id == bank.product_id
    analyzed = client.post("/analyze", json={"yaml_text": body})
    assert analyzed.status_code == 200, analyzed.text
    assert bank.pipeline_profile_id in analyzed.json()["pipeline_aggregate"]["profiles"]


# ================================================================ delivery-review fixes
# Decisions 75, 76, 78, 80 and 81 (criteria 20 and 22). The codes themselves
# are in ERROR_CASES above.

DELIVERY_REVIEW_CODES = {
    "E_HOLDER_CONTAINER_INVALID", "E_CLAIM_CUSTODIAN_INVALID",
    "E_CLAIM_OPENING_CURRENCY_INVALID", "E_DEPOSIT_OPENING_INVALID",
}


def test_every_delivery_review_code_is_covered_and_no_retired_code_is_expected():
    codes = {c for c, _ in ERROR_CASES}
    assert DELIVERY_REVIEW_CODES <= codes
    # Nothing in the money-storage set answers with the generic code any more.
    assert "E_CONFIG_INVALID" not in codes


# ---------------------------------------------------------------- criterion 20

@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=["default", "fixture"])
def test_settlement_and_fee_claim_refs_load_as_custodian_role_and_claim_ref(path):
    """Decision 76: each is `{custodian_role, claim_ref}` and matches an
    entry of the product's `claims[]`; a product that authors none has none."""
    authored = [p for v in yamlio.load(path.read_text(encoding="utf-8"))["world"]["vendor_agents"]
                for p in v["products"] if "settlement_claim_ref" in p or "fee_claim_ref" in p]
    assert authored
    for product in authored:
        for key in ("settlement_claim_ref", "fee_claim_ref"):
            assert set(product[key]) == {"custodian_role", "claim_ref"}, (product["product_id"], key)
            assert product[key] in product["claims"]
    cfg, _ = load_config(path)
    products = [p for v in cfg.world.vendor_agents for p in v.products]
    named = [p for p in products if p.settlement_claim_ref is not None or p.fee_claim_ref is not None]
    assert {p.product_id for p in named} == {p["product_id"] for p in authored}
    for product in named:
        declared = {(c.custodian_role, c.claim_ref) for c in product.claims}
        for ref in (product.settlement_claim_ref, product.fee_claim_ref):
            assert isinstance(ref.custodian_role, str) and isinstance(ref.claim_ref, str)
            assert (ref.custodian_role, ref.claim_ref) in declared
    for product in products:
        if product not in named:
            assert product.settlement_claim_ref is None and product.fee_claim_ref is None


def test_the_agent_reads_the_claim_ref_objects_of_its_config(tmp_path):
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    issuer = eng.model.vendors[ISSUER[0]].products[ISSUER[1]]
    assert (issuer.settlement_claim_ref.custodian_role, issuer.settlement_claim_ref.claim_ref) == (
        "correspondent_product", "settlement")
    assert (issuer.fee_claim_ref.custodian_role, issuer.fee_claim_ref.claim_ref) == (
        "correspondent_product", "fees")
    rail = eng.model.vendors[RAIL[0]].products[RAIL[1]]
    assert rail.settlement_claim_ref is None and rail.fee_claim_ref is None


def test_a_claim_ref_object_names_the_claim_by_role_and_ref_together(tmp_path):
    """One `claim_ref` at two custodians is two claims (decision 54): the
    role in the object says which one receives."""
    data = _one_pop()
    second = _second_bank(data)
    _own_funds(data, 10.0, 0.0)
    _product(data, *ISSUER)["settlement_claim_ref"] = {
        "custodian_role": "second_bank", "claim_ref": "settlement"}
    eng = _engine_for(_write(tmp_path, data))
    end = eng._pipeline_executor._resolve_creditor_destination(
        ISSUER[0], ISSUER[1], "settlement_demand", "USD")
    part = end.parts[0]
    assert (part.product_id, part.holder_id, part.claim_ref) == (second[1], ISSUER[1], "settlement")
    fee_end = eng._pipeline_executor._resolve_creditor_destination(ISSUER[0], ISSUER[1], "fee", "USD")
    assert (fee_end.parts[0].product_id, fee_end.parts[0].claim_ref) == (BANK[1], "fees")


def _ctx_in_claims(d, ref):
    _product(d, *ISSUER)["claims"][0]["custodian_role"] = ref


def _ctx_in_settlement_claim_ref(d, ref):
    _product(d, *ISSUER)["settlement_claim_ref"]["custodian_role"] = ref


def _ctx_in_fee_claim_ref(d, ref):
    _product(d, *ISSUER)["fee_claim_ref"]["custodian_role"] = ref


def _ctx_in_policy_source_claim(d, ref):
    policy = _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]
    policy["source_claim"]["custodian_role"] = ref


def _ctx_in_rule_source_claim(d, ref):
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if "source_claim" in r)
    rule["source_claim"]["custodian_role"] = ref


def _ctx_in_rule_destination_claim(d, ref):
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if "destination_claim" in r)
    rule["destination_claim"]["custodian_role"] = ref


def _ctx_in_ledger_map(d, ref):
    entry = next(m for m in _profile(d, "prepaid_card_pipeline")["ledger_value_container_map"]
                 if "custodian_role" in m)
    entry["custodian_role"] = ref


# The six positions of a `custodian_role` (decision 75); `source_claim` stands
# on a payment policy and on an asset-transfer rule.
CUSTODIAN_ROLE_POSITIONS = [
    (_ctx_in_claims, "claims[].custodian_role"),
    (_ctx_in_policy_source_claim, "settlement_payment_policies[fee].source_claim.custodian_role"),
    (_ctx_in_rule_source_claim, "asset_transfer_rules[sd_load_rail_to_issuer].source_claim.custodian_role"),
    (_ctx_in_rule_destination_claim,
     "asset_transfer_rules[sd_withdraw_issuer_to_rail].destination_claim.custodian_role"),
    (_ctx_in_settlement_claim_ref, "settlement_claim_ref.custodian_role"),
    (_ctx_in_fee_claim_ref, "fee_claim_ref.custodian_role"),
    (_ctx_in_ledger_map, "ledger_value_container_map[settlement_funds].custodian_role"),
]
CONTEXT_REFERENCES = [
    "ctx.origin", "ctx.upstream", "ctx.pop", "ctx.instrument", "ctx.holder",
    "ctx.instrument.correspondent_product", "ctx.custodian", "load_payer",
]


@pytest.mark.parametrize("ref", CONTEXT_REFERENCES)
@pytest.mark.parametrize("mutate,where", CUSTODIAN_ROLE_POSITIONS,
                         ids=[m.__name__ for m, _ in CUSTODIAN_ROLE_POSITIONS])
def test_a_context_reference_in_custodian_role_is_rejected_in_every_position(tmp_path, mutate, where, ref):
    """Criterion 20, decision 75: `custodian_role` is a bound role. A value
    that begins with `ctx.`, or `load_payer`, is `E_PIPELINE_CONTEXT_REF_INVALID`
    wherever a `custodian_role` is authored, and the error names the place."""
    data = _fixture_data()
    mutate(data, ref)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_CONTEXT_REF_INVALID", exc.value.message
    assert where in exc.value.message and f"'{ref}'" in exc.value.message
    assert exc.value.field.endswith(where.split("]")[-1] if "]." in where else where)


@pytest.mark.parametrize("mutate,where", CUSTODIAN_ROLE_POSITIONS,
                         ids=[m.__name__ for m, _ in CUSTODIAN_ROLE_POSITIONS])
def test_binding_load_payer_does_not_make_it_a_custodian_role(tmp_path, mutate, where):
    """`load_payer` resolves from the intent whatever `entity_roles` binds
    (spec 40 §Context role references), so it is no bound role here either."""
    data = _fixture_data()
    _product(data, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["load_payer"] = {
        "product_id": BANK[1]}
    mutate(data, "load_payer")
    assert _error_code(tmp_path, data) == "E_PIPELINE_CONTEXT_REF_INVALID"


def test_a_context_reference_in_custodian_role_is_reported_in_a_profile_no_product_binds(tmp_path):
    data = _fixture_data()
    spare = copy.deepcopy(_profile(data, "prepaid_card_pipeline"))
    spare["pipeline_profile_id"] = "spare_card_pipeline"
    spare["settlement_payment_policies"][0]["source_claim"]["custodian_role"] = "ctx.origin"
    data["pipeline"]["pipeline_profiles"].append(spare)
    assert _error_code(tmp_path, data) == "E_PIPELINE_CONTEXT_REF_INVALID"


def test_a_bound_role_whatever_its_name_is_a_custodian_role(tmp_path):
    """The rule is about context references, not about role names: any role
    the product binds to a custodian may stand in every position."""
    data = _fixture_data()
    _product(data, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["context_bank"] = {
        "product_id": BANK[1]}
    text = yamlio.dump(data)
    assert 'custodian_role: correspondent_product' in text
    renamed = yamlio.load(text.replace("custodian_role: correspondent_product",
                                       "custodian_role: context_bank"))
    for mutate, _where in CUSTODIAN_ROLE_POSITIONS:
        probe = copy.deepcopy(renamed)
        mutate(probe, "context_bank")   # already that role: every position names it
        assert probe == renamed
    cfg, _ = load_config(_write(tmp_path, renamed))
    issuer = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == ISSUER[1])
    assert issuer.settlement_claim_ref.custodian_role == "context_bank"


# ---------------------------------------------------------------- decision 78

def test_an_instrument_balance_container_and_a_custodian_deposit_container_are_the_holder_containers():
    """`E_HOLDER_CONTAINER_INVALID` leaves the two legitimate `{ctx.holder}`
    containers alone: both shipped worlds load."""
    for path in (DEFAULT_CONFIG, FIXTURE):
        cfg, _ = load_config(path)
        profiles = {p.pipeline_profile_id: p for p in cfg.pipeline.pipeline_profiles}
        for vendor in cfg.world.vendor_agents:
            for product in vendor.products:
                scoped = profiles[product.pipeline_profile_id].holder_scoped_refs()
                if product.is_custodian:
                    assert len(scoped) == 1
                elif product.is_instrument:
                    assert scoped == [product.balance_container_ref]
                else:
                    assert scoped == []


def test_a_holder_container_error_names_the_product_and_the_container(tmp_path):
    data = _fixture_data()
    _holder_container(data, "funding_rail_pipeline", ref="per_payer")
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == "E_HOLDER_CONTAINER_INVALID"
    assert RAIL[1] in exc.value.message and "per_payer" in exc.value.message


def test_an_instrument_that_names_no_balance_container_declares_no_holder_container(tmp_path):
    """ADR-0008 decision 84: an instrument with no `balance_container_ref`
    on a profile that declares a `{ctx.holder}` container is
    `E_HOLDER_CONTAINER_INVALID`. `W_INSTRUMENT_NO_BALANCE_CONTAINER` is for
    an instrument whose profile declares no holder container."""
    data = _fixture_data()
    balance_ref = _product(data, *ISSUER).pop("balance_container_ref")
    _product(data, *ISSUER)["pipeline_role_bindings"]["value_container_balances"] = []
    for pop in data["world"]["pops"]:
        pop["product_links"][0]["opening_balance"] = 0.0
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data, "holder_container.yaml"))
    assert exc.value.code == "E_HOLDER_CONTAINER_INVALID"
    assert ISSUER[1] in exc.value.message and balance_ref in exc.value.message
    _without_holder_container(data, "prepaid_card_pipeline", balance_ref)
    _, warnings = load_config(_write(tmp_path, data))
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" in {w.code for w in warnings}


def test_claims_at_a_role_bound_to_a_custodian_need_no_correspondent_role(tmp_path):
    """`E_CLAIM_CUSTODIAN_INVALID` is about what the role resolves to, not
    about its name: any role bound to a `CustodianProduct` holds a claim."""
    data = _fixture_data()
    _second_bank(data)
    cfg, _ = load_config(_write(tmp_path, data))
    issuer = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == ISSUER[1])
    assert ("second_bank", "settlement") in {(c.custodian_role, c.claim_ref) for c in issuer.claims}


@pytest.mark.parametrize("mutate", [
    _case_claim_role_of_claims_not_a_custodian, _case_claim_role_of_claims_unbound,
    _case_claim_role_of_claims_bound_to_a_missing_product,
], ids=lambda m: m.__name__)
def test_a_claim_custodian_error_names_the_claim_and_its_role(tmp_path, mutate):
    data = _fixture_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == "E_CLAIM_CUSTODIAN_INVALID"
    assert "reserves" in exc.value.message and ISSUER[1] in exc.value.message
    assert exc.value.field == "world.vendor_agents[].products[].claims[].custodian_role"


def test_a_correspondent_of_another_class_is_reported_as_the_correspondent(tmp_path):
    """Spec 50: `E_CUSTODIAN_INVALID` is the code of a `correspondent_product`
    that is not a `CustodianProduct`. The claims declared at that role have
    no custodian either; the binding is reported, as before."""
    data = _fixture_data()
    _case_correspondent_not_a_custodian(data)
    assert {c["custodian_role"] for c in _product(data, *ISSUER)["claims"]} == {"correspondent_product"}
    assert _error_code(tmp_path, data) == "E_CUSTODIAN_INVALID"


def test_an_opening_row_currency_error_names_the_row(tmp_path):
    data = _fixture_data()
    _bank_pop(data, 10.0, 0.0, 0.2)
    _pop_row(data)["currency"] = "EUR"
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == "E_CLAIM_OPENING_CURRENCY_INVALID"
    assert "(pop_main, own_funds)" in exc.value.message and "'EUR'" in exc.value.message
    assert exc.value.field == "world.vendor_agents[].products[].deposit_opening_balances[].currency"


def test_a_wrong_amount_on_a_pop_row_is_still_the_pop_opening_code(tmp_path):
    """`E_POP_CLAIM_OPENING_INVALID` keeps the amount; only the currency
    cases moved to `E_CLAIM_OPENING_CURRENCY_INVALID`. A row with both
    wrong reports its currency: every row is checked as a row first."""
    data = _fixture_data()
    _bank_pop(data, 10.0, 0.0, 0.2)
    _pop_row(data)["opening_amount"] = 79999.99
    assert _error_code(tmp_path, data) == "E_POP_CLAIM_OPENING_INVALID"
    del _pop_row(data)["currency"]
    assert _error_code(tmp_path, data) == "E_CLAIM_OPENING_CURRENCY_INVALID"


def test_a_loaded_opening_row_always_carries_the_world_currency():
    for path in (DEFAULT_CONFIG, FIXTURE):
        cfg, _ = load_config(path)
        rows = [r for v in cfg.world.vendor_agents for p in v.products
                for r in p.deposit_opening_balances]
        assert rows and {r.currency for r in rows} == {cfg.money.default_currency}


def test_nested_opening_rows_are_reported_by_their_own_code_not_as_an_unknown_key(tmp_path):
    data = _fixture_data()
    _case_opening_rows_nested_in_the_bindings(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data, "nested.yaml"))
    assert exc.value.code == "E_DEPOSIT_OPENING_INVALID"
    assert "pipeline_role_bindings" in exc.value.message
    # Another key the bindings do not define is still not this code.
    data = _fixture_data()
    _product(data, *BANK)["pipeline_role_bindings"]["opening_rows"] = []
    assert _error_code(tmp_path, data) == "E_CONFIG_INVALID"


# ---------------------------------------------------------------- criterion 22, decision 81

def _same_day_fee(data: dict, profile_id: str, fee_id: str) -> dict:
    fee = next(f for seq in _profile(data, profile_id)["fee_sequences"] for f in seq["fees"]
               if f["fee_id"] == fee_id)
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
    return fee


def _engine_without_receipt(tmp_path, data: dict, profile_id: str, category: str) -> SimulationEngine:
    """An engine whose creditor profile has lost its payment policy for
    `category`. A world authored that way does not load (ADR-0008 decision
    85, `E_CREDITOR_RECEIPT_MISSING`), so the policy is taken out of the
    loaded config: the run-time rule (decisions 81 and 92, spec 33 §Money
    storage) is the engine's own and is still exercised here."""
    path = _write(tmp_path, data)
    cfg, _ = load_config(path)
    profile = next(p for p in cfg.pipeline.pipeline_profiles if p.pipeline_profile_id == profile_id)
    kept = [p for p in profile.settlement_payment_policies if p.applies_to_category != category]
    assert len(kept) == len(profile.settlement_payment_policies) - 1
    profile.settlement_payment_policies = kept
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    return eng


def _condition_messages(events: list[dict], tick: int | None = None, **where) -> list[tuple]:
    return [(m["message_type"], m["severity"])
            for m in _events(events, "operator_message_event", tick, **where)]


@pytest.mark.asyncio
@pytest.mark.parametrize("banked", [False, True], ids=["unbanked", "banked"])
async def test_a_creditor_product_with_no_receipt_leaves_the_payment_unpaid_and_draws_nothing(tmp_path, banked):
    """Criterion 22: the rail has no claim and no `settlement_demand` policy,
    so nothing receives the Pop's load payment (a state no authored world
    reaches after decision 85; see `_engine_without_receipt`). The payment stays unpaid, no
    stock is drawn, and the operator is told `missing_container_mapping`
    once; every attempt still emits its failed resolution. The rail's
    container is named `rail_settlement_container`: no name is looked for."""
    data = _one_pop()
    if banked:
        _bank_pop(data, opening=10.0, income=0.0, cash_share=0.2)     # claim 80,000, cash 20,000
    else:
        _own_funds(data, 10.0, 0.0)                                   # cash 100,000
    assert RAIL_VAULT in {c["container_ref"] for c in
                          _profile(data, "funding_rail_pipeline")["value_container_construction"]}
    eng = _engine_without_receipt(tmp_path, data, "funding_rail_pipeline", "settlement_demand")
    pop, store = _pop_agent(eng), _store(eng)
    before = (pop.bank_claim, pop.cash_in_hand, store.balance(BANK[1], VAULT))
    assert before[:2] == ((80000.0, 20000.0) if banked else (0.0, 100000.0))

    events = await _run_ticks(eng)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "success" and _amount(load["successful_total_amount"]) == 50000.0
    attempts = _events(events, "settlement_resolution_event", tick=1,
                       settlement_demand_id="sd_load_pop_to_rail")
    assert attempts and {(r["final_status"], _amount(r["settled_amount"]), _amount(r["residual_amount"]))
                         for r in attempts} == {("failed", 0.0, 50000.0)}
    invoice_id = attempts[0]["invoice_id"]
    assert {r["invoice_id"] for r in attempts} == {invoice_id}
    # Nothing was drawn and nothing was credited, anywhere.
    assert (pop.bank_claim, pop.cash_in_hand, store.balance(BANK[1], VAULT)) == before
    assert store.balance(RAIL[1], RAIL_VAULT) == 0.0
    assert _events(events, "value_transfer_event", trigger_id=invoice_id) == []
    assert _legs(events, tick=1) == []
    assert _row(eng) == 0.0, "the card is credited only when the rail has been paid"
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_load_rail_to_issuer") == []
    messages = _events(events, "operator_message_event", tick=1)
    assert [(m["message_type"], m["severity"], m["invoice_id"]) for m in messages] == [
        ("missing_container_mapping", "warning", invoice_id)]
    # The message is addressed to the payer and names the creditor without a receipt.
    assert messages[0]["agent_id"] == (BANK[0] if banked else "pop_main")
    assert RAIL[0] in messages[0]["body"] and "settlement_demand" in messages[0]["body"]
    # The unpaid demand still reserves the Pop's own funds (spec 33 §Money storage).
    assert eng._pipeline_executor.reserved_for_pop("pop_main") == pytest.approx(50000.0)

    # Tick 2: attempted again, failed again, and no second message for it.
    events = await _run_ticks(eng)
    again = _events(events, "settlement_resolution_event", tick=2, invoice_id=invoice_id)
    assert again and {r["final_status"] for r in again} == {"failed"}
    assert _events(events, "operator_message_event", tick=2, invoice_id=invoice_id) == []
    assert _events(events, "value_transfer_event", trigger_id=invoice_id) == []
    assert store.balance(RAIL[1], RAIL_VAULT) == 0.0
    assert pop.own_funds == pytest.approx(100000.0)
    assert not any(r["final_status"] == "paid"
                   for r in _events(events, "settlement_resolution_event"))
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_receipt_is_per_invoice_category(tmp_path):
    """The rail receives settlement demands and has nothing for fees: its
    load demand is paid as before, and its load fee stays unpaid with
    `missing_container_mapping` while the issuer's fee claim is not drawn."""
    data = _one_pop()
    _own_funds(data, 10.0, 0.0)
    _same_day_fee(data, "funding_rail_pipeline", "fee_funding_rail_load")
    eng = _engine_without_receipt(tmp_path, data, "funding_rail_pipeline", "fee")
    vault_before = _store(eng).balance(BANK[1], VAULT)
    customer_cash_before = _store(eng).balance(ISSUER[1], CUSTOMER_CASH)
    events = await _run_ticks(eng)
    assert _unpaid(events) == [(None, "failed")], "the fee, and only the fee"
    paid = {r["settlement_demand_id"] for r in _events(events, "settlement_resolution_event", tick=1)
            if r["final_status"] == "paid"}
    assert paid == {"sd_load_pop_to_rail", "sd_load_rail_to_issuer"}
    fee = next(r for r in _events(events, "settlement_resolution_event", tick=1)
               if r["final_status"] == "failed")
    assert (fee["fee_id"], fee["invoice_category"]) == ("fee_funding_rail_load", "fee")
    assert _amount(fee["residual_amount"]) > 0.0 and _amount(fee["settled_amount"]) == 0.0
    assert _events(events, "value_transfer_event", trigger_id=fee["invoice_id"]) == []
    assert _claim(eng, ISSUER[1], "fees") == 15000.0, "the payer's claim is not drawn"
    # The load ran its whole chain: rail paid, issuer paid, card credited.
    assert _store(eng).balance(RAIL[1], RAIL_VAULT) == 0.0
    assert _store(eng).balance(ISSUER[1], CUSTOMER_CASH) == customer_cash_before + 50000.0
    assert _row(eng) == 50000.0
    assert _store(eng).balance(BANK[1], VAULT) == vault_before, "no fee cash left the bank"
    messages = _events(events, "operator_message_event", tick=1)
    assert [(m["message_type"], m["severity"], m["invoice_id"], m["agent_id"]) for m in messages] == [
        ("missing_container_mapping", "warning", fee["invoice_id"], ISSUER[0])]
    _bank_is_whole(eng)


@pytest.mark.asyncio
async def test_a_receipt_missing_and_a_closed_payer_custodian_report_the_missing_receipt(tmp_path):
    """The receipt is looked for before any gate: with the issuer's
    correspondent closed as well, the fee is still reported as
    `missing_container_mapping`, not as a refusal that would be retried
    when the correspondent reopens."""
    data = _one_pop()
    _own_funds(data, 10.0, 0.0)
    _same_day_fee(data, "funding_rail_pipeline", "fee_funding_rail_load")
    eng = _engine_without_receipt(tmp_path, data, "funding_rail_pipeline", "fee")
    executor = eng._pipeline_executor
    bank = eng.model.vendors[BANK[0]].products[BANK[1]]
    original = executor.run_post_adjudication

    def shut(tick_id, simulation_date):
        bank.accepting_transact = False
        return original(tick_id=tick_id, simulation_date=simulation_date)

    executor.run_post_adjudication = shut
    events = await _run_ticks(eng)
    fee = next(r for r in _events(events, "settlement_resolution_event", tick=1)
               if r["fee_id"] == "fee_funding_rail_load")
    assert fee["final_status"] == "failed"
    assert _condition_messages(events, tick=1, invoice_id=fee["invoice_id"]) == [
        ("missing_container_mapping", "warning")]
    assert executor._open_payables[fee["invoice_id"]].failed_on_gate is False


def test_no_container_name_gives_a_product_a_receipt(tmp_path):
    """Decision 81: the fallback that credited the first container whose ref
    contains `settlement` is retired. A receipt is a claim the product names
    for the category, or its payment policy for the category."""
    data = _fixture_data()
    processor = ("vendor_processor", "prod_processor_services")
    prof = _profile(data, _product(data, *processor)["pipeline_profile_id"])
    assert any("settlement" in c["container_ref"] for c in prof["value_container_construction"])
    assert [p["applies_to_category"] for p in prof["settlement_payment_policies"]] == ["fee"]
    executor = _engine_for(_write(tmp_path, data, "fixture.yaml"))._pipeline_executor
    fee_end = executor._resolve_creditor_destination(*processor, "fee", "USD")
    assert fee_end.parts[0].container_ref == prof["settlement_payment_policies"][0]["source_container_ref"]
    assert executor._resolve_creditor_destination(*processor, "settlement_demand", "USD") is None
    assert executor._resolve_creditor_destination(processor[0], None, "settlement_demand", "USD") is None

    # The built-in receipts of a Pop and of MAL are not authored and stay.
    pop_end = executor._resolve_creditor_destination("pop_main", None, "settlement_demand", "USD")
    assert pop_end.parts[0].container_ref == POP_CASH
    mal_id = executor.model.mal.mal_id
    assert executor._resolve_creditor_destination(mal_id, None, "settlement_demand", "USD") is not None
    # Without its `fee` policy the processor has no receipt for the fees it
    # issues, whatever its container is called: the world does not load
    # (ADR-0008 decision 85).
    prof["settlement_payment_policies"] = []
    assert _error_code(tmp_path, data) == "E_CREDITOR_RECEIPT_MISSING"


def test_no_engine_code_looks_for_a_container_by_the_word_settlement():
    source = (ROOT / "engine" / "pipeline" / "executor.py").read_text(encoding="utf-8")
    assert '"settlement" in' not in source and "'settlement' in" not in source
    assert "external_payments_received" not in source and "Payments-Received" not in source


@pytest.mark.asyncio
@pytest.mark.parametrize("path,ticks,fee_creditors", [(DEFAULT_CONFIG, 45, 3), (FIXTURE, 45, 1)],
                         ids=["default", "fixture"])
async def test_every_creditor_of_the_shipped_worlds_has_a_receipt(tmp_path, path, ticks, fee_creditors):
    """The shipped configs author a receipt for every fee and settlement
    demand they declare: through the first monthly fee run nothing is left
    unpaid for a missing mapping, and each fee creditor is paid in the
    container its `fee` policy names. In the default world those are the
    scheme, the processor and the rail; the fixture's Pops never load, and
    its scheme fee outgrows the issuer's fee claim."""
    data = yamlio.load(path.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, ticks)
    assert [m for m in _events(events, "operator_message_event")
            if m["message_type"] == "missing_container_mapping"] == []
    fee_invoices = {r["invoice_id"]: r for r in _events(events, "settlement_resolution_event")
                    if r["invoice_category"] == "fee" and r["final_status"] == "paid"}
    creditors = {r["beneficiary_product_id"] for r in fee_invoices.values()}
    assert len(creditors) == fee_creditors
    checked: set[str] = set()
    profiles = {p["pipeline_profile_id"]: p for p in data["pipeline"]["pipeline_profiles"]}
    products = {p["product_id"]: p for v in data["world"]["vendor_agents"] for p in v["products"]}
    for leg in _legs(events):
        invoice = fee_invoices.get(leg["trigger_id"])
        if invoice is None:
            continue
        creditor = products[invoice["beneficiary_product_id"]]
        policy = next(p for p in profiles[creditor["pipeline_profile_id"]]["settlement_payment_policies"]
                      if p["applies_to_category"] == "fee")
        assert (leg["destination_product_id"], leg["destination_container_ref"]) == (
            creditor["product_id"], policy["source_container_ref"])
        checked.add(creditor["product_id"])
    assert checked == creditors
