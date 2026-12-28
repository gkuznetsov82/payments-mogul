"""Money storage, handoff 92 (ADR-0008; spec 31/32/33/40/50/52/60 §Money
storage). Criteria 1-12.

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
import inspect
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import SimulationEngine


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
    the rest is authored as its claim row on the custodian. The rail's load
    demand names `load_payer` once any Pop is banked."""
    pop = _pop(data, pop_id)
    pop["own_funds"] = {
        "opening_amount": opening, "daily_income": income,
        "custodian_product": {"vendor_id": BANK[0], "product_id": BANK[1]},
        "cash_share": cash_share, "claim_ref": claim_ref}
    rows = _product(data, *BANK)["deposit_opening_balances"]
    rows[:] = [r for r in rows if r["holder_id"] != pop_id]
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
    return [t for t in _events(events, "value_transfer_event", tick)
            if t["trigger_id"] in invoices and t["status"] == "executed"]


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
    credit = _events(events, "value_transfer_event", tick=1, trigger_id="sd_load_rail_to_issuer")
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
    assert pop.unreserved_own_funds() == pytest.approx(100000.0 - amt, abs=0.01)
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
        assert {c.claim_ref for c in issuer.claims} == {issuer.settlement_claim_ref, issuer.fee_claim_ref}
        # The holder of an issuer claim is the instrument product id.
        assert rows[(issuer.product_id, issuer.settlement_claim_ref)] == 10000000.00
        assert rows[(issuer.product_id, issuer.fee_claim_ref)] == 15000.00
        profile = profiles[issuer.pipeline_profile_id]
        assert {c.container_ref for c in profile.value_container_construction} == {CUSTOMER_FUNDS, CUSTOMER_CASH}
        for policy in profile.settlement_payment_policies:
            assert policy.source_container_ref is None
            assert policy.source_claim.custodian_role == "correspondent_product"
            assert policy.source_claim.claim_ref == (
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
        assert (mapped.custodian_role, mapped.claim_ref) == ("correspondent_product", issuer.settlement_claim_ref)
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
    payments = [t for t in _events(events, "value_transfer_event")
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
    del _product(d, *ISSUER)["pipeline_role_bindings"]["entity_roles"]["correspondent_product"]
    issuer = _product(d, *ISSUER)
    for key in ("claims", "settlement_claim_ref", "fee_claim_ref"):
        del issuer[key]
    prof = _profile(d, "prepaid_card_pipeline")
    prof["asset_transfer_rules"] = []
    prof["settlement_payment_policies"] = []
    prof["ledger_value_container_map"] = []
    _product(d, *BANK)["deposit_opening_balances"] = []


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
    _product(d, *ISSUER)["settlement_claim_ref"] = "reserves"


def _case_fee_claim_ref_not_in_claims(d):
    _product(d, *ISSUER)["fee_claim_ref"] = "reserves"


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


ERROR_CASES = [
    ("E_INVALID_PRODUCT_CLASS", _case_class_unknown),
    ("E_CUSTODIAN_INVALID", _case_pop_custodian_missing),
    ("E_CUSTODIAN_INVALID", _case_pop_custodian_not_a_custodian),
    ("E_CUSTODIAN_INVALID", _case_correspondent_not_a_custodian),
    ("E_CASH_SHARE_INVALID", _case_cash_share_missing),
    ("E_CASH_SHARE_INVALID", _case_cash_share_out_of_range),
    ("E_CASH_SHARE_INVALID", _case_cash_share_without_custodian),
    ("E_CORRESPONDENT_UNBOUND", _case_correspondent_unbound),
    ("E_CUSTODIAN_CASH_SHORT", _case_custodian_cash_short),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_and_container_on_one_side),
    ("E_CLAIM_SOURCE_INVALID", _case_neither_claim_nor_container),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_role_not_a_custodian),
    ("E_CLAIM_SOURCE_INVALID", _case_claim_ref_not_declared),
    ("E_CLAIM_REF_INVALID", _case_duplicate_claim_ref),
    ("E_CLAIM_REF_INVALID", _case_settlement_claim_ref_not_in_claims),
    ("E_CLAIM_REF_INVALID", _case_fee_claim_ref_not_in_claims),
    ("E_CLAIM_REF_INVALID", _case_pop_claim_ref_empty),
    ("E_CLAIM_REF_INVALID", _case_opening_row_for_undeclared_claim),
    ("E_CLAIM_REF_INVALID", _case_opening_row_for_unknown_holder),
    ("E_CLAIM_REF_INVALID", _case_opening_rows_on_a_non_custodian),
    ("E_POP_SETTLEMENT_INVALID", _case_debtor_ctx_pop_with_a_banked_pop),
    ("E_POP_SETTLEMENT_INVALID", _case_debtor_load_payer_with_no_banked_pop),
    ("E_LOAD_FUNDING_UNFORWARDED", _case_load_not_forwarded),
    ("E_LOAD_FUNDING_UNFORWARDED", _case_load_forwarded_under_another_id),
    ("E_CUSTOMER_FUNDS_CASH_MISSING", _case_customer_funds_cash_missing),
    ("E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", _case_no_deposit_container),
    ("E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID", _case_two_deposit_containers),
    ("E_BALANCE_CONTAINER_INVALID", _case_ctx_pop_in_a_container_path),
]


@pytest.mark.parametrize("code,mutate", ERROR_CASES, ids=[f"{c}:{m.__name__}" for c, m in ERROR_CASES])
def test_adr_0008_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    data = _fixture_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == code, exc.value.message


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
