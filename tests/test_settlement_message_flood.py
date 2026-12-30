"""Settlement message flood, handoff 88 (ADR-0005 decision 48; spec 33 §Stage
5 — Settlement of funding and of MAL; spec 52 §Message and action
acknowledgement contract; spec 40 §Stage 3).

- A payable that failed in the post-step pass is attempted again in a later
  round of that pass only when its source container balance is higher than
  at the failure. The next tick attempts every unpaid due payable again.
- `insufficient_funds`, `missing_container_mapping` and `autopay_skipped_hold`
  are emitted when the condition first holds for the invoice, again only
  when the reason or the residual changes, and once more when the item
  leaves the condition. Every attempt still emits a settlement resolution.
- Each issuer's fee money opens at 15,000 and pays the fees. Since ADR-0008
  it is the issuer's `fees` claim at its correspondent bank, not a vault.

Fixture: tests/fixtures/v3_pipeline_full.yaml (zero friction, no pacing).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from engine import yamlio

from engine.config.loader import load_config
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
DEFAULT_CONFIG = ROOT / "configs" / "prototype_v3_runtime_example.yaml"
QR_CHANNEL = ("vendor_qr_row", "prod_qr_acceptance")
ISSUER = ("vendor_alpha", "prod_prepaid_alpha")
RAIL = ("vendor_funding_row", "prod_bank_transfer")
# ADR-0008: the issuer's fee and settlement money are claims at its bank.
OWN_FUNDS = "fees"
SETTLEMENT = "settlement"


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


def _fee(data: dict, profile_id: str, fee_id: str) -> dict:
    return next(f for seq in _profile(data, profile_id)["fee_sequences"]
                for f in seq["fees"] if f["fee_id"] == fee_id)


def _pop(data: dict, pop_id: str = "pop_main") -> dict:
    return next(p for p in data["world"]["pops"] if p["pop_id"] == pop_id)


def _bank(data: dict) -> dict:
    """The custodian product of the world, found by class (never by id)."""
    return next(p for v in data["world"]["vendor_agents"] for p in v["products"]
                if p["product_class"] == "CustodianProduct")


def _opening(data: dict, claim_ref: str, amount: float, key=ISSUER) -> None:
    """Set the opening amount of an issuer claim; the bank's cash opens at
    the sum of its rows."""
    bank = _bank(data)
    for row in bank["deposit_opening_balances"]:
        if (row["holder_id"], row["claim_ref"]) == (key[1], claim_ref):
            row["opening_amount"] = amount
    cash = bank["pipeline_role_bindings"]["value_container_balances"][0]
    cash["opening_amount"] = sum(r["opening_amount"] for r in bank["deposit_opening_balances"])


def _claim(eng: SimulationEngine, claim_ref: str, key=ISSUER) -> float:
    ex = eng._pipeline_executor
    part = ex._claim_part(next(iter(ex._custodians.values())), key[1], claim_ref)
    return ex.balance_store.balance(*part.key)


def _fund_claim(eng: SimulationEngine, claim_ref: str, amount: float, key=ISSUER) -> None:
    """Money from outside the model onto a claim and the cash behind it."""
    ex = eng._pipeline_executor
    part = ex._claim_part(next(iter(ex._custodians.values())), key[1], claim_ref)
    ex.balance_store.adjust(part.product_id, part.container_ref, amount,
                            holder_id=part.holder_id, claim_ref=part.claim_ref)
    ex.balance_store.adjust(*part.backing, amount)


def _dual_world() -> dict:
    """The fixture with only the dual-message Pop, loading from own funds, and
    the processor's card-issue fee invoiced and due the same day so that a
    fee invoice falls due in tick 1."""
    data = _fixture_data()
    data["world"]["vendor_agents"] = [v for v in data["world"]["vendor_agents"]
                                      if v["vendor_id"] != QR_CHANNEL[0]]
    data["world"]["pops"] = [p for p in data["world"]["pops"] if p["pop_id"] == "pop_main"]
    _pop(data)["own_funds"] = {"opening_amount": 10.0, "daily_income": 0.0}
    _pop(data)["product_links"][0]["opening_balance"] = 0.0
    _pop(data)["daily_active"] = 0.0
    fee = _fee(data, "processor_services_pipeline", "fee_processor_card_issue")
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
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


def _amount(v) -> float:
    return float(v["amount"]) if isinstance(v, dict) else float(v)


def _fee_invoice_id(events: list[dict], tick: int, fee_id: str) -> str:
    invs = _events(events, "invoice_transaction_event", tick=tick, fee_id=fee_id)
    assert len(invs) == 1, invs
    return invs[0]["invoice_id"]


def _card_issue_invoice_id(events: list[dict], tick: int) -> str:
    return _fee_invoice_id(events, tick, "fee_processor_card_issue")


# ================================================================ criteria 1-3

@pytest.mark.asyncio
async def test_failed_payable_is_attempted_once_per_tick_and_reported_once(tmp_path):
    """Criteria 1 and 2."""
    data = _dual_world()
    _opening(data, OWN_FUNDS, 1.0)       # the 250 card-issue fee cannot be paid
    eng = _engine_for(_write(tmp_path, data))
    ev1 = await _run_ticks(eng, 1)
    inv = _card_issue_invoice_id(ev1, 1)
    failed = _events(ev1, "settlement_resolution_event", tick=1, invoice_id=inv)
    assert [r["final_status"] for r in failed] == ["failed"], "one attempt in the tick, not one per round"
    assert _amount(failed[0]["residual_amount"]) == pytest.approx(250.0, abs=0.01)
    msgs = _events(ev1, "operator_message_event", tick=1, invoice_id=inv)
    assert [(m["message_type"], m["severity"]) for m in msgs] == [("insufficient_funds", "critical")]
    # The pass still ran its rounds: the load's two legs settled in this tick.
    paid = {r["settlement_demand_id"] for r in _events(ev1, "settlement_resolution_event", tick=1)
            if r["final_status"] == "paid"}
    assert {"sd_load_pop_to_rail", "sd_load_rail_to_issuer"} <= paid

    # Next tick: attempted again (a resolution), same residual: no new message.
    ev2 = await _run_ticks(eng, 1)
    failed2 = _events(ev2, "settlement_resolution_event", tick=2, invoice_id=inv)
    assert [r["final_status"] for r in failed2] == ["failed"]
    assert _events(ev2, "operator_message_event", tick=2, invoice_id=inv) == []
    # Tick 2's own card-issue invoice is a new item and reports once.
    inv2 = _card_issue_invoice_id(ev2, 2)
    assert inv2 != inv
    assert len(_events(ev2, "operator_message_event", tick=2, invoice_id=inv2)) == 1


@pytest.mark.asyncio
async def test_message_repeats_only_when_the_condition_changes_or_ends(tmp_path):
    """Criterion 3: hold, release, then funds: one message per change, an
    info message when the item leaves the condition, a resolution on every
    attempt."""
    # The rail's load fee, invoiced and due the same day, is the item under test.
    data = _dual_world()
    _opening(data, OWN_FUNDS, 1.0)
    fee = _fee(data, "funding_rail_pipeline", "fee_funding_rail_load")
    fee.update({"invoice_issue_date_policy": "same_day", "invoice_issue_date_offset_days": 0,
                "payment_due_date_policy": "same_day", "payment_due_date_offset_days": 0})
    eng = _engine_for(_write(tmp_path, data, "b.yaml"))
    ev1 = await _run_ticks(eng, 1)
    inv = _fee_invoice_id(ev1, 1, "fee_funding_rail_load")
    assert [m["message_type"] for m in _events(ev1, "operator_message_event", tick=1, invoice_id=inv)] == ["insufficient_funds"]

    # Hold: the condition changes to a skipped autopay; one warning, no attempt.
    eng._pipeline_executor.request_hold("invoice", inv)
    ev2 = await _run_ticks(eng, 1)
    assert [(m["message_type"], m["severity"]) for m in _events(ev2, "operator_message_event", tick=2, invoice_id=inv)] == \
        [("autopay_skipped_hold", "warning")]
    assert _events(ev2, "settlement_resolution_event", tick=2, invoice_id=inv) == []
    ev3 = await _run_ticks(eng, 1)
    assert _events(ev3, "operator_message_event", tick=3, invoice_id=inv) == [], "the hold goes on: nothing new"

    # Release: the failure reason returns; one message, and a resolution.
    eng._pipeline_executor.request_release_hold("invoice", inv)
    ev4 = await _run_ticks(eng, 1)
    assert [m["message_type"] for m in _events(ev4, "operator_message_event", tick=4, invoice_id=inv)] == ["insufficient_funds"]
    assert [r["final_status"] for r in _events(ev4, "settlement_resolution_event", tick=4, invoice_id=inv)] == ["failed"]

    # Funds arrive: paid, and the item leaving the condition is said once, as info.
    _fund_claim(eng, OWN_FUNDS, 100000.0)
    ev5 = await _run_ticks(eng, 1)
    res = _events(ev5, "settlement_resolution_event", tick=5, invoice_id=inv)
    assert [r["final_status"] for r in res] == ["paid"]
    left = _events(ev5, "operator_message_event", tick=5, invoice_id=inv)
    assert [(m["message_type"], m["severity"]) for m in left] == [("insufficient_funds", "info")]
    assert "no longer holds" in left[0]["body"]
    ev6 = await _run_ticks(eng, 1)
    assert _events(ev6, "operator_message_event", tick=6, invoice_id=inv) == []
    assert _events(ev6, "settlement_resolution_event", tick=6, invoice_id=inv) == []


# ================================================================ criteria 4-5

@pytest.mark.asyncio
async def test_failed_payable_is_retried_in_a_later_round_when_its_source_was_credited(tmp_path):
    """Criteria 4 and 5: the issuer pays fees from its settlement claim,
    which opens almost empty; the rail's payment for the tick's load credits
    it in round two, so the fee that failed in round one is paid in round
    three of the same pass. Both load legs still settle in the tick."""
    data = _dual_world()
    prof = _profile(data, "prepaid_card_pipeline")
    for policy in prof["settlement_payment_policies"]:
        if policy["applies_to_category"] == "fee":
            policy["source_claim"]["claim_ref"] = SETTLEMENT
    # Keep the rail's payment in the settlement claim (no row credit).
    prof["asset_transfer_rules"] = [r for r in prof["asset_transfer_rules"]
                                    if r["trigger_id"] != "sd_load_rail_to_issuer"]
    _opening(data, SETTLEMENT, 100.0)
    path = _write(tmp_path, data)
    _, warns = load_config(path)
    assert "W_BALANCE_NOT_FUNDED" in {w.code for w in warns}
    eng = _engine_for(path)
    ev = await _run_ticks(eng, 1)
    inv = _card_issue_invoice_id(ev, 1)
    res = _events(ev, "settlement_resolution_event", tick=1, invoice_id=inv)
    assert [r["final_status"] for r in res] == ["failed", "paid"]
    msgs = _events(ev, "operator_message_event", tick=1, invoice_id=inv)
    assert [(m["message_type"], m["severity"]) for m in msgs] == [("insufficient_funds", "critical"),
                                                                 ("insufficient_funds", "info")]
    # The fee was paid after the rail paid the issuer, inside the same pass.
    order = [(e["event"], e["data"].get("settlement_demand_id") or e["data"].get("invoice_id"), e["data"].get("final_status"))
             for e in ev if e["event"] == "settlement_resolution_event"]
    i_rail_paid = order.index(("settlement_resolution_event", "sd_load_rail_to_issuer", "paid"))
    i_fee_paid = order.index(("settlement_resolution_event", inv, "paid"))
    i_fee_failed = order.index(("settlement_resolution_event", inv, "failed"))
    assert i_fee_failed < i_rail_paid < i_fee_paid
    paid = {r["settlement_demand_id"] for r in _events(ev, "settlement_resolution_event", tick=1)
            if r["final_status"] == "paid"}
    assert {"sd_load_pop_to_rail", "sd_load_rail_to_issuer"} <= paid, "criterion 5: both legs in the tick"
    assert _claim(eng, SETTLEMENT) == pytest.approx(100.0 + 50000.0 - 250.0, abs=0.01)


# ================================================================ criterion 6

def test_issuers_open_own_funds_at_15000_and_pay_fees_from_them():
    for path in (DEFAULT_CONFIG, FIXTURE):
        cfg, _ = load_config(path)
        issuers = [p for v in cfg.world.vendor_agents for p in v.products
                   if p.product_class == "RetailPayment-Card-Prepaid"]
        assert issuers
        bank = next(p for v in cfg.world.vendor_agents for p in v.products
                    if p.product_class == "CustodianProduct")
        opening = {(r.holder_id, r.claim_ref): r.opening_amount
                   for r in bank.deposit_opening_balances}
        for issuer in issuers:
            assert (issuer.fee_claim_ref.custodian_role, issuer.fee_claim_ref.claim_ref) == (
                "correspondent_product", OWN_FUNDS)
            assert opening[(issuer.product_id, OWN_FUNDS)] == 15000.00, (path.name, issuer.product_id)
            profile = next(p for p in cfg.pipeline.pipeline_profiles
                           if p.pipeline_profile_id == issuer.pipeline_profile_id)
            fee_policy = next(pol for pol in profile.settlement_payment_policies
                              if pol.applies_to_category == "fee")
            assert fee_policy.source_container_ref is None
            assert fee_policy.source_claim == issuer.fee_claim_ref


@pytest.mark.asyncio
async def test_default_world_pays_its_first_fee_invoices_from_own_funds(tmp_path):
    """Criterion 6 at run time: the first monthly fee invoices of the default
    world are paid out of the issuers' own funds, with no failure message."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    eng = _engine_for(_write(tmp_path, data))
    events = await _run_ticks(eng, 40)       # past 2026-02-06, the first fee due date
    fee_paid = [r for r in _events(events, "settlement_resolution_event", invoice_category="fee")
                if r["final_status"] == "paid"]
    assert fee_paid, "the February fee invoices were paid"
    fee_payments = [t for t in _events(events, "value_transfer_event")
                    if t["trigger_id"].startswith("inv_fee_") and t["backing_of_transfer_id"] is None]
    # ADR-0008: every fee is paid out of an issuer's fee claim at the bank.
    assert fee_payments and all(t["source_container_path"].endswith(f"[{OWN_FUNDS}]")
                                for t in fee_payments)
    assert {t["source_product_id"] for t in fee_payments} == {"prod_proto_bank_deposits"}
    assert _events(events, "operator_message_event", message_type="insufficient_funds") == []
    for key in (ISSUER, ("vendor_beta", "prod_prepaid_beta")):
        assert _claim(eng, OWN_FUNDS, key) < 15000.0


@pytest.mark.asyncio
async def test_the_pre_88_default_world_no_longer_floods(tmp_path):
    """Review note 87, the observed flood: with the issuers' own funds opening
    at zero (the state before handoff 88) the monthly fee invoices fail from
    tick 36 and, before this change, emitted 9 to 18 critical messages per
    tick (444 by tick 75). Now each failing invoice is reported once, and the
    failed attempts stay visible as settlement resolutions."""
    data = yamlio.load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    data["simulation"]["tick_wall_clock_base_ms"] = 0
    data["simulation"]["intake_window_ms"] = 1
    for key in (ISSUER, ("vendor_beta", "prod_prepaid_beta")):
        _opening(data, OWN_FUNDS, 0.0, key)
    eng = _engine_for(_write(tmp_path, data))
    q = eng.subscribe()
    msgs_by_tick: dict[int, list[dict]] = {}
    failed_by_tick: dict[int, int] = {}
    for tick in range(1, 76):
        await eng._run_one_tick(next_day_mode=True)
        events = await _drain(q, timeout=0.02)
        msgs_by_tick[tick] = _events(events, "operator_message_event", message_type="insufficient_funds")
        failed_by_tick[tick] = len([r for r in _events(events, "settlement_resolution_event", invoice_category="fee")
                                    if r["final_status"] == "failed"])
    all_msgs = [m for ms in msgs_by_tick.values() for m in ms]
    critical = [m for m in all_msgs if m["severity"] == "critical"]
    info = [m for m in all_msgs if m["severity"] == "info"]
    total_failures = sum(failed_by_tick.values())
    stuck = {m["invoice_id"] for m in critical}
    # The failures are real and repeated every tick, once per stuck invoice
    # per tick (before: once per settlement round) ...
    # One attempt per stuck invoice per tick (before handoff 88: one per
    # settlement round). The count depends on how many monthly fee invoices
    # the cadence produces; the flood test is about messages, not attempts.
    assert 40 < total_failures < 200, total_failures
    assert all(failed_by_tick[t] > 0 for t in range(40, 76))
    # ... but each stuck invoice is reported once, when it first fails, and
    # once more, as info, if the 2% sweep eventually covers it. Before this
    # change the same run produced 444 critical messages by tick 75.
    assert len(critical) == len(stuck) and 2 <= len(stuck) <= 12, (len(critical), len(stuck))
    assert len(all_msgs) == len(critical) + len(info) < 20
    quiet = [t for t in range(40, 76) if not msgs_by_tick[t]]
    assert len(quiet) >= 30, "ticks with ongoing failures and no new invoice emit nothing"
    assert all(len(msgs_by_tick[t]) <= 4 for t in msgs_by_tick), "at most one message per newly failing invoice"
    unresolved_fees = [p for p in eng._pipeline_executor._open_payables.values()
                       if not p.resolved and p.invoice_category == "fee"]
    assert unresolved_fees, "invoices are still unpaid: only the retry and the reporting changed"
    # Every info message belongs to an invoice that was first reported critical.
    assert {m["invoice_id"] for m in info} <= stuck
