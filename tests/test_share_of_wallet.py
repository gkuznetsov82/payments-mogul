"""Share of wallet, Stage 5 of ADR-0005 (handoff 81, acceptance criteria 1-36).

Specs: 11 §World shape by stage, 31 §Stage 5 contracts, 32 §Onboarding and
share of wallet, 33 §Stage 5, 40 §Stage 5, 41, 50 §Stage 5, 52 §Stage 5, 60.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing):
    pop_main --Spend / Return--> card channel (dual_message, delay 1)
    pop_qr   --Spend / Return--> QR channel   (single_message)
    both hold prod_prepaid_alpha with a settled opening balance and no own
    funds, so the whole wallet is the card (share 1.0). Tests that need own
    funds, loads or MAL set `own_funds` / `opening_balance` themselves.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
from pathlib import Path

import pytest
from engine import yamlio

from engine.agents.mal import MarketAtLarge
from engine.agents.pop import GenericPop
from engine.config import loader as loader_module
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
BETA = ("vendor_beta", "prod_prepaid_beta")
RAIL = ("vendor_funding_row", "prod_bank_transfer")
ROUTE = [CHANNEL, ACQUIRER, SCHEME, PROCESSOR, ISSUER]
CUSTOMER_FUNDS = "customer_funds_container"
POP_FUNDS = "pop_cash"
ROOT_IDS = {"Onboard", "Load", "Spend", "Return", "Withdraw"}
STAGE5_HARD_CODES = {
    "E_SPENDING_NEEDS_INVALID", "E_CHANNEL_NEEDS_INVALID", "E_ATTRITION_OUT_OF_RANGE",
    "E_POP_FUNDS_REF_INVALID", "E_POP_SETTLEMENT_INVALID", "E_FUNDING_RAIL_UNBOUND",
    "E_OPENING_CASH_SHORT",
}
STAGE5_DEMANDS = {"sd_load_pop_to_rail", "sd_load_rail_to_issuer",
                  "sd_withdraw_issuer_to_rail", "sd_withdraw_rail_to_pop", "sd_mal_absorb"}
# pop_main: 10,000 x 0.4 x 22.5 = 90,000 of spend demand per tick, over three
# needs with avg_ticket 18.75.
DEMAND = 10000 * 0.40 * 22.5
NEED_SHARES = {"grocery": 0.5, "fnb": 0.3, "shopping": 0.2}


# ---------------------------------------------------------------- helpers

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
    beta["product_id"] = BETA[1]
    beta["product_label"] = "Beta Prepaid Card"
    roles = beta["pipeline_role_bindings"]["entity_roles"]
    roles["product_role"] = {"product_id": BETA[1]}
    roles["self_agent"] = {"agent_id": BETA[0]}
    roles["cardholder_counterparty"] = {"agent_id": BETA[0]}
    data["world"]["vendor_agents"].append({
        "vendor_id": BETA[0], "vendor_label": "Vendor Beta", "operational": True,
        "products": [beta],
    })
    link = copy.deepcopy(_link(data, pop_id))
    link["vendor_id"] = BETA[0]
    link["product_id"] = BETA[1]
    link.update(link_overrides)
    _pop(data, pop_id)["product_links"].append(link)


def _own_funds(data: dict, opening: float, income: float, pop_id: str = "pop_main") -> None:
    _pop(data, pop_id)["own_funds"] = {"opening_amount": opening, "daily_income": income}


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


def _legs(events, tick=None, **where):
    """Transfers of rules and payments, without the second event for the
    cash that moves behind a row (spec 52 §Money storage)."""
    return [t for t in _events(events, "value_transfer_event", tick, **where)
            if t["backing_of_transfer_id"] is None]


def _intents(events, tick=None, **where):
    return _events(events, "transaction_intent_event", tick, **where)


def _outcomes(events: list[dict], kind: str | None = None, tick: int | None = None,
              pop_id: str | None = None, **where) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "action_outcome"]
    if kind is not None:
        out = [o for o in out if o["intent_kind"] == kind]
    if tick is not None:
        out = [o for o in out if o["tick_id"] == tick]
    if pop_id is not None:
        out = [o for o in out if o["pop_id"] == pop_id]
    for k, v in where.items():
        out = [o for o in out if o.get(k) == v]
    return out


def _snapshots(events: list[dict]) -> list[dict]:
    return [e["data"] for e in events if e["event"] == "state_snapshot"]


def _commits(events: list[dict]) -> dict[int, dict]:
    return {e["data"]["tick_id"]: e["data"] for e in events if e["event"] == "tick_committed"}


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _sum_amount(outcomes: list[dict]) -> float:
    return sum(_amount(o["successful_total_amount"]) for o in outcomes)


def _absorbed(events: list[dict], tick: int | None = None, pop_id: str | None = None) -> float:
    return _sum_amount(_outcomes(events, "Absorb", tick=tick, pop_id=pop_id))


def _pop_agent(eng: SimulationEngine, pop_id: str = "pop_main") -> GenericPop:
    return eng.model.pops[pop_id]


def _issuer(eng: SimulationEngine, key=ISSUER):
    return eng.model.vendors[key[0]].products[key[1]]


def _balance(eng: SimulationEngine, pop_id: str = "pop_main", key=ISSUER) -> float:
    return _issuer(eng, key).instrument_balance(pop_id)


def _total_money(eng: SimulationEngine) -> float:
    """Spec 32 §Money storage §Conservation: every cash stock (cash-in-hand,
    custodian cash, issuer customer-funds cash, vaults, the MAL sink). Claims
    are rows on cash already counted and are not counted twice."""
    return eng._pipeline_executor.balance_store.total_cash()


def _index(events: list[dict], predicate) -> int:
    for i, e in enumerate(events):
        if predicate(e):
            return i
    raise AssertionError("event not found")


# ================================================================ onboarding and stocks (1-5)

def test_links_may_sum_past_pop_count_and_the_total_code_is_gone(tmp_path):
    """Criterion 1."""
    data = _fixture_data()
    _add_second_card(data)
    _link(data)["onboarded_count"] = 6000
    _link(data, product_id=BETA[1])["onboarded_count"] = 6000
    cfg, _ = load_config(_write(tmp_path, data))
    assert sum(l.onboarded_count for l in cfg.world.pops[0].product_links) == 12000 > 10000
    assert "E_ONBOARDED_TOTAL_INVALID" not in inspect.getsource(loader_module)
    # The per-link rule stays.
    data = _fixture_data()
    _link(data)["onboarded_count"] = 10001
    assert _error_code(tmp_path, data) == "E_ONBOARDED_COUNT_INVALID"


@pytest.mark.asyncio
async def test_onboard_requests_are_limited_per_link_only(tmp_path):
    """Criterion 2: a Pop can be fully onboarded to two instruments at once."""
    data = _dual_world()
    _pop(data)["daily_onboard"] = 0.6
    _add_second_card(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    req = lambda t: {o["product_id"]: o["accepted_pop_count"] + o["rejected_pop_count"]
                     for o in _outcomes(events, "Onboard", tick=t)}
    assert req(1) == {ISSUER[1]: 6000, BETA[1]: 6000}, "each link asks for its own 60%"
    assert req(2) == {ISSUER[1]: 4000, BETA[1]: 4000}, "each link is cut to its own remainder"
    assert req(3) == {}, "both links are full"
    pop = _pop_agent(eng)
    assert pop.products[ISSUER[0]][ISSUER[1]].onboarded_count == pytest.approx(10000)
    assert pop.products[BETA[0]][BETA[1]].onboarded_count == pytest.approx(10000)
    assert not hasattr(pop, "mal_count")


@pytest.mark.asyncio
async def test_loads_are_limited_by_own_funds_not_already_reserved(tmp_path):
    """Criterion 3."""
    # Two cards competing for 10,000 of own funds: one factor for both, and
    # own funds end at zero once the Pop has paid the rail.
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 1.0, 0.0)
    _add_second_card(data, opening_balance=0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    loads = {o["instrument_product_id"]: o for o in _outcomes(events, "Load", tick=1)}
    assert set(loads) == {ISSUER[1], BETA[1]}
    assert all((o["vendor_id"], o["product_id"]) == RAIL for o in loads.values())
    requested = 500 * 100.0   # onboarded x target at loads_per_month 1.0, balance 0
    factors = [_amount(o["successful_total_amount"]) / requested for o in loads.values()]
    assert factors[0] == pytest.approx(factors[1], abs=1e-6) and 0 < factors[0] < 1
    assert _sum_amount(loads.values()) == pytest.approx(10000.0, abs=0.02)
    assert _pop_agent(eng).own_funds == pytest.approx(0.0, abs=0.02)

    # A demand that stays unpaid reserves own funds: with the rail paid the
    # next day, tick 2 can only load what tick 1 has not promised.
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 12.0, 0.0)                      # 120,000
    _pop(data)["daily_active"] = 0.0                 # no spend, so MAL takes nothing
    d = _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")
    d["payment_due_date_policy"] = "next_day_plus_x"
    d["payment_due_date_offset_days"] = 0
    eng = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev1 = await _run_ticks(eng, 1)
    load1 = _sum_amount(_outcomes(ev1, "Load", tick=1))
    assert load1 == pytest.approx(50000.0, abs=0.01)
    assert eng._pipeline_executor.reserved_for_pop("pop_main") == pytest.approx(50000.0, abs=0.01)
    assert _balance(eng) == 0.0, "the rail has not been paid, so the issuer has not been either"
    ev2 = await _run_ticks(eng, 1)
    load2 = _sum_amount(_outcomes(ev2, "Load", tick=2))
    # gap is 1,000 x 100 = 100,000; unreserved own funds are 120,000 - 50,000.
    assert load2 == pytest.approx(70000.0, abs=0.01)


@pytest.mark.asyncio
async def test_attrition_moves_active_to_dormant_and_dormant_does_not_transact(tmp_path):
    """Criterion 4."""
    data = _dual_world(onboarded_count=1000, daily_attrition=0.5, withdraws_per_month=3,
                       loads_per_month=15, opening_balance=50000.0)
    _pop(data)["daily_onboard"] = 0.0
    _pop(data)["daily_active"] = 0.05
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    link_snaps = [s["pops"]["pop_main"]["product_links"][0] for s in _snapshots(events)]
    assert [l["active_count"] for l in link_snaps] == [500, 250, 125]
    assert [l["dormant_count"] for l in link_snaps] == [500, 750, 875]
    assert all(l["onboarded_count"] == 1000 for l in link_snaps)
    # Persons acting on the link follow the active stock as it stood: Load and
    # Withdraw counts are active x rate.
    loads = {o["tick_id"]: o["successful_txn_count"] for o in _outcomes(events, "Load")}
    assert loads[1] == 500 and loads[2] == 250 and loads[3] == 125
    withdraws = {o["tick_id"]: o["successful_txn_count"] for o in _outcomes(events, "Withdraw")}
    assert withdraws[1] == 100 and withdraws[2] == 50

    # Everyone dormant: the link emits no Load, Spend or Withdraw at all, and
    # keeps its balance and its onboarded count.
    data = _dual_world(onboarded_count=1000, daily_attrition=1.0, withdraws_per_month=3,
                       opening_balance=50000.0)
    _pop(data)["daily_onboard"] = 0.0
    _pop(data)["daily_active"] = 0.05
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data, "b.yaml"))
    events = await _run_ticks(eng, 2)
    assert _outcomes(events, "Spend", tick=1) and _outcomes(events, "Load", tick=1)
    for kind in ("Load", "Spend", "Withdraw", "Return"):
        assert _outcomes(events, kind, tick=2) == [], kind
    link = _snapshots(events)[-1]["pops"]["pop_main"]["product_links"][0]
    assert (link["active_count"], link["dormant_count"], link["onboarded_count"]) == (0, 1000, 1000)
    assert _balance(eng) > 0


@pytest.mark.asyncio
async def test_rejected_onboard_mass_is_not_offboarded_and_applies_again(tmp_path):
    """Criterion 5."""
    data = _dual_world()
    data["control_defaults"]["accepting_onboard"] = False
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    for o in _outcomes(events, "Onboard"):
        assert o["status"] == "rejected" and o["rejected_pop_count"] == 500
    _issuer(eng).open_onboarding()
    events2 = await _run_ticks(eng, 2)
    accepted = [o for o in _outcomes(events2, "Onboard") if o["status"] == "accepted"]
    assert len(accepted) == 2 and all(o["accepted_pop_count"] == 500 for o in accepted)
    assert _pop_agent(eng).products[ISSUER[0]][ISSUER[1]].onboarded_count == pytest.approx(1000)
    for snap in _snapshots(events + events2):
        for link in snap["pops"]["pop_main"]["product_links"]:
            assert "offboarded_count" not in link
    assert not any("Offboard" in str(e["data"].get("intent_kind")) or
                   "Offboard" in str(e["data"].get("intent_id")) for e in events + events2)
    assert not hasattr(GenericPop, "Offboard") and not hasattr(MarketAtLarge, "Offboard")


# ================================================================ needs and allocation (6-14)

def test_need_shares_must_sum_to_one_and_other_need_errors(tmp_path):
    """Criterion 6 (and the other forms of E_SPENDING_NEEDS_INVALID)."""
    def needs(*shares):
        data = _dual_world()
        for need, share in zip(_pop(data)["spending_needs"], shares):
            need["share"] = share
        return data
    assert _error_code(tmp_path, needs(0.5, 0.3, 0.3)) == "E_SPENDING_NEEDS_INVALID"
    assert _error_code(tmp_path, needs(0.5, 0.3, 0.1)) == "E_SPENDING_NEEDS_INVALID"
    cfg, _ = load_config(_write(tmp_path, needs(0.5, 0.3, 0.2)))
    assert len(cfg.world.pops[0].spending_needs) == 3
    data = _dual_world(); _pop(data)["spending_needs"] = []
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"
    data = _dual_world(); del _pop(data)["spending_needs"]
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"
    data = _dual_world(); _pop(data)["spending_needs"][0]["avg_ticket"] = 0
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"
    data = _dual_world(); _pop(data)["spending_needs"][0]["geography"] = "lunar"
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"
    data = _dual_world(); _pop(data)["spending_needs"][0]["presence"] = "mail_order"
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"
    data = _dual_world(); _pop(data)["spending_needs"][0]["share"] = 1.5
    assert _error_code(tmp_path, data) == "E_SPENDING_NEEDS_INVALID"


@pytest.mark.asyncio
async def test_need_requested_amount_and_count(tmp_path):
    """Criterion 7: amount = pop_count x daily_active x daily_transact_amount x
    share; count = amount / avg_ticket. The fixture's wallet is the card alone."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 1)
    spends = {o["category"]: o for o in _outcomes(events, "Spend", tick=1)}
    assert set(spends) == set(NEED_SHARES)
    for category, share in NEED_SHARES.items():
        o = spends[category]
        assert o["status"] == "success"
        assert _amount(o["successful_total_amount"]) == pytest.approx(DEMAND * share, abs=0.01)
        assert o["successful_txn_count"] == round(DEMAND * share / 18.75)
        assert (o["geography"], o["presence"]) == ("domestic", "in_person" if category != "shopping" else "e_com")
    assert _absorbed(events, tick=1) == 0.0, "no own funds: nothing is MAL's share"


@pytest.mark.asyncio
async def test_funds_split_30_70_keeps_each_need_mix_on_both_instruments(tmp_path):
    """Criterion 8."""
    data = _dual_world(opening_balance=30000.0)
    _add_second_card(data, opening_balance=70000.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    spends = _outcomes(events, "Spend", tick=1)
    by = {(o["instrument_product_id"], o["category"]): o for o in spends}
    assert set(by) == {(pid, c) for pid in (ISSUER[1], BETA[1]) for c in NEED_SHARES}
    for category, share in NEED_SHARES.items():
        a = by[(ISSUER[1], category)]
        b = by[(BETA[1], category)]
        assert _amount(a["successful_total_amount"]) == pytest.approx(DEMAND * share * 0.3, abs=0.01)
        assert _amount(b["successful_total_amount"]) == pytest.approx(DEMAND * share * 0.7, abs=0.01)
        assert a["successful_txn_count"] == round(DEMAND * share * 0.3 / 18.75)
        assert b["successful_txn_count"] == round(DEMAND * share * 0.7 / 18.75)
        # Category, presence and geography of the need are the same on both.
        assert (a["geography"], a["category"], a["presence"]) == (b["geography"], b["category"], b["presence"])
    pop = _snapshots(events)[-1]["pops"]["pop_main"]
    shares = {l["product_id"]: l["wallet_share"] for l in pop["product_links"]}
    assert shares[ISSUER[1]] == pytest.approx(0.3) and shares[BETA[1]] == pytest.approx(0.7)
    assert pop["mal_wallet_share"] == 0.0


@pytest.mark.asyncio
async def test_mal_receives_its_funds_share_of_every_matched_need(tmp_path):
    """Criterion 9: MAL gets need x F / W, F being own funds less unpaid debtor demands."""
    data = _dual_world(opening_balance=100000.0)
    _own_funds(data, 10.0, 0.0)   # F = 100,000; the target gap is covered, so no Load
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    assert _outcomes(events, "Load", tick=1) == []
    for category, share in NEED_SHARES.items():
        spend = _outcomes(events, "Spend", tick=1, category=category)
        assert len(spend) == 1
        assert _amount(spend[0]["successful_total_amount"]) == pytest.approx(DEMAND * share * 0.5, abs=0.01)
    absorb = _outcomes(events, "Absorb", tick=1)
    assert len(absorb) == 1 and absorb[0].get("category") is None, "one funds-share piece over all needs"
    assert _amount(absorb[0]["successful_total_amount"]) == pytest.approx(DEMAND * 0.5, abs=0.01)
    assert absorb[0]["successful_txn_count"] == round(DEMAND * 0.5 / 18.75)
    pop = _snapshots(events)[-1]["pops"]["pop_main"]
    assert pop["mal_wallet_share"] == pytest.approx(0.5)
    assert _amount(pop["wallet_funds_total"]) == pytest.approx(200000.0, abs=0.01)

    # F excludes what unpaid demands have reserved: with the rail paid the next
    # day, the load of tick 1 is still owed when tick 2 is split.
    data = _dual_world(opening_balance=0.0, load_target_amount=20.0)
    _own_funds(data, 2.0, 0.0)   # 20,000
    d = _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")
    d["payment_due_date_policy"] = "next_day_plus_x"
    d["payment_due_date_offset_days"] = 0
    eng = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev = await _run_ticks(eng, 2)
    load1 = _sum_amount(_outcomes(ev, "Load", tick=1))       # 500 x 20 = 10,000, unpaid until tick 2
    assert load1 == pytest.approx(10000.0, abs=0.01)
    # Tick 1 split: B = 0, F = 20,000 - 10,000 reserved: MAL absorbs that F.
    assert _absorbed(ev, tick=1) == pytest.approx(10000.0, abs=0.01)
    pop1 = _snapshots(ev)[0]["pops"]["pop_main"]
    assert _amount(pop1["wallet_funds_total"]) == pytest.approx(10000.0, abs=0.01)
    # Tick 2: own funds 10,000, all of it still promised to the rail -> F = 0,
    # B = 0 (the rail has not paid the issuer) -> W = 0: no load, no spend,
    # nothing absorbed.
    assert _outcomes(ev, "Load", tick=2) == []
    pop2 = _snapshots(ev)[-1]["pops"]["pop_main"]
    assert _amount(pop2["wallet_funds_total"]) == pytest.approx(0.0, abs=0.01)
    assert _outcomes(ev, "Spend", tick=2) == [] and _absorbed(ev, tick=2) == 0.0
    # The tick-1 demand is paid in the tick-2 pass and the row is credited then.
    assert _balance(eng) == pytest.approx(10000.0, abs=0.01)
    assert _pop_agent(eng).own_funds == pytest.approx(0.0, abs=0.01)


@pytest.mark.asyncio
async def test_unmatched_need_is_absorbed_in_full_and_never_enters_the_pipeline(tmp_path):
    """Criterion 10."""
    data = _dual_world(opening_balance=100000.0)
    _own_funds(data, 100.0, 0.0)
    needs = _pop(data)["spending_needs"]
    needs[0]["share"] = 0.3
    needs.append({"geography": "overseas", "category": "travel", "presence": "in_person",
                  "share": 0.2, "avg_ticket": 120.0})
    path = _write(tmp_path, data)
    _, warns = load_config(path)
    assert "W_NEED_UNSERVED" in {w.code for w in warns}
    eng = _engine_for(path)
    events = await _run_ticks(eng, 1)
    travel = _outcomes(events, "Absorb", tick=1, category="travel")
    assert len(travel) == 1
    assert _amount(travel[0]["successful_total_amount"]) == pytest.approx(DEMAND * 0.2, abs=0.01)
    assert travel[0]["successful_txn_count"] == round(DEMAND * 0.2 / 120.0)
    assert (travel[0]["geography"], travel[0]["presence"]) == ("overseas", "in_person")
    assert travel[0]["vendor_id"] == "MAL" and travel[0]["product_id"] is None
    assert _intents(events, category="travel") == []
    assert _outcomes(events, "Spend", category="travel") == []
    # The funds share of the matched needs is a separate piece.
    assert len(_outcomes(events, "Absorb", tick=1)) == 2


@pytest.mark.asyncio
async def test_zero_balance_or_zero_active_mass_receives_no_spend(tmp_path):
    """Criterion 11."""
    data = _dual_world()
    _add_second_card(data, opening_balance=0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    assert _outcomes(events, "Spend", instrument_product_id=BETA[1]) == []
    assert _outcomes(events, "Spend", instrument_product_id=ISSUER[1])
    # Balance but no active customers: nothing either.
    data = _dual_world()
    data["control_defaults"]["accepting_onboard"] = False
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev = await _run_ticks(eng2, 2)
    assert _balance(eng2) == 5000000.0
    assert _outcomes(ev, "Spend") == [] and _intents(ev, root_kind="Spend") == []
    assert _snapshots(ev)[-1]["pops"]["pop_main"]["product_links"][0]["wallet_share"] == 0.0


@pytest.mark.asyncio
async def test_wallet_of_zero_spends_nothing_and_absorbs_nothing(tmp_path):
    """Criterion 12."""
    data = _dual_world(opening_balance=0.0, loads_per_month=0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    assert _outcomes(events, "Spend") == [] and _outcomes(events, "Absorb") == []
    assert _intents(events, root_kind="Spend") == []
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_mal_absorb") == []
    pop = _snapshots(events)[-1]["pops"]["pop_main"]
    assert _amount(pop["wallet_funds_total"]) == 0.0 and pop["mal_wallet_share"] == 0.0
    assert all(l["wallet_share"] == 0.0 for l in pop["product_links"])


@pytest.mark.asyncio
async def test_raising_a_load_target_raises_that_instruments_share_of_spend(tmp_path):
    """Criterion 13."""
    # Own funds are modest next to the loads, so that most of the wallet is on
    # the cards; with large unloaded own funds a higher target drains F faster
    # than it raises W, and the other card's share can edge up (spec 32: the
    # split is B_i / W, with F part of W).
    async def shares_at_tick_4(alpha_target: float) -> dict:
        data = _dual_world(opening_balance=0.0, load_target_amount=alpha_target)
        _own_funds(data, 30.0, 12.0)
        _add_second_card(data, opening_balance=0.0, load_target_amount=100.0)
        eng = _engine_for(_write(tmp_path, data, f"t{int(alpha_target)}.yaml"))
        events = await _run_ticks(eng, 4)
        spends = _outcomes(events, "Spend", tick=4)
        total = _sum_amount(spends) + _absorbed(events, tick=4)
        out = {pid: _sum_amount([o for o in spends if o["instrument_product_id"] == pid]) / total
               for pid in (ISSUER[1], BETA[1])}
        out["MAL"] = _absorbed(events, tick=4) / total
        return out
    base = await shares_at_tick_4(100.0)
    raised = await shares_at_tick_4(200.0)
    assert raised[ISSUER[1]] > base[ISSUER[1]]
    assert raised[BETA[1]] < base[BETA[1]]
    assert raised["MAL"] < base["MAL"]
    assert sum(base.values()) == pytest.approx(1.0, abs=1e-6)


@pytest.mark.asyncio
async def test_return_follows_accepted_spend_of_the_same_need(tmp_path):
    """Criterion 14."""
    data = _single_world()
    _pop(data, "pop_qr")["spending_needs"] = [
        {"geography": "domestic", "category": "grocery", "presence": "in_person", "share": 0.6, "avg_ticket": 10.0},
        {"geography": "domestic", "category": "fnb", "presence": "in_person", "share": 0.4, "avg_ticket": 8.0},
    ]
    _pop(data, "pop_qr")["refund_to_purchase_ratio"] = 0.05
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    spends = {o["category"]: o for o in _outcomes(events, "Spend", tick=1)}
    returns = {o["category"]: o for o in _outcomes(events, "Return", tick=1)}
    assert set(spends) == set(returns) == {"grocery", "fnb"}
    for category in spends:
        assert _amount(returns[category]["successful_total_amount"]) == pytest.approx(
            _amount(spends[category]["successful_total_amount"]) * 0.05, abs=0.01)
        assert (returns[category]["geography"], returns[category]["presence"]) == \
            (spends[category]["geography"], spends[category]["presence"])
    for i in _intents(events, root_kind="Return"):
        assert i["category"] in ("grocery", "fnb") and i["geography"] == "domestic"


# ================================================================ coding (15-16)

@pytest.mark.asyncio
async def test_channel_codes_the_spend_and_every_hop_carries_it(tmp_path):
    """Criterion 15."""
    data = _dual_world()
    del _product(data, *CHANNEL)["coding_table"]["fnb"]   # falls to `default`
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    expected = {"grocery": ("5411", 0.0), "shopping": ("5999", 0.6), "fnb": ("5999", 0.2)}
    spend_intents = _intents(events, root_kind="Spend")
    assert spend_intents
    for i in spend_intents:
        mcc, rate = expected[i["category"]]
        assert i["mcc"] == mcc and i["threeds_rate"] == rate, i["intent_id"]
    # Authorization in tick 1 and clearing in tick 2, five hops each, all coded.
    def hops(intents):
        return {i["product_id"] for i in intents} | {i["destination_product_id"] for i in intents} - {""}
    hops_t1 = hops(_intents(events, tick=1, root_kind="Spend", category="grocery"))
    hops_t2 = hops(_intents(events, tick=2, root_kind="Spend", category="grocery", message_kind="clearing"))
    assert hops_t1 == hops_t2 == {p for _, p in ROUTE}
    # The Pop sets no coding: its outcomes carry the need, not the MCC.
    for o in _outcomes(events, "Spend"):
        assert "mcc" not in o and "threeds_rate" not in o and o["category"] in expected


@pytest.mark.asyncio
async def test_pop_outcome_and_fees_do_not_depend_on_coding(tmp_path):
    """Criterion 16."""
    def signature(events):
        outs = [(o["tick_id"], o["intent_kind"], o.get("category"), o["product_id"], o["status"],
                 o["successful_txn_count"], str(o["successful_total_amount"]))
                for o in _outcomes(events)]
        fees = [(f["tick_id"], f["fee_id"], str(f["fee_amount"])) for f in _events(events, "fee_accrual_event")]
        return outs, fees
    a = _dual_world()
    b = _dual_world()
    _product(b, *CHANNEL)["coding_table"] = {
        "grocery": {"mcc": "4111", "threeds_rate": 1.0},
        "default": {"mcc": "7995", "threeds_rate": 0.9},
    }
    ev_a = await _run_ticks(_engine_for(_write(tmp_path, a, "a.yaml")), 3)
    ev_b = await _run_ticks(_engine_for(_write(tmp_path, b, "b.yaml")), 3)
    assert signature(ev_a) == signature(ev_b)
    assert {i["mcc"] for i in _intents(ev_b, root_kind="Spend")} == {"4111", "7995"}


# ================================================================ settlement (17-23)

@pytest.mark.asyncio
async def test_load_settles_pop_to_rail_then_rail_to_issuer_then_credits_the_row(tmp_path):
    """Criteria 17 and 19."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    amt = _amount(load["successful_total_amount"])
    assert amt == pytest.approx(50000.0, abs=0.01)
    assert (load["vendor_id"], load["product_id"]) == RAIL
    assert (load["instrument_vendor_id"], load["instrument_product_id"]) == ISSUER
    root = _intents(events, tick=1, root_kind="Load", intent_stage="original_incoming")[0]
    assert root["product_id"] == RAIL[1] and root["origin_product_id"] == RAIL[1]
    assert root["instrument_product_id"] == ISSUER[1]
    assert _intents(events, tick=1, root_kind="Load", intent_stage="routed_outgoing") == [], "the rail is terminal"

    d1 = _events(events, "settlement_demand_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")
    d2 = _events(events, "settlement_demand_event", tick=1, settlement_demand_id="sd_load_rail_to_issuer")
    assert len(d1) == 1 and (d1[0]["creditor_agent_id"], d1[0]["debtor_agent_id"]) == (RAIL[0], "pop_main")
    assert len(d2) == 1 and (d2[0]["creditor_agent_id"], d2[0]["debtor_agent_id"]) == (ISSUER[0], RAIL[0])
    assert _amount(d1[0]["amount"]) == _amount(d2[0]["amount"]) == amt
    assert d1[0]["pop_id"] == d2[0]["pop_id"] == "pop_main"
    r1 = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_load_pop_to_rail")
    r2 = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_load_rail_to_issuer")
    assert r1[0]["final_status"] == "paid" and r2[0]["final_status"] == "paid"
    credit = _legs(events, tick=1, trigger_id="sd_load_rail_to_issuer")
    assert len(credit) == 1 and credit[0]["status"] == "executed" and credit[0]["pop_id"] == "pop_main"
    # ADR-0008: out of the issuer's settlement claim at its correspondent.
    assert credit[0]["source_product_id"] == "prod_bank_deposits"
    assert credit[0]["source_container_path"].endswith("[settlement]")
    assert credit[0]["destination_container_ref"] == CUSTOMER_FUNDS
    assert _amount(credit[0]["amount"]) == amt
    # Order: the second demand accrues only after the first is paid; the row
    # is credited only after the second is paid. All inside tick 1.
    i_paid1 = _index(events, lambda e: e["event"] == "settlement_resolution_event"
                     and e["data"]["settlement_demand_id"] == "sd_load_pop_to_rail")
    i_acc2 = _index(events, lambda e: e["event"] == "settlement_demand_event"
                    and e["data"]["settlement_demand_id"] == "sd_load_rail_to_issuer")
    i_paid2 = _index(events, lambda e: e["event"] == "settlement_resolution_event"
                     and e["data"]["settlement_demand_id"] == "sd_load_rail_to_issuer")
    i_credit = _index(events, lambda e: e["event"] == "value_transfer_event"
                      and e["data"]["trigger_id"] == "sd_load_rail_to_issuer")
    assert i_paid1 < i_acc2 < i_paid2 < i_credit
    assert _balance(eng) == pytest.approx(amt, abs=0.01)
    # Own funds paid the rail and MAL (the unreserved rest, with no balance
    # to spend from, was MAL's share of wallet).
    assert _pop_agent(eng).own_funds == pytest.approx(100000.0 - amt - _absorbed(events, tick=1), abs=0.01)
    # The rail does not keep the principal; it is a sink with the fee receivable only.
    assert eng._pipeline_executor.balance_store.balance(RAIL[1], "rail_settlement_container") == pytest.approx(0.0, abs=0.01)
    # The transfers that paid the demands are container to container. The
    # issuer is paid on its settlement claim, a row at its correspondent: the
    # event names the owner of the credited row (spec 52 §value_transfer_event).
    pays = [t for t in _legs(events, tick=1) if t["trigger_id"].startswith("inv_sd_")]
    assert {(t["source_agent_id"], t["destination_agent_id"]) for t in pays} == {
        ("pop_main", RAIL[0]), (RAIL[0], "vendor_bank"), ("pop_main", "MAL")}


@pytest.mark.asyncio
async def test_load_is_not_spendable_in_its_own_tick(tmp_path):
    """Criteria 18 and 19: Spend reads the balance before the rail has paid;
    the load is spendable from the next tick."""
    data = _dual_world(opening_balance=0.0)
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    ev1 = await _run_ticks(eng, 1)
    pop = _snapshots(ev1)[-1]["pops"]["pop_main"]
    assert pop["product_links"][0]["wallet_share"] == 0.0, "the balance Spend read was zero"
    assert _amount(pop["product_links"][0]["instrument_balance"]) == pytest.approx(50000.0, abs=0.01), \
        "the load settled in the post-step pass of the same tick"
    assert _outcomes(ev1, "Spend", tick=1) == []
    assert _absorbed(ev1, tick=1) == pytest.approx(50000.0, abs=0.01), "F = own funds less the load just promised"
    ev2 = await _run_ticks(eng, 1)
    spends = _outcomes(ev2, "Spend", tick=2)
    assert spends and any(o["status"] == "success" for o in spends)
    # The wallet is the card alone (no own funds left): the 90,000 of demand
    # meet the 50,000 balance, served in need order, not apportioned.
    assert _sum_amount(spends) == pytest.approx(50000.0, abs=0.02)
    # Nothing paid the rail before the normal settlement pass: no resolution
    # precedes the tick's action outcomes in the stream.
    i_last_outcome = max(i for i, e in enumerate(ev1) if e["event"] == "action_outcome")
    i_first_res = _index(ev1, lambda e: e["event"] == "settlement_resolution_event")
    assert i_last_outcome < i_first_res


@pytest.mark.asyncio
async def test_withdraw_chain_issuer_to_rail_then_rail_to_pop(tmp_path):
    """Criterion 20."""
    data = _dual_world(opening_balance=20000.0, loads_per_month=0, withdraws_per_month=15)
    _pop(data)["daily_active"] = 0.05        # demand 11,250 is held; 8,750 stays available
    _pop(data)["refund_to_purchase_ratio"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    w = _outcomes(events, "Withdraw", tick=1)[0]
    amt = _amount(w["successful_total_amount"])
    assert amt == pytest.approx(8750.0 * 0.5, abs=0.011)
    assert (w["vendor_id"], w["product_id"]) == ISSUER
    legs = _intents(events, tick=1, root_kind="Withdraw", intent_stage="routed_outgoing")
    assert [l["intent_id"] for l in legs] == ["Withdraw-Payout"] and legs[0]["destination_product_id"] == RAIL[1]
    fee = _events(events, "fee_accrual_event", tick=1, fee_id="fee_funding_rail_withdraw")
    assert len(fee) == 1 and fee[0]["payer_agent_id"] == ISSUER[0] and fee[0]["trigger_id"] == "Withdraw-Payout"
    d1 = _events(events, "settlement_demand_event", tick=1, settlement_demand_id="sd_withdraw_issuer_to_rail")
    d2 = _events(events, "settlement_demand_event", tick=1, settlement_demand_id="sd_withdraw_rail_to_pop")
    assert (d1[0]["creditor_agent_id"], d1[0]["debtor_agent_id"]) == (RAIL[0], ISSUER[0])
    assert (d2[0]["creditor_agent_id"], d2[0]["debtor_agent_id"]) == ("pop_main", RAIL[0])
    assert _amount(d1[0]["amount"]) == _amount(d2[0]["amount"]) == amt
    for did in ("sd_withdraw_issuer_to_rail", "sd_withdraw_rail_to_pop"):
        assert _events(events, "settlement_resolution_event", tick=1, settlement_demand_id=did)[0]["final_status"] == "paid"
    debit = _legs(events, tick=1, trigger_id="sd_withdraw_issuer_to_rail")
    assert len(debit) == 1 and debit[0]["source_container_ref"] == CUSTOMER_FUNDS and debit[0]["pop_id"] == "pop_main"
    i_paid1 = _index(events, lambda e: e["event"] == "settlement_resolution_event"
                     and e["data"]["settlement_demand_id"] == "sd_withdraw_issuer_to_rail")
    i_acc2 = _index(events, lambda e: e["event"] == "settlement_demand_event"
                    and e["data"]["settlement_demand_id"] == "sd_withdraw_rail_to_pop")
    i_paid2 = _index(events, lambda e: e["event"] == "settlement_resolution_event"
                     and e["data"]["settlement_demand_id"] == "sd_withdraw_rail_to_pop")
    assert i_paid1 < i_acc2 < i_paid2
    assert _balance(eng) == pytest.approx(20000.0 - amt, abs=0.011), "the row falls when the issuer pays the rail"
    assert _pop_agent(eng).own_funds == pytest.approx(amt, abs=0.011), "own funds rise when the rail pays the Pop"


@pytest.mark.asyncio
async def test_mal_absorption_is_a_settlement_demand_paid_from_own_funds(tmp_path):
    """Criterion 21."""
    data = _dual_world(opening_balance=100000.0)
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    absorbed = _absorbed(events, tick=1)
    assert absorbed == pytest.approx(DEMAND * 0.5, abs=0.01)
    d = _events(events, "settlement_demand_event", tick=1, settlement_demand_id="sd_mal_absorb")
    assert len(d) == 1 and (d[0]["creditor_agent_id"], d[0]["debtor_agent_id"]) == ("MAL", "pop_main")
    assert _amount(d[0]["amount"]) == pytest.approx(absorbed, abs=0.01) and d[0]["pop_id"] == "pop_main"
    r = _events(events, "settlement_resolution_event", tick=1, settlement_demand_id="sd_mal_absorb")
    assert r[0]["final_status"] == "paid" and _amount(r[0]["settled_amount"]) == pytest.approx(absorbed, abs=0.01)
    assert _pop_agent(eng).own_funds == pytest.approx(100000.0 - absorbed, abs=0.01)
    assert eng.model.mal.container_balance == pytest.approx(absorbed, abs=0.01)
    assert _amount(_snapshots(events)[-1]["mal"]["container_balance"]) == pytest.approx(absorbed, abs=0.01)
    # MAL is on no spend route and in no routing event.
    for i in _intents(events):
        assert "MAL" not in (i.get("product_id"), i.get("destination_vendor_id"), i.get("origin_vendor_id"))
        assert i["root_kind"] in ROOT_IDS
    pay = [t for t in _events(events, "value_transfer_event", tick=1) if t["destination_agent_id"] == "MAL"]
    assert len(pay) == 1 and pay[0]["source_agent_id"] == "pop_main" and pay[0]["pop_id"] == "pop_main"


def test_no_shipped_profile_names_ctx_pop_own_funds_and_naming_it_fails(tmp_path):
    """Criterion 22."""
    for path in (DEFAULT_CONFIG, FIXTURE):
        assert "ctx.pop.own_funds" not in path.read_text(encoding="utf-8")
    data = _dual_world()
    rule = _profile(data, "prepaid_card_pipeline")["asset_transfer_rules"][0]
    rule.pop("source_claim", None)
    rule["source_container_ref"] = "ctx.pop.own_funds"
    assert _error_code(tmp_path, data) == "E_POP_FUNDS_REF_INVALID"
    data = _dual_world()
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "ctx.pop.own_funds"
    assert _error_code(tmp_path, data) == "E_POP_FUNDS_REF_INVALID"
    data = _dual_world()
    _profile(data, "funding_rail_pipeline")["value_container_construction"].append(
        {"container_ref": "ctx.pop.own_funds", "path_pattern": "[Own][{ctx.pop}]"})
    assert _error_code(tmp_path, data) == "E_POP_FUNDS_REF_INVALID"
    data = _dual_world()
    policy = _profile(data, "prepaid_card_pipeline")["settlement_payment_policies"][0]
    policy.pop("source_claim", None)
    policy["source_container_ref"] = "ctx.pop.own_funds"
    assert _error_code(tmp_path, data) == "E_POP_FUNDS_REF_INVALID"


@pytest.mark.asyncio
async def test_income_and_opening_amount_credit_the_pop_container_without_demands(tmp_path):
    """Criterion 23."""
    data = _dual_world(opening_balance=0.0, loads_per_month=0)
    _own_funds(data, 5.0, 2.0)
    eng = _engine_for(_write(tmp_path, data))
    rows = [c for c in eng.build_snapshot()["containers"] if c["container_ref"] == POP_FUNDS]
    assert len(rows) == 1 and rows[0]["product_id"] == "pop_main" and rows[0]["agent_id"] == "pop_main"
    assert rows[0]["opening_balance"] == 50000.0 and rows[0]["current_balance"] == 50000.0
    assert not rows[0]["is_sink"]
    assert _pop_agent(eng).own_funds == 50000.0
    events = await _run_ticks(eng, 1)
    assert _amount(_commits(events)[1]["income_amount"]) == 20000.0
    # No balance anywhere: W = F, everything is MAL's, paid out of own funds.
    absorbed = _absorbed(events, tick=1)
    assert _pop_agent(eng).own_funds == pytest.approx(50000.0 + 20000.0 - absorbed, abs=0.01)
    demands = _events(events, "settlement_demand_event", tick=1)
    assert {d["settlement_demand_id"] for d in demands} == {"sd_mal_absorb"}
    assert all("income" not in str(t["trigger_id"]).lower() for t in _events(events, "value_transfer_event"))
    mal_row = [c for c in eng.build_snapshot()["containers"] if c["product_id"] == "MAL"]
    assert len(mal_row) == 1 and mal_row[0]["is_sink"] and mal_row[0]["agent_id"] == "MAL"


# ================================================================ conservation, determinism, observability (24-27)

@pytest.mark.asyncio
async def test_all_containers_change_by_exactly_the_income_every_tick(tmp_path):
    """Criterion 24."""
    data = _fixture_data()
    _own_funds(data, 20.0, 5.0)
    _own_funds(data, 10.0, 3.0, "pop_qr")
    _link(data, "pop_main").update({"opening_balance": 50000.0, "withdraws_per_month": 3, "daily_attrition": 0.02})
    _link(data, "pop_qr").update({"opening_balance": 5000.0})
    _add_second_card(data, opening_balance=20000.0, withdraws_per_month=1.5)
    _product(data, *CHANNEL)["capture_rate"] = 0.8
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.2}
    _pop(data)["spending_needs"].append({"geography": "overseas", "category": "travel",
                                         "presence": "in_person", "share": 0.2, "avg_ticket": 100.0})
    _pop(data)["spending_needs"][0]["share"] = 0.3
    eng = _engine_for(_write(tmp_path, data))
    total = _total_money(eng)
    for tick in range(1, 7):
        events = await _run_ticks(eng, 1)
        income = _amount(_commits(events)[tick]["income_amount"])
        assert income > 0 and _absorbed(events, tick=tick) > 0
        assert _outcomes(events, "Load", tick=tick) or tick == 1
        new_total = _total_money(eng)
        assert (new_total - total) == pytest.approx(income, abs=0.01), f"tick {tick}"
        total = new_total
    assert _outcomes(events, "Withdraw") and _outcomes(events, "Spend")


@pytest.mark.asyncio
async def test_determinism_two_pops_two_instruments_several_needs(tmp_path):
    """Criterion 25."""
    data = _fixture_data()
    _own_funds(data, 20.0, 5.0)
    _own_funds(data, 10.0, 3.0, "pop_qr")
    _link(data, "pop_main").update({"opening_balance": 30000.0, "withdraws_per_month": 3, "daily_attrition": 0.03})
    _add_second_card(data, opening_balance=70000.0, withdraws_per_month=6)
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.0, "max": 0.3}
    _pop(data)["spending_needs"].append({"geography": "overseas", "category": "travel",
                                         "presence": "e_com", "share": 0.1, "avg_ticket": 75.0})
    _pop(data)["spending_needs"][0]["share"] = 0.4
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
    assert any(e[0] == "action_outcome" and ("intent_kind", "Absorb") in e[1] for e in a)
    assert any(e[0] == "action_outcome" and ("instrument_product_id", BETA[1]) in e[1]
               and ("intent_kind", "Spend") in e[1] for e in a)
    assert any(e[0] == "settlement_demand_event" and ("settlement_demand_id", "sd_withdraw_rail_to_pop") in e[1] for e in a)


@pytest.mark.asyncio
async def test_snapshots_and_events_carry_stage5_fields(tmp_path):
    """Criterion 26."""
    data = _dual_world(opening_balance=30000.0, daily_attrition=0.1)
    _own_funds(data, 5.0, 1.0)
    _add_second_card(data, opening_balance=70000.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    snap = _snapshots(events)[-1]
    pop = snap["pops"]["pop_main"]
    assert "mal_count" not in pop and "mal_count" not in snap["mal"] and "population_share" not in snap["mal"]
    assert "wallet_funds_total" in pop and "mal_wallet_share" in pop
    shares = [l["wallet_share"] for l in pop["product_links"]] + [pop["mal_wallet_share"]]
    assert _amount(pop["wallet_funds_total"]) > 0
    assert sum(shares) == pytest.approx(1.0, abs=1e-9)
    assert all(0.0 <= s <= 1.0 for s in shares)
    for link in pop["product_links"]:
        assert {"active_count", "dormant_count", "daily_attrition", "wallet_share"} <= set(link)
        assert link["active_count"] + link["dormant_count"] == link["onboarded_count"]
    for i in _intents(events, root_kind="Spend"):
        assert {"geography", "category", "presence", "mcc", "threeds_rate"} <= set(i)
    for i in _intents(events):
        if i["root_kind"] in ("Load", "Withdraw", "Onboard"):
            assert "category" not in i and "mcc" not in i
    for o in _outcomes(events, "Load"):
        assert (o["vendor_id"], o["product_id"]) == RAIL
        assert o["instrument_product_id"] in (ISSUER[1], BETA[1])
    absorbs = _outcomes(events, "Absorb")
    assert absorbs and all(o["vendor_id"] == "MAL" and o["product_id"] is None for o in absorbs)
    demand_ids = {d["settlement_demand_id"] for d in _events(events, "settlement_demand_event")}
    assert {"sd_load_pop_to_rail", "sd_load_rail_to_issuer", "sd_mal_absorb"} <= demand_ids
    assert "container_balance" in snap["mal"]
    channel = snap["vendors"][CHANNEL[0]]["products"][CHANNEL[1]]
    assert {(n["geography"], n["category"], n["presence"]) for n in channel["served_needs"]} == {
        ("domestic", "grocery", "in_person"), ("domestic", "fnb", "in_person"), ("domestic", "shopping", "e_com")}
    last_snapshot = [e["data"] for e in events if e["event"] == "state_snapshot"][-1]
    assert set(last_snapshot["pops"]["pop_main"].keys()) == set(eng.build_snapshot()["pops"]["pop_main"].keys())


@pytest.mark.asyncio
async def test_counts_are_integers_and_amounts_at_scale_on_every_stage5_field(tmp_path):
    """Criterion 27."""
    data = _dual_world(opening_balance=12345.67, daily_attrition=0.13, withdraws_per_month=2.1)
    _own_funds(data, 7.0, 1.3)
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.07, "max": 0.13}
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.07, "max": 0.13}
    _pop(data)["spending_needs"].append({"geography": "overseas", "category": "travel",
                                         "presence": "in_person", "share": 0.2, "avg_ticket": 33.33})
    _pop(data)["spending_needs"][0]["share"] = 0.3
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)

    def at_scale(v) -> bool:
        return isinstance(v, dict) and len(v["amount"].split(".")[1]) == 2

    for o in _outcomes(events):
        for key in ("accepted_pop_count", "rejected_pop_count", "successful_txn_count", "failed_txn_count"):
            assert isinstance(o[key], int)
        assert at_scale(o["successful_total_amount"]) and at_scale(o["failed_total_amount"])
    for d in _events(events, "settlement_demand_event"):
        assert isinstance(d["txn_count_basis"], int) and at_scale(d["amount"])
    snap = _snapshots(events)[-1]
    pop = snap["pops"]["pop_main"]
    assert at_scale(pop["own_funds"]) and at_scale(pop["wallet_funds_total"])
    assert isinstance(pop["mal_wallet_share"], float)
    for link in pop["product_links"]:
        for key in ("onboarded_count", "active_count", "dormant_count"):
            assert isinstance(link[key], int), key
        assert isinstance(link["wallet_share"], float)
    mal = snap["mal"]
    assert isinstance(mal["absorbed_txn_count"], int) and at_scale(mal["absorbed_amount"])
    assert at_scale(mal["container_balance"])
    for commit in _commits(events).values():
        for key, value in commit.items():
            if key.endswith("_count"):
                assert isinstance(value, int), key
            elif key.endswith("_amount"):
                assert at_scale(value), key
    assert isinstance(_pop_agent(eng).own_funds, float)
    assert isinstance(_pop_agent(eng).products[ISSUER[0]][ISSUER[1]].active_count, float)


# ================================================================ delivery (28-36)

def test_default_config_has_the_stage5_shape():
    """Criterion 28."""
    cfg, warns = load_config(DEFAULT_CONFIG)
    assert "W_NEED_UNSERVED" in {w.code for w in warns}
    assert {w.code for w in warns} - {"W_NEED_UNSERVED"} == set()
    issuers = [(v.vendor_id, p) for v in cfg.world.vendor_agents for p in v.products
               if p.product_class == "RetailPayment-Card-Prepaid"]
    assert {v for v, _ in issuers} == {"vendor_alpha", "vendor_beta"}
    pop = cfg.world.pops[0]
    assert {l.product_id for l in pop.product_links} == {"prod_prepaid_alpha", "prod_prepaid_beta"}
    assert len(pop.spending_needs) >= 2 and sum(n.share for n in pop.spending_needs) == pytest.approx(1.0)
    channel = next(p for v in cfg.world.vendor_agents for p in v.products if p.product_class == "SinkChannelProduct")
    assert channel.served_needs and "default" in channel.coding_table
    unserved = [n for n in pop.spending_needs if not channel.serves(*n.key)]
    assert unserved, "at least one need no channel serves"
    for pid, demand_id in (("funding_rail_pipeline", "sd_load_pop_to_rail"),
                           ("funding_rail_pipeline", "sd_withdraw_rail_to_pop"),
                           ("prepaid_card_pipeline", "sd_load_rail_to_issuer"),
                           ("prepaid_card_pipeline", "sd_withdraw_issuer_to_rail")):
        profile = next(p for p in cfg.pipeline.pipeline_profiles if p.pipeline_profile_id == pid)
        assert any(d.settlement_demand_id == demand_id for s in profile.settlement_demand_sequences
                   for d in s.settlement_demands), demand_id
    for _, issuer in issuers:
        assert issuer.bound_product_id("funding_rail_product") == "prod_bank_transfer"
    assert not hasattr(pop, "daily_transact_count")


def test_fixture_has_the_stage5_shape():
    """Criterion 29."""
    cfg, _ = load_config(FIXTURE)
    for pop in cfg.world.pops:
        assert pop.spending_needs and sum(n.share for n in pop.spending_needs) == pytest.approx(1.0)
    for v in cfg.world.vendor_agents:
        for p in v.products:
            if p.product_class == "SinkChannelProduct":
                assert p.served_needs and p.coding_table and "default" in p.coding_table
    text = FIXTURE.read_text(encoding="utf-8")
    assert "daily_transact_count" not in text and "ctx.pop.own_funds" not in text
    assert "sd_load_pop_to_rail" in text and "sd_withdraw_rail_to_pop" in text


@pytest.mark.asyncio
async def test_default_world_splits_each_need_across_both_cards_and_mal(tmp_path):
    """Criterion 30 (scenario completion condition of spec 11, Stage 5)."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    # Tick 1: loads accepted and settled, nothing spendable yet; MAL absorbs.
    assert _outcomes(events, "Load", tick=1) and _outcomes(events, "Spend", tick=1) == []
    assert _absorbed(events, tick=1) > 0
    # Tick 2: both instruments and MAL receive spend in the same tick.
    spends = _outcomes(events, "Spend", tick=2)
    by_instrument = {pid: [o for o in spends if o["instrument_product_id"] == pid]
                     for pid in ("prod_prepaid_alpha", "prod_prepaid_beta")}
    assert all(by_instrument.values()) and _absorbed(events, tick=2) > 0
    # Each need keeps its mix: the category split is the same on both cards.
    cfg = eng.cfg
    shares = {n.category: n.share for n in cfg.world.pops[0].spending_needs}
    for pid, outs in by_instrument.items():
        total = _sum_amount(outs)
        for o in outs:
            # Friction and balance factors are per card, not per need: the
            # relative weight of a category on a card is its need share among
            # the served needs (requested quantities are proportional).
            requested = _amount(o["successful_total_amount"]) + _amount(o["failed_total_amount"])
            req_total = sum(_amount(x["successful_total_amount"]) + _amount(x["failed_total_amount"]) for x in outs)
            served_total = sum(shares[x["category"]] for x in outs)
            assert requested / req_total == pytest.approx(shares[o["category"]] / served_total, rel=1e-3)
    # The instrument split follows funds: requested amounts are in the ratio
    # of the balances the Pop read.
    tick1 = _snapshots(events)[0]["pops"]["pop_main"]
    balances = {l["product_id"]: _amount(l["instrument_balance"]) for l in tick1["product_links"]}
    req = {pid: sum(_amount(o["successful_total_amount"]) + _amount(o["failed_total_amount"]) for o in outs)
           for pid, outs in by_instrument.items()}
    assert req["prod_prepaid_alpha"] / req["prod_prepaid_beta"] == pytest.approx(
        balances["prod_prepaid_alpha"] / balances["prod_prepaid_beta"], rel=1e-3)
    # The unserved need is absorbed in full every tick.
    travel = _outcomes(events, "Absorb", tick=2, category="travel")
    assert len(travel) == 1 and _amount(travel[0]["successful_total_amount"]) == pytest.approx(
        10000 * 0.40 * 22.5 * 0.15, abs=0.01)


def _case_channel_without_served_needs(d):
    del _product(d, *CHANNEL)["served_needs"]


def _case_channel_without_coding_table(d):
    del _product(d, *CHANNEL)["coding_table"]


def _case_channel_coding_without_default(d):
    del _product(d, *CHANNEL)["coding_table"]["default"]


def _case_channel_mcc_three_digits(d):
    _product(d, *CHANNEL)["coding_table"]["grocery"]["mcc"] = "541"


def _case_channel_threeds_out_of_range(d):
    _product(d, *CHANNEL)["coding_table"]["grocery"]["threeds_rate"] = 1.5


def _case_needs_on_non_channel(d):
    _product(d, *ISSUER)["served_needs"] = []


def _case_attrition_out_of_range(d):
    _link(d)["daily_attrition"] = 1.2


def _case_own_funds_ref(d):
    rule = _profile(d, "prepaid_card_pipeline")["asset_transfer_rules"][0]
    rule.pop("source_claim", None)
    rule["source_container_ref"] = "ctx.pop.own_funds"


def _case_rail_demand_missing(d):
    seq = _profile(d, "funding_rail_pipeline")["settlement_demand_sequences"][0]
    seq["settlement_demands"] = [x for x in seq["settlement_demands"]
                                 if x["settlement_demand_id"] != "sd_load_pop_to_rail"]


def _case_rail_demand_not_pop(d):
    _demand_cfg(d, "funding_rail_pipeline", "sd_load_pop_to_rail")["debtor_role"] = "ctx.instrument"


def _case_issuer_demand_missing(d):
    seq = _profile(d, "prepaid_card_pipeline")["settlement_demand_sequences"][0]
    seq["settlement_demands"] = [x for x in seq["settlement_demands"]
                                 if x["settlement_demand_id"] != "sd_withdraw_issuer_to_rail"]


def _case_rail_unbound(d):
    """The issuer binds and references the rail under another name: the
    profile resolves, but no `funding_rail_product` role is bound."""
    issuer = _product(d, *ISSUER)
    roles = issuer["pipeline_role_bindings"]["entity_roles"]
    roles["payout_rail_product"] = roles.pop("funding_rail_product")
    prof = _profile(d, "prepaid_card_pipeline")
    for intent in prof["transaction_intents"]:
        for dest in intent["destinations"]:
            if dest["destination_role"] == "funding_rail_product":
                dest["destination_role"] = "payout_rail_product"
    for seq in prof["settlement_demand_sequences"]:
        for x in seq["settlement_demands"]:
            for side in ("creditor_role", "debtor_role"):
                if x[side] == "funding_rail_product":
                    x[side] = "payout_rail_product"


def _case_opening_cash_short(d):
    _product(d, *ISSUER)["pipeline_role_bindings"]["value_container_balances"][0]["opening_amount"] = 1000.0


HARD_ERROR_CASES = [
    ("E_CHANNEL_NEEDS_INVALID", _case_channel_without_served_needs),
    ("E_CHANNEL_NEEDS_INVALID", _case_channel_without_coding_table),
    ("E_CHANNEL_NEEDS_INVALID", _case_channel_coding_without_default),
    ("E_CHANNEL_NEEDS_INVALID", _case_channel_mcc_three_digits),
    ("E_CHANNEL_NEEDS_INVALID", _case_channel_threeds_out_of_range),
    ("E_CHANNEL_NEEDS_INVALID", _case_needs_on_non_channel),
    ("E_ATTRITION_OUT_OF_RANGE", _case_attrition_out_of_range),
    ("E_POP_FUNDS_REF_INVALID", _case_own_funds_ref),
    ("E_POP_SETTLEMENT_INVALID", _case_rail_demand_missing),
    ("E_POP_SETTLEMENT_INVALID", _case_rail_demand_not_pop),
    ("E_POP_SETTLEMENT_INVALID", _case_issuer_demand_missing),
    ("E_FUNDING_RAIL_UNBOUND", _case_rail_unbound),
    ("E_OPENING_CASH_SHORT", _case_opening_cash_short),
]


@pytest.mark.parametrize("code,mutate", HARD_ERROR_CASES,
                         ids=[f"{c}:{m.__name__}" for c, m in HARD_ERROR_CASES])
def test_stage5_hard_error_codes_returned_exactly(tmp_path, code, mutate):
    """Criterion 31."""
    data = _dual_world()
    mutate(data)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write(tmp_path, data))
    assert exc.value.code == code, exc.value.message


def test_every_stage5_hard_code_is_covered():
    assert {c for c, _ in HARD_ERROR_CASES} | {"E_SPENDING_NEEDS_INVALID"} == STAGE5_HARD_CODES


def test_stage5_warnings_do_not_block(tmp_path):
    """Criterion 31, warnings."""
    data = _dual_world()
    _pop(data)["spending_needs"][0]["category"] = "pharmacy"
    cfg, warns = load_config(_write(tmp_path, data, "a.yaml"))
    assert "W_NEED_UNSERVED" in {w.code for w in warns} and cfg.pipeline.is_runtime
    data = _dual_world()
    prof = _profile(data, "prepaid_card_pipeline")
    prof["asset_transfer_rules"] = [r for r in prof["asset_transfer_rules"]
                                    if r["trigger_id"] != "sd_load_rail_to_issuer"]
    cfg, warns = load_config(_write(tmp_path, data, "b.yaml"))
    assert "W_BALANCE_NOT_FUNDED" in {w.code for w in warns}
    # The Stage 3 form (a rule triggered by the Load intent) no longer counts.
    data = _dual_world()
    prof = _profile(data, "prepaid_card_pipeline")
    for r in prof["asset_transfer_rules"]:
        if r["trigger_id"] == "sd_load_rail_to_issuer":
            r["trigger_id"] = "Load"
    _, warns = load_config(_write(tmp_path, data, "c.yaml"))
    assert "W_BALANCE_NOT_FUNDED" in {w.code for w in warns}


def test_no_shipped_file_or_engine_path_depends_on_retired_behavior():
    """Criterion 32 (static part)."""
    import engine.agents.pop as pop_module
    import engine.pipeline.executor as executor_module
    pop_src = inspect.getsource(pop_module)
    for retired in ("mal_count", "resolved_share", "mal_limit", "load_limit", "daily_transact_count"):
        assert retired not in pop_src, retired
    assert "_OwnFundsEndpoint" not in inspect.getsource(executor_module)
    for path in (DEFAULT_CONFIG, FIXTURE, ROOT / "configs" / "prototype_v0.yaml",
                 ROOT / "configs" / "prototype_v2_foundations_example.yaml"):
        text = path.read_text(encoding="utf-8")
        assert "daily_transact_count" not in text and "ctx.pop.own_funds" not in text
        # ADR-0008 retirements: the Pop vault and `{ctx.pop}` container paths.
        assert "pop_own_funds" not in text and "{ctx.pop}" not in text


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_world_builder_accepts_stage5_worlds(path):
    """Criterion 34."""
    from engine.config.loader import load_config_from_string
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    body = path.read_text(encoding="utf-8")
    validation = validate_yaml_string(body).to_dict()
    assert validation["errors"] == [], validation["errors"]
    normalized = normalize_yaml_string(body).to_dict()
    cfg, _ = load_config_from_string(normalized["normalized_yaml"])
    assert all(p.spending_needs for p in cfg.world.pops)
    report = analyze_yaml_string(body)
    assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]


# ================================================================ remediation (handoff 86, criteria 1-9)

def _no_spend(data: dict) -> dict:
    """Spend off, so that MAL takes nothing and own funds move only by funding."""
    _pop(data)["daily_active"] = 0.0
    return data


@pytest.mark.asyncio
async def test_funding_demands_are_not_netted_and_netting_demands_still_net(tmp_path):
    """Handoff 86 criteria 1 and 2 (ADR-0005 decision 45)."""
    # A load and a withdrawal of equal amounts through the same rail in the
    # same tick: 500 onboarded x target 200 - 50,000 opening = 50,000 to load;
    # 50,000 x withdraws_per_month 1.0 to withdraw.
    data = _no_spend(_dual_world(opening_balance=50000.0, load_target_amount=200.0, withdraws_per_month=30))
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    load = _sum_amount(_outcomes(events, "Load", tick=1))
    withdraw = _sum_amount(_outcomes(events, "Withdraw", tick=1))
    assert load == pytest.approx(50000.0, abs=0.01) and withdraw == pytest.approx(load, abs=0.01)
    demands = {d["settlement_demand_id"]: d for d in _events(events, "settlement_demand_event", tick=1)}
    assert all(demands[k]["netting"] is False for k in ("sd_load_pop_to_rail", "sd_withdraw_rail_to_pop",
                                                      "sd_load_rail_to_issuer", "sd_withdraw_issuer_to_rail"))
    invoices = _events(events, "invoice_transaction_event", tick=1, invoice_category="settlement_demand")
    by_demand = {i["settlement_demand_id"]: i for i in invoices}
    assert {"sd_load_pop_to_rail", "sd_withdraw_rail_to_pop"} <= set(by_demand)
    for did in ("sd_load_pop_to_rail", "sd_withdraw_rail_to_pop"):
        inv = by_demand[did]
        assert inv["payable"] is True and inv["component_count"] == 1
        assert _amount(inv["amount"]) == pytest.approx(50000.0, abs=0.01), "its own amount, not the net"
    assert not any(i["settlement_status"] == "netted_internal" for i in invoices)
    paid = {r["settlement_demand_id"]: r for r in _events(events, "settlement_resolution_event", tick=1)}
    for did in ("sd_load_pop_to_rail", "sd_load_rail_to_issuer", "sd_withdraw_issuer_to_rail", "sd_withdraw_rail_to_pop"):
        assert paid[did]["final_status"] == "paid" and _amount(paid[did]["settled_amount"]) == pytest.approx(50000.0, abs=0.01)
    # Own funds fell by the load and rose by the withdrawal; the balance rose
    # by the load and fell by the withdrawal, each when its own chain paid.
    assert _pop_agent(eng).own_funds == pytest.approx(100000.0, abs=0.02)
    assert _balance(eng) == pytest.approx(50000.0, abs=0.02)
    credits = _legs(events, tick=1, trigger_id="sd_load_rail_to_issuer")
    debits = _legs(events, tick=1, trigger_id="sd_withdraw_issuer_to_rail")
    assert len(credits) == 1 and len(debits) == 1
    assert _amount(credits[0]["amount"]) == _amount(debits[0]["amount"]) == pytest.approx(50000.0, abs=0.01)

    # Netting demands still net within their grouping tuple: the scheme's
    # purchase and refund demands of one clearing day become one invoice.
    data = _dual_world()
    _pop(data)["refund_to_purchase_ratio"] = 0.05
    eng2 = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev = await _run_ticks(eng2, 4)   # the fixture issues the scheme invoice on the next working day
    scheme = [d for d in _events(ev, "settlement_demand_event", tick=2)
              if d["settlement_demand_id"] in ("sd_scheme_purchase_clearing", "sd_scheme_refund_clearing")]
    assert scheme and all(d["netting"] is True for d in scheme)
    purchase = sum(_amount(d["amount"]) for d in scheme if d["settlement_demand_id"] == "sd_scheme_purchase_clearing")
    refund = sum(_amount(d["amount"]) for d in scheme if d["settlement_demand_id"] == "sd_scheme_refund_clearing")
    assert purchase > refund > 0
    netted = [i for i in _events(ev, "invoice_transaction_event", invoice_category="settlement_demand")
              if {i["creditor_agent_id"], i["debtor_agent_id"]} == {SCHEME[0], ISSUER[0]}
              and set(i["component_tick_ids"]) == {2}]
    assert len(netted) == 1 and netted[0]["component_count"] == len(scheme)
    assert _amount(netted[0]["amount"]) == pytest.approx(purchase - refund, abs=0.02)


@pytest.mark.asyncio
async def test_load_is_rejected_when_the_instrument_cannot_take_it(tmp_path):
    """Handoff 86 criteria 3, 4, 5 and 6 (ADR-0005 decision 46)."""
    # 3: CloseTransacting on the instrument.
    data = _no_spend(_dual_world(opening_balance=0.0))
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data, "closed.yaml"))
    _issuer(eng).close_transacting()
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "TRANSACT_CLOSED"
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_load_pop_to_rail") == []
    assert _pop_agent(eng).own_funds == 100000.0 and _balance(eng) == 0.0

    # 4: an issuer that is not operational (the Pop starts onboarded, since
    # the same gate refuses onboarding).
    data = _no_spend(_dual_world(opening_balance=0.0, onboarded_count=1000))
    _own_funds(data, 10.0, 0.0)
    _pop(data)["daily_onboard"] = 0.0
    _vendor(data, ISSUER[0])["operational"] = False
    eng = _engine_for(_write(tmp_path, data, "offline.yaml"))
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "VENDOR_NOT_OPERATIONAL"
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_load_pop_to_rail") == []
    assert _pop_agent(eng).own_funds == 100000.0

    # 5: no balance container.
    data = _no_spend(_dual_world(opening_balance=0.0))
    _own_funds(data, 10.0, 0.0)
    # The instrument names no balance container, and its profile declares no
    # `{ctx.holder}` container (ADR-0008 decision 84: with one, the world is
    # `E_HOLDER_CONTAINER_INVALID`).
    issuer = _product(data, *ISSUER)
    balance_ref = issuer.pop("balance_container_ref")
    prof = _profile(data, issuer["pipeline_profile_id"])
    prof["value_container_construction"] = [
        c for c in prof["value_container_construction"] if c["container_ref"] != balance_ref]
    prof["asset_transfer_rules"] = [
        r for r in prof["asset_transfer_rules"]
        if balance_ref not in (r.get("source_container_ref"), r.get("destination_container_ref"))]
    eng = _engine_for(_write(tmp_path, data, "nocontainer.yaml"))
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "NO_BALANCE_CONTAINER"
    assert _pop_agent(eng).own_funds == 100000.0

    # 6: the rail's own gate still applies.
    data = _no_spend(_dual_world(opening_balance=0.0))
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data, "rail.yaml"))
    eng.model.vendors[RAIL[0]].products[RAIL[1]].close_transacting()
    events = await _run_ticks(eng, 1)
    load = _outcomes(events, "Load", tick=1)[0]
    assert load["status"] == "failure" and load["reason_code"] == "TRANSACT_CLOSED"
    assert _pop_agent(eng).own_funds == 100000.0
    # With every gate open the same world loads and settles both legs in the tick.
    eng = _engine_for(_write(tmp_path, data, "open.yaml"))
    events = await _run_ticks(eng, 1)
    assert _outcomes(events, "Load", tick=1)[0]["status"] == "success"
    assert _balance(eng) == pytest.approx(50000.0, abs=0.01)


@pytest.mark.asyncio
async def test_settlement_pass_has_no_round_cap_and_stops_on_a_cycle(tmp_path):
    """Handoff 86 criteria 7 and 8."""
    import engine.pipeline.executor as executor_module
    src = inspect.getsource(executor_module)
    assert "_MAX_SETTLEMENT_ROUNDS" not in src and "settlement_rounds_exhausted" not in src
    # A normal load and withdrawal chain finishes in the tick with no operator message.
    data = _no_spend(_dual_world(opening_balance=50000.0, load_target_amount=200.0, withdraws_per_month=15))
    _own_funds(data, 10.0, 0.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    assert _events(events, "operator_message_event") == []
    paid = {r["settlement_demand_id"] for r in _events(events, "settlement_resolution_event", tick=1)
            if r["final_status"] == "paid"}
    assert {"sd_load_pop_to_rail", "sd_load_rail_to_issuer", "sd_withdraw_issuer_to_rail",
            "sd_withdraw_rail_to_pop"} <= paid
    ev2 = await _run_ticks(eng, 1)
    assert _balance(eng) > 0 and _events(ev2, "operator_message_event") == []

    # Demands that trigger one another: the rail re-accrues the Pop's demand
    # whenever the issuer has been paid. The pass stops as soon as a demand
    # paid earlier in the pass is paid again, and says so.
    data = _no_spend(_dual_world(opening_balance=0.0))
    _own_funds(data, 100.0, 0.0)
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["trigger_ids"] = [
        "Load", "sd_load_rail_to_issuer"]
    eng = _engine_for(_write(tmp_path, data, "cycle.yaml"))
    events = await _run_ticks(eng, 1)
    msgs = _events(events, "operator_message_event", tick=1, message_type="settlement_cycle_detected")
    assert len(msgs) == 1 and "sd_load_pop_to_rail" in msgs[0]["body"]
    assert msgs[0]["message_id"] == "msg_1_warning_settlement_cycle_detected", "the same id on every run"
    pop_to_rail = [r for r in _events(events, "settlement_resolution_event", tick=1)
                   if r["settlement_demand_id"] == "sd_load_pop_to_rail"]
    assert len(pop_to_rail) == 2, "paid once, re-triggered, paid again, then stopped"


def test_netting_must_be_a_boolean(tmp_path):
    """Handoff 86 criterion 9: E_NETTING_INVALID."""
    data = _dual_world()
    _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["netting"] = "yes"
    assert _error_code(tmp_path, data) == "E_NETTING_INVALID"
    data = _dual_world()
    _demand_cfg(data, "prepaid_card_pipeline", "sd_load_rail_to_issuer")["netting"] = 0
    assert _error_code(tmp_path, data) == "E_NETTING_INVALID"
    data = _dual_world()
    del _demand_cfg(data, "funding_rail_pipeline", "sd_load_pop_to_rail")["netting"]
    cfg, _ = load_config(_write(tmp_path, data, "default.yaml"))
    rail = next(p for p in cfg.pipeline.pipeline_profiles if p.pipeline_profile_id == "funding_rail_pipeline")
    assert next(d for s in rail.settlement_demand_sequences for d in s.settlement_demands
                if d.settlement_demand_id == "sd_load_pop_to_rail").netting is True
