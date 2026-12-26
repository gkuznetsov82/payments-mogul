"""Market At Large, Stage 4 of ADR-0005 (handoff 80, acceptance criteria 1-23).

Specs: 11 §MAL, 31 §Stage 4 contracts, 32 §Consumer funds (MAL mass, limits,
conservation), 33 §Stage 4, 40 §Stage 4, 50 §Stage 4, 52 §Stage 4, 60 §View A.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing):
    pop_main --Spend / Return--> card channel (dual_message, delay 1)
    pop_qr   --Spend / Return--> QR channel   (single_message)
    both hold prod_prepaid_alpha and start wholly on MAL (onboarded_count 0).
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest
import yaml as pyyaml

from engine.agents.mal import MarketAtLarge
from engine.agents.pop import GenericPop
from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import ControlCommand, SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
SHIPPED_CONFIGS = [
    ROOT / "configs" / "prototype_v3_runtime_example.yaml",
    ROOT / "configs" / "prototype_v0.yaml",
    ROOT / "configs" / "prototype_v2_foundations_example.yaml",
    FIXTURE,
]

CHANNEL = ("vendor_merchants_row", "prod_card_acceptance")
QR_CHANNEL = ("vendor_qr_row", "prod_qr_acceptance")
PROCESSOR = ("vendor_processor", "prod_processor_services")
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
BETA = ("vendor_beta", "prod_prepaid_beta")
ROOT_IDS = {"Onboard", "Load", "Spend", "Return", "Withdraw"}
PIPELINE_EVENTS = {"transaction_intent_event", "fee_event", "settlement_demand_event",
                   "posting_entry_event", "value_transfer_event", "invoice_event"}


# ---------------------------------------------------------------- helpers

def _fixture_data() -> dict:
    return pyyaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


def _vendor(data: dict, vendor_id: str) -> dict:
    return next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    return next(p for p in _vendor(data, vendor_id)["products"] if p["product_id"] == product_id)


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


def _write(tmp_path, data: dict, name: str = "cfg.yaml") -> Path:
    p = tmp_path / name
    p.write_text(pyyaml.dump(data), encoding="utf-8")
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


def _snapshots(events: list[dict]) -> list[dict]:
    return [e["data"] for e in events if e["event"] == "state_snapshot"]


def _commits(events: list[dict]) -> dict[int, dict]:
    return {e["data"]["tick_id"]: e["data"] for e in events if e["event"] == "tick_committed"}


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _absorbed(events: list[dict], tick: int | None = None, pop_id: str | None = None) -> float:
    return sum(_amount(o["successful_total_amount"])
               for o in _outcomes(events, "Absorb", tick=tick, pop_id=pop_id))


def _pop_agent(eng: SimulationEngine, pop_id: str = "pop_main") -> GenericPop:
    return eng.model.pops[pop_id]


def _total_money(eng: SimulationEngine) -> float:
    """Spec 32 §Conservation: Pop own funds + every value container."""
    return (sum(p.own_funds for p in eng.model.pops.values())
            + sum(c.current_balance for c in eng._pipeline_executor.balance_store.iter_containers()))


def _pop_identity(snap_pop: dict) -> None:
    """Criterion 4 on the wire: mal_count = pop_count − Σ onboarded_count, Σ <= pop_count."""
    onboarded = sum(l["onboarded_count"] for l in snap_pop["product_links"])
    assert onboarded <= snap_pop["pop_count"]
    assert snap_pop["mal_count"] == snap_pop["pop_count"] - onboarded


# ================================================================ config and validation (1-3)

def test_world_without_mal_section_uses_defaults_and_authored_values_win(tmp_path):
    """Criterion 1."""
    cfg, _ = load_config(FIXTURE)
    assert "mal" not in pyyaml.safe_load(FIXTURE.read_text(encoding="utf-8"))["world"]
    assert (cfg.world.mal.mal_id, cfg.world.mal.mal_label) == ("MAL", "Market At Large")
    eng = SimulationEngine(cfg)
    assert isinstance(eng.model.mal, MarketAtLarge)
    assert (eng.model.mal.mal_id, eng.model.mal.mal_label) == ("MAL", "Market At Large")
    snap = eng.build_snapshot()["mal"]
    assert (snap["mal_id"], snap["mal_label"]) == ("MAL", "Market At Large")

    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": "rest_of_market", "mal_label": "Rest of the market"}
    eng2 = _engine_for(_write(tmp_path, data))
    assert (eng2.model.mal.mal_id, eng2.model.mal.mal_label) == ("rest_of_market", "Rest of the market")
    assert eng2.build_snapshot()["mal"]["mal_id"] == "rest_of_market"


def test_stage4_hard_error_codes_are_returned_exactly(tmp_path):
    """Criterion 2: each code of spec 50 §Stage 4 from a config violating only that rule."""
    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": ""}
    assert _error_code(tmp_path, data) == "E_MAL_ID_INVALID"

    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": ISSUER[0]}
    assert _error_code(tmp_path, data) == "E_MAL_ID_INVALID"

    # Each link alone fits in the Pop; together they do not.
    data = _fixture_data()
    _add_second_card(data)
    _link(data)["onboarded_count"] = 6000
    _link(data, product_id=BETA[1])["onboarded_count"] = 6000
    assert _error_code(tmp_path, data) == "E_ONBOARDED_TOTAL_INVALID"

    # The Stage 1 per-link rule still wins when one link alone is too big.
    data = _fixture_data()
    _link(data)["onboarded_count"] = 10001
    assert _error_code(tmp_path, data) == "E_ONBOARDED_COUNT_INVALID"

    # Exactly the whole Pop is allowed: the rest (none) starts on MAL.
    data = _fixture_data()
    _add_second_card(data)
    _link(data)["onboarded_count"] = 4000
    _link(data, product_id=BETA[1])["onboarded_count"] = 6000
    cfg, _ = load_config(_write(tmp_path, data))
    assert sum(l.onboarded_count for l in cfg.world.pops[0].product_links) == 10000


@pytest.mark.asyncio
async def test_mal_is_not_a_vendor_for_links_or_commands(tmp_path):
    """Criterion 3 (and 14): links naming mal_id fail with the target-missing
    codes; a control command addressed to mal_id is treated like one for an
    unknown vendor; MAL is in no vendor roster and has no gates."""
    data = _fixture_data()
    _link(data)["vendor_id"] = "MAL"
    assert _error_code(tmp_path, data) == "E_LINK_TARGET_MISSING"

    data = _fixture_data()
    _pop(data)["channel_links"][0]["vendor_id"] = "MAL"
    assert _error_code(tmp_path, data) == "E_CHANNEL_LINK_TARGET_MISSING"

    eng = _engine_for(_write(tmp_path, _dual_world()))
    assert "MAL" not in eng.model.vendors
    assert "MAL" not in eng.build_snapshot()["vendors"]
    gates_before = {(vid, pid): (p.accepting_onboard, p.accepting_transact)
                    for vid, v in eng.model.vendors.items() for pid, p in v.products.items()}
    ack_mal = await eng.submit_command(ControlCommand(
        command_id="c-mal", command_type="CloseOnboarding", vendor_id="MAL", product_id="anything"))
    ack_unknown = await eng.submit_command(ControlCommand(
        command_id="c-unknown", command_type="CloseOnboarding", vendor_id="no_such_vendor",
        product_id="anything"))
    assert (ack_mal.accepted, ack_mal.rejection_reason, ack_mal.command_scope) == \
        (ack_unknown.accepted, ack_unknown.rejection_reason, ack_unknown.command_scope)
    events = await _run_ticks(eng, 1)
    processed = _events(events, "tick_user_inputs_processed")[0]
    assert processed["command_count"] == 2
    gates_after = {(vid, pid): (p.accepting_onboard, p.accepting_transact)
                   for vid, v in eng.model.vendors.items() for pid, p in v.products.items()}
    assert gates_after == gates_before, "a command addressed to MAL changes nothing"
    mal = eng.model.mal
    for attr in ("close_onboarding", "open_onboarding", "close_transacting", "open_transacting",
                 "products", "gate_reason", "accepting_onboard", "accepting_transact"):
        assert not hasattr(mal, attr), attr
    # The absorbed spend of that tick was not stopped by anything.
    assert _absorbed(events, tick=1) > 0


# ================================================================ population (4-6)

@pytest.mark.asyncio
async def test_mal_mass_identity_holds_every_committed_tick(tmp_path):
    """Criterion 4, with two instruments racing for the same Pop."""
    data = _dual_world()
    _pop(data)["daily_onboard"] = 0.3
    _add_second_card(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 5)
    snaps = _snapshots(events)
    assert len(snaps) == 5
    for snap in snaps:
        _pop_identity(snap["pops"]["pop_main"])
    pop = _pop_agent(eng)
    assert pop.resolved_count <= pop.pop_count + 1e-9
    assert abs(pop.mal_count - (pop.pop_count - pop.resolved_count)) < 1e-9
    assert snaps[-1]["pops"]["pop_main"]["mal_count"] == 0, "both cards together emptied MAL"


@pytest.mark.asyncio
async def test_onboard_requests_are_limited_by_mal_mass_and_scaled_together(tmp_path):
    """Criterion 5."""
    data = _dual_world()
    _pop(data)["daily_onboard"] = 0.6     # 6,000 per link per tick; MAL mass is 10,000
    _add_second_card(data)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 2)
    t1 = {o["product_id"]: o for o in _outcomes(events, "Onboard", tick=1)}
    assert set(t1) == {ISSUER[1], BETA[1]}
    requested = {pid: o["accepted_pop_count"] + o["rejected_pop_count"] for pid, o in t1.items()}
    assert sum(requested.values()) == 10000, "together exactly the MAL mass at the start of the call"
    assert requested[ISSUER[1]] == requested[BETA[1]] == 5000, "both scaled by the same factor"
    pop = _pop_agent(eng)
    assert pop.products[ISSUER[0]][ISSUER[1]].onboarded_count == pytest.approx(5000)
    assert pop.products[BETA[0]][BETA[1]].onboarded_count == pytest.approx(5000)
    assert pop.mal_count == 0
    # Tick 2: MAL is empty, so no onboard request is emitted at all.
    assert _outcomes(events, "Onboard", tick=2) == []
    assert _events(events, "transaction_intent_event", tick=2, root_kind="Onboard") == []


@pytest.mark.asyncio
async def test_single_instrument_request_never_exceeds_remaining_mal_mass(tmp_path):
    """Criterion 5, one instrument: the last request is cut to what is left on MAL."""
    data = _dual_world()
    _pop(data)["daily_onboard"] = 0.4
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 4)
    requested = [o["accepted_pop_count"] + o["rejected_pop_count"]
                 for o in _outcomes(events, "Onboard")]
    assert requested == [4000, 4000, 2000], requested
    _pop_identity(_snapshots(events)[-1]["pops"]["pop_main"])
    assert _pop_agent(eng).mal_count == 0


@pytest.mark.asyncio
async def test_population_leaves_mal_only_by_onboarding_and_never_returns(tmp_path):
    """Criterion 6: a Pop that stops loading stays on its instrument; no offboarding."""
    data = _dual_world(daily_load=0.0, opening_balance=50.0, daily_withdraw=1.0)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 6)
    mal_counts = [s["pops"]["pop_main"]["mal_count"] for s in _snapshots(events)]
    assert mal_counts == sorted(mal_counts, reverse=True) and mal_counts[-1] < mal_counts[0]
    onboarded = [s["pops"]["pop_main"]["product_links"][0]["onboarded_count"] for s in _snapshots(events)]
    assert onboarded == sorted(onboarded)
    # The balance was withdrawn in full on tick 1 and never reloaded, yet the
    # population stays on the instrument.
    assert _snapshots(events)[-1]["pops"]["pop_main"]["product_links"][0]["instrument_balance"]["amount"] == "0.00"
    assert not any("Offboard" in str(e["data"].get("intent_kind")) or
                   "Offboard" in str(e["data"].get("intent_id")) for e in events)
    assert not hasattr(GenericPop, "Offboard") and not hasattr(MarketAtLarge, "Offboard")


# ================================================================ funds (7-11)

@pytest.mark.asyncio
async def test_own_funds_are_split_per_capita_between_loads_and_mal(tmp_path):
    """Criterion 7: loads <= own_funds × r, absorbed <= own_funds × (1 − r)."""
    data = _dual_world()
    _pop(data)["own_funds"] = {"opening_amount": 1.0, "daily_income": 0.0}   # 10,000 in total
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 1)
    pop = _pop_agent(eng)
    r = pop.resolved_share                       # 500 / 10,000 after the tick-1 onboarding
    assert r == pytest.approx(0.05)
    loaded = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", tick=1))
    absorbed = _absorbed(events, tick=1)
    assert loaded <= 10000.0 * r + 0.01 and loaded == pytest.approx(10000.0 * r, abs=0.01)
    assert absorbed <= 10000.0 * (1 - r) + 0.01 and absorbed == pytest.approx(10000.0 * (1 - r), abs=0.01)
    assert pop.own_funds == pytest.approx(0.0, abs=0.02)


@pytest.mark.asyncio
async def test_mal_absorbs_demand_at_pop_parameters_capped_by_its_limit(tmp_path):
    """Criterion 8: amount = min(mass × daily_active × daily_transact_amount, MAL limit),
    count scaled by the same factor."""
    # Unconstrained: the fixture's own funds are ample.
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 1)
    absorb = _outcomes(events, "Absorb", tick=1)
    assert len(absorb) == 1
    mass = 10000 - 500                            # tick-1 onboarding at daily_onboard 0.05, no friction
    assert _amount(absorb[0]["successful_total_amount"]) == pytest.approx(mass * 0.40 * 22.5, abs=0.01)
    assert absorb[0]["successful_txn_count"] == round(mass * 0.40 * 1.2)

    # Constrained: the MAL limit binds and the count is scaled by the same factor.
    data = _dual_world()
    _pop(data)["own_funds"] = {"opening_amount": 1.0, "daily_income": 0.0}
    eng2 = _engine_for(_write(tmp_path, data, "cfg2.yaml"))
    events2 = await _run_ticks(eng2, 1)
    absorb2 = _outcomes(events2, "Absorb", tick=1)[0]
    limit = 10000.0 * 0.95
    demand_amt = mass * 0.40 * 22.5
    factor = limit / demand_amt
    assert _amount(absorb2["successful_total_amount"]) == pytest.approx(limit, abs=0.01)
    assert absorb2["successful_txn_count"] == round(mass * 0.40 * 1.2 * factor)
    assert absorb2["failed_txn_count"] == 0


@pytest.mark.asyncio
async def test_absorbed_amount_leaves_own_funds_and_lands_on_mal_counters(tmp_path):
    """Criterion 9, in total and per Pop."""
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    start = {pid: p.own_funds for pid, p in eng.model.pops.items()}
    events = await _run_ticks(eng, 3)
    mal = eng.model.mal
    total_absorbed = _absorbed(events)
    assert mal.absorbed_amount == pytest.approx(total_absorbed, abs=0.05)
    assert mal.absorbed_txn_count == pytest.approx(
        sum(o["successful_txn_count"] for o in _outcomes(events, "Absorb")), abs=2)
    for pid, pop in eng.model.pops.items():
        per_pop = _absorbed(events, pop_id=pid)
        assert per_pop > 0
        assert mal.absorbed_by_pop[pid]["absorbed_amount"] == pytest.approx(per_pop, abs=0.05)
        loaded = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Load", pop_id=pid))
        withdrawn = sum(_amount(o["successful_total_amount"]) for o in _outcomes(events, "Withdraw", pop_id=pid))
        pop_income = 3 * pop.pop_count * pop.daily_income
        assert pop.own_funds == pytest.approx(start[pid] + pop_income - loaded + withdrawn - per_pop, abs=0.05)
    snap = _snapshots(events)[-1]["mal"]
    assert set(snap["pops"]) == {"pop_main", "pop_qr"}
    assert _amount(snap["absorbed_amount"]) == pytest.approx(total_absorbed, abs=0.05)
    assert _amount(snap["tick_absorbed_amount"]) == pytest.approx(_absorbed(events, tick=3), abs=0.01)


@pytest.mark.asyncio
async def test_closed_onboarding_means_nothing_loads_no_spend_and_mal_absorbs_from_tick_one(tmp_path):
    """Criterion 10."""
    data = _dual_world()
    data["control_defaults"]["accepting_onboard"] = False
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    assert all(o["status"] == "rejected" and o["accepted_pop_count"] == 0
               for o in _outcomes(events, "Onboard"))
    assert _outcomes(events, "Load") == [] and _outcomes(events, "Spend") == []
    assert _events(events, "transaction_intent_event", root_kind="Spend") == []
    assert _events(events, "transaction_intent_event", root_kind="Load") == []
    for tick in (1, 2, 3):
        assert _absorbed(events, tick=tick) == pytest.approx(10000 * 0.40 * 22.5, abs=0.01)
    assert _snapshots(events)[-1]["pops"]["pop_main"]["mal_count"] == 10000
    assert _snapshots(events)[-1]["mal"]["population_share"] == 1.0


@pytest.mark.asyncio
async def test_wholly_onboarded_pop_gives_mal_nothing(tmp_path):
    """Criterion 11: zero demand records nothing."""
    data = _dual_world(onboarded_count=10000)
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 3)
    assert _outcomes(events, "Absorb") == []
    assert _outcomes(events, "Onboard") == []
    assert eng.model.mal.absorbed_amount == 0.0 and eng.model.mal.absorbed_txn_count == 0.0
    snap = _snapshots(events)[-1]
    assert snap["pops"]["pop_main"]["mal_count"] == 0
    assert snap["mal"]["mal_count"] == 0 and snap["mal"]["population_share"] == 0.0
    assert _amount(snap["mal"]["absorbed_amount"]) == 0.0
    # With r = 1 the whole of own funds is available to loads.
    assert _outcomes(events, "Load", tick=1) and _outcomes(events, "Spend", tick=1)
    for c in _commits(events).values():
        assert c["absorbed_txn_count"] == 0 and _amount(c["absorbed_amount"]) == 0.0


# ================================================================ isolation (12-14)

@pytest.mark.asyncio
async def test_absorbed_spend_is_one_outcome_and_no_pipeline_event(tmp_path):
    """Criterion 12."""
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    events = await _run_ticks(eng, 2)
    for tick in (1, 2):
        for pop_id in ("pop_main", "pop_qr"):
            absorb = _outcomes(events, "Absorb", tick=tick, pop_id=pop_id)
            assert len(absorb) == 1
            o = absorb[0]
            assert o["action_type"] == "Transact" and o["intent_kind"] == "Absorb"
            assert o["vendor_id"] == "MAL" and o["product_id"] is None
            assert o["reason_code"] == "OK_MAL_ABSORBED" and o["status"] == "success"
            assert "instrument_vendor_id" not in o and "instrument_product_id" not in o
            assert o["successful_txn_count"] > 0 and _amount(o["successful_total_amount"]) > 0
    # Nothing in the pipeline knows MAL.
    for e in events:
        if e["event"] in PIPELINE_EVENTS:
            d = e["data"]
            assert "MAL" not in {d.get("vendor_id"), d.get("product_id"), d.get("agent_id"),
                                 d.get("origin_vendor_id"), d.get("destination_vendor_id"),
                                 d.get("source_container_ref"), d.get("destination_container_ref")}
            if e["event"] == "transaction_intent_event":
                assert d["root_kind"] in ROOT_IDS
    # No Return follows absorbed spend: every Return outcome is addressed to a channel.
    for o in _outcomes(events, "Return"):
        assert (o["vendor_id"], o["product_id"]) in (CHANNEL, QR_CHANNEL)
    # No transfer touches own funds for absorption: own-funds transfers are Load / Withdraw.
    for t in _events(events, "value_transfer_event"):
        if "ctx.pop.own_funds" in (t.get("source_container_ref"), t.get("destination_container_ref")):
            assert t["trigger_id"] in ("Load", "Withdraw")


@pytest.mark.asyncio
async def test_mal_absorption_makes_no_pseudo_random_draw(tmp_path, monkeypatch):
    """Criterion 13: the friction draws of a world are the same with and
    without absorbed spend."""
    data = _fixture_data()
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.3}
    _product(data, *ISSUER)["onboarding_friction"] = {"min": 0.0, "max": 0.3}
    path = _write(tmp_path, data)

    def resolved_signature(events):
        return [(o["tick_id"], o["pop_id"], o["intent_kind"], o["product_id"], o["status"],
                 o["successful_txn_count"], str(o["successful_total_amount"]), o["accepted_pop_count"])
                for o in _outcomes(events) if o["intent_kind"] != "Absorb"]

    eng_with = _engine_for(path)
    events_with = await _run_ticks(eng_with, 3)
    assert _absorbed(events_with) > 0

    monkeypatch.setattr(GenericPop, "_mal_pass", lambda self, limit: None)
    eng_without = _engine_for(path)
    events_without = await _run_ticks(eng_without, 3)
    assert _absorbed(events_without) == 0

    assert eng_with.model.random.getstate() == eng_without.model.random.getstate()
    assert resolved_signature(events_with) == resolved_signature(events_without)


def test_mal_has_no_gates_and_is_no_command_target():
    """Criterion 14 (static part): the agent class carries no gate surface."""
    cfg, _ = load_config(FIXTURE)
    eng = SimulationEngine(cfg)
    mal = eng.model.mal
    assert isinstance(mal, MarketAtLarge)
    assert mal not in eng.model.vendors.values()
    assert not hasattr(MarketAtLarge, "close_onboarding")
    assert not hasattr(MarketAtLarge, "handle_transact_from_pop")
    assert not hasattr(MarketAtLarge, "handle_onboard_from_pop")
    import inspect
    src = inspect.getsource(MarketAtLarge)
    assert "self.random" not in src and "model.random" not in src and "import random" not in src


# ================================================================ conservation, determinism, observability (15-18)

@pytest.mark.asyncio
async def test_money_identity_includes_mal_absorption_every_tick(tmp_path):
    """Criterion 15: Δ(own funds + containers) = income − absorbed."""
    data = _fixture_data()
    _link(data, "pop_main")["daily_withdraw"] = 0.1
    _product(data, *CHANNEL)["capture_rate"] = 0.8
    _product(data, *ISSUER)["transaction_friction"] = {"min": 0.05, "max": 0.2}
    eng = _engine_for(_write(tmp_path, data))
    total = _total_money(eng)
    cumulative = 0.0
    for tick in range(1, 7):
        events = await _run_ticks(eng, 1)
        income = _amount(_commits(events)[tick]["income_amount"])
        absorbed = _absorbed(events, tick=tick)
        cumulative += absorbed
        assert absorbed > 0
        new_total = _total_money(eng)
        assert abs((new_total - total) - (income - absorbed)) < 0.01, f"tick {tick}"
        # Spec 32 §Conservation: checked over own funds, containers and the cumulative MAL amount.
        assert eng.model.mal.absorbed_amount == pytest.approx(cumulative, abs=0.05)
        total = new_total


@pytest.mark.asyncio
async def test_determinism_with_two_pops_and_two_instruments_including_mal(tmp_path):
    """Criterion 16."""
    data = _fixture_data()
    _pop(data)["own_funds"] = {"opening_amount": 2.0, "daily_income": 1.0}
    _pop(data)["daily_onboard"] = 0.3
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
    assert any(e[0] == "action_outcome" and ("intent_kind", "Absorb") in e[1] for e in a)
    assert any(e[0] == "state_snapshot" and any(k == "mal" for k, _ in e[1]) for e in a)


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_stage4_fields(tmp_path):
    """Criteria 17 and 18."""
    eng = _engine_for(_write(tmp_path, _fixture_data()))
    events = await _run_ticks(eng, 2)
    snap = _snapshots(events)[-1]
    mal = snap["mal"]
    for key in ("mal_id", "mal_label", "absorbed_txn_count", "absorbed_amount",
                "tick_absorbed_txn_count", "tick_absorbed_amount"):
        assert key in mal, key
    assert isinstance(mal["absorbed_txn_count"], int) and isinstance(mal["tick_absorbed_txn_count"], int)
    for key in ("absorbed_amount", "tick_absorbed_amount"):
        assert isinstance(mal[key], dict) and mal[key]["currency"] == "USD"
        assert len(mal[key]["amount"].split(".")[1]) == 2
    for pop_id in ("pop_main", "pop_qr"):
        p = snap["pops"][pop_id]
        assert isinstance(p["mal_count"], int)
        _pop_identity(p)
        row = mal["pops"][pop_id]
        assert isinstance(row["absorbed_txn_count"], int) and isinstance(row["absorbed_amount"], dict)
    commit = _commits(events)[2]
    assert isinstance(commit["absorbed_txn_count"], int)
    assert isinstance(commit["absorbed_amount"], dict)
    # Absorbed totals apart from the transact totals of resolved products.
    resolved = [o for o in _outcomes(events, tick=2)
                if o["action_type"] == "Transact" and o["intent_kind"] != "Absorb"]
    assert commit["transact_succeeded"] == sum(o["successful_txn_count"] for o in resolved)
    assert _amount(commit["transact_amount"]) == pytest.approx(
        sum(_amount(o["successful_total_amount"]) for o in resolved), abs=0.05)
    assert commit["absorbed_txn_count"] == sum(o["successful_txn_count"]
                                               for o in _outcomes(events, "Absorb", tick=2))
    assert _amount(commit["absorbed_amount"]) == pytest.approx(_absorbed(events, tick=2), abs=0.01)
    assert commit["absorbed_txn_count"] > 0
    for o in _outcomes(events, "Absorb"):
        assert isinstance(o["successful_txn_count"], int) and isinstance(o["successful_total_amount"], dict)
        assert len(o["successful_total_amount"]["amount"].split(".")[1]) == 2


# ================================================================ delivery (19-23)

@pytest.mark.parametrize("path", SHIPPED_CONFIGS, ids=lambda p: p.name)
def test_shipped_configs_load_and_respect_the_onboarded_total(path):
    """Criterion 19."""
    cfg, _ = load_config(path)
    for pop in cfg.world.pops:
        assert sum(l.onboarded_count for l in pop.product_links) <= pop.pop_count
    assert cfg.world.mal.mal_id == "MAL"
    eng = SimulationEngine(cfg)
    assert eng.build_snapshot()["mal"]["mal_id"] == "MAL"


@pytest.mark.asyncio
async def test_default_world_shows_mal_absorbing_first_and_losing_share(tmp_path):
    """Criterion 20 (scenario completion condition of spec 11, Stage 4)."""
    data = pyyaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 4)
    assert _absorbed(events, tick=1) > 0
    shares = [s["mal"]["population_share"] for s in _snapshots(events)]
    assert shares == sorted(shares, reverse=True) and shares[-1] < shares[0] < 1.0
    counts = [s["pops"]["pop_main"]["mal_count"] for s in _snapshots(events)]
    assert counts == sorted(counts, reverse=True) and counts[-1] < counts[0]
    # Resolved spend exists next to absorbed spend from tick 2 (loads land on tick 1).
    assert _outcomes(events, "Spend", tick=2) and _absorbed(events, tick=2) > 0


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_world_builder_accepts_stage4_worlds(path, tmp_path):
    """Criterion 23, with and without `world.mal`."""
    from engine.config.loader import load_config_from_string
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    bodies = [path.read_text(encoding="utf-8")]
    data = pyyaml.safe_load(bodies[0])
    data["world"]["mal"] = {"mal_id": "market", "mal_label": "The market"}
    bodies.append(pyyaml.dump(data))
    for body in bodies:
        validation = validate_yaml_string(body).to_dict()
        assert validation["errors"] == [], validation["errors"]
        normalized = normalize_yaml_string(body).to_dict()
        cfg, _ = load_config_from_string(normalized["normalized_yaml"])
        assert cfg.world.mal.mal_id in ("MAL", "market")
        report = analyze_yaml_string(body)
        assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]
    # The authored name survives normalization.
    assert "market" in normalize_yaml_string(bodies[1]).to_dict()["normalized_yaml"]
