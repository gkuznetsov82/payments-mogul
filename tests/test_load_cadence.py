"""Load cadence and funds share, handoff 89 (ADR-0005 decision 47; spec 31
§Stage 3 Load and Withdraw passes; spec 32 flow equations; spec 40 §Stage 3;
spec 41; spec 50 `E_FUNDING_CADENCE_INVALID`, `E_RATE_OUT_OF_RANGE`,
`W_POP_NEVER_LOADS`).

`loads_per_month` and `withdraws_per_month` replace `daily_load` and
`daily_withdraw`. Each tick the active mass loads or withdraws the share
`min(1, times / 30)`; the loading share closes that share of the gap to the
target, which is still sized by `onboarded_count`.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
QR_CHANNEL = ("vendor_qr_row", "prod_qr_acceptance")
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")


# ---------------------------------------------------------------- helpers

def _fixture_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _link(data: dict, pop_id: str = "pop_main") -> dict:
    return _pop(data, pop_id)["product_links"][0]


def _dual_world(**link_overrides) -> dict:
    """The fixture's dual-message Pop alone, loading from own funds, with no
    spend so that the balances move by Load and Withdraw only."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _pop(data)["own_funds"] = {"opening_amount": 100.0, "daily_income": 0.0}
    _pop(data)["daily_active"] = 0.0
    _link(data).update({"opening_balance": 0.0, "loads_per_month": 2, "withdraws_per_month": 0})
    _link(data).update(link_overrides)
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


def _outcomes(events: list[dict], kind: str, tick: int | None = None) -> list[dict]:
    out = [e["data"] for e in events if e["event"] == "action_outcome" and e["data"]["intent_kind"] == kind]
    if tick is not None:
        out = [o for o in out if o["tick_id"] == tick]
    return out


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _link_state(eng: SimulationEngine, key=ISSUER, pop_id: str = "pop_main"):
    return eng.model.pops[pop_id].products[key[0]][key[1]]


def _available(eng: SimulationEngine, key=ISSUER, pop_id: str = "pop_main") -> float:
    return eng.model.vendors[key[0]].products[key[1]].available_balance(pop_id)


# ================================================================ criterion 1

def test_daily_rates_are_rejected_and_negative_cadence_has_its_code(tmp_path):
    data = _dual_world()
    _link(data)["daily_load"] = 0.25
    assert _error_code(tmp_path, data) == "E_RATE_OUT_OF_RANGE"
    data = _dual_world()
    _link(data)["daily_withdraw"] = 0.1
    assert _error_code(tmp_path, data) == "E_RATE_OUT_OF_RANGE"
    data = _dual_world(loads_per_month=-1)
    assert _error_code(tmp_path, data) == "E_FUNDING_CADENCE_INVALID"
    data = _dual_world(withdraws_per_month=-0.5)
    assert _error_code(tmp_path, data) == "E_FUNDING_CADENCE_INVALID"
    # Above 30 is allowed: the share is capped at 1.
    cfg, _ = load_config(_write(tmp_path, _dual_world(loads_per_month=45), "cap.yaml"))
    assert cfg.world.pops[0].product_links[0].loading_share == 1.0
    # A zero cadence on a link with no opening balance is the never-loads warning.
    _, warns = load_config(_write(tmp_path, _dual_world(loads_per_month=0), "never.yaml"))
    assert "W_POP_NEVER_LOADS" in {w.code for w in warns}


# ================================================================ criteria 2-4

@pytest.mark.asyncio
async def test_two_loads_a_month_request_one_fifteenth_of_the_active_mass_and_the_gap(tmp_path):
    """Criterion 2."""
    eng = _engine_for(_write(tmp_path, _dual_world()))
    events = await _run_ticks(eng, 1)
    link = _link_state(eng)
    assert link.active_count == pytest.approx(500.0)
    load = _outcomes(events, "Load", tick=1)
    assert len(load) == 1 and load[0]["status"] == "success"
    share = 2 / 30
    assert load[0]["successful_txn_count"] == round(500 * share)
    assert _amount(load[0]["successful_total_amount"]) == pytest.approx(500 * 100.0 * share, abs=0.01)
    # Tick 2: the gap is onboarded x target less what the rail has settled.
    events2 = await _run_ticks(eng, 1)
    link = _link_state(eng)
    settled = 500 * 100.0 * share
    gap = link.onboarded_count * 100.0 - settled
    load2 = _outcomes(events2, "Load", tick=2)[0]
    assert _amount(load2["successful_total_amount"]) == pytest.approx(gap * share, abs=0.02)
    assert load2["successful_txn_count"] == round(link.active_count * share)


@pytest.mark.asyncio
async def test_zero_cadence_emits_nothing(tmp_path):
    """Criterion 3."""
    eng = _engine_for(_write(tmp_path, _dual_world(loads_per_month=0, opening_balance=50000.0)))
    events = await _run_ticks(eng, 3)
    assert _outcomes(events, "Load") == [] and _outcomes(events, "Withdraw") == []
    assert [e for e in events if e["event"] == "transaction_intent_event"
            and e["data"]["root_kind"] in ("Load", "Withdraw")] == []
    eng = _engine_for(_write(tmp_path, _dual_world(withdraws_per_month=3, opening_balance=30000.0), "w.yaml"))
    events = await _run_ticks(eng, 1)
    w = _outcomes(events, "Withdraw", tick=1)
    assert len(w) == 1 and _amount(w[0]["successful_total_amount"]) == pytest.approx(30000.0 * 3 / 30, abs=0.01)
    assert w[0]["successful_txn_count"] == round(500 * 3 / 30)


@pytest.mark.asyncio
async def test_dormant_mass_neither_loads_nor_withdraws_and_the_target_is_sized_by_onboarded(tmp_path):
    """Criterion 4."""
    data = _dual_world(onboarded_count=1000, daily_attrition=0.5, loads_per_month=6,
                       withdraws_per_month=3, opening_balance=20000.0, load_target_amount=100.0)
    _pop(data)["daily_onboard"] = 0.0
    eng = _engine_for(_write(tmp_path, data))
    ev1 = await _run_ticks(eng, 1)
    # Tick 1: all 1,000 active. Load: gap (1,000 x 100 - 20,000) x 6/30; count 1,000 x 6/30.
    load1 = _outcomes(ev1, "Load", tick=1)[0]
    assert _amount(load1["successful_total_amount"]) == pytest.approx(80000.0 * 0.2, abs=0.01)
    assert load1["successful_txn_count"] == 200
    w1 = _outcomes(ev1, "Withdraw", tick=1)[0]
    assert w1["successful_txn_count"] == 100
    # After tick 1 half the mass is dormant; onboarded stays 1,000.
    link = _link_state(eng)
    assert (link.active_count, link.dormant_count, link.onboarded_count) == (500.0, 500.0, 1000.0)
    available = _available(eng)
    ev2 = await _run_ticks(eng, 1)
    load2 = _outcomes(ev2, "Load", tick=2)[0]
    gap = 1000 * 100.0 - available
    assert _amount(load2["successful_total_amount"]) == pytest.approx(gap * 0.2, abs=0.02), \
        "the target is still sized by onboarded_count"
    assert load2["successful_txn_count"] == 100, "only the active half loads"
    w2 = _outcomes(ev2, "Withdraw", tick=2)[0]
    assert w2["successful_txn_count"] == 50
    # Everyone dormant: nothing moves on the link.
    data = _dual_world(onboarded_count=1000, daily_attrition=1.0, loads_per_month=6,
                       withdraws_per_month=3, opening_balance=20000.0)
    _pop(data)["daily_onboard"] = 0.0
    eng = _engine_for(_write(tmp_path, data, "d.yaml"))
    ev = await _run_ticks(eng, 2)
    assert _outcomes(ev, "Load", tick=2) == [] and _outcomes(ev, "Withdraw", tick=2) == []
    assert _link_state(eng).onboarded_count == 1000.0


# ================================================================ criteria 5-6

@pytest.mark.asyncio
async def test_default_world_cards_hold_about_a_quarter_of_the_wallet_on_the_first_of_february(tmp_path):
    """Criterion 5: the sum of the instruments' `wallet_share` (the allocation
    share B_i / W of the tick dated 2026-02-01, not the snapshot available
    balance) is between 0.22 and 0.28."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    assert data["scenario"]["start_date"] == "2026-01-01"
    eng = _engine_for(_write(tmp_path, data))
    snap = None
    for _ in range(40):
        await eng._run_one_tick(next_day_mode=True)
        snap = eng.build_snapshot()
        if snap["simulation_date"] == "2026-02-01":
            break
    assert snap is not None and snap["simulation_date"] == "2026-02-01"
    pop = snap["pops"]["pop_main"]
    shares = {l["product_id"]: l["wallet_share"] for l in pop["product_links"]}
    total = sum(shares.values())
    assert 0.22 <= total <= 0.28, (total, shares)
    # The shares are the allocation of this tick, B_i / W as the Pop read it.
    wallet = eng.model.pops["pop_main"].last_wallet
    for link in pop["product_links"]:
        key = (link["vendor_id"], link["product_id"])
        assert link["wallet_share"] == pytest.approx(wallet["balances"][key] / wallet["W"])
    assert total == pytest.approx(sum(wallet["balances"].values()) / wallet["W"])
    assert all(_amount(l["available_balance"]) > 0 for l in pop["product_links"])


def test_default_config_and_fixture_use_the_monthly_cadence():
    """Criterion 6."""
    for path in (DEFAULT_CONFIG, FIXTURE):
        text = path.read_text(encoding="utf-8")
        assert "daily_load" not in text and "daily_withdraw" not in text
        cfg, _ = load_config(path)
        for pop in cfg.world.pops:
            for link in pop.product_links:
                assert link.loads_per_month >= 0 and link.withdraws_per_month >= 0
    cfg, _ = load_config(DEFAULT_CONFIG)
    links = {l.product_id: l for l in cfg.world.pops[0].product_links}
    assert links["prod_prepaid_alpha"].load_target_amount == 200.0
    assert links["prod_prepaid_beta"].load_target_amount == 120.0
    assert all(l.loads_per_month == 2 and l.withdraws_per_month == 0 for l in links.values())
    assert cfg.world.pops[0].own_funds.daily_income == 30.0
