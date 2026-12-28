"""Market At Large, Stage 4 of ADR-0005 (handoff 80) as it stands after Stage 5
(handoff 81).

Stage 5 retired exclusive onboarding, `MAL` mass, the per-capita limits and
`mal_count`; those Stage 4 tests are gone. What survives of Stage 4 is the
agent itself: a built-in singleton outside the pipeline, named by `world.mal`,
not a vendor, with no gates and no draw, whose absorbed spend is one
`action_outcome` per piece and never a routing event. Its settlement with the
Pop (a demand, decision 42) is covered in tests/test_share_of_wallet.py.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing).
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

import pytest
from engine import yamlio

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
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
ROOT_IDS = {"Onboard", "Load", "Spend", "Return", "Withdraw"}
ROUTING_EVENTS = {"transaction_intent_event", "fee_accrual_event", "posting_entry_event"}


# ---------------------------------------------------------------- helpers

def _fixture_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


def _product(data: dict, vendor_id: str, product_id: str) -> dict:
    vendor = next(v for v in data["world"]["vendor_agents"] if v["vendor_id"] == vendor_id)
    return next(p for p in vendor["products"] if p["product_id"] == product_id)


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _link(data: dict, pop_id: str = "pop_main", product_id: str = ISSUER[1]) -> dict:
    return next(l for l in _pop(data, pop_id)["product_links"] if l["product_id"] == product_id)


def _dual_world(**link_overrides) -> dict:
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _link(data).update(link_overrides)
    return data


def _with_own_funds(data: dict, opening: float, income: float = 0.0) -> dict:
    """Own funds make MAL's share of wallet; the fixture ships without any."""
    for pop in data["world"]["pops"]:
        pop["own_funds"] = {"opening_amount": opening, "daily_income": income}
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


def _total_money(eng: SimulationEngine) -> float:
    """Spec 32 §Money storage §Conservation: every cash stock (cash-in-hand,
    custodian cash, issuer customer-funds cash, vaults, the MAL sink). Claims
    are rows on cash already counted and are not counted twice."""
    return eng._pipeline_executor.balance_store.total_cash()


# ================================================================ naming and validation

def test_world_without_mal_section_uses_defaults_and_authored_values_win(tmp_path):
    cfg, _ = load_config(FIXTURE)
    assert "mal" not in yamlio.load(FIXTURE.read_text(encoding="utf-8"))["world"]
    assert (cfg.world.mal.mal_id, cfg.world.mal.mal_label) == ("MAL", "Market At Large")
    eng = SimulationEngine(cfg)
    assert isinstance(eng.model.mal, MarketAtLarge)
    snap = eng.build_snapshot()["mal"]
    assert (snap["mal_id"], snap["mal_label"]) == ("MAL", "Market At Large")

    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": "rest_of_market", "mal_label": "Rest of the market"}
    eng2 = _engine_for(_write(tmp_path, data))
    assert (eng2.model.mal.mal_id, eng2.model.mal.mal_label) == ("rest_of_market", "Rest of the market")
    assert eng2.build_snapshot()["mal"]["mal_id"] == "rest_of_market"
    # The built-in sink container follows the authored id.
    rows = [c for c in eng2.build_snapshot()["containers"] if c["product_id"] == "rest_of_market"]
    assert len(rows) == 1 and rows[0]["is_sink"] and rows[0]["agent_id"] == "rest_of_market"


def test_mal_id_codes_are_returned_exactly(tmp_path):
    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": ""}
    assert _error_code(tmp_path, data) == "E_MAL_ID_INVALID"
    data = _fixture_data()
    data["world"]["mal"] = {"mal_id": ISSUER[0]}
    assert _error_code(tmp_path, data) == "E_MAL_ID_INVALID"


@pytest.mark.asyncio
async def test_mal_is_not_a_vendor_for_links_or_commands(tmp_path):
    """Links naming mal_id fail with the target-missing codes; a control
    command addressed to mal_id is treated like one for an unknown vendor;
    MAL is in no vendor roster and has no gates."""
    data = _fixture_data()
    _link(data)["vendor_id"] = "MAL"
    assert _error_code(tmp_path, data) == "E_LINK_TARGET_MISSING"

    data = _fixture_data()
    _pop(data)["channel_links"][0]["vendor_id"] = "MAL"
    assert _error_code(tmp_path, data) == "E_CHANNEL_LINK_TARGET_MISSING"

    eng = _engine_for(_write(tmp_path, _with_own_funds(_dual_world(), 10.0)))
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
    assert _events(events, "tick_user_inputs_processed")[0]["command_count"] == 2
    gates_after = {(vid, pid): (p.accepting_onboard, p.accepting_transact)
                   for vid, v in eng.model.vendors.items() for pid, p in v.products.items()}
    assert gates_after == gates_before, "a command addressed to MAL changes nothing"
    mal = eng.model.mal
    for attr in ("close_onboarding", "open_onboarding", "close_transacting", "open_transacting",
                 "products", "gate_reason", "accepting_onboard", "accepting_transact"):
        assert not hasattr(mal, attr), attr
    assert _absorbed(events, tick=1) > 0, "absorbed spend was stopped by nothing"


# ================================================================ absorption

@pytest.mark.asyncio
async def test_absorbed_amount_lands_on_mal_counters_in_total_and_per_pop(tmp_path):
    eng = _engine_for(_write(tmp_path, _with_own_funds(_fixture_data(), 5.0, 1.0)))
    events = await _run_ticks(eng, 3)
    mal = eng.model.mal
    total_absorbed = _absorbed(events)
    assert total_absorbed > 0
    assert mal.absorbed_amount == pytest.approx(total_absorbed, abs=0.05)
    assert mal.absorbed_txn_count == pytest.approx(
        sum(o["successful_txn_count"] for o in _outcomes(events, "Absorb")), abs=2)
    for pid in eng.model.pops:
        per_pop = _absorbed(events, pop_id=pid)
        assert per_pop > 0
        assert mal.absorbed_by_pop[pid]["absorbed_amount"] == pytest.approx(per_pop, abs=0.05)
    snap = _snapshots(events)[-1]["mal"]
    assert set(snap["pops"]) == {"pop_main", "pop_qr"}
    assert _amount(snap["absorbed_amount"]) == pytest.approx(total_absorbed, abs=0.05)
    assert _amount(snap["tick_absorbed_amount"]) == pytest.approx(_absorbed(events, tick=3), abs=0.01)
    # Stage 5: what MAL absorbed has been paid into its sink container.
    assert _amount(snap["container_balance"]) == pytest.approx(total_absorbed, abs=0.05)


@pytest.mark.asyncio
async def test_pop_without_own_funds_gives_mal_nothing_and_records_nothing(tmp_path):
    """No own funds: MAL's share of wallet is zero, so no Absorb outcome, no
    demand, no counter movement."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 3)
    assert _outcomes(events, "Absorb") == []
    assert _events(events, "settlement_demand_event", settlement_demand_id="sd_mal_absorb") == []
    assert eng.model.mal.absorbed_amount == 0.0 and eng.model.mal.absorbed_txn_count == 0.0
    snap = _snapshots(events)[-1]
    assert _amount(snap["mal"]["absorbed_amount"]) == 0.0 and _amount(snap["mal"]["container_balance"]) == 0.0
    assert snap["pops"]["pop_main"]["mal_wallet_share"] == 0.0
    assert _outcomes(events, "Spend", tick=1), "the card takes the whole wallet"
    for c in _commits(events).values():
        assert c["absorbed_txn_count"] == 0 and _amount(c["absorbed_amount"]) == 0.0


# ================================================================ isolation

@pytest.mark.asyncio
async def test_absorbed_spend_is_an_outcome_and_no_routing_event(tmp_path):
    eng = _engine_for(_write(tmp_path, _with_own_funds(_fixture_data(), 5.0, 1.0)))
    events = await _run_ticks(eng, 2)
    for tick in (1, 2):
        for pop_id in ("pop_main", "pop_qr"):
            absorb = _outcomes(events, "Absorb", tick=tick, pop_id=pop_id)
            assert absorb, (tick, pop_id)
            for o in absorb:
                assert o["action_type"] == "Transact" and o["intent_kind"] == "Absorb"
                assert o["vendor_id"] == "MAL" and o["product_id"] is None
                assert o["reason_code"] == "OK_MAL_ABSORBED" and o["status"] == "success"
                assert "instrument_vendor_id" not in o and "instrument_product_id" not in o
                assert o["successful_txn_count"] > 0 and _amount(o["successful_total_amount"]) > 0
    # Nothing on a route knows MAL.
    for e in events:
        if e["event"] in ROUTING_EVENTS:
            d = e["data"]
            assert "MAL" not in {d.get("vendor_id"), d.get("product_id"), d.get("agent_id"),
                                 d.get("origin_vendor_id"), d.get("destination_vendor_id"),
                                 d.get("payer_agent_id"), d.get("beneficiary_agent_id")}
            if e["event"] == "transaction_intent_event":
                assert d["root_kind"] in ROOT_IDS
    # No Return follows absorbed spend: every Return outcome is addressed to a channel.
    for o in _outcomes(events, "Return"):
        assert (o["vendor_id"], o["product_id"]) in (CHANNEL, QR_CHANNEL)
    # MAL's only money movement is the settlement of its demand (Stage 5).
    for t in _events(events, "value_transfer_event"):
        if "MAL" in (t.get("source_agent_id"), t.get("destination_agent_id")):
            assert t["destination_agent_id"] == "MAL" and t["trigger_id"].startswith("inv_sd_")


@pytest.mark.asyncio
async def test_mal_absorption_makes_no_pseudo_random_draw(tmp_path, monkeypatch):
    """The friction draws of a world are the same with and without absorbed spend."""
    data = _with_own_funds(_fixture_data(), 5.0, 1.0)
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

    monkeypatch.setattr(GenericPop, "_mal_pass", lambda self: None)
    eng_without = _engine_for(path)
    events_without = await _run_ticks(eng_without, 3)
    assert _absorbed(events_without) == 0

    assert eng_with.model.random.getstate() == eng_without.model.random.getstate()
    # Without the MAL demand own funds stay higher, so loads differ from tick
    # 2; the draws, and tick 1's resolved outcomes, are identical.
    assert ([s for s in resolved_signature(events_with) if s[0] == 1]
            == [s for s in resolved_signature(events_without) if s[0] == 1])


def test_mal_has_no_gates_and_is_no_command_target():
    cfg, _ = load_config(FIXTURE)
    eng = SimulationEngine(cfg)
    mal = eng.model.mal
    assert isinstance(mal, MarketAtLarge)
    assert mal not in eng.model.vendors.values()
    assert not hasattr(MarketAtLarge, "close_onboarding")
    assert not hasattr(MarketAtLarge, "handle_transact_from_pop")
    assert not hasattr(MarketAtLarge, "handle_onboard_from_pop")
    src = inspect.getsource(MarketAtLarge)
    assert "self.random" not in src and "model.random" not in src and "import random" not in src
    # Stage 5: no population lives on MAL.
    assert "mal_count" not in src and "population_share" not in src


# ================================================================ conservation, determinism, observability

@pytest.mark.asyncio
async def test_money_identity_holds_with_absorption_every_tick(tmp_path):
    """Spec 32 §Conservation, Stage 5 form: Δ(all containers, MAL's included) = income."""
    data = _with_own_funds(_fixture_data(), 5.0, 2.0)
    _link(data, "pop_main")["withdraws_per_month"] = 3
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
        assert (new_total - total) == pytest.approx(income, abs=0.01), f"tick {tick}"
        assert eng.model.mal.absorbed_amount == pytest.approx(cumulative, abs=0.05)
        assert eng.model.mal.container_balance == pytest.approx(cumulative, abs=0.05)
        total = new_total


@pytest.mark.asyncio
async def test_events_and_snapshots_carry_the_mal_fields(tmp_path):
    eng = _engine_for(_write(tmp_path, _with_own_funds(_fixture_data(), 5.0, 1.0)))
    events = await _run_ticks(eng, 2)
    snap = _snapshots(events)[-1]
    mal = snap["mal"]
    for key in ("mal_id", "mal_label", "absorbed_txn_count", "absorbed_amount",
                "tick_absorbed_txn_count", "tick_absorbed_amount", "container_balance", "pops"):
        assert key in mal, key
    assert "mal_count" not in mal and "population_share" not in mal and "pop_count" not in mal
    assert isinstance(mal["absorbed_txn_count"], int) and isinstance(mal["tick_absorbed_txn_count"], int)
    for key in ("absorbed_amount", "tick_absorbed_amount", "container_balance"):
        assert isinstance(mal[key], dict) and mal[key]["currency"] == "USD"
        assert len(mal[key]["amount"].split(".")[1]) == 2
    for pop_id in ("pop_main", "pop_qr"):
        assert "mal_count" not in snap["pops"][pop_id]
        row = mal["pops"][pop_id]
        assert isinstance(row["absorbed_txn_count"], int) and isinstance(row["absorbed_amount"], dict)
    commit = _commits(events)[2]
    assert isinstance(commit["absorbed_txn_count"], int) and isinstance(commit["absorbed_amount"], dict)
    # Absorbed totals apart from the transact totals of resolved products.
    resolved = [o for o in _outcomes(events, tick=2)
                if o["action_type"] == "Transact" and o["intent_kind"] != "Absorb"]
    # Each outcome count is rounded on its own; the summary rounds the raw sum.
    assert commit["transact_succeeded"] == pytest.approx(
        sum(o["successful_txn_count"] for o in resolved), abs=len(resolved))
    assert _amount(commit["transact_amount"]) == pytest.approx(
        sum(_amount(o["successful_total_amount"]) for o in resolved), abs=0.05)
    assert commit["absorbed_txn_count"] == sum(o["successful_txn_count"]
                                               for o in _outcomes(events, "Absorb", tick=2))
    assert _amount(commit["absorbed_amount"]) == pytest.approx(_absorbed(events, tick=2), abs=0.01)
    assert commit["absorbed_txn_count"] > 0


# ================================================================ delivery

@pytest.mark.parametrize("path", SHIPPED_CONFIGS, ids=lambda p: p.name)
def test_shipped_configs_load_with_a_mal(path):
    cfg, _ = load_config(path)
    assert cfg.world.mal.mal_id == "MAL"
    eng = SimulationEngine(cfg)
    snap = eng.build_snapshot()
    assert snap["mal"]["mal_id"] == "MAL"
    assert any(c["product_id"] == "MAL" and c["is_sink"] for c in snap["containers"])


@pytest.mark.parametrize("path", [DEFAULT_CONFIG, FIXTURE], ids=lambda p: p.name)
def test_world_builder_accepts_an_authored_mal_name(path, tmp_path):
    from engine.config.loader import load_config_from_string
    from engine.world_builder.service import (
        analyze_yaml_string, normalize_yaml_string, validate_yaml_string,
    )
    bodies = [path.read_text(encoding="utf-8")]
    data = yamlio.load(bodies[0])
    data["world"]["mal"] = {"mal_id": "market", "mal_label": "The market"}
    bodies.append(yamlio.dump(data))
    for body in bodies:
        validation = validate_yaml_string(body).to_dict()
        assert validation["errors"] == [], validation["errors"]
        normalized = normalize_yaml_string(body).to_dict()
        cfg, _ = load_config_from_string(normalized["normalized_yaml"])
        assert cfg.world.mal.mal_id in ("MAL", "market")
        report = analyze_yaml_string(body)
        assert report.unresolved_refs == [], [d.to_dict() for d in report.unresolved_refs]
    assert "market" in normalize_yaml_string(bodies[1]).to_dict()["normalized_yaml"]
