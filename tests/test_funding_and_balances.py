"""Funding and balances, Stage 3 of ADR-0005 (handoff 79, acceptance criteria 1-28).

Specs: 33 §Stage 3 — issuer-directed intents and balances, 31 §Stage 3
contracts, 32 §Consumer funds, 40 §Stage 3, 50 §Stage 3, 52 §Stage 3.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing):
    pop_main --Spend / Return--> card channel (dual_message, delay 1)
    pop_qr   --Spend / Return--> QR channel   (single_message)
    both hold prod_prepaid_alpha; Load / Withdraw go to the issuer and on to
    the funding rail; Onboard goes to the issuer and on to the processor.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest
import yaml as pyyaml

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
    "E_POP_OWN_FUNDS_INVALID", "E_POP_LINK_AMOUNT_INVALID", "E_RATE_OUT_OF_RANGE",
    "E_AMOUNT_CURRENCY_WITHOUT_MONEY", "E_AMOUNT_CURRENCY_MISMATCH",
    "E_BALANCE_CONTAINER_INVALID", "E_CONTEXT_CONTAINER_MISUSE", "E_POP_FUNDS_REF_INVALID",
    "E_OPENING_BALANCE_WITHOUT_CONTAINER", "E_PIPELINE_INTENT_ID_RESERVED",
}
STAGE3_WARNING_CODES = {"W_INSTRUMENT_NO_BALANCE_CONTAINER", "W_BALANCE_NOT_FUNDED",
                        "W_POP_NEVER_LOADS", "W_SPEND_ROUTE_MISSES_INSTRUMENT"}


# ---------------------------------------------------------------- helpers

def _fixture_data() -> dict:
    return pyyaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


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
    p.write_text(pyyaml.dump(data), encoding="utf-8")
    return p


def _engine_for(path: Path) -> SimulationEngine:
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    return eng


async def _drain(q: asyncio.Queue, timeout: float = 0.1) -> list[dict]:
    out = []
    while True:
        try:
            out.append(await asyncio.wait_for(q.get(), timeout=timeout))
        except asyncio.TimeoutError:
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
    return _events(events, "value_transfer_event", tick, **where)


def _commits(events: list[dict]) -> dict[int, dict]:
    return {e["data"]["tick_id"]: e["data"] for e in events if e["event"] == "tick_committed"}


def _absorbed(events: list[dict], tick: int | None = None, pop_id: str | None = None) -> float:
    """Stage 4 (handoff 80): the amount MAL absorbed out of own funds. Own-funds
    identities of Stage 3 hold net of it."""
    return sum(_amount(o["successful_total_amount"])
               for o in _outcomes(events, "Absorb", tick=tick, pop_id=pop_id))


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _issuer(eng: SimulationEngine, key=ISSUER):
    return eng.model.vendors[key[0]].products[key[1]]


def _pop_agent(eng: SimulationEngine, pop_id: str = "pop_main"):
    return eng.model.pops[pop_id]


def _balance(eng: SimulationEngine, pop_id: str = "pop_main", key=ISSUER) -> float:
    return _issuer(eng, key).instrument_balance(pop_id)


def _total_money(eng: SimulationEngine) -> float:
    """Spec 32 §Conservation: Pop own funds + every value container."""
    return (sum(p.own_funds for p in eng.model.pops.values())
            + sum(c.current_balance for c in eng._pipeline_executor.balance_store.iter_containers()))


def _snap_link(eng: SimulationEngine, pop_id: str = "pop_main", product_id: str = ISSUER[1]) -> dict:
    pop = eng.build_snapshot()["pops"][pop_id]
    return next(l for l in pop["product_links"] if l["product_id"] == product_id)


# ================================================================ config and validation (1-3)

def test_default_config_has_stage3_shape_and_no_stage3_warnings():
    """Criteria 1 and 29."""
    cfg, warns = load_config(DEFAULT_CONFIG)
    assert {w.code for w in warns} & STAGE3_WARNING_CODES == set()
    pop = cfg.world.pops[0]
    assert pop.own_funds.opening_amount > 0 and pop.own_funds.daily_income > 0
    link = pop.product_links[0]
    assert link.load_target_amount > 0 and link.daily_load > 0 and link.opening_balance == 0
    issuer = next(p for v in cfg.world.vendor_agents for p in v.products
                  if p.product_class == "RetailPayment-Card-Prepaid")
    assert issuer.balance_container_ref == CUSTOMER_FUNDS
    profile = next(p for p in cfg.pipeline.pipeline_profiles
                   if p.pipeline_profile_id == issuer.pipeline_profile_id)
    container = next(c for c in profile.value_container_construction if c.container_ref == CUSTOMER_FUNDS)
    assert "{ctx.pop}" in container.path_pattern
    assert {i.intent_id for i in profile.transaction_intents} >= {"Load", "Withdraw", "Onboard"}
    assert not any(ob.container_ref == CUSTOMER_FUNDS
                   for ob in issuer.pipeline_role_bindings.value_container_balances)
    rail = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_id == RAIL[1])
    assert rail.product_class == "SinkProduct"
    rules = {(r.trigger_id, r.source_container_ref, r.destination_container_ref)
             for r in profile.asset_transfer_rules}
    assert ("Load", "ctx.pop.own_funds", CUSTOMER_FUNDS) in rules
    assert ("Withdraw", CUSTOMER_FUNDS, "ctx.pop.own_funds") in rules


def _case_own_funds_missing(d):
    del _pop(d)["own_funds"]


def _case_income_negative(d):
    _pop(d)["own_funds"]["daily_income"] = -1


def _case_target_negative(d):
    _link(d)["load_target_amount"] = -5


def _case_opening_negative(d):
    _link(d)["opening_balance"] = -1


def _case_daily_load_out_of_range(d):
    _link(d)["daily_load"] = 1.5


def _case_daily_withdraw_out_of_range(d):
    _link(d)["daily_withdraw"] = -0.1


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
    _product(d, *ISSUER)["balance_container_ref"] = "settlement_funds_container"


def _case_scoped_container_seeded(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["value_container_balances"].append(
        {"container_ref": CUSTOMER_FUNDS, "opening_amount": 100.0, "currency": "USD"})


def _case_scoped_container_as_payment_source(d):
    _profile(d, "prepaid_card_pipeline")["settlement_payment_policies"][0]["source_container_ref"] = CUSTOMER_FUNDS


def _case_own_funds_both_sides(d):
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if r["trigger_id"] == "Load")
    rule["destination_container_ref"] = "ctx.pop.own_funds"


def _case_own_funds_not_same_day(d):
    rule = next(r for r in _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"]
                if r["trigger_id"] == "Load")
    rule["value_date_policy"] = "next_day_plus_x"
    rule["value_date_offset_days"] = 1


def _case_own_funds_as_container(d):
    _profile(d, "prepaid_card_pipeline")["value_container_construction"].append(
        {"container_ref": "ctx.pop.own_funds", "path_pattern": "[Own][{ctx.pop}]"})


def _case_opening_balance_without_container(d):
    del _product(d, *ISSUER)["balance_container_ref"]
    _link(d)["opening_balance"] = 100.0


def _case_outgoing_is_load(d):
    _profile(d, "acquiring_pipeline")["transaction_intents"][0]["destinations"][0][
        "outgoing_intent_id"] = "Load"


HARD_ERROR_CASES = [
    ("E_POP_OWN_FUNDS_INVALID", _case_own_funds_missing),
    ("E_POP_OWN_FUNDS_INVALID", _case_income_negative),
    ("E_POP_LINK_AMOUNT_INVALID", _case_target_negative),
    ("E_POP_LINK_AMOUNT_INVALID", _case_opening_negative),
    ("E_RATE_OUT_OF_RANGE", _case_daily_load_out_of_range),
    ("E_RATE_OUT_OF_RANGE", _case_daily_withdraw_out_of_range),
    ("E_AMOUNT_CURRENCY_WITHOUT_MONEY", _case_money_object_without_money),
    ("E_AMOUNT_CURRENCY_MISMATCH", _case_currency_mismatch),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_on_sink),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_unknown),
    ("E_BALANCE_CONTAINER_INVALID", _case_balance_container_not_scoped),
    ("E_CONTEXT_CONTAINER_MISUSE", _case_scoped_container_seeded),
    ("E_CONTEXT_CONTAINER_MISUSE", _case_scoped_container_as_payment_source),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_both_sides),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_not_same_day),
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
    data = _dual_world()
    del _product(data, *ISSUER)["balance_container_ref"]
    _, warns = load_config(_write(tmp_path, data, "a.yaml"))
    assert "W_INSTRUMENT_NO_BALANCE_CONTAINER" in {w.code for w in warns}

    data = _dual_world()
    prof = _profile(data, "prepaid_card_pipeline")
    prof["asset_transfer_rules"] = [r for r in prof["asset_transfer_rules"] if r["trigger_id"] != "Load"]
    _, warns = load_config(_write(tmp_path, data, "b.yaml"))
    assert "W_BALANCE_NOT_FUNDED" in {w.code for w in warns}

    data = _dual_world(daily_load=0.0)
    cfg, warns = load_config(_write(tmp_path, data, "c.yaml"))
    assert "W_POP_NEVER_LOADS" in {w.code for w in warns}
    assert cfg.pipeline.is_runtime


# ================================================================ own funds and load (4-9)

@pytest.mark.asyncio
async def test_own_funds_start_and_income_before_load(tmp_path):
    """Criterion 4."""
    data = _dual_world()
    _pop(data)["own_funds"] = {"opening_amount": 10.0, "daily_income": 2.0}
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    assert pop.own_funds == 10000 * 10.0
    events = await _run_ticks(eng, 1)
    loaded = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", tick=1))
    assert loaded > 0
    # Income (10000 x 2) lands before the Load: own funds = start + income - loaded
    # - what MAL absorbed from the population still on it (Stage 4).
    assert abs(pop.own_funds - (100000.0 + 20000.0 - loaded - _absorbed(events, tick=1))) < 0.01
    assert _amount(_commits(events)[1]["income_amount"]) == 20000.0
    assert abs(_amount(_commits(events)[1]["loaded_amount"]) - loaded) < 0.01


@pytest.mark.asyncio
async def test_load_request_follows_target_gap_and_zero_is_not_emitted(tmp_path):
    """Criterion 5."""
    data = _dual_world(load_target_amount=100.0, daily_load=0.25)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    onboarded = _pop_agent(eng).products[ISSUER[0]][ISSUER[1]].onboarded_count
    load = _outcomes(events, "Load", tick=1)[0]
    expected = onboarded * 100.0 * 0.25   # available balance was zero
    assert abs(_amount(load["successful_total_amount"]) - expected) < 0.01
    assert load["successful_txn_count"] == round(onboarded * 0.25)
    # Tick 2: the gap shrinks by what is already available.
    events2 = await _run_ticks(eng, 1)
    load2 = _outcomes(events2, "Load", tick=2)[0]
    onboarded2 = _pop_agent(eng).products[ISSUER[0]][ISSUER[1]].onboarded_count
    assert _amount(load2["successful_total_amount"]) < onboarded2 * 100.0 * 0.25

    data = _dual_world(daily_load=0.0)
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev = await _run_ticks(eng2, 2)
    assert _outcomes(ev, "Load") == []
    assert _intents(ev, root_kind="Load") == []


@pytest.mark.asyncio
async def test_accepted_load_moves_exactly_its_amount_and_emits_root_leg_and_transfer(tmp_path):
    """Criterion 6."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    pop = _pop_agent(eng)
    before = pop.own_funds + 10000 * pop.daily_income
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    amt = _amount(load["successful_total_amount"])
    assert load["status"] == "success" and load["action_type"] == "Transact"
    assert (load["vendor_id"], load["product_id"]) == ISSUER
    assert (load["instrument_vendor_id"], load["instrument_product_id"]) == ISSUER
    assert load["message_pattern"] is None
    assert abs(before - pop.own_funds - amt - _absorbed(events, tick=1)) < 0.01
    # The clearing of tick 1 has not happened yet: the balance is the load alone.
    assert abs(_balance(eng) - amt) < 0.01
    root = _intents(events, tick=1, root_kind="Load", intent_stage="original_incoming")
    assert len(root) == 1 and root[0]["intent_id"] == "Load" and root[0]["product_id"] == ISSUER[1]
    assert (root[0]["origin_product_id"], root[0]["instrument_product_id"]) == (ISSUER[1], ISSUER[1])
    assert "message_kind" not in root[0]
    leg = _intents(events, tick=1, root_kind="Load", intent_stage="routed_outgoing")
    assert [l["intent_id"] for l in leg] == ["Load-Funding"]
    assert leg[0]["destination_product_id"] == RAIL[1] and leg[0]["status"] == "executed"
    xfer = _transfers(events, tick=1, trigger_id="Load")
    assert len(xfer) == 1 and xfer[0]["status"] == "executed"
    assert xfer[0]["source_container_ref"] == "ctx.pop.own_funds"
    assert xfer[0]["destination_container_ref"] == CUSTOMER_FUNDS
    assert xfer[0]["pop_id"] == "pop_main" and "pop_main" in xfer[0]["destination_container_path"]
    assert _amount(xfer[0]["amount"]) == amt


@pytest.mark.asyncio
async def test_two_instruments_competing_for_own_funds_are_scaled_together(tmp_path):
    """Criterion 7."""
    data = _dual_world()
    _pop(data)["own_funds"] = {"opening_amount": 1.0, "daily_income": 0.0}   # 10,000 in total
    _add_second_card(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    loads = {o["product_id"]: o for o in _outcomes(events, "Load", tick=1)}
    assert set(loads) == {"prod_prepaid_alpha", "prod_prepaid_beta"}
    pop = _pop_agent(eng)
    for pid, vid in (("prod_prepaid_alpha", "vendor_alpha"), ("prod_prepaid_beta", "vendor_beta")):
        onboarded = pop.products[vid][pid].onboarded_count
        requested = onboarded * 100.0   # target gap at daily_load 1.0
        loads[pid]["_requested"] = requested
    factor_a = _amount(loads["prod_prepaid_alpha"]["successful_total_amount"]) / loads["prod_prepaid_alpha"]["_requested"]
    factor_b = _amount(loads["prod_prepaid_beta"]["successful_total_amount"]) / loads["prod_prepaid_beta"]["_requested"]
    assert abs(factor_a - factor_b) < 1e-6 and 0 < factor_a < 1
    # Stage 4 (handoff 80 criterion 7): loads together are limited to the
    # resolved share of own funds, `own_funds x r`; MAL takes the rest.
    total_loaded = sum(_amount(o["successful_total_amount"]) for o in loads.values())
    assert abs(total_loaded - 10000.0 * pop.resolved_share) < 0.02
    assert 0.0 <= pop.own_funds < 0.02, "own funds end at zero, not below"


@pytest.mark.asyncio
async def test_closed_funding_rail_rejects_the_load_and_moves_nothing(tmp_path):
    """Criterion 8."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    eng.model.vendors[RAIL[0]].products[RAIL[1]].close_transacting()
    pop = _pop_agent(eng)
    expected_funds = pop.own_funds + 10000 * pop.daily_income
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "SYNC_SUBDEP_FAILED:TRANSACT_CLOSED"
    assert abs(pop.own_funds - (expected_funds - _absorbed(events, tick=1))) < 0.01
    assert _balance(eng) == 0.0
    assert _transfers(events, tick=1, trigger_id="Load") == []
    assert all(i["status"] == "rejected" for i in _intents(events, tick=1, root_kind="Load"))


@pytest.mark.asyncio
async def test_load_to_instrument_without_balance_container_is_rejected(tmp_path):
    """Criterion 9."""
    data = _dual_world()
    del _product(data, *ISSUER)["balance_container_ref"]
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "NO_BALANCE_CONTAINER"
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["status"] == "failure" and spend["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"


# ================================================================ spend against balance (10-17)

def _fixed_issuer_friction(data: dict, f: float) -> None:
    _product(data, *ISSUER)["transaction_friction"] = {"min": f, "max": f}


@pytest.mark.asyncio
async def test_ample_balance_leaves_spend_quantities_as_in_stage2(tmp_path):
    """Criterion 10."""
    f = 0.2
    data = _dual_world(load_target_amount=1000.0, daily_load=1.0)
    _fixed_issuer_friction(data, f)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    pop = _pop_agent(eng)
    active = pop.products[ISSUER[0]][ISSUER[1]].onboarded_count * pop.daily_active
    n, a = active * pop.daily_transact_count, active * pop.daily_transact_amount
    spend = _outcomes(events, "Spend", tick=1)[0]
    assert spend["successful_txn_count"] == round(n * (1 - f))
    assert abs(_amount(spend["successful_total_amount"]) - a * (1 - f)) < 0.01


@pytest.mark.asyncio
async def test_half_balance_halves_the_authorized_quantity_everywhere(tmp_path):
    """Criterion 11."""
    f = 0.2
    # Zero friction onboarding: 500 onboarded -> demand 500 x 0.4 x 22.5 = 4500.
    data = _dual_world(daily_load=0.0, opening_balance=2250.0)
    _fixed_issuer_friction(data, f)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    pop = _pop_agent(eng)
    active = pop.products[ISSUER[0]][ISSUER[1]].onboarded_count * pop.daily_active
    n, a = active * pop.daily_transact_count, active * pop.daily_transact_amount
    assert abs(a - 4500.0) < 0.01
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
async def test_zero_balance_rejects_spend_but_still_draws_friction(tmp_path):
    """Criterion 12."""
    broke = _dual_world(daily_load=0.0, opening_balance=0.0)
    _product(broke, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    rich = copy.deepcopy(broke)
    _link(rich)["opening_balance"] = 1_000_000.0
    eng_b = _engine_for(_write(tmp_path, broke, "broke.yaml"))
    eng_r = _engine_for(_write(tmp_path, rich, "rich.yaml"))
    ev_b = await _run_ticks(eng_b, 1)
    await _run_ticks(eng_r, 1)
    spend = _outcomes(ev_b, "Spend", tick=1)[0]
    assert spend["status"] == "failure"
    assert spend["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"
    assert _outcomes(ev_b, "Return", tick=1) == []
    root = _intents(ev_b, tick=1, root_kind="Spend", intent_stage="original_incoming")[0]
    assert root["status"] == "rejected" and root["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"
    # The rich run makes exactly the same draws (onboarding + the issuer's
    # friction draw) plus a Return that draws nothing.
    assert eng_b.model.random.getstate() == eng_r.model.random.getstate()


@pytest.mark.asyncio
async def test_authorization_lowers_available_balance_until_clearing(tmp_path):
    """Criterion 13."""
    data = _dual_world(daily_withdraw=1.0)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    loaded = _amount(_outcomes(events, "Load", tick=1)[0]["successful_total_amount"])
    authorized = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    withdrawn = _amount(_outcomes(events, "Withdraw", tick=1)[0]["successful_total_amount"])
    assert authorized > 0 and withdrawn > 0
    # The withdrawal took everything that was not held.
    assert abs(withdrawn - (loaded - authorized)) < 0.011
    issuer = _issuer(eng)
    assert abs(issuer.instrument_balance("pop_main") - authorized) < 0.011
    assert abs(issuer.held_for_pop("pop_main") - authorized) < 0.01
    assert issuer.available_balance("pop_main") < 0.011
    link = _snap_link(eng)
    assert abs(_amount(link["held_amount"]) - authorized) < 0.01
    assert _amount(link["available_balance"]) < 0.011


@pytest.mark.asyncio
async def test_clearing_moves_cleared_amount_from_pop_balance_to_settlement(tmp_path):
    """Criterion 14."""
    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    authorized = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    settlement_before = eng._pipeline_executor.balance_store.balance(ISSUER[1], "settlement_funds_container")
    balance_before = _balance(eng)
    events2 = await _run_ticks(eng, 1)
    debit = _transfers(events2, tick=2, trigger_id="Purchase-Clearing-Issuer")
    assert len(debit) == 1 and debit[0]["status"] == "executed" and debit[0]["pop_id"] == "pop_main"
    assert _amount(debit[0]["amount"]) == round(authorized, 2)
    assert "pop_main" in debit[0]["source_container_path"]
    loaded2 = _amount(_outcomes(events2, "Load", tick=2)[0]["successful_total_amount"])
    assert abs(_balance(eng) - (balance_before - authorized + loaded2)) < 0.011
    settlement_after = eng._pipeline_executor.balance_store.balance(ISSUER[1], "settlement_funds_container")
    # Everything else that moved settlement funds in the tick (fee sweeps,
    # settlement payments) is netted out so only the clearing debit remains.
    others = sum((_amount(t["amount"]) if t["destination_container_ref"] == "settlement_funds_container"
                  else -_amount(t["amount"]))
                 for t in _transfers(events2, tick=2, status="executed")
                 if t["trigger_id"] != "Purchase-Clearing-Issuer"
                 and "settlement_funds_container" in (t["source_container_ref"], t["destination_container_ref"])
                 and t["product_id"] == ISSUER[1])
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
    # Single message: the refund credit lands in the tick of the Return.
    data = _single_world()
    _pop(data, "pop_qr")["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data, "s.yaml"))
    ev = await _run_ticks(eng, 1)
    ret = _outcomes(ev, "Return", tick=1)[0]
    credit = _transfers(ev, tick=1, trigger_id="Refund-Clearing-Issuer")
    assert len(credit) == 1 and credit[0]["destination_container_ref"] == CUSTOMER_FUNDS
    assert credit[0]["pop_id"] == "pop_qr"
    assert _amount(credit[0]["amount"]) == _amount(ret["successful_total_amount"])

    # Dual message: the credit lands at the refund's clearing, one tick later.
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
    data = _dual_world(daily_load=0.0, opening_balance=4500.0)
    _pop(data)["refund_to_purchase_ratio"] = 0.1
    eng3 = _engine_for(_write(tmp_path, data, "e.yaml"))
    ev = await _run_ticks(eng3, 1)
    spend = _outcomes(ev, "Spend", tick=1)[0]
    assert abs(_amount(spend["successful_total_amount"]) - 4500.0) < 0.01
    assert _issuer(eng3).available_balance("pop_main") < 0.011
    ret = _outcomes(ev, "Return", tick=1)[0]
    assert ret["status"] == "success" and ret["failed_txn_count"] == 0


@pytest.mark.asyncio
async def test_two_pops_on_one_instrument_have_separate_balances(tmp_path):
    """Criterion 16."""
    data = _fixture_data()
    _link(data, "pop_qr").update({"daily_load": 0.0, "opening_balance": 0.0})
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    assert _balance(eng, "pop_main") > 0 and _balance(eng, "pop_qr") == 0.0
    qr_spends = _outcomes(events, "Spend", pop_id="pop_qr")
    assert qr_spends and all(o["status"] == "failure" and
                             o["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE" for o in qr_spends)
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

    # No pipeline section: Pops onboard and never spend.
    data = _dual_world()
    del data["pipeline"]
    for v in data["world"]["vendor_agents"]:
        for p in v["products"]:
            p.pop("pipeline_profile_id", None)
            p.pop("pipeline_role_bindings", None)
            p.pop("balance_container_ref", None)
    _link(data).update({"daily_load": 0.0})
    path = _write(tmp_path, data, "nopipe.yaml")
    cfg, warns = load_config(path)
    assert cfg.pipeline is None
    eng2 = _engine_for(path)
    ev = await _run_ticks(eng2, 2)
    assert any(o["status"] == "accepted" for o in _outcomes(ev, "Onboard"))
    spends = _outcomes(ev, "Spend")
    assert spends and all(o["status"] == "failure" and o["reason_code"] == "INSTRUMENT_NOT_ON_ROUTE" for o in spends)
    assert _intents(ev) == [], "no executable pipeline: no intent events"
    assert eng2.model.vendors[ISSUER[0]].products[ISSUER[1]].onboarded_pop_count > 0


# ================================================================ withdraw (18)

@pytest.mark.asyncio
async def test_withdraw_empties_the_balance_and_quietly_stops_the_spend(tmp_path):
    """Criterion 18."""
    data = _dual_world(daily_load=0.0, opening_balance=20000.0, daily_withdraw=0.5)
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    pop = _pop_agent(eng)
    funds_before = pop.own_funds + 10000 * pop.daily_income
    events = await _run_ticks(eng, 1)
    spend = _amount(_outcomes(events, "Spend", tick=1)[0]["successful_total_amount"])
    withdraw = _outcomes(events, "Withdraw", tick=1)[0]
    available_after_spend = 20000.0 - spend
    assert withdraw["status"] == "success"
    assert abs(_amount(withdraw["successful_total_amount"]) - available_after_spend * 0.5) < 0.011
    assert (withdraw["vendor_id"], withdraw["product_id"]) == ISSUER
    assert abs(pop.own_funds - funds_before - _amount(withdraw["successful_total_amount"])
               + _absorbed(events, tick=1)) < 0.01
    xfer = _transfers(events, tick=1, trigger_id="Withdraw")
    assert len(xfer) == 1 and xfer[0]["destination_container_ref"] == "ctx.pop.own_funds"
    assert xfer[0]["pop_id"] == "pop_main"
    onboarded_t1 = pop.products[ISSUER[0]][ISSUER[1]].onboarded_count
    # Keep withdrawing: the balance runs dry, spend is declined, onboarding never falls.
    more = await _run_ticks(eng, 12)
    assert _balance(eng) < 1.0
    last = _outcomes(more, "Spend", tick=13)[0]
    assert last["status"] == "failure" and last["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE"
    assert pop.products[ISSUER[0]][ISSUER[1]].onboarded_count >= onboarded_t1
    assert _outcomes(more, "Withdraw", tick=13) == [], "nothing left to withdraw"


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
    data = _dual_world(daily_load=0.0, opening_balance=100.0, daily_withdraw=1.0)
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
    """Criterion 23."""
    data = _fixture_data()
    _link(data, "pop_main")["daily_withdraw"] = 0.1
    _product(data, *CHANNEL)["capture_rate"] = 0.8
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.2}
    eng = _engine_for(_write(tmp_path, data))
    total = _total_money(eng)
    for tick in range(1, 7):
        events = await _run_ticks(eng, 1)
        income = _amount(_commits(events)[tick]["income_amount"])
        new_total = _total_money(eng)
        # Stage 4 (spec 32 §Conservation): money is created only by income and
        # destroyed only by absorption into MAL.
        assert abs(new_total - total - income + _absorbed(events, tick=tick)) < 0.01, f"tick {tick}"
        total = new_total


@pytest.mark.asyncio
async def test_customer_funds_have_no_opening_balance_and_nothing_is_spent_before_a_load(tmp_path):
    """Criterion 24."""
    cfg, _ = load_config(DEFAULT_CONFIG)
    eng = SimulationEngine(cfg); eng.state_from_idle()
    rows = [c for c in eng.build_snapshot()["containers"] if c["container_ref"] == CUSTOMER_FUNDS]
    assert rows and all(c["opening_balance"] == 0.0 and c["current_balance"] == 0.0 for c in rows)
    data = pyyaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    _link(data)["daily_load"] = 0.0
    eng2 = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng2, 2)
    spends = _outcomes(events, "Spend")
    assert spends and all(o["status"] == "failure" and
                          o["reason_code"] == "SYNC_SUBDEP_FAILED:INSUFFICIENT_BALANCE" for o in spends)
    assert _transfers(events) == []


# ================================================================ determinism and observability (25-28)

@pytest.mark.asyncio
async def test_determinism_with_two_pops_and_two_competing_instruments(tmp_path):
    """Criterion 25."""
    data = _fixture_data()
    _pop(data)["own_funds"] = {"opening_amount": 2.0, "daily_income": 1.0}
    _add_second_card(data, daily_withdraw=0.2)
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
               and ("product_id", "prod_prepaid_beta") in e[1] for e in a)


@pytest.mark.asyncio
async def test_outcome_intent_kinds_are_the_five_root_ids(tmp_path):
    """Criterion 26 (plus the Stage 4 `Absorb` outcome kind of handoff 80)."""
    data = _fixture_data()
    _link(data, "pop_main")["daily_withdraw"] = 0.1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    kinds = {o["intent_kind"] for o in _outcomes(events)}
    assert kinds == ROOT_IDS | {"Absorb"}
    for o in _outcomes(events):
        assert o["action_type"] in ("Onboard", "Transact")
        assert (o["action_type"] == "Onboard") == (o["intent_kind"] == "Onboard")


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_stage3_fields(tmp_path):
    """Criterion 27 (spec 52 §Stage 3)."""
    data = _fixture_data()
    _link(data, "pop_main")["daily_withdraw"] = 0.1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    for o in _outcomes(events):
        if o["intent_kind"] in ("Onboard", "Load", "Withdraw"):
            assert (o["vendor_id"], o["product_id"]) == ISSUER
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
    assert link["daily_load"] == 1.0 and link["daily_withdraw"] == 0.1
    issuer = snap["vendors"][ISSUER[0]]["products"][ISSUER[1]]
    assert "customer_balance_amount" in issuer and "held_amount" in issuer
    rows = [c for c in snap["containers"] if c["container_ref"] == CUSTOMER_FUNDS]
    assert {c["pop_id"] for c in rows} == {"pop_main", "pop_qr"}
    assert all(c["pop_id"] is None for c in snap["containers"] if c["container_ref"] != CUSTOMER_FUNDS)
    for commit in _commits(events).values():
        for key in ("income_amount", "loaded_amount", "withdrawn_amount", "loaded_count", "withdrawn_count"):
            assert key in commit, key
    assert _amount(_commits(events)[2]["withdrawn_amount"]) > 0
    # GET /snapshot shape equals the state_snapshot event.
    last_snapshot = [e["data"] for e in events if e["event"] == "state_snapshot"][-1]
    assert set(last_snapshot["pops"]["pop_main"].keys()) == set(pop.keys())


@pytest.mark.asyncio
async def test_counts_are_integers_and_amounts_at_scale_on_every_stage3_field(tmp_path):
    """Criterion 28."""
    data = _fixture_data()
    _link(data, "pop_main")["daily_withdraw"] = 0.13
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
    # Own funds and balances keep float precision internally.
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
    assert {"Load", "Withdraw", "Onboard"} <= labels
