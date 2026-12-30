"""Funding and balances, Stage 3 of ADR-0005 (handoff 79, acceptance criteria
1-28), as they stand after Stage 5 (handoff 81).

Specs: 33 §Stage 3 — issuer-directed intents and balances and §Stage 5 —
settlement of funding, 31 §Stage 3 and §Stage 5 contracts, 32 §Consumer
funds, 40, 50, 52.

Stage 5 changed three Stage 3 contracts, and the tests here follow:
- a `Load` is addressed to the instrument's funding rail and settles through
  demands; the balance rises in the post-step pass of the tick, so the load
  is spendable from the next tick;
- `Withdraw` stays addressed to the issuer, but the row falls and own funds
  rise through demands in the same pass;
- an instrument with no available balance receives no `Spend` at all (its
  share of wallet is zero), so `INSUFFICIENT_BALANCE` appears only when a
  balance is short, not empty.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing).
pop_main spends through the dual-message card channel, pop_qr through the
single-message QR channel; both hold prod_prepaid_alpha with a settled
opening balance and no own funds. Tests that exercise own funds and loads
set `own_funds` and `opening_balance` themselves. pop_main is reduced to one
spending need so that there is one Spend root per tick.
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
RAIL = ("vendor_funding_row", "prod_bank_transfer")
ROUTE = [CHANNEL, ACQUIRER, SCHEME, PROCESSOR, ISSUER]
CUSTOMER_FUNDS = "customer_funds_container"
ROOT_IDS = {"Onboard", "Load", "Spend", "Return", "Withdraw"}
STAGE3_HARD_CODES = {
    "E_POP_OWN_FUNDS_INVALID", "E_POP_LINK_AMOUNT_INVALID", "E_RATE_OUT_OF_RANGE", "E_FUNDING_CADENCE_INVALID",
    "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
    "E_BALANCE_CONTAINER_INVALID", "E_CONTEXT_CONTAINER_MISUSE", "E_POP_FUNDS_REF_INVALID",
    "E_OPENING_BALANCE_WITHOUT_CONTAINER", "E_PIPELINE_INTENT_ID_RESERVED",
}
STAGE3_WARNING_CODES = {"W_INSTRUMENT_NO_BALANCE_CONTAINER", "W_BALANCE_NOT_FUNDED",
                        "W_POP_NEVER_LOADS", "W_SPEND_ROUTE_MISSES_INSTRUMENT"}
ONE_NEED = {"geography": "domestic", "category": "grocery", "presence": "in_person",
            "share": 1.0, "avg_ticket": 18.75}
# pop_main: 10,000 x 0.4 x 22.5 of demand per tick (Stage 5 sizes demand by pop_count).
DEMAND = 10000 * 0.40 * 22.5


# ---------------------------------------------------------------- helpers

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


def _link(data: dict, pop_id: str = "pop_main", product_id: str = ISSUER[1]) -> dict:
    return next(l for l in _pop(data, pop_id)["product_links"] if l["product_id"] == product_id)


def _own_funds(data: dict, opening: float, income: float, pop_id: str = "pop_main") -> None:
    _pop(data, pop_id)["own_funds"] = {"opening_amount": opening, "daily_income": income}


def _no_balance_container(data: dict) -> None:
    """Make the issuer an instrument that holds no balances: it names no
    `balance_container_ref`, and its profile declares no `{ctx.holder}`
    container (ADR-0008 decision 84: with one, the world is
    `E_HOLDER_CONTAINER_INVALID`). The asset-transfer rules that moved that
    container go with it."""
    issuer = _product(data, *ISSUER)
    ref = issuer.pop("balance_container_ref")
    prof = _profile(data, issuer["pipeline_profile_id"])
    prof["value_container_construction"] = [
        c for c in prof["value_container_construction"] if c["container_ref"] != ref]
    prof["asset_transfer_rules"] = [
        r for r in prof["asset_transfer_rules"]
        if ref not in (r.get("source_container_ref"), r.get("destination_container_ref"))]


def _dual_world(**link_overrides) -> dict:
    """The fixture with only the dual-message Pop and channel."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _link(data).update(link_overrides)
    return data


def _single_world(**link_overrides) -> dict:
    """The fixture with only the single-message Pop and channel."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_qr"]
    _link(data, "pop_qr").update(link_overrides)
    return data


def _add_second_card(data: dict, pop_id: str = "pop_main", **link_overrides) -> None:
    """A second issuer (vendor_beta) with its own prepaid card on the same
    scheme, processor and funding rail; `pop_id` holds both cards."""
    alpha = _product(data, *ISSUER)
    beta = copy.deepcopy(alpha)
    beta["product_id"] = "prod_prepaid_beta"
    beta["product_label"] = "Beta Prepaid Card"
    roles = beta["pipeline_role_bindings"]["entity_roles"]
    roles["product_role"] = {"product_id": "prod_prepaid_beta"}
    roles["self_agent"] = {"agent_id": "vendor_beta"}
    roles["cardholder_counterparty"] = {"agent_id": "vendor_beta"}
    data["world"]["vendor_agents"].append({
        "vendor_id": "vendor_beta", "vendor_label": "Vendor Beta", "operational": True,
        "products": [beta],
    })
    link = copy.deepcopy(_link(data, pop_id))
    link["vendor_id"] = "vendor_beta"
    link["product_id"] = "prod_prepaid_beta"
    link.update(link_overrides)
    _pop(data, pop_id)["product_links"].append(link)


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


def _events(events: list[dict], name: str, tick: int | None = None, **where) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == name]
    if tick is not None:
        out = [d for d in out if d["tick_id"] == tick]
    for k, v in where.items():
        out = [d for d in out if d.get(k) == v]
    return out


def _intents(events, tick=None, **where):
    return _events(events, "transaction_intent_event", tick, **where)


def _outcomes(events: list[dict], kind: str | None = None, tick: int | None = None,
              pop_id: str | None = None) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "action_outcome"]
    if kind is not None:
        out = [o for o in out if o["intent_kind"] == kind]
    if tick is not None:
        out = [o for o in out if o["tick_id"] == tick]
    if pop_id is not None:
        out = [o for o in out if o["pop_id"] == pop_id]
    return out


def _transfers(events, tick=None, **where):
    """The transfers of the rules and payments themselves. The cash that
    moves behind a row is a second event (spec 52 §Money storage), covered in
    `tests/test_money_storage.py`."""
    return [t for t in _events(events, "value_transfer_event", tick, **where)
            if t["backing_of_transfer_id"] is None]


def _commits(events: list[dict]) -> dict[int, dict]:
    return {e["data"]["tick_id"]: e["data"] for e in events if e["event"] == "tick_committed"}


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _absorbed(events: list[dict], tick: int | None = None, pop_id: str | None = None) -> float:
    """What MAL absorbed out of own funds (its share of wallet, Stage 5)."""
    return sum(_amount(o["successful_total_amount"])
               for o in _outcomes(events, "Absorb", tick=tick, pop_id=pop_id))


def _issuer(eng: SimulationEngine, key=ISSUER):
    return eng.model.vendors[key[0]].products[key[1]]


def _pop_agent(eng: SimulationEngine, pop_id: str = "pop_main"):
    return eng.model.pops[pop_id]


def _balance(eng: SimulationEngine, pop_id: str = "pop_main", key=ISSUER) -> float:
    return _issuer(eng, key).instrument_balance(pop_id)


BANK = ("vendor_bank", "prod_bank_deposits")
BANK_DEPOSITS = "accounts"
BANK_CASH = "vault"


def _settlement_claim(eng: SimulationEngine, claim_ref: str = "settlement") -> float:
    """ADR-0008: the issuer's claim at its correspondent."""
    return eng._pipeline_executor.balance_store.balance(
        BANK[1], BANK_DEPOSITS, holder_id=ISSUER[1], claim_ref=claim_ref)


def _total_money(eng: SimulationEngine) -> float:
    """Spec 32 §Money storage §Conservation: every cash stock (cash-in-hand,
    custodian cash, issuer customer-funds cash, vaults, the MAL sink). Claims
    are rows on cash already counted and are not counted twice."""
    return eng._pipeline_executor.balance_store.total_cash()


def _snap_link(eng: SimulationEngine, pop_id: str = "pop_main", product_id: str = ISSUER[1]) -> dict:
    pop = eng.build_snapshot()["pops"][pop_id]
    return next(l for l in pop["product_links"] if l["product_id"] == product_id)


# ================================================================ config and validation (1-3)

def test_default_config_has_stage3_shape_and_no_stage3_warnings():
    """Criteria 1 and 29, in their Stage 5 form."""
    cfg, warns = load_config(DEFAULT_CONFIG)
    assert {w.code for w in warns} & STAGE3_WARNING_CODES == set()
    pop = cfg.world.pops[0]
    assert pop.own_funds.opening_amount > 0 and pop.own_funds.daily_income > 0
    for link in pop.product_links:
        assert link.load_target_amount > 0 and link.loads_per_month > 0 and link.opening_balance == 0
    issuers = [p for v in cfg.world.vendor_agents for p in v.products
               if p.product_class == "RetailPayment-Card-Prepaid"]
    assert issuers and all(p.balance_container_ref == CUSTOMER_FUNDS for p in issuers)
    profile = next(p for p in cfg.pipeline.pipeline_profiles
                   if p.pipeline_profile_id == issuers[0].pipeline_profile_id)
    container = next(c for c in profile.value_container_construction if c.container_ref == CUSTOMER_FUNDS)
    assert "{ctx.holder}" in container.path_pattern
    # Stage 5: the issuer routes Withdraw and Onboard; Load is addressed to the rail.
    assert {i.intent_id for i in profile.transaction_intents} >= {"Withdraw", "Onboard"}
    assert "Load" not in {i.intent_id for i in profile.transaction_intents}
    for issuer in issuers:
        assert not any(ob.container_ref == CUSTOMER_FUNDS
                       for ob in issuer.pipeline_role_bindings.value_container_balances)
        assert issuer.bound_product_id("funding_rail_product") == RAIL[1]
    rail = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == RAIL[1])
    assert rail.product_class == "SinkProduct"
    # ADR-0008: the other end of each rule is the issuer's settlement claim.
    rules = {(r.trigger_id,
              r.source_container_ref or r.source_claim.claim_ref,
              r.destination_container_ref or r.destination_claim.claim_ref)
             for r in profile.asset_transfer_rules}
    assert ("sd_load_rail_to_issuer", "settlement", CUSTOMER_FUNDS) in rules
    assert ("sd_withdraw_issuer_to_rail", CUSTOMER_FUNDS, "settlement") in rules
    assert not any("ctx.pop.own_funds" in (r.source_container_ref, r.destination_container_ref)
                   for r in profile.asset_transfer_rules)


def _case_own_funds_missing(d):
    del _pop(d)["own_funds"]


def _case_income_negative(d):
    _pop(d)["own_funds"]["daily_income"] = -1


def _case_target_negative(d):
    _link(d)["load_target_amount"] = -5


def _case_opening_negative(d):
    _link(d)["opening_balance"] = -1


def _case_retired_daily_load_authored(d):
    """Handoff 89: the Stage 3 daily rates are retired and not accepted."""
    _link(d)["daily_load"] = 0.25


def _case_retired_daily_withdraw_authored(d):
    _link(d)["daily_withdraw"] = 0.1


def _case_loads_per_month_negative(d):
    _link(d)["loads_per_month"] = -2


def _case_withdraws_per_month_negative(d):
    _link(d)["withdraws_per_month"] = -0.1


def _case_money_object_without_money(d):
    del d["money"]
    for pop in d["world"]["pops"]:
        pop["daily_transact_amount"] = float(pop["daily_transact_amount"]["amount"])
    _pop(d)["own_funds"]["opening_amount"] = {"amount": 1000.0, "currency": "USD"}


def _case_currency_mismatch(d):
    _pop(d)["own_funds"]["daily_income"] = {"amount": 50.0, "currency": "EUR"}


def _case_balance_container_on_sink(d):
    _product(d, *SCHEME)["balance_container_ref"] = "scheme_settlement_container"


def _case_balance_container_unknown(d):
    _product(d, *ISSUER)["balance_container_ref"] = "no_such_container"


def _case_balance_container_not_scoped(d):
    _product(d, *ISSUER)["balance_container_ref"] = "customer_funds_cash_container"


def _case_scoped_container_seeded(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["value_container_balances"].append(
        {"container_ref": CUSTOMER_FUNDS, "opening_amount": 100.0, "currency": "USD"})


def _case_scoped_container_as_payment_source(d):
    policy = _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]
    del policy["source_claim"]
    policy["source_container_ref"] = CUSTOMER_FUNDS


def _case_own_funds_as_transfer_source(d):
    """Stage 5: the Stage 3 endpoint may appear nowhere, not even as a same_day rule."""
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if r["trigger_id"] == "sd_load_rail_to_issuer")
    del rule["source_claim"]
    rule["source_container_ref"] = "ctx.pop.own_funds"


def _case_own_funds_as_transfer_destination(d):
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if r["trigger_id"] == "sd_withdraw_issuer_to_rail")
    del rule["destination_claim"]
    rule["destination_container_ref"] = "ctx.pop.own_funds"


def _case_own_funds_as_container(d):
    _profile(d, "prepaid_card_pipeline")["value_container_construction"].append(
        {"container_ref": "ctx.pop.own_funds", "path_pattern": "[Own][{ctx.pop}]"})


def _case_opening_balance_without_container(d):
    _no_balance_container(d)
    _link(d)["opening_balance"] = 100.0


def _case_outgoing_is_load(d):
    _profile(d, "acquiring_pipeline")["transaction_intents"][0]["destinations"][0][
        "outgoing_intent_id"] = "Load"


HARD_ERROR_CASES = [
    ("E_POP_OWN_FUNDS_INVALID", _case_own_funds_missing),
    ("E_POP_OWN_FUNDS_INVALID", _case_income_negative),
    ("E_POP_LINK_AMOUNT_INVALID", _case_target_negative),
    ("E_POP_LINK_AMOUNT_INVALID", _case_opening_negative),
    ("E_RATE_OUT_OF_RANGE", _case_retired_daily_load_authored),
    ("E_RATE_OUT_OF_RANGE", _case_retired_daily_withdraw_authored),
    ("E_FUNDING_CADENCE_INVALID", _case_loads_per_month_negative),
    ("E_FUNDING_CADENCE_INVALID", _case_withdraws_per_month_negative),
    ("E_AMOUNT_CURRENCY_WITHOUT_MONEY", _case_money_object_without_money),
    ("E_AMOUNT_CURRENCY_MISMATCH", _case_currency_mismatch),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_on_sink),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_unknown),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_not_scoped),
    ("E_CONTEXT_CONTAINER_MISUSE", _case_scoped_container_seeded),
    ("E_CONTEXT_CONTAINER_MISUSE", _case_scoped_container_as_payment_source),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_as_transfer_source),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_as_transfer_destination),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_as_container),
    ("E_OPENING_BALANCE_WITHOUT_CONTAINER", _case_opening_balance_without_container),
    ("E_PIPELINE_INTENT_ID_RESERVED", _case_outgoing_is_load),
]


@pytest.mark.parametrize("code,mutate", HARD_ERROR_CASES,
                         ids=[f"{c}:{m.__name__}" for c, m in HARD_ERROR_CASES])
def test_stage3_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    """Criterion 2."""
    data = _fixture_data()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == code, exc.value.message


def test_every_stage3_hard_code_is_covered():
    assert {c for c, _ in HARD_ERROR_CASES} == STAGE3_HARD_CODES


def test_stage3_warnings_do_not_block(tmp_path):
    """Criterion 3."""
    data = _dual_world(opening_balance=0.0)
    _no_balance_container(data)
    _, warns = load_config(_write(tmp_path, data, "a.yaml"))
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" in {w.code for w in warns}

    data = _dual_world()
    prof = _profile(data, "prepaid_card_pipeline")
    prof["asset_transfer_rules"] = [r for r in prof["asset_transfer_rules"]
                                    if r["trigger_id"] != "sd_load_rail_to_issuer"]
    _, warns = load_config(_write(tmp_path, data, "b.yaml"))
    assert "W_BALANCE_NOT_FUNDED" in {w.code for w in warns}

    data = _dual_world(loads_per_month=0, opening_balance=0.0)
    cfg, warns = load_config(_write(tmp_path, data, "c.yaml"))
    assert "W_POP_NEVER_LOADS" in {w.code for w in warns}
    assert cfg.pipeline.is_runtime


# ================================================================ own funds and load (4-9)

@pytest.mark.asyncio
async def test_own_funds_start_and_income_before_load(tmp_path):
    """Criterion 4."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 2.0)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.own_funds == 10000 * 10.0
    events = await _run_ticks(eng, 1)
    loaded = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", tick=1))
    assert loaded > 0
    # Income (10000 x 2) lands before the Load. By the end of the tick the Pop
    # has paid the rail for the load and MAL for its share of wallet.
    assert abs(pop.own_funds - (100000.0 + 20000.0 - loaded - _absorbed(events, tick=1))) < 0.01
    assert _amount(_commits(events)[1]["income_amount"]) == 20000.0
    assert abs(_amount(_commits(events)[1]["loaded_amount"]) - loaded) < 0.01


@pytest.mark.asyncio
async def test_load_request_follows_target_gap_and_zero_is_not_emitted(tmp_path):
    """Criterion 5."""
    data = _dual_world(load_target_amount=100.0, loads_per_month=7.5, opening_balance=0.0)
    _own_funds(data, 100.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    link = _pop_agent(eng).products[ISSUER[0]][ISSUER[1]]
    load = _outcomes(events, "Load", tick=1)[0]
    expected = link.onboarded_count * 100.0 * 0.25   # available balance was zero
    assert abs(_amount(load["successful_total_amount"]) - expected) < 0.01
    assert load["successful_txn_count"] == round(link.active_count * 0.25)
    # Tick 2: the gap shrinks by what the rail has settled meanwhile.
    events2 = await _run_ticks(eng, 1)
    load2 = _outcomes(events2, "Load", tick=2)[0]
    assert _amount(load2["successful_total_amount"]) < link.onboarded_count * 100.0 * 0.25

    data = _dual_world(loads_per_month=0, opening_balance=0.0)
    _own_funds(data, 100.0, 0.0)
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev = await _run_ticks(eng2, 2)
    assert _outcomes(ev, "Load") == []
    assert _intents(ev, root_kind="Load") == []


@pytest.mark.asyncio
async def test_accepted_load_moves_exactly_its_amount_through_the_rail(tmp_path):
    """Criterion 6, Stage 5 form: the Load is addressed to the rail, the Pop
    pays the rail, the rail pays the issuer, and the issuer credits the row
    for exactly the accepted amount, all in the tick's post-step pass."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    before = pop.own_funds
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    amt = _amount(load["successful_total_amount"])
    assert load["status"] == "success" and load["action_type"] == "Transact"
    assert (load["vendor_id"], load["product_id"]) == RAIL
    assert (load["instrument_vendor_id"], load["instrument_product_id"]) == ISSUER
    assert load["message_pattern"] is None
    assert abs(before - pop.own_funds - amt - _absorbed(events, tick=1)) < 0.01
    assert abs(_balance(eng) - amt) < 0.01
    root = _intents(events, tick=1, root_kind="Load", intent_stage="original_incoming")
    assert len(root) == 1 and root[0]["intent_id"] == "Load" and root[0]["product_id"] == RAIL[1]
    assert (root[0]["origin_product_id"], root[0]["instrument_product_id"]) == (RAIL[1], ISSUER[1])
    assert "message_kind" not in root[0]
    assert _intents(events, tick=1, root_kind="Load", intent_stage="routed_outgoing") == []
    credit = _transfers(events, tick=1, trigger_id="sd_load_rail_to_issuer")
    assert len(credit) == 1 and credit[0]["status"] == "executed"
    # ADR-0008: out of the issuer's settlement claim at its correspondent.
    assert credit[0]["source_container_ref"] == BANK_DEPOSITS
    assert credit[0]["source_product_id"] == BANK[1]
    assert "[settlement]" in credit[0]["source_container_path"]
    assert credit[0]["destination_container_ref"] == CUSTOMER_FUNDS
    assert credit[0]["pop_id"] == "pop_main" and "pop_main" in credit[0]["destination_container_path"]
    assert _amount(credit[0]["amount"]) == amt
    paid = {r["settlement_demand_id"]: r for r in _events(events, "settlement_resolution_event", tick=1)}
    assert paid["sd_load_pop_to_rail"]["final_status"] == "paid"
    assert paid["sd_load_rail_to_issuer"]["final_status"] == "paid"


@pytest.mark.asyncio
async def test_two_instruments_competing_for_own_funds_are_scaled_together(tmp_path):
    """Criterion 7."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 1.0, 0.0)   # 10,000 in total
    _add_second_card(data, opening_balance=0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    loads = {o["instrument_product_id"]: o for o in _outcomes(events, "Load", tick=1)}
    assert set(loads) == {"prod_prepaid_alpha", "prod_prepaid_beta"}
    pop = _pop_agent(eng)
    factors = []
    for pid, vid in (("prod_prepaid_alpha", "vendor_alpha"), ("prod_prepaid_beta", "vendor_beta")):
        requested = pop.products[vid][pid].onboarded_count * 100.0   # target gap at loads_per_month 1.0
        factors.append(_amount(loads[pid]["successful_total_amount"]) / requested)
    assert abs(factors[0] - factors[1]) < 1e-6 and 0 < factors[0] < 1
    # Stage 5: loads together are limited by the own funds not reserved by
    # unpaid demands; with nothing reserved that is the whole 10,000.
    total_loaded = sum(_amount(o["successful_total_amount"]) for o in loads.values())
    assert abs(total_loaded - 10000.0) < 0.02
    assert 0.0 <= pop.own_funds < 0.02, "own funds end at zero, not below"


@pytest.mark.asyncio
async def test_closed_funding_rail_rejects_the_load_and_moves_nothing(tmp_path):
    """Criterion 8. Stage 5: the rail is the origin of the Load, so its own
    gate is the reason."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    eng.model.vendors[RAIL[0]].products[RAIL[1]].close_transacting()
    pop = _pop_agent(eng)
    before = pop.own_funds
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "TRANSACT_CLOSED"
    assert abs(pop.own_funds - (before - _absorbed(events, tick=1))) < 0.01
    assert _balance(eng) == 0.0
    assert _transfers(events, tick=1, trigger_id="sd_load_rail_to_issuer") == []
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_load_pop_to_rail") == []
    assert all(i["status"] == "rejected" for i in _intents(events, tick=1, root_kind="Load"))


@pytest.mark.asyncio
async def test_instrument_without_balance_container_rejects_the_load_and_gets_no_spend(tmp_path):
    """Criterion 9, Stage 5 form (handoff 86 criterion 5): nothing can hold
    the load, so the rail rejects it with NO_BALANCE_CONTAINER and no demand
    accrues; the card's share of wallet is zero, so no Spend is emitted and
    the whole wallet is MAL's."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 0.0)
    _no_balance_container(data)
    path = _write(tmp_path, data)
    _, warns = load_config(path)
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" in {w.code for w in warns}
    eng = _engine_for(path)
    events = await _run_ticks(eng, 2)
    loads = _outcomes(events, "Load")
    assert loads and all(o["status"] == "failure" and o["reason_code"] == "NO_BALANCE_CONTAINER" for o in loads)
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_load_pop_to_rail") == []
    assert _outcomes(events, "Spend") == [] and _intents(events, root_kind="Spend") == []
    assert _absorbed(events, tick=1) == pytest.approx(DEMAND, abs=0.01)
    assert eng.build_snapshot()["pops"]["pop_main"]["mal_wallet_share"] == 1.0


# ================================================================ spend against balance (10-17)

def _fixed_issuer_friction(data: dict, f: float) -> None:
    _product(data, *ISSUER)["transaction_friction"] = {"min": f, "max": f}


@pytest.mark.asyncio
async def test_ample_balance_leaves_spend_quantities_as_in_stage2(tmp_path):
    """Criterion 10."""
    f = 0.2
    data = _dual_world()
    _fixed_issuer_friction(data, f)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    n, a = DEMAND / 18.75, DEMAND
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["successful_txn_count"] == round(n * (1 - f))
    assert abs(_amount(spend["successful_total_amount"]) - a * (1 - f)) < 0.01


@pytest.mark.asyncio
async def test_half_balance_halves_the_authorized_quantity_everywhere(tmp_path):
    """Criterion 11."""
    f = 0.2
    data = _dual_world(loads_per_month=0, opening_balance=DEMAND / 2)
    _fixed_issuer_friction(data, f)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    n, a = DEMAND / 18.75, DEMAND
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "success"
    assert abs(_amount(spend["successful_total_amount"]) - a * (1 - f) * 0.5) < 0.01
    assert spend["successful_txn_count"] == round(n * (1 - f) * 0.5)
    snap = eng.build_snapshot()
    for vid, pid in ROUTE:
        prod = snap["vendors"][vid]["products"][pid]
        assert prod["authorized_transact_count"] == spend["successful_txn_count"], (vid, pid)
        assert abs(_amount(prod["authorized_transact_amount"]) - a * (1 - f) * 0.5) < 0.01


@pytest.mark.asyncio
async def test_empty_balance_gets_no_spend_and_a_short_balance_declines_the_rest(tmp_path):
    """Criterion 12, Stage 5 form: an instrument with no available balance
    receives no Spend at all (no draw either); a balance short of a later
    need is declined with INSUFFICIENT_BALANCE after the friction draw."""
    broke = _dual_world(loads_per_month=0, opening_balance=0.0)
    _product(broke, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    eng_b = _engine_for(_write(tmp_path, broke, "broke.yaml"))
    ev_b = await _run_ticks(eng_b, 1)
    assert _outcomes(ev_b, "Spend", tick=1) == [] and _outcomes(ev_b, "Return", tick=1) == []
    assert _intents(ev_b, root_kind="Spend") == []

    # Two needs of 45,000; the balance covers the first and nothing of the second.
    short = _dual_world(loads_per_month=0, opening_balance=DEMAND / 2)
    _pop(short)["spending_needs"] = [
        dict(ONE_NEED, share=0.5),
        dict(ONE_NEED, category="fnb", share=0.5),
    ]
    _pop(short)["refund_to_purchase_ratio"] = 0.0
    rich = copy.deepcopy(short)
    _link(rich)["opening_balance"] = 1_000_000.0
    eng_s = _engine_for(_write(tmp_path, short, "short.yaml"))
    eng_r = _engine_for(_write(tmp_path, rich, "rich.yaml"))
    ev_s = await _run_ticks(eng_s, 1)
    await _run_ticks(eng_r, 1)
    spends = {o["category"]: o for o in _outcomes(ev_s, "Spend", tick=1)}
    assert spends["grocery"]["status"] == "success"
    assert spends["fnb"]["status"] == "failure"
    assert spends["fnb"]["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"
    root = _intents(ev_s, tick=1, root_kind="Spend", intent_stage="original_incoming", category="fnb")[0]
    assert root["status"] == "rejected" and root["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"
    # The rich run makes exactly the same draws (onboarding + both friction draws).
    assert eng_s.model.random.getstate() == eng_r.model.random.getstate()


@pytest.mark.asyncio
async def test_authorization_lowers_available_balance_until_clearing(tmp_path):
    """Criterion 13. The settled opening balance stands in for the load."""
    data = _dual_world(loads_per_month=0, withdraws_per_month=30)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    opening = _balance(eng)
    events = await _run_ticks(eng, 1)
    authorized = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    withdrawn = _amount(_outcomes(events, "Withdraw", tick=1)[0]["successful_total_amount"])
    assert authorized > 0 and withdrawn > 0
    # The withdrawal took everything that was not held.
    assert abs(withdrawn - (opening - authorized)) < 0.011
    issuer = _issuer(eng)
    # Stage 5: the row falls when the issuer has paid the rail, in the same tick.
    assert abs(issuer.instrument_balance("pop_main") - authorized) < 0.011
    assert abs(issuer.held_for_pop("pop_main") - authorized) < 0.01
    assert issuer.available_balance("pop_main") < 0.011
    link = _snap_link(eng)
    assert abs(_amount(link["held_amount"]) - authorized) < 0.01
    assert _amount(link["available_balance"]) < 0.011
    assert _pop_agent(eng).own_funds == pytest.approx(withdrawn, abs=0.011)


@pytest.mark.asyncio
async def test_clearing_moves_cleared_amount_from_pop_balance_to_settlement(tmp_path):
    """Criterion 14."""
    data = _dual_world(loads_per_month=0)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    authorized = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    settlement_before = _settlement_claim(eng)
    balance_before = _balance(eng)
    events2 = await _run_ticks(eng, 1)
    debit = _transfers(events2, tick=2, trigger_id="Purchase-Clearing-Issuer")
    assert len(debit) == 1 and debit[0]["status"] == "executed" and debit[0]["pop_id"] == "pop_main"
    assert _amount(debit[0]["amount"]) == round(authorized, 2)
    assert "pop_main" in debit[0]["source_container_path"]
    assert abs(_balance(eng) - (balance_before - authorized)) < 0.011
    settlement_after = _settlement_claim(eng)

    def is_claim(path: str) -> bool:
        return ISSUER[1] in path and path.endswith("[settlement]")

    others = sum((_amount(t["amount"]) if is_claim(t["destination_container_path"])
                  else -_amount(t["amount"]))
                 for t in _transfers(events2, tick=2, status="executed")
                 if t["trigger_id"] != "Purchase-Clearing-Issuer"
                 and (is_claim(t["source_container_path"])
                      or is_claim(t["destination_container_path"])))
    assert abs(settlement_after - settlement_before - authorized - others) < 0.011

    # A single_message spend moves the money in its own tick.
    eng_s = _engine_for(_write(tmp_path, _single_world(), "s.yaml"))
    ev = await _run_ticks(eng_s, 1)
    spend = _outcomes(ev, "Spend", tick=1, pop_id="pop_qr")[0]
    debit = _transfers(ev, tick=1, trigger_id="Purchase-Clearing-Issuer")
    assert len(debit) == 1 and debit[0]["pop_id"] == "pop_qr"
    assert _amount(debit[0]["amount"]) == _amount(spend["successful_total_amount"])


@pytest.mark.asyncio
async def test_return_credits_the_balance_when_its_money_moves_and_is_never_balance_checked(tmp_path):
    """Criterion 15."""
    data = _single_world()
    _pop(data, "pop_qr")["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data, "s.yaml"))
    ev = await _run_ticks(eng, 1)
    ret = _outcomes(ev, "Return", tick=1)[0]
    credit = _transfers(ev, tick=1, trigger_id="Refund-Clearing-Issuer")
    assert len(credit) == 1 and credit[0]["destination_container_ref"] == CUSTOMER_FUNDS
    assert credit[0]["pop_id"] == "pop_qr"
    assert _amount(credit[0]["amount"]) == _amount(ret["successful_total_amount"])

    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    eng2 = _engine_for(_write(tmp_path, data, "d.yaml"))
    ev1 = await _run_ticks(eng2, 1)
    assert _transfers(ev1, tick=1, trigger_id="Refund-Clearing-Issuer") == []
    ev2 = await _run_ticks(eng2, 1)
    ret = _outcomes(ev1, "Return", tick=1)[0]
    credit = _transfers(ev2, tick=2, trigger_id="Refund-Clearing-Issuer")
    assert len(credit) == 1 and _amount(credit[0]["amount"]) == _amount(ret["successful_total_amount"])

    # A Return is never checked against the balance: with the balance exactly
    # equal to the spend demand, the Spend takes it all and the Return still passes.
    data = _dual_world(loads_per_month=0, opening_balance=DEMAND)
    _pop(data)["refund_to_purchase_ratio"] = 0.1
    eng3 = _engine_for(_write(tmp_path, data, "e.yaml"))
    ev = await _run_ticks(eng3, 1)
    spend = _outcomes(ev, "Spend", tick=1)[0]
    assert abs(_amount(spend["successful_total_amount"]) - DEMAND) < 0.01
    assert _issuer(eng3).available_balance("pop_main") < 0.011
    ret = _outcomes(ev, "Return", tick=1)[0]
    assert ret["status"] == "success" and ret["failed_txn_count"] == 0


@pytest.mark.asyncio
async def test_two_pops_on_one_instrument_have_separate_balances(tmp_path):
    """Criterion 16."""
    data = _fixture_data()
    _link(data, "pop_qr").update({"loads_per_month": 0, "opening_balance": 0.0})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    assert _balance(eng, "pop_main") > 0 and _balance(eng, "pop_qr") == 0.0
    # Stage 5: an empty balance is no share of wallet, so pop_qr emits no Spend.
    assert _outcomes(events, "Spend", pop_id="pop_qr") == []
    main_spends = _outcomes(events, "Spend", pop_id="pop_main")
    assert main_spends and all(o["status"] == "success" for o in main_spends)
    rows = [c for c in eng.build_snapshot()["containers"] if c["container_ref"] == CUSTOMER_FUNDS]
    assert {c["pop_id"] for c in rows} == {"pop_main", "pop_qr"}
    assert all("pop_main" in c["path"] or "pop_qr" in c["path"] for c in rows)
    issuer = _issuer(eng)
    assert abs(issuer.customer_balance_amount - _balance(eng, "pop_main")) < 0.001


@pytest.mark.asyncio
async def test_spend_whose_route_misses_the_instrument_is_rejected(tmp_path):
    """Criterion 17."""
    data = _dual_world()
    entry = next(i for i in _profile(data, "processor_services_pipeline")["transaction_intents"]
                 if i["intent_id"] == "Purchase-Authorization-Processor")
    entry["destinations"][0]["destination_role"] = "self_product"
    path = _write(tmp_path, data)
    _, warns = load_config(path)
    assert "W_SPEND_ROUTE_MISSES_INSTRUMENT" in {w.code for w in warns}
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "failure" and spend["reason_code"] == "INSTRUMENT_NOT_ON_ROUTE"
    assert _outcomes(events, "Return", tick=1) == []
    for vid, pid in ROUTE:
        prod = eng.build_snapshot()["vendors"][vid]["products"][pid]
        assert prod["authorized_transact_count"] == 0 and prod["successful_transact_count"] == 0
    assert _issuer(eng).held_amount == 0.0

    # No pipeline section: Pops onboard; with no balance container the card
    # has no share of wallet, so nothing is spent through it.
    data = _dual_world(opening_balance=0.0, loads_per_month=0)
    _own_funds(data, 10.0, 0.0)
    del data["pipeline"]
    for v in data["world"]["vendor_agents"]:
        for p in v["products"]:
            p.pop("pipeline_profile_id", None)
            p.pop("pipeline_role_bindings", None)
            p.pop("balance_container_ref", None)
            for key in ("claims", "settlement_claim_ref", "fee_claim_ref"):
                p.pop(key, None)
    # A custodian needs a profile; a world without a pipeline has no bank.
    data["world"]["vendor_agents"] = [
        v for v in data["world"]["vendor_agents"]
        if not any(p["product_class"] == "CustodianProduct" for p in v["products"])]
    path = _write(tmp_path, data, "nopipe.yaml")
    cfg, warns = load_config(path)
    assert cfg.pipeline is None
    eng2 = _engine_for(path)
    ev = await _run_ticks(eng2, 2)
    assert any(o["status"] == "accepted" for o in _outcomes(ev, "Onboard"))
    assert _outcomes(ev, "Spend") == [] and _absorbed(ev, tick=1) > 0
    assert _intents(ev) == [], "no executable pipeline: no intent events"
    assert eng2.model.vendors[ISSUER[0]].products[ISSUER[1]].onboarded_pop_count > 0


# ================================================================ withdraw (18)

@pytest.mark.asyncio
async def test_withdraw_empties_the_balance_and_quietly_stops_the_spend(tmp_path):
    """Criterion 18, Stage 5 form: the Withdraw stays addressed to the issuer;
    the row falls and own funds rise through the issuer-rail-Pop demands."""
    data = _dual_world(loads_per_month=0, opening_balance=20000.0, withdraws_per_month=15)
    _pop(data)["daily_active"] = 0.05           # demand 11,250 is held; 8,750 stays available
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    events = await _run_ticks(eng, 1)
    spend = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    withdraw = _outcomes(events, "Withdraw", tick=1)[0]
    available_after_spend = 20000.0 - spend
    assert withdraw["status"] == "success"
    assert abs(_amount(withdraw["successful_total_amount"]) - available_after_spend * 0.5) < 0.011
    assert (withdraw["vendor_id"], withdraw["product_id"]) == ISSUER
    assert pop.own_funds == pytest.approx(_amount(withdraw["successful_total_amount"]), abs=0.011)
    xfer = _transfers(events, tick=1, trigger_id="sd_withdraw_issuer_to_rail")
    assert len(xfer) == 1 and xfer[0]["source_container_ref"] == CUSTOMER_FUNDS
    assert xfer[0]["pop_id"] == "pop_main"
    paid = {r["settlement_demand_id"] for r in _events(events, "settlement_resolution_event", tick=1)
            if r["final_status"] == "paid"}
    assert {"sd_withdraw_issuer_to_rail", "sd_withdraw_rail_to_pop"} <= paid
    onboarded_t1 = pop.products[ISSUER[0]][ISSUER[1]].onboarded_count
    # Keep withdrawing: the balance runs dry and onboarding never falls.
    more = await _run_ticks(eng, 20)
    assert _balance(eng) < 1.0
    assert pop.products[ISSUER[0]][ISSUER[1]].onboarded_count >= onboarded_t1
    last_spends = _outcomes(more, "Spend", tick=21)
    assert all(_amount(o["successful_total_amount"]) < 1.0 for o in last_spends), "nothing left to spend"


# ================================================================ lifecycle intents (19-22)

@pytest.mark.asyncio
async def test_onboard_is_a_root_intent_with_population_count_and_zero_amount(tmp_path):
    """Criterion 19."""
    data = _fixture_data()
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.1, "max": 0.1}
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    roots = _intents(events, tick=1, root_kind="Onboard", intent_stage="original_incoming")
    assert [r["pop_id"] for r in roots] == ["pop_main", "pop_qr"], "Pops in sorted order, one Onboard each"
    for root in roots:
        assert root["intent_id"] == "Onboard" and root["product_id"] == ISSUER[1]
        assert _amount(root["amount"]) == 0.0 and "message_kind" not in root
        pop_count = eng.model.pops[root["pop_id"]].pop_count
        assert root["txn_count"] == round(pop_count * 0.05 * 0.9), "count is population after friction"
    legs = _intents(events, tick=1, root_kind="Onboard", intent_stage="routed_outgoing")
    assert [l["intent_id"] for l in legs] == ["Card-Issue", "Card-Issue"]
    assert all(l["destination_product_id"] == PROCESSOR[1] and _amount(l["amount"]) == 0.0 for l in legs)
    onboard = _outcomes(events, "Onboard", tick=1, pop_id="pop_main")[0]
    assert onboard["action_type"] == "Onboard" and onboard["intent_kind"] == "Onboard"
    assert onboard["accepted_pop_count"] == round(10000 * 0.05 * 0.9)
    assert onboard["rejected_pop_count"] == round(10000 * 0.05 * 0.1)
    assert (onboard["vendor_id"], onboard["product_id"]) == ISSUER
    assert eng.model.vendors[ISSUER[0]].products[ISSUER[1]].onboarded_pop_count == pytest.approx(
        10000 * 0.05 * 0.9 + 2000 * 0.05 * 0.9)
    assert _transfers(events, tick=1, trigger_id="Onboard") == [], "an Onboard moves no money"


@pytest.mark.asyncio
async def test_closed_processor_fails_onboarding_through_the_card_issue_leg(tmp_path):
    """Criterion 20."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    eng.model.vendors[PROCESSOR[0]].products[PROCESSOR[1]].close_transacting()
    events = await _run_ticks(eng, 1)
    onboard = _outcomes(events, "Onboard", tick=1)[0]
    assert onboard["status"] == "rejected"
    assert onboard["reason_code"] == "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
    assert onboard["accepted_pop_count"] == 0 and onboard["rejected_pop_count"] == 500
    assert _pop_agent(eng).products[ISSUER[0]][ISSUER[1]].onboarded_count == 0
    assert _issuer(eng).onboarded_pop_count == 0
    assert all(i["status"] == "rejected" for i in _intents(events, tick=1, root_kind="Onboard"))


@pytest.mark.asyncio
async def test_card_issue_fee_bills_the_issuer_once_per_onboarded_unit(tmp_path):
    """Criterion 21."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 1)
    onboard = _outcomes(events, "Onboard", tick=1)[0]
    fees = _events(events, "fee_accrual_event", tick=1, fee_id="fee_processor_card_issue")
    assert len(fees) == 1
    fee = fees[0]
    assert fee["trigger_id"] == "Card-Issue" and fee["product_id"] == PROCESSOR[1]
    assert fee["txn_count_basis"] == onboard["accepted_pop_count"]
    assert fee["payer_agent_id"] == ISSUER[0] and fee["payer_product_id"] == ISSUER[1]
    assert abs(_amount(fee["fee_amount"]) - 0.5 * onboard["accepted_pop_count"]) < 0.01
    assert _amount(fee["amount_basis"]) == 0.0


@pytest.mark.asyncio
async def test_no_offboard_exists_and_onboarded_count_never_falls(tmp_path):
    """Criterion 22."""
    data = _dual_world(loads_per_month=0, opening_balance=100.0, withdraws_per_month=30)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 6)
    assert not any("Offboard" in (e["data"].get("intent_kind") or "") or
                   "Offboard" in (e["data"].get("intent_id") or "") for e in events)
    assert all(o["intent_kind"] in ROOT_IDS | {"Absorb"} for o in _outcomes(events))
    counts = [p["product_links"][0]["onboarded_count"]
              for p in (e["data"]["pops"]["pop_main"] for e in events if e["event"] == "state_snapshot")]
    assert counts == sorted(counts) and counts[-1] > counts[0]
    from engine.agents.pop import GenericPop
    assert not hasattr(GenericPop, "Offboard")


# ================================================================ conservation (23-24)

@pytest.mark.asyncio
async def test_money_is_conserved_every_tick(tmp_path):
    """Criterion 23, Stage 5 form: Δ(every container) = income."""
    data = _fixture_data()
    _own_funds(data, 10.0, 3.0)
    _own_funds(data, 5.0, 2.0, "pop_qr")
    _link(data, "pop_main").update({"withdraws_per_month": 3, "opening_balance": 50000.0})
    _link(data, "pop_qr").update({"opening_balance": 5000.0})
    _product(data, *CHANNEL)["capture_rate"] = 0.8
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.2}
    eng = _engine_for(_write(tmp_path, data))
    total = _total_money(eng)
    seen: list[dict] = []
    for tick in range(1, 7):
        events = await _run_ticks(eng, 1)
        seen.extend(events)
        income = _amount(_commits(events)[tick]["income_amount"])
        new_total = _total_money(eng)
        assert (new_total - total) == pytest.approx(income, abs=0.01), f"tick {tick}"
        total = new_total
    assert _outcomes(seen, "Load") and _outcomes(seen, "Withdraw") and _absorbed(seen) > 0


@pytest.mark.asyncio
async def test_customer_funds_have_no_opening_balance_and_nothing_is_spent_before_a_load(tmp_path):
    """Criterion 24."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg); eng.state_from_idle()
    rows = [c for c in eng.build_snapshot()["containers"] if c["container_ref"] == CUSTOMER_FUNDS]
    assert rows and all(c["opening_balance"] == 0.0 and c["current_balance"] == 0.0 for c in rows)
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    for link in _pop(data)["product_links"]:
        link["loads_per_month"] = 0
    eng2 = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng2, 2)
    # Stage 5: with no balance anywhere the cards have no share of wallet, so
    # no Spend is emitted; nothing touches a customer-funds row.
    assert _outcomes(events, "Spend") == [] and _outcomes(events, "Load") == []
    assert all(CUSTOMER_FUNDS not in (t["source_container_ref"], t["destination_container_ref"])
               for t in _transfers(events))
    assert _absorbed(events, tick=1) > 0


# ================================================================ determinism and observability (25-28)

@pytest.mark.asyncio
async def test_determinism_with_two_pops_and_two_competing_instruments(tmp_path):
    """Criterion 25."""
    data = _fixture_data()
    _own_funds(data, 2.0, 1.0)
    _link(data).update({"opening_balance": 0.0})
    _add_second_card(data, withdraws_per_month=6, opening_balance=0.0)
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.0, "max": 0.3}
    path = _write(tmp_path, data)

    async def signature() -> list[tuple]:
        eng = _engine_for(path)
        events = await _run_ticks(eng, 5)
        return [(e["event"], tuple(sorted((k, str(v)) for k, v in e["data"].items()
                                          if k != "committed_at")))
                for e in events if e["event"] not in ("tick_intake_window_opened",)]

    a = await signature()
    b = await signature()
    assert a == b
    assert any(e[0] == "action_outcome" and ("intent_kind", "Load") in e[1]
               and ("instrument_product_id", "prod_prepaid_beta") in e[1] for e in a)


@pytest.mark.asyncio
async def test_outcome_intent_kinds_are_the_five_root_ids(tmp_path):
    """Criterion 26 (plus the `Absorb` outcome kind of Stage 4)."""
    data = _fixture_data()
    _own_funds(data, 10.0, 2.0)
    _pop(data)["daily_active"] = 0.05       # leaves something to withdraw after the spend
    _link(data, "pop_main").update({"withdraws_per_month": 3, "opening_balance": 0.0})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    kinds = {o["intent_kind"] for o in _outcomes(events)}
    assert kinds == ROOT_IDS | {"Absorb"}
    for o in _outcomes(events):
        assert o["action_type"] in ("Onboard", "Transact")
        assert (o["action_type"] == "Onboard") == (o["intent_kind"] == "Onboard")


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_stage3_fields(tmp_path):
    """Criterion 27 (spec 52 §Stage 3, with the Stage 5 Load addressing)."""
    data = _fixture_data()
    _own_funds(data, 10.0, 2.0)
    _pop(data)["daily_active"] = 0.05       # leaves something to withdraw after the spend
    _link(data, "pop_main").update({"withdraws_per_month": 3, "opening_balance": 0.0})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    for o in _outcomes(events):
        if o["intent_kind"] in ("Onboard", "Withdraw"):
            assert (o["vendor_id"], o["product_id"]) == ISSUER
            assert (o["instrument_vendor_id"], o["instrument_product_id"]) == ISSUER
        if o["intent_kind"] == "Load":
            assert (o["vendor_id"], o["product_id"]) == RAIL
            assert (o["instrument_vendor_id"], o["instrument_product_id"]) == ISSUER
        if o["intent_kind"] == "Onboard":
            assert o["accepted_pop_count"] + o["rejected_pop_count"] > 0
    for i in _intents(events):
        if i["root_kind"] in ("Onboard", "Load", "Withdraw"):
            assert "message_kind" not in i and "root_tick_id" in i
        else:
            assert "message_kind" in i
    assert {i["root_kind"] for i in _intents(events)} == ROOT_IDS
    snap = eng.build_snapshot()
    pop = snap["pops"]["pop_main"]
    assert "own_funds" in pop and pop["own_funds"]["currency"] == "USD"
    link = pop["product_links"][0]
    for key in ("instrument_balance", "available_balance", "held_amount", "load_target_amount"):
        assert key in link and link[key]["currency"] == "USD", key
    assert link["loads_per_month"] == 30 and link["withdraws_per_month"] == 3
    issuer = snap["vendors"][ISSUER[0]]["products"][ISSUER[1]]
    assert "customer_balance_amount" in issuer and "held_amount" in issuer
    rows = [c for c in snap["containers"] if c["container_ref"] == CUSTOMER_FUNDS]
    assert {c["pop_id"] for c in rows} == {"pop_main", "pop_qr"}
    assert all(c["pop_id"] is None for c in snap["containers"] if c["container_ref"] != CUSTOMER_FUNDS)
    for commit in _commits(events).values():
        for key in ("income_amount", "loaded_amount", "withdrawn_amount", "loaded_count", "withdrawn_count"):
            assert key in commit, key
    assert _amount(_commits(events)[2]["withdrawn_amount"]) > 0
    last_snapshot = [e["data"] for e in events if e["event"] == "state_snapshot"][-1]
    assert set(last_snapshot["pops"]["pop_main"].keys()) == set(pop.keys())


@pytest.mark.asyncio
async def test_counts_are_integers_and_amounts_at_scale_on_every_stage3_field(tmp_path):
    """Criterion 28."""
    data = _fixture_data()
    _own_funds(data, 10.0, 2.0)
    _link(data, "pop_main").update({"withdraws_per_month": 3.9, "opening_balance": 0.0})
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.07, "max": 0.13}
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.07, "max": 0.13}
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)

    def at_scale(v) -> bool:
        return isinstance(v, dict) and len(v["amount"].split(".")[1]) == 2

    for o in _outcomes(events):
        for key in ("accepted_pop_count", "rejected_pop_count", "successful_txn_count", "failed_txn_count"):
            assert isinstance(o[key], int)
        for key in ("successful_total_amount", "failed_total_amount"):
            assert at_scale(o[key])
    for i in _intents(events):
        assert isinstance(i["txn_count"], int) and at_scale(i["amount"])
    snap = eng.build_snapshot()
    pop = snap["pops"]["pop_main"]
    assert at_scale(pop["own_funds"])
    for link in pop["product_links"]:
        assert isinstance(link["onboarded_count"], int)
        for key in ("instrument_balance", "available_balance", "held_amount", "load_target_amount"):
            assert at_scale(link[key]), key
    for v in snap["vendors"].values():
        for p in v["products"].values():
            if "customer_balance_amount" in p:
                assert at_scale(p["customer_balance_amount"])
    for commit in _commits(events).values():
        for key, value in commit.items():
            if key.endswith("_count"):
                assert isinstance(value, int), key
            elif key.endswith("_amount"):
                assert at_scale(value), key
    assert isinstance(_pop_agent(eng).own_funds, float)
    assert isinstance(_balance(eng), float)


# ================================================================ delivery (33)

@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=["default_config", "fixture"])
def test_world_builder_handles_context_scoped_containers_and_own_funds(path):
    """Criterion 33."""
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    body = path.read_text(encoding="utf-8")
    validation = validate_yaml_string(body).to_dict()
    assert validation["errors"] == [], validation["errors"]
    normalized = normalize_yaml_string(body).to_dict()
    from engine.config.loader import load_config_from_string
    cfg, _ = load_config_from_string(normalized["normalized_yaml"])
    assert all(p.own_funds.opening_amount >= 0 for p in cfg.world.pops)
    report = analyze_yaml_string(body)
    assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]
    text = str([d.to_dict() for d in report.unresolved_refs]) + str(report.to_dict().get("diagnostics", ""))
    assert "ctx.pop" not in text
    issuer_view = next(v for v in report.pipeline_views if v.profile_id == "prepaid_card_pipeline")
    labels = {n.label for n in issuer_view.nodes if n.kind == "pv_intent"}
    assert {"Withdraw", "Onboard"} <= labels
    rail_view = next(v for v in report.pipeline_views if v.profile_id == "funding_rail_pipeline")
    assert "Load" in {n.label for n in rail_view.nodes if n.kind == "pv_intent"}
