"""Engine tests: determinism, intake timing, agent boundary, control-plane (pause, reload, shutdown)."""

import asyncio
import copy
from pathlib import Path

import pytest

from engine.config.loader import load_config
from engine.simulation.engine import ControlCommand, EngineState, SimulationEngine

VALID = Path(__file__).parent.parent / "configs" / "prototype_v0.yaml"
V3_DEFAULT = Path(__file__).parent.parent / "configs" / "prototype_v3_runtime_example.yaml"


def make_engine(config_path: Path | None = None) -> SimulationEngine:
    path = config_path or VALID
    cfg, _ = load_config(path)
    engine = SimulationEngine(cfg, config_path=path)
    engine.state_from_idle()
    return engine


async def drain_events(q: asyncio.Queue, timeout: float = 0.1) -> list[dict]:
    """Drain currently queued events without blocking for new ones."""
    events = []
    while True:
        try:
            ev = await asyncio.wait_for(q.get(), timeout=timeout)
            events.append(ev)
        except asyncio.TimeoutError:
            break
    return events


# ------------------------------------------------------------------ helpers

async def run_tick_no_intake(engine: SimulationEngine) -> dict:
    """Run one tick in next_day mode, return snapshot after commit."""
    events = []
    q = engine.subscribe()

    async def collect():
        while True:
            ev = await asyncio.wait_for(q.get(), timeout=2.0)
            events.append(ev)
            if ev["event"] == "state_snapshot":
                break

    await asyncio.gather(
        engine._run_one_tick(next_day_mode=True),
        collect(),
    )
    engine.unsubscribe(q)
    return engine.build_snapshot()


# ------------------------------------------------------------------ determinism

@pytest.mark.asyncio
async def test_determinism_no_commands():
    """Same seed + no commands → identical outcomes across two fresh engines."""
    engine_a = make_engine()
    engine_b = make_engine()

    snap_a = await run_tick_no_intake(engine_a)
    snap_b = await run_tick_no_intake(engine_b)

    # Pop onboarded counts must match
    for pop_id in snap_a["pops"]:
        for link_a, link_b in zip(
            snap_a["pops"][pop_id]["product_links"],
            snap_b["pops"][pop_id]["product_links"],
        ):
            assert link_a["onboarded_count"] == link_b["onboarded_count"]

    # Vendor product counters must match
    for vid in snap_a["vendors"]:
        for pid in snap_a["vendors"][vid]["products"]:
            pa = snap_a["vendors"][vid]["products"][pid]
            pb = snap_b["vendors"][vid]["products"][pid]
            assert pa["onboarded_pop_count"] == pb["onboarded_pop_count"]
            assert pa["successful_transact_count"] == pb["successful_transact_count"]


@pytest.mark.asyncio
async def test_determinism_with_commands():
    """Same seed + same command sequence → identical outcomes."""
    cmd = ControlCommand(
        command_id="det-test-1",
        command_type="CloseOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    )

    async def run_with_cmd(engine: SimulationEngine) -> dict:
        # Submit command before intake (goes to pending → applied in tick)
        await engine.submit_command(cmd)
        return await run_tick_no_intake(engine)

    engine_a = make_engine()
    engine_b = make_engine()

    snap_a = await run_with_cmd(engine_a)
    snap_b = await run_with_cmd(engine_b)

    for vid in snap_a["vendors"]:
        for pid in snap_a["vendors"][vid]["products"]:
            pa = snap_a["vendors"][vid]["products"][pid]
            pb = snap_b["vendors"][vid]["products"][pid]
            assert pa["accepting_onboard"] == pb["accepting_onboard"]
            assert pa["onboarded_pop_count"] == pb["onboarded_pop_count"]


# ------------------------------------------------------------------ intake timing / scenario A + B

@pytest.mark.asyncio
async def test_scenario_a_command_in_intake_applies_same_tick():
    """Scenario A: command submitted before intake close applies in tick T."""
    engine = make_engine()

    # Submit CloseOnboarding before intake opens (goes to pending → moved to current on open)
    cmd = ControlCommand(
        command_id="close-ob-before",
        command_type="CloseOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    )
    await engine.submit_command(cmd)

    snap = await run_tick_no_intake(engine)

    # accepting_onboard must be False after this tick
    product = snap["vendors"]["vendor_alpha"]["products"]["prod_prepaid_alpha"]
    assert product["accepting_onboard"] is False

    # No onboarding should have been accepted (gate was closed before simulation ran)
    outcomes = snap["recent_outcomes"]
    onboard_outcomes = [o for o in outcomes if o["action_type"] == "Onboard"]
    for o in onboard_outcomes:
        assert o["accepted_pop_count"] == 0, "Expected 0 accepted (gate closed in same tick)"


@pytest.mark.asyncio
async def test_scenario_b_command_after_intake_close_applies_next_tick():
    """Scenario B: command after intake close has no effect in T, takes effect in T+1."""
    engine = make_engine()

    # Run tick 1 with onboarding open → some pops onboard
    snap_t1 = await run_tick_no_intake(engine)
    assert snap_t1["tick_id"] == 1
    onboarded_t1 = (
        snap_t1["vendors"]["vendor_alpha"]["products"]["prod_prepaid_alpha"]["onboarded_pop_count"]
    )
    assert onboarded_t1 > 0, "Expected some onboarding in tick 1"

    # Simulate 'after intake close': directly put command in pending (intake is closed between ticks)
    cmd = ControlCommand(
        command_id="close-ob-after",
        command_type="CloseOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    )
    # Intake is currently closed (between ticks) — submit goes to pending
    assert not engine._intake_open
    await engine.submit_command(cmd)  # → pending queue

    # Tick 2: command should apply in T2's intake → gate closes BEFORE simulation
    snap_t2 = await run_tick_no_intake(engine)
    assert snap_t2["tick_id"] == 2
    product_t2 = snap_t2["vendors"]["vendor_alpha"]["products"]["prod_prepaid_alpha"]
    assert product_t2["accepting_onboard"] is False

    # onboarded count should not increase in tick 2 vs tick 1 (gate closed in T2 intake)
    onboarded_t2 = product_t2["onboarded_pop_count"]
    assert onboarded_t2 == onboarded_t1, (
        f"No new onboarding expected in T2 (gate closed). T1={onboarded_t1}, T2={onboarded_t2}"
    )


# ------------------------------------------------------------------ agent boundary (Scenario C)

@pytest.mark.asyncio
async def test_scenario_c_api_does_not_bypass_agent_loop():
    """Scenario C: API command only mutates control state, not execution path."""
    engine = make_engine()

    # Submit OpenOnboarding (gate already open by default, but this proves API path)
    cmd = ControlCommand(
        command_id="open-ob-api",
        command_type="OpenOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    )
    ack = await engine.submit_command(cmd)
    assert ack.accepted is True

    # Product counters must be untouched — no execution happened
    product = engine.model.vendors["vendor_alpha"].products["prod_prepaid_alpha"]
    assert product.onboarded_pop_count == 0, "API command must not execute agent actions"
    assert product.successful_transact_count == 0


# ------------------------------------------------------------------ basic tick sequence

@pytest.mark.asyncio
async def test_onboarded_count_never_exceeds_pop_count():
    """Stock-flow cap (spec 31-agents §pops, spec 40 §pops): onboarded_count
    must stay <= pop_count at runtime, not just at config load. Regression
    against the bug where 541 ticks of 3% onboard against pop=10000 produced
    150k onboarded customers.
    """
    engine = make_engine()
    pop = engine.model.pops["pop_main"]
    cap = float(pop.pop_count)
    for _ in range(50):  # >> 1/daily_onboard so saturation is reached
        await engine._run_one_tick(next_day_mode=True)
    snap = engine.build_snapshot()
    p = snap["vendors"]["vendor_alpha"]["products"]["prod_prepaid_alpha"]
    assert p["onboarded_pop_count"] <= int(cap), (
        f"onboarded_pop_count={p['onboarded_pop_count']} exceeds pop_count cap={int(cap)}"
    )
    for pop_snap in snap["pops"].values():
        for link in pop_snap["product_links"]:
            assert link["onboarded_count"] <= int(cap), (
                f"link onboarded_count={link['onboarded_count']} exceeds pop_count cap={int(cap)}"
            )


@pytest.mark.asyncio
async def test_onboard_then_transact_ordering():
    """Onboard runs before Transact within the same tick.

    Proof: pop starts at 0 onboarded. In tick 1, Onboard runs first and
    updates onboarded_count. Transact then sees that stock and emits a Load
    for it (Stage 5: the card's target balance times the newly onboarded
    mass). If the order were reversed, tick-1 transact would be empty (no
    stock yet). The v0 config has no balance container, so the default v3
    world is used; its pacing is irrelevant in next_day mode.
    """
    engine = make_engine(V3_DEFAULT)

    snap1 = await run_tick_no_intake(engine)
    t1_outcomes = snap1["recent_outcomes"]

    t1_onboard = [o for o in t1_outcomes if o["action_type"] == "Onboard"]
    t1_load = [o for o in t1_outcomes if o["intent_kind"] == "Load"]

    # Onboard must have run and accepted some stock
    assert any(o["accepted_pop_count"] > 0 for o in t1_onboard), "Expected onboard in tick 1"

    # Because Onboard ran first, Transact in the same tick sees stock > 0 and
    # emits a Load for it, addressed to the Pop's bank.
    assert t1_load, "Expected a Load in tick 1 (Onboard runs first so stock is available)"
    assert all(o["successful_txn_count"] + o["failed_txn_count"] > 0 for o in t1_load)
    # ADR-0008: the default Pop is banked, so its Load is addressed to its
    # custodian, which forwards it to the funding rail.
    assert all(o["vendor_id"] == "vendor_proto_bank" for o in t1_load)
    assert t1_outcomes.index(t1_onboard[0]) < t1_outcomes.index(t1_load[0])

    # The v0 world, with no balance container, onboards and spends nothing
    # through the card: every need is absorbed by MAL out of own funds.
    v0 = make_engine()
    snap_v0 = await run_tick_no_intake(v0)
    outs = snap_v0["recent_outcomes"]
    assert any(o["action_type"] == "Onboard" and o["accepted_pop_count"] > 0 for o in outs)
    assert not any(o["intent_kind"] == "Spend" for o in outs)
    assert any(o["intent_kind"] == "Absorb" for o in outs)


# ------------------------------------------------------------------ command_ack envelope (51-api-contract)

@pytest.mark.asyncio
async def test_command_ack_envelope_uses_target_tick():
    """CommandAck exposes target_tick and processed_in_tick per 51-api-contract."""
    engine = make_engine()
    cmd = ControlCommand(
        command_id="ack-shape",
        command_type="OpenOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    )
    ack = await engine.submit_command(cmd)
    assert ack.command_id == "ack-shape"
    assert ack.accepted is True
    assert ack.target_tick == engine.tick_id + 1
    assert ack.processed_in_tick is None  # not yet processed
    assert ack.rejection_reason is None
    # Must NOT carry the old field name
    assert not hasattr(ack, "effective_tick"), "effective_tick was renamed to target_tick"


@pytest.mark.asyncio
async def test_command_ack_envelope_includes_command_scope_agent():
    """Spec 51 §Minimum command acknowledgement envelope: command_scope field required.
    Gate commands (Open/CloseOnboarding etc.) must be scoped 'agent'."""
    engine = make_engine()
    q = engine.subscribe()
    ack = await engine.submit_command(ControlCommand(
        command_id="scope-test",
        command_type="CloseOnboarding",
        vendor_id="vendor_alpha",
        product_id="prod_prepaid_alpha",
    ))
    assert ack.command_scope == "agent"
    events = await drain_events(q)
    ack_events = [e for e in events if e["event"] == "command_ack"]
    assert ack_events, "expected command_ack SSE emission"
    assert ack_events[0]["data"]["command_scope"] == "agent"


@pytest.mark.asyncio
async def test_control_plane_results_include_world_scope():
    """Spec 51: control-plane actions (pause/resume/next_day/shutdown/reload)
    return 'world' command_scope so clients can branch on scope generically."""
    engine = make_engine()
    # pause needs RUNNING state to do anything interesting; starting from PAUSED
    # returns noop with world scope
    assert (await engine.pause())["command_scope"] == "world"
    # resume from paused -> RUNNING
    r = await engine.resume()
    assert r["command_scope"] == "world"
    # next_day from RUNNING is rejected but still carries scope
    r = await engine.next_day()
    assert r["command_scope"] == "world"


@pytest.mark.asyncio
async def test_manual_shutdown_sets_will_restart_false():
    """Spec 51/52: manual shutdown has will_restart=false unless part of declared restart flow."""
    engine = make_engine()
    q = engine.subscribe()
    await engine.shutdown(reason="manual_shutdown",
                          grace_period_ms=5,
                          reconnect_after_ms=100,
                          will_restart=False)
    events = await drain_events(q)
    shutdown_evts = [e for e in events if e["event"] == "server_shutdown"]
    assert len(shutdown_evts) == 1
    payload = shutdown_evts[0]["data"]
    assert payload["will_restart"] is False
    assert payload["reason"] == "manual_shutdown"


# ------------------------------------------------------------------ run_mode property (51-api-contract)

def test_run_mode_states():
    """run_mode reflects engine state + pause-pending flag."""
    engine = make_engine()
    assert engine.run_mode == "paused"  # state_from_idle moved IDLE → PAUSED

    engine.state = EngineState.RUNNING
    assert engine.run_mode == "running"

    engine._pause_requested = True
    assert engine.run_mode == "pause_pending"

    engine._pause_requested = False
    engine.state = EngineState.RESTARTING
    assert engine.run_mode == "restarting"


# ------------------------------------------------------------------ pause during intake completes tick then pauses (30, 51)

@pytest.mark.asyncio
async def test_pause_during_intake_completes_tick_then_pauses():
    """Pause while intake is open keeps intake running, then pauses after commit."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 250
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    q = engine.subscribe()

    await engine.resume()
    deadline = asyncio.get_event_loop().time() + 1.0
    while not engine._intake_open and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine._intake_open

    pause_result = await engine.pause()
    assert pause_result["effect"] == "pause_after_tick_commit"
    assert pause_result["run_mode"] == "pause_pending"
    assert engine._intake_open

    deadline = asyncio.get_event_loop().time() + 2.0
    while engine.state != EngineState.PAUSED and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine.state == EngineState.PAUSED
    assert engine.tick_id == 1
    assert engine.run_mode == "paused"

    events = await drain_events(q)
    types = [e["event"] for e in events]
    assert "tick_intake_window_opened" in types
    assert "pause_requested" in types
    assert "tick_intake_window_closed" in types
    assert "tick_committed" in types
    # ADR 0004 §4: the intake-freeze surface is retired and must not resurface.
    assert "intake_countdown_paused" not in types
    assert "intake_countdown_resumed" not in types
    pause_evt = next(e for e in events if e["event"] == "pause_requested")
    assert "freeze_intake" not in pause_evt["data"]
    assert pause_evt["data"]["tick_id"] == 1

    idx = {t: types.index(t) for t in (
        "tick_intake_window_opened",
        "pause_requested",
        "tick_intake_window_closed",
        "tick_committed",
    )}
    assert (
        idx["tick_intake_window_opened"]
        < idx["pause_requested"]
        < idx["tick_intake_window_closed"]
        < idx["tick_committed"]
    )


@pytest.mark.asyncio
async def test_resume_cancels_pause_pending_during_intake():
    """Resume during pause-pending cancels the pause; continuous play continues."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 250
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()

    await engine.resume()
    deadline = asyncio.get_event_loop().time() + 1.0
    while not engine._intake_open and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine._intake_open

    pause_result = await engine.pause()
    assert pause_result["run_mode"] == "pause_pending"

    resume_result = await engine.resume()
    assert resume_result["effect"] == "cancelled_pause_pending"
    assert resume_result["run_mode"] == "running"

    deadline = asyncio.get_event_loop().time() + 2.0
    while engine.tick_id < 1 and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine.tick_id >= 1
    assert engine.state == EngineState.RUNNING
    await engine.pause()
    deadline = asyncio.get_event_loop().time() + 2.0
    while engine.state != EngineState.PAUSED and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    await engine.shutdown(reason="test_done", grace_period_ms=10, reconnect_after_ms=50)


@pytest.mark.asyncio
async def test_pause_between_ticks_pauses_immediately():
    """Pause after commit, during inter-tick wait, stops without starting the next tick."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 40
    cfg.simulation.tick_wall_clock_base_ms = 400
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()

    await engine.resume()
    deadline = asyncio.get_event_loop().time() + 2.0
    while engine.tick_id < 1 and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine.tick_id == 1
    assert engine.state == EngineState.RUNNING
    assert not engine._tick_in_progress

    pause_result = await engine.pause()
    assert pause_result["effect"] == "pause_immediate"
    assert pause_result["run_mode"] == "paused"
    assert engine.state == EngineState.PAUSED
    tick_after_pause = engine.tick_id
    await asyncio.sleep(0.2)
    assert engine.tick_id == tick_after_pause
    await engine.shutdown(reason="test_done", grace_period_ms=10, reconnect_after_ms=50)


# ------------------------------------------------------------------ pause-after-intake-close (51)

class _MidTickGate(asyncio.Queue):
    """Subscriber queue that parks the engine inside `_emit`, mid-tick.

    Between `tick_intake_window_closed` and `tick_committed` the tick body never
    suspends: `_emit` puts onto unbounded subscriber queues and `model.step()`
    is synchronous, so no amount of `asyncio.sleep` in a test can observe that
    window. This queue creates a suspension point by holding the engine on the
    `tick_user_inputs_processed` emit until `release` is set. It disarms after
    firing once, so control-plane emits (such as `pause_requested`) are not
    blocked by it. Real SSE subscribers are plain unbounded queues.
    """

    def __init__(self) -> None:
        super().__init__()
        self.parked = asyncio.Event()
        self.release = asyncio.Event()
        self._armed = True

    async def put(self, item: dict) -> None:
        if self._armed and item.get("event") == "tick_user_inputs_processed":
            self._armed = False
            self.parked.set()
            await self.release.wait()
        await super().put(item)


@pytest.mark.asyncio
async def test_pause_after_intake_close_during_real_tick_pauses_after_commit():
    """Pause requested between intake close and commit of a real tick (ADR 0004 §5)."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 40
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()

    gate = _MidTickGate()
    engine._subscribers.append(gate)

    await engine.resume()
    await asyncio.wait_for(gate.parked.wait(), timeout=3.0)

    # Engine is parked mid-tick: intake for tick 1 is closed, commit hasn't run.
    assert engine._tick_in_progress, "tick should still be in progress"
    assert not engine._intake_open, "intake should already be closed"
    assert engine.tick_id == 0, "tick 1 has not committed yet"

    pause_result = await engine.pause()
    assert pause_result["effect"] == "pause_after_tick_commit"
    assert pause_result["run_mode"] == "pause_pending"
    assert engine.run_mode == "pause_pending"

    gate.release.set()

    deadline = asyncio.get_event_loop().time() + 3.0
    while engine.state != EngineState.PAUSED and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine.state == EngineState.PAUSED
    assert engine.run_mode == "paused"
    assert engine.tick_id == 1

    types = [e["event"] for e in await drain_events(gate)]
    assert types.index("pause_requested") > types.index("tick_intake_window_closed")
    assert types.index("pause_requested") < types.index("tick_committed")
    await engine.shutdown(reason="test_done", grace_period_ms=10, reconnect_after_ms=50)


@pytest.mark.asyncio
async def test_pause_after_intake_close_pauses_after_commit():
    """Pause requested after intake closed pauses after current tick commits, not mid-tick."""
    engine = make_engine()
    engine.state = EngineState.RUNNING
    engine._tick_in_progress = True
    engine._intake_open = False

    pause_result = await engine.pause()
    assert pause_result["effect"] == "pause_after_tick_commit"
    assert pause_result["run_mode"] == "pause_pending"
    assert engine._pause_requested is True


# ------------------------------------------------------------------ pause_cancelled on resume (ADR 0004 §5)

@pytest.mark.asyncio
async def test_resume_during_pause_pending_emits_pause_cancelled():
    """Cancelling a pending pause is observable on the stream immediately."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 250
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    q = engine.subscribe()

    await engine.resume()
    deadline = asyncio.get_event_loop().time() + 1.0
    while not engine._intake_open and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    assert engine._intake_open

    assert (await engine.pause())["run_mode"] == "pause_pending"
    assert (await engine.resume())["effect"] == "cancelled_pause_pending"
    assert engine.run_mode == "running"

    events = await drain_events(q)
    types = [e["event"] for e in events]
    assert "pause_cancelled" in types
    assert types.index("pause_requested") < types.index("pause_cancelled")
    cancelled = next(e for e in events if e["event"] == "pause_cancelled")
    # tick_id is the in-progress tick, matching the pause_requested it cancels.
    assert cancelled["data"]["tick_id"] == 1

    await engine.pause()
    deadline = asyncio.get_event_loop().time() + 2.0
    while engine.state != EngineState.PAUSED and asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.01)
    await engine.shutdown(reason="test_done", grace_period_ms=10, reconnect_after_ms=50)


# ------------------------------------------------------------------ snapshot includes new fields (51, 52)

@pytest.mark.asyncio
async def test_snapshot_includes_run_mode_and_world_generation():
    engine = make_engine()
    snap = engine.build_snapshot()
    assert snap["run_mode"] == "paused"
    assert snap["world_generation"] == 0
    # ADR 0004 §4: retired intake-freeze fields must be absent, not just falsy.
    assert "intake_frozen" not in snap
    assert "intake_remaining_ms" not in snap
    assert "config" in snap and "intake_window_ms" in snap["config"]


# ------------------------------------------------------------------ reload_config success (51, 52)

@pytest.mark.asyncio
async def test_reload_config_success_emits_lifecycle():
    """Reload from PAUSED replaces world, bumps generation, emits world_restarting + world_restarted."""
    engine = make_engine()
    q = engine.subscribe()

    # Advance one tick so we have non-trivial state to reset
    await engine._run_one_tick(next_day_mode=True)
    assert engine.tick_id == 1
    pre_gen = engine._world_generation

    result = await engine.reload_config()
    assert result["accepted"] is True
    assert result["reloaded"] is True
    assert result["world_generation"] == pre_gen + 1
    assert result["run_mode"] == "paused"
    # Spec 51 §Config reload: reload acceptance implies graceful-restart intent.
    assert result["command_scope"] == "world"
    assert result["will_restart"] is True
    assert "reconnect_after_ms" in result

    # World should be reset
    assert engine.tick_id == 0
    assert engine.state == EngineState.PAUSED

    events = await drain_events(q)
    types = [e["event"] for e in events]
    assert "world_restarting" in types
    assert "world_restarted" in types
    restarting_idx = types.index("world_restarting")
    restarted_idx = types.index("world_restarted")
    assert restarting_idx < restarted_idx


@pytest.mark.asyncio
async def test_reload_emits_server_shutdown_with_restart_intent_before_world_restarting():
    """Spec 51 §Config reload + spec 52 §Shutdown: reload must emit
    server_shutdown(reason=config_reload_restart, will_restart=true) BEFORE
    world_restarting so clients can disambiguate from unexpected close."""
    engine = make_engine()
    q = engine.subscribe()
    await engine.reload_config()
    events = await drain_events(q)

    # Both events present
    shutdown_evts = [e for e in events if e["event"] == "server_shutdown"]
    restarting_evts = [e for e in events if e["event"] == "world_restarting"]
    assert len(shutdown_evts) == 1
    assert len(restarting_evts) == 1

    # Ordering: server_shutdown comes first
    types = [e["event"] for e in events]
    assert types.index("server_shutdown") < types.index("world_restarting")

    # Payload contract
    payload = shutdown_evts[0]["data"]
    assert payload["reason"] == "config_reload_restart"
    assert payload["will_restart"] is True
    assert isinstance(payload["grace_period_ms"], int)
    assert isinstance(payload["reconnect_after_ms"], int)


@pytest.mark.asyncio
async def test_reload_config_validation_failure_keeps_world():
    """Reload with invalid YAML must keep current world running and surface error_codes."""
    engine = make_engine()
    # Point at an invalid config file
    engine.config_path = Path(__file__).parent.parent / "configs" / "invalid_scenario_id.yaml"
    pre_gen = engine._world_generation
    pre_tick = engine.tick_id

    result = await engine.reload_config()
    assert result["accepted"] is False
    assert result["reloaded"] is False
    assert "E_SCENARIO_ID_UNSUPPORTED" in result.get("error_codes", [])
    assert engine._world_generation == pre_gen  # unchanged on failure
    assert engine.tick_id == pre_tick
    assert engine.state == EngineState.PAUSED  # restored


@pytest.mark.asyncio
async def test_reload_config_works_from_running_state():
    """Reload while continuous loop is active: cancels loop, replaces world, ends PAUSED."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 500
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()

    # Start continuous loop
    await engine.resume()
    assert engine.state == EngineState.RUNNING
    await asyncio.sleep(0.05)  # let the loop get to the intake wait

    result = await engine.reload_config()
    assert result["accepted"] is True
    assert result["reloaded"] is True
    assert engine.state == EngineState.PAUSED
    assert engine.tick_id == 0
    # Continuous task should be torn down
    assert engine._continuous_task is None or engine._continuous_task.done()


# ------------------------------------------------------------------ server_shutdown event (52)

@pytest.mark.asyncio
async def test_shutdown_emits_server_shutdown_event():
    engine = make_engine()
    q = engine.subscribe()
    await engine.shutdown(reason="test_shutdown",
                          grace_period_ms=10,
                          reconnect_after_ms=500,
                          will_restart=False)
    events = await drain_events(q)
    shutdown_evts = [e for e in events if e["event"] == "server_shutdown"]
    assert len(shutdown_evts) == 1
    payload = shutdown_evts[0]["data"]
    assert payload["reason"] == "test_shutdown"
    assert payload["grace_period_ms"] == 10
    assert payload["reconnect_after_ms"] == 500
    assert payload["will_restart"] is False


@pytest.mark.asyncio
async def test_shutdown_transitions_to_shutting_down_run_mode():
    """After shutdown(), engine state is SHUTTING_DOWN and run_mode == 'shutting_down' (51-api-contract)."""
    engine = make_engine()
    await engine.shutdown(reason="test", grace_period_ms=10, reconnect_after_ms=100)
    assert engine.state == EngineState.SHUTTING_DOWN
    assert engine.run_mode == "shutting_down"


@pytest.mark.asyncio
async def test_tick_committed_includes_inter_tick_wait_ms():
    """tick_committed carries the server-computed inter-tick wait so the TUI
    doesn't have to sum intake + post-commit itself (40-yaml-config). The
    emitted value is the remainder of tick_wall_clock_base_ms after elapsed."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 100
    cfg.simulation.tick_wall_clock_base_ms = 1000  # 1s total, 100ms intake
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    q = engine.subscribe()

    engine.state = EngineState.RUNNING
    await engine._run_one_tick(next_day_mode=False)

    events = await drain_events(q)
    committed = next(e for e in events if e["event"] == "tick_committed")
    wait_ms = committed["data"]["inter_tick_wait_ms"]
    # Intake ran ~100ms, sim ~0ms → remaining should be close to 900ms
    # (allow generous envelope for timing jitter on slow CI machines)
    assert 700 <= wait_ms <= 1000, (
        f"inter_tick_wait_ms should be close to base - intake (~900ms), got {wait_ms}"
    )


@pytest.mark.asyncio
async def test_action_outcome_counts_are_integers():
    """Counts in emitted action_outcome must be int per spec 40/51/52 numeric typing."""
    engine = make_engine()
    q = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)
    events = await drain_events(q)
    outcomes = [e for e in events if e["event"] == "action_outcome"]
    assert outcomes, "expected at least one action_outcome"
    for evt in outcomes:
        d = evt["data"]
        for field in ("accepted_pop_count", "rejected_pop_count",
                      "successful_txn_count", "failed_txn_count"):
            v = d[field]
            assert isinstance(v, int), (
                f"{field} must be int per spec 40 §numeric typing, got {type(v).__name__}={v!r}"
            )


@pytest.mark.asyncio
async def test_snapshot_counts_are_integers():
    """Snapshot vendor/product/pop counts must be int per spec 40 §numeric typing."""
    engine = make_engine()
    await engine._run_one_tick(next_day_mode=True)
    snap = engine.build_snapshot()
    for vid, v in snap["vendors"].items():
        for pid, p in v["products"].items():
            assert isinstance(p["onboarded_pop_count"], int), (
                f"product.onboarded_pop_count must be int, got {type(p['onboarded_pop_count']).__name__}"
            )
            assert isinstance(p["successful_transact_count"], int)
    for pid, pop in snap["pops"].items():
        assert isinstance(pop["pop_count"], int)
        for link in pop["product_links"]:
            assert isinstance(link["onboarded_count"], int)


@pytest.mark.asyncio
async def test_tick_summary_counts_are_integers():
    """tick_committed summary fields (onboard/transact requested/accepted/succeeded/failed)
    must be integers per spec 40."""
    engine = make_engine()
    q = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)
    events = await drain_events(q)
    committed = next(e for e in events if e["event"] == "tick_committed")
    d = committed["data"]
    for field in ("onboard_requested", "onboard_accepted", "onboard_rejected",
                  "transact_requested", "transact_succeeded", "transact_failed"):
        assert isinstance(d[field], int), (
            f"{field} must be int, got {type(d[field]).__name__}={d[field]!r}"
        )
    # transact_amount remains numeric (float) with configured scale
    assert isinstance(d["transact_amount"], (int, float))


@pytest.mark.asyncio
async def test_inter_tick_wait_is_zero_when_no_pacing():
    """When tick_wall_clock_base_ms=0, inter_tick_wait_ms must be 0 (no pacing)."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 100
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    q = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)

    events = await drain_events(q)
    committed = next(e for e in events if e["event"] == "tick_committed")
    assert committed["data"]["inter_tick_wait_ms"] == 0


@pytest.mark.asyncio
async def test_shutdown_cancels_running_continuous_loop():
    """shutdown() while running cancels the in-flight tick loop cleanly."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 500
    cfg.simulation.tick_wall_clock_base_ms = 0
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    await engine.resume()
    await asyncio.sleep(0.05)  # let intake wait start

    await engine.shutdown(reason="test_cancel", grace_period_ms=10, reconnect_after_ms=100)
    assert engine.state == EngineState.SHUTTING_DOWN
    assert engine._continuous_task is None or engine._continuous_task.done()


# ------------------------------------------------------------------ speed multiplier (51 §Speed, 52 §Set speed, 60 §Tick timing display)

@pytest.mark.asyncio
async def test_set_speed_default_is_1x():
    """Fresh engines start at 1× (baseline pacing)."""
    engine = make_engine()
    assert engine.speed_multiplier == 1.0
    snap = engine.build_snapshot()
    assert snap["speed_multiplier"] == 1.0


@pytest.mark.asyncio
async def test_set_speed_emits_speed_changed_event_and_returns_status():
    """POST /control/speed → engine.set_speed must emit speed_changed SSE and
    return a world-scoped status dict with effective durations."""
    engine = make_engine()
    q = engine.subscribe()
    result = await engine.set_speed(2.0)
    assert result["accepted"] is True
    assert result["command_scope"] == "world"
    assert result["speed_multiplier"] == 2.0
    assert result["previous_multiplier"] == 1.0
    # Effective durations are base / speed.
    sim = engine.cfg.simulation
    assert result["effective_intake_window_ms"] == int(sim.intake_window_ms / 2.0)
    assert result["effective_tick_wall_clock_base_ms"] == int(sim.tick_wall_clock_base_ms / 2.0)

    events = await drain_events(q)
    speed_events = [e for e in events if e["event"] == "speed_changed"]
    assert len(speed_events) == 1
    payload = speed_events[0]["data"]
    assert payload["speed_multiplier"] == 2.0
    assert payload["previous_multiplier"] == 1.0
    assert "effective_intake_window_ms" in payload
    assert "effective_tick_wall_clock_base_ms" in payload


@pytest.mark.asyncio
async def test_set_speed_rejects_non_positive_and_non_finite():
    """Spec 51 §Speed: multiplier must be a positive scalar."""
    import math
    engine = make_engine()
    for bad in (0, -1.0, -0.5, math.nan, math.inf, -math.inf):
        result = await engine.set_speed(bad)
        assert result["accepted"] is False, f"should have rejected {bad}"
        assert result["rejection_reason"] == "invalid_speed_multiplier"
        # Speed stays at prior value on reject.
        assert engine.speed_multiplier == 1.0


@pytest.mark.asyncio
async def test_set_speed_clamps_to_supported_range():
    """Extreme values are clamped so tick budgets stay finite + positive."""
    engine = make_engine()
    # Well-below lower bound.
    result = await engine.set_speed(0.0005)
    assert result["accepted"] is True
    assert result["speed_multiplier"] == 0.01
    # Above upper bound.
    result = await engine.set_speed(9_999_999)
    assert result["accepted"] is True
    assert result["speed_multiplier"] == 100.0


@pytest.mark.asyncio
async def test_set_speed_accepts_arbitrary_scalar_per_api_contract():
    """Spec 51 §Speed: API accepts scalar multiplier (not just 1/2/3)."""
    engine = make_engine()
    result = await engine.set_speed(0.5)
    assert result["accepted"] is True
    assert engine.speed_multiplier == 0.5
    # Effective intake window doubles at 0.5× (slow-mo).
    sim = engine.cfg.simulation
    assert int(engine._effective_intake_window_ms()) == int(sim.intake_window_ms / 0.5)


@pytest.mark.asyncio
async def test_set_speed_shrinks_tick_committed_inter_tick_wait():
    """Spec 52 §Set speed + spec 60 §Tick timing display: inter_tick_wait_ms in
    tick_committed payload must reflect the speed-adjusted budget."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 100
    cfg.simulation.tick_wall_clock_base_ms = 2000  # 2s at 1×
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    # Set 4× before running: effective budget = 500ms.
    await engine.set_speed(4.0)
    q = engine.subscribe()
    engine.state = EngineState.RUNNING
    await engine._run_one_tick(next_day_mode=False)

    events = await drain_events(q)
    committed = next(e for e in events if e["event"] == "tick_committed")
    wait_ms = committed["data"]["inter_tick_wait_ms"]
    # Effective base is 500ms; intake consumed ~25ms at 4× (100/4); remaining
    # should be close to 475ms. Allow generous envelope for CI jitter.
    assert 300 <= wait_ms <= 500, (
        f"speed-adjusted inter_tick_wait_ms expected in [300, 500], got {wait_ms}"
    )
    # tick_committed payload also carries speed_multiplier.
    assert committed["data"]["speed_multiplier"] == 4.0


@pytest.mark.asyncio
async def test_tick_intake_window_opened_carries_effective_durations():
    """Spec 60 §Tick timing display contract: the event's intake_window_ms and
    tick_wall_clock_base_ms are EFFECTIVE (speed-adjusted) values, not base."""
    cfg, _ = load_config(VALID)
    cfg.simulation.intake_window_ms = 100
    cfg.simulation.tick_wall_clock_base_ms = 1000
    engine = SimulationEngine(cfg, config_path=VALID)
    engine.state_from_idle()
    await engine.set_speed(2.0)
    q = engine.subscribe()
    await engine._run_one_tick(next_day_mode=True)

    events = await drain_events(q)
    opened = next(e for e in events if e["event"] == "tick_intake_window_opened")
    assert opened["data"]["intake_window_ms"] == 50   # 100 / 2
    assert opened["data"]["tick_wall_clock_base_ms"] == 500  # 1000 / 2
    assert opened["data"]["speed_multiplier"] == 2.0


@pytest.mark.asyncio
async def test_speed_persists_across_reload_config():
    """Spec decision: speed is an operator-level wall-clock setting; reload
    replaces world state but preserves current speed."""
    engine = make_engine()
    await engine.set_speed(3.0)
    # Reload (valid config).
    result = await engine.reload_config()
    assert result["accepted"] is True
    # Speed survived.
    assert engine.speed_multiplier == 3.0
    snap = engine.build_snapshot()
    assert snap["speed_multiplier"] == 3.0


@pytest.mark.asyncio
async def test_speed_does_not_affect_simulation_outcomes():
    """CLAUDE.md §Determinism: speed only changes wall-clock pacing — the
    same seed/config/command stream must produce identical outcomes at 1× vs 3×."""
    async def run_one_at_speed(speed: float) -> dict:
        engine = make_engine()
        await engine.set_speed(speed)
        await engine._run_one_tick(next_day_mode=True)
        snap = engine.build_snapshot()
        # Strip volatile fields (speed + timing) before comparison.
        for k in ("speed_multiplier", "effective_intake_window_ms",
                  "effective_tick_wall_clock_base_ms"):
            snap.pop(k, None)
        return snap

    snap_1x = await run_one_at_speed(1.0)
    snap_3x = await run_one_at_speed(3.0)
    # Core simulation state (vendors / pops / tick) identical.
    assert snap_1x["tick_id"] == snap_3x["tick_id"]
    assert snap_1x["vendors"] == snap_3x["vendors"]
    assert snap_1x["pops"] == snap_3x["pops"]
    assert snap_1x["recent_outcomes"] == snap_3x["recent_outcomes"]


@pytest.mark.asyncio
async def test_snapshot_carries_speed_and_effective_durations():
    """State snapshot must expose speed_multiplier + effective durations so
    reconnecting clients can render current pacing without probing tick events."""
    engine = make_engine()
    await engine.set_speed(2.5)
    snap = engine.build_snapshot()
    assert snap["speed_multiplier"] == 2.5
    sim = engine.cfg.simulation
    assert snap["effective_intake_window_ms"] == int(sim.intake_window_ms / 2.5)
    assert snap["effective_tick_wall_clock_base_ms"] == int(sim.tick_wall_clock_base_ms / 2.5)
    # Base values still in config block for reference.
    assert snap["config"]["intake_window_ms"] == sim.intake_window_ms
    assert snap["config"]["tick_wall_clock_base_ms"] == sim.tick_wall_clock_base_ms


@pytest.mark.asyncio
async def test_set_speed_same_value_is_noop_effect_but_still_accepted():
    """Setting the same speed twice: second call returns accepted=True, effect=noop."""
    engine = make_engine()
    first = await engine.set_speed(2.0)
    assert first["effect"] == "speed_changed"
    second = await engine.set_speed(2.0)
    assert second["accepted"] is True
    assert second["effect"] == "noop"
    assert second["speed_multiplier"] == 2.0
