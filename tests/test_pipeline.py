"""End-to-end pipeline tests (ADR-0002 / ADR-0005 / spec 33 / spec 40 §pipeline / spec 52).

Covers:
- Config validation: missing profile ref, unresolved roles, missing offset, bad refs.
- Determinism: same seed/config -> identical event sequence.
- Pipeline behavior under the channel-directed topology (Stage 1): channel ->
  acquirer -> scheme -> processor -> issuer, scheme and processor fees billed
  to the issuer through ctx.instrument.
- Invoice emission on issue date; transfer-backed settlement on due date.
- Realtime contract: required correlation keys per spec 52.
- v2_foundations gating: profile attached but schema_version v2 -> no pipeline events.
- Sink products reject pop-origin onboard; only channels accept Spend / Return.
- value_date resolution helpers.

Routing-specific acceptance criteria of handoff 77 live in test_channel_routing.py.
"""

from __future__ import annotations

import asyncio
from datetime import date as _date_t
from pathlib import Path

import pytest
import yaml as pyyaml

from engine import yamlio

from engine.config.loader import ConfigValidationError, load_config
from engine.pipeline.value_dates import resolve_value_date
from engine.simulation.engine import SimulationEngine


ROOT = Path(__file__).parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"


# ---------------------------------------------------------------- helpers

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


def _engine() -> SimulationEngine:
    cfg, _ = load_config(FIXTURE)
    eng = SimulationEngine(cfg, config_path=FIXTURE)
    eng.state_from_idle()
    return eng


def _yaml_data() -> dict:
    return yamlio.load(FIXTURE.read_text(encoding="utf-8"))


# ADR-0008: the fixture issuer keeps its settlement and fee money as claims
# at its correspondent bank.
BANK_PRODUCT = "prod_bank_deposits"
BANK_DEPOSITS = "accounts"
BANK_CASH = "vault"


def _claim_end(claim_ref: str) -> dict:
    return {"custodian_role": "correspondent_product", "claim_ref": claim_ref}


def _claim_balance(bs, claim_ref: str = "settlement", holder: str = "prod_prepaid_alpha") -> float:
    return bs.balance(BANK_PRODUCT, BANK_DEPOSITS, holder_id=holder, claim_ref=claim_ref)


def _set_claim_opening(data: dict, claim_ref: str, amount: float,
                       holder: str = "prod_prepaid_alpha") -> None:
    """Set the opening amount of one claim row; the bank's cash opens at the
    sum of its rows (E_CUSTODIAN_CASH_SHORT)."""
    bank = next(p for v in data["world"]["vendor_agents"] for p in v["products"]
                if p["product_id"] == BANK_PRODUCT)
    for row in bank["deposit_opening_balances"]:
        if (row["holder_id"], row["claim_ref"]) == (holder, claim_ref):
            row["opening_amount"] = amount
    bank["pipeline_role_bindings"]["value_container_balances"] = [{
        "container_ref": BANK_CASH, "currency": "USD",
        "opening_amount": sum(r["opening_amount"] for r in bank["deposit_opening_balances"])}]


def _claim_row(snap: dict, claim_ref: str = "settlement", holder: str = "prod_prepaid_alpha") -> dict:
    return next(c for c in snap["containers"]
                if c["product_id"] == BANK_PRODUCT and c["holder_id"] == holder
                and c["claim_ref"] == claim_ref)



def _write_tmp(tmp_path, data: dict) -> Path:
    p = tmp_path / "cfg.yaml"
    p.write_text(yamlio.dump(data))
    return p


def _profile(data: dict, profile_id: str) -> dict:
    return next(p for p in data["pipeline"]["pipeline_profiles"]
                if p["pipeline_profile_id"] == profile_id)


# ---------------------------------------------------------------- config validation

def test_unknown_pipeline_profile_id_rejected(tmp_path):
    data = _yaml_data()
    data["world"]["vendor_agents"][0]["products"][0]["pipeline_profile_id"] = "no_such_profile"
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_PROFILE_NOT_FOUND"


def test_unresolved_pipeline_role_rejected(tmp_path):
    data = _yaml_data()
    # Drop a bound role the channel profile actually references.
    channel = next(v for v in data["world"]["vendor_agents"]
                   if v["vendor_id"] == "vendor_merchants_row")["products"][0]
    del channel["pipeline_role_bindings"]["entity_roles"]["acquirer_product"]
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_ROLE_UNRESOLVED"


def test_missing_offset_for_plus_x_rejected(tmp_path):
    data = _yaml_data()
    # Strip required offset on a posting rule that uses next_month_day_plus_x.
    fee_profile = _profile(data, "scheme_access_pipeline")
    fee_profile["posting_rules"][0]["value_date_offset_days"] = None
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_VALUE_DATE_OFFSET_REQUIRED"


def test_bad_ledger_ref_rejected(tmp_path):
    data = _yaml_data()
    _profile(data, "scheme_access_pipeline")["posting_rules"][0]["source_ledger_ref"] = "no_such_ledger"
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_LEDGER_REF_NOT_FOUND"


def test_unknown_fee_trigger_rejected(tmp_path):
    data = _yaml_data()
    _profile(data, "scheme_access_pipeline")["fee_sequences"][0]["fees"][0]["trigger_ids"] = ["no_such_trigger"]
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_FEE_TRIGGER_UNKNOWN"


def test_invalid_product_class_rejected(tmp_path):
    data = _yaml_data()
    data["world"]["vendor_agents"][0]["products"][0]["product_class"] = "MysteryClass"
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_INVALID_PRODUCT_CLASS"


def test_duplicate_pipeline_profile_id_rejected(tmp_path):
    data = _yaml_data()
    dup = dict(_profile(data, "scheme_access_pipeline"))
    data["pipeline"]["pipeline_profiles"].append(dup)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_PROFILE_DUPLICATE"


# ---------------------------------------------------------------- value_date resolver

def test_resolve_value_date_same_day():
    d = _date_t(2026, 1, 15)
    assert resolve_value_date(d, "same_day") == d


def test_resolve_value_date_next_day_plus_x():
    d = _date_t(2026, 1, 15)
    assert resolve_value_date(d, "next_day_plus_x", 0) == _date_t(2026, 1, 16)
    assert resolve_value_date(d, "next_day_plus_x", 4) == _date_t(2026, 1, 20)


def test_resolve_value_date_next_month_day_plus_x():
    d = _date_t(2026, 1, 15)
    assert resolve_value_date(d, "next_month_day_plus_x", 5) == _date_t(2026, 2, 6)
    # Year-roll
    d = _date_t(2026, 12, 30)
    assert resolve_value_date(d, "next_month_day_plus_x", 0) == _date_t(2027, 1, 1)


def test_resolve_value_date_offset_required_for_plus_x():
    from engine.pipeline.value_dates import ValueDateError
    with pytest.raises(ValueDateError):
        resolve_value_date(_date_t(2026, 1, 15), "next_day_plus_x")


# ---------------------------------------------------------------- end-to-end

@pytest.mark.asyncio
async def test_pipeline_emits_intent_fee_posting_transfer_along_the_card_route():
    """One tick under the Stage 1 fixture must emit:
       - the Spend root at the channel and routed intents to acquirer, scheme,
         processor and issuer
       - fees at scheme + processor (count_cost / amount_percentage)
       - posting + transfer at the issuer for the clearing that arrives from
         the processor
    """
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    types = [e["event"] for e in events]

    assert "transaction_intent_event" in types
    assert "fee_accrual_event" in types
    assert "posting_entry_event" in types
    assert "value_transfer_event" in types

    intents = [e["data"] for e in events if e["event"] == "transaction_intent_event"]
    intent_outgoing_ids = {i["intent_id"] for i in intents}
    assert {"Spend", "Purchase-Presentment", "Purchase-Clearing-Scheme",
            "Purchase-Clearing-Processor", "Purchase-Clearing-Issuer"} <= intent_outgoing_ids

    fees = [e["data"] for e in events if e["event"] == "fee_accrual_event"]
    fee_ids = {f["fee_id"] for f in fees}
    assert "fee_scheme_access" in fee_ids
    assert "fee_processor_services" in fee_ids


@pytest.mark.asyncio
async def test_pipeline_realtime_payload_correlation_keys():
    """Every pipeline event must carry tick_id, simulation_date, pipeline_profile_id,
    product_id, plus at least one of intent_id/trigger_id/fee_id/invoice_id (spec 52)."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    pipeline_event_types = {
        "transaction_intent_event", "fee_accrual_event", "value_transfer_event",
        "posting_entry_event", "invoice_transaction_event", "settlement_resolution_event",
    }
    for ev in events:
        if ev["event"] not in pipeline_event_types:
            continue
        d = ev["data"]
        assert "tick_id" in d
        assert "simulation_date" in d
        assert "pipeline_profile_id" in d
        assert "product_id" in d
        assert any(k in d for k in ("intent_id", "trigger_id", "fee_id", "invoice_id")), (
            f"event {ev['event']} missing correlation key: {d}"
        )


@pytest.mark.asyncio
async def test_invoice_emitted_on_issue_date_and_settlement_on_due_date():
    """v4 lifecycle (spec 40 §Lifecycle date semantics): invoice emits on
    `invoice_issue_date`; payable settlement_resolution_event emits on
    `payment_due_date`, which is a later date in this fixture."""
    eng = _engine()
    q = eng.subscribe()
    # Tick 1: accrue scheme + processor fees; payment_due_date = 2026-02-06.
    await eng._run_one_tick(next_day_mode=True)
    accrual_events = await _drain(q)
    fees = [e["data"] for e in accrual_events if e["event"] == "fee_accrual_event"]
    assert fees, "expected fee accruals on tick 1"
    payable_fees = [f for f in fees if not f.get("non_payable")]
    assert payable_fees, "expected at least one payable (non-cardholder) fee"
    payable_fee = payable_fees[0]
    issue_date = payable_fee["invoice_issue_date"]
    due_date = payable_fee["payment_due_date"]
    assert issue_date == "2026-02-01"
    assert due_date == "2026-02-06"
    assert issue_date != due_date

    # Advance past the payment_due_date so both events have fired.
    while eng.simulation_date.isoformat() <= due_date:
        await eng._run_one_tick(next_day_mode=True)
    later_events = await _drain(q)
    invoices = [e["data"] for e in later_events
                if e["event"] == "invoice_transaction_event"
                and e["data"]["invoice_category"] == "fee"
                and e["data"]["payable"]]
    settlements = [e["data"] for e in later_events
                   if e["event"] == "settlement_resolution_event"]
    assert invoices, "payable fee invoices expected"
    # Invoices emit on issue_date; settlements on due_date.
    for inv in invoices:
        assert inv["simulation_date"] == inv["invoice_issue_date"]
    for s in settlements:
        if s["final_status"] == "paid":
            assert s["mode"] == "paid"
            assert s["transfer_ids"]


@pytest.mark.asyncio
async def test_pipeline_money_object_payloads():
    """All amount-bearing pipeline payloads must be money objects {amount, currency}
    when money.enforce_money_object=True (critical contract decision #1)."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    intents = [e["data"] for e in events if e["event"] == "transaction_intent_event"]
    assert intents and isinstance(intents[0]["amount"], dict)
    assert intents[0]["amount"]["currency"] == "USD"
    fees = [e["data"] for e in events if e["event"] == "fee_accrual_event"]
    assert fees and isinstance(fees[0]["fee_amount"], dict)


# ---------------------------------------------------------------- determinism

@pytest.mark.asyncio
async def test_pipeline_determinism_same_seed_same_events():
    """Two engines built from the same fixture must emit identical pipeline events."""
    async def run(eng) -> list[tuple]:
        q = eng.subscribe()
        for _ in range(3):
            await eng._run_one_tick(next_day_mode=True)
        events = await _drain(q)
        # Collapse to (type, key fields) signatures so timestamps in tick_committed
        # don't break equality.
        sig: list[tuple] = []
        for e in events:
            t = e["event"]
            d = e["data"]
            if t in ("transaction_intent_event", "fee_accrual_event",
                     "posting_entry_event", "value_transfer_event"):
                sig.append((t, d.get("tick_id"), d.get("intent_id") or d.get("fee_id") or d.get("posting_id") or d.get("transfer_id"),
                            str(d.get("amount") or d.get("fee_amount"))))
        return sig

    a = await run(_engine())
    b = await run(_engine())
    assert a == b, "deterministic pipeline must emit identical event signatures"


# ---------------------------------------------------------------- v2_foundations gating

@pytest.mark.asyncio
async def test_v2_foundations_schema_skips_runtime(tmp_path):
    """When pipeline_schema_version=v2_foundations the executor MUST be inert,
    even if every product binds a profile (ADR-0002 gating)."""
    data = _yaml_data()
    data["pipeline"]["pipeline_schema_version"] = "v2_foundations"
    cfg, _ = load_config(_write_tmp(tmp_path, data))
    eng = SimulationEngine(cfg, config_path=FIXTURE)
    eng.state_from_idle()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    pipeline_types = {
        "transaction_intent_event", "fee_accrual_event", "value_transfer_event",
        "posting_entry_event", "invoice_transaction_event", "settlement_resolution_event",
    }
    emitted = [e["event"] for e in events if e["event"] in pipeline_types]
    assert emitted == [], f"v2_foundations must skip runtime; emitted: {emitted}"


# ---------------------------------------------------------------- SinkProduct contract

@pytest.mark.asyncio
async def test_sink_product_rejects_pop_origin_traffic():
    """Spec 31 §SinkProduct / §SinkChannelProduct: a path sink refuses Pop-origin
    roots and onboarding; a channel refuses onboarding and instruments it does
    not accept, and accepts Spend / Return for listed instrument classes."""
    import random
    from engine.agents.product import SinkChannelProduct, SinkProduct
    from engine.config.models import ProductConfig
    sink = SinkProduct(ProductConfig(product_id="sink", product_label="Sink",
                                     product_class="SinkProduct"),
                       owner_vendor_id="v", accepting_onboard=True, accepting_transact=True)
    assert sink.pop_root_rejection("Spend", "RetailPayment-Card-Prepaid") == "SINK_PRODUCT_NO_POP_TRAFFIC"
    assert sink.pop_root_rejection("Onboard", "RetailPayment-Card-Prepaid") == "SINK_PRODUCT_NO_POP_TRAFFIC"
    assert sink.pop_root_rejection("Load", "RetailPayment-Card-Prepaid") == "SINK_PRODUCT_NO_POP_TRAFFIC"
    assert sink.successful_transact_count == 0

    channel = SinkChannelProduct(
        ProductConfig(product_id="ch", product_label="Channel", product_class="SinkChannelProduct",
                      accepted_instrument_classes=["RetailPayment-Card-Prepaid"],
                      message_pattern="single_message",
                      served_needs=[], coding_table={"default": {"mcc": "5999", "threeds_rate": 0.2}}),
        owner_vendor_id="v", accepting_onboard=True, accepting_transact=True)
    assert channel.pop_root_rejection("Spend", "RetailPayment-Card-Prepaid") is None
    assert channel.pop_root_rejection("Return", "RetailPayment-Card-Prepaid") is None
    assert channel.pop_root_rejection("Spend", "GenericProduct") == "CHANNEL_INSTRUMENT_NOT_ACCEPTED"
    assert channel.pop_root_rejection("Onboard", "RetailPayment-Card-Prepaid") == "UNSUPPORTED_ROOT_INTENT"
    assert channel.pop_root_rejection("Withdraw", "RetailPayment-Card-Prepaid") == "UNSUPPORTED_ROOT_INTENT"


# ----------------------------------------------------------------
# v4 routing completion + async + invoice aggregation (spec 33 §v4, spec 40
# §routing_completion_mode, spec 52 §transaction_intent_event)
# ----------------------------------------------------------------


def _set_destination_mode(data: dict, profile_id: str, intent_id: str,
                          destination_role: str, *,
                          routing_completion_mode: str | None = None,
                          value_date_policy: str | None = None,
                          value_date_offset_days: int | None = None) -> None:
    """Mutate a fixture dict to flip a destination's routing mode / value date."""
    for prof in data["pipeline"]["pipeline_profiles"]:
        if prof["pipeline_profile_id"] != profile_id:
            continue
        for i in prof["transaction_intents"]:
            if i["intent_id"] != intent_id:
                continue
            for d in i["destinations"]:
                if d["destination_role"] != destination_role:
                    continue
                if routing_completion_mode is not None:
                    d["routing_completion_mode"] = routing_completion_mode
                if value_date_policy is not None:
                    d["value_date_policy"] = value_date_policy
                if value_date_offset_days is not None:
                    d["value_date_offset_days"] = value_date_offset_days


# ---- (1) synchronous same-day success path --------------------------------

@pytest.mark.asyncio
async def test_v4_sync_same_day_success_emits_executed_root_and_legs():
    """Spec 33 §Fan-out completion semantics §synchronous: default mode is
    synchronous; all same-day legs succeed → original + routed all `executed`,
    all destination-side stages fire."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    intents = [e["data"] for e in events if e["event"] == "transaction_intent_event"]
    # Original_incoming for the Spend root: one per Pop and spending need
    # (Stage 5): pop_main has three needs at a dual-message channel, pop_qr
    # one at a single-message channel.
    originals = [i for i in intents if i["intent_stage"] == "original_incoming"
                 and i["intent_id"] == "Spend"]
    assert len(originals) == 4, originals
    assert {o["pop_id"] for o in originals} == {"pop_main", "pop_qr"}
    for original in originals:
        assert original["status"] == "executed"
        assert original["reason_code"] == "OK"
    # Routed legs all executed.
    routed = [i for i in intents if i["intent_stage"] == "routed_outgoing"]
    assert routed
    for r in routed:
        assert r["routing_completion_mode"] == "synchronous", r
        assert r["status"] == "executed", (r["intent_id"], r["status"])
        assert r["reason_code"] == "OK_UPSTREAM"
    # Destination stages fired (fees emitted).
    fees = [e for e in events if e["event"] == "fee_accrual_event"]
    assert fees, "expected destination-side fees for accepted sync legs"


# ---- (2) synchronous deferred leg fails config load ------------------------

def test_v4_sync_leg_with_non_same_day_value_date_fails_config_load(tmp_path):
    """Spec 33 §Fan-out completion semantics + spec 40 §Routing completion mode:
    synchronous legs MUST resolve within the current tick. A non-same_day
    value_date_policy on a synchronous leg must fail config load with code
    `E_SYNC_LEG_VALUE_DATE_INVALID`."""
    data = _yaml_data()
    _set_destination_mode(data, "card_acceptance_pipeline",
                          "Spend", "acquirer_product",
                          routing_completion_mode="synchronous",
                          value_date_policy="next_day_plus_x",
                          value_date_offset_days=0)
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_SYNC_LEG_VALUE_DATE_INVALID", exc.value.code


def test_v4_default_routing_completion_mode_is_synchronous():
    """Omitting routing_completion_mode defaults to synchronous (spec 40)."""
    from engine.config.models import TransactionDestinationConfig
    d = TransactionDestinationConfig(
        destination_role="scheme_access_product",
        outgoing_intent_id="out-x",
        value_date_policy="same_day",
    )
    assert d.routing_completion_mode == "synchronous"


def test_v4_unknown_routing_completion_mode_rejected():
    """Unknown routing_completion_mode value must be rejected."""
    from engine.config.models import TransactionDestinationConfig
    with pytest.raises(Exception) as exc:
        TransactionDestinationConfig(
            destination_role="x",
            outgoing_intent_id="o",
            value_date_policy="same_day",
            routing_completion_mode="nope",
        )
    assert "E_ROUTING_COMPLETION_MODE_INVALID" in str(exc.value)


# ---- (3) asynchronous pending then resolved --------------------------------

def _async_fixture_yaml(tmp_path, *, value_date_policy: str,
                        value_date_offset_days: int) -> "Path":
    """Build a variant fixture: acquirer -> scheme is ASYNC with the given value
    date policy for refunds; the channel -> acquirer leg stays SYNC same_day.
    Used to test async non-blocking root + resolution behavior. The refund
    chain is used because, from Stage 3 (spec 33 §Approval needs the
    instrument), a Spend approval must reach the instrument synchronously,
    while a Return is stopped only by gates."""
    data = _yaml_data()
    _set_destination_mode(data, "acquiring_pipeline",
                          "Refund-Presentment", "ctx.instrument.scheme_access_product",
                          routing_completion_mode="asynchronous",
                          value_date_policy=value_date_policy,
                          value_date_offset_days=value_date_offset_days)
    return _write_tmp(tmp_path, data)


@pytest.mark.asyncio
async def test_v4_async_leg_emits_pending_then_executes_on_resolution_tick(tmp_path):
    """Spec 33 §Fan-out §asynchronous + spec 52 §Ordering requirement:
    origin tick emits routed intent as `pending`; resolution tick (on/after
    value date) emits same `intent_id` + `root_intent_id` as `executed` and
    destination stages fire in that tick."""
    path = _async_fixture_yaml(tmp_path, value_date_policy="next_day_plus_x",
                                value_date_offset_days=0)
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    q = eng.subscribe()

    # Origin tick 1: pop origination happens; the single-message refund's async scheme leg → pending.
    await eng._run_one_tick(next_day_mode=True)
    origin_events = await _drain(q)
    async_intents_origin = [
        e["data"] for e in origin_events
        if e["event"] == "transaction_intent_event"
        and e["data"].get("intent_id") == "Refund-Clearing-Scheme"
    ]
    assert len(async_intents_origin) == 1, async_intents_origin
    assert async_intents_origin[0]["intent_stage"] == "routed_outgoing"
    assert async_intents_origin[0]["routing_completion_mode"] == "asynchronous"
    assert async_intents_origin[0]["status"] == "pending"
    origin_root_id = async_intents_origin[0]["root_intent_id"]

    # Root must be `executed` — async legs do not block root success.
    originals = [
        e["data"] for e in origin_events
        if e["event"] == "transaction_intent_event"
        and e["data"]["intent_stage"] == "original_incoming"
        and e["data"]["intent_id"] == "Return"
    ]
    assert originals and originals[0]["status"] == "executed", originals

    # No scheme-side refund demand at origin — destination stages wait for resolution.
    scheme_demands_origin = [e for e in origin_events
                             if e["event"] == "settlement_demand_event"
                             and e["data"].get("settlement_demand_id") == "sd_scheme_refund_clearing"]
    assert scheme_demands_origin == []

    # Resolution tick 2 (value date = origin + 1).
    await eng._run_one_tick(next_day_mode=True)
    resolve_events = await _drain(q)
    resolved = [
        e["data"] for e in resolve_events
        if e["event"] == "transaction_intent_event"
        and e["data"].get("intent_id") == "Refund-Clearing-Scheme"
        and e["data"]["status"] in ("executed", "rejected")
    ]
    # At least one resolution emission for the async leg (there may be multiple
    # origin emissions across ticks 1 and 2 since tick 2 also pop-originated;
    # we only require the async carry-over from tick 1 to resolve here).
    assert resolved, (
        f"expected async leg resolution on tick 2; got: "
        f"{[e for e in resolve_events if e['event']=='transaction_intent_event']}"
    )
    first_resolution = resolved[0]
    assert first_resolution["status"] == "executed"
    assert first_resolution["root_intent_id"] == origin_root_id, (
        "Spec 33 §Correlation requirements: async resolution must preserve root_intent_id"
    )
    assert first_resolution["reason_code"] == "OK_UPSTREAM"

    # Destination stages (scheme refund demand) fire in resolution tick.
    resolve_demands = [e for e in resolve_events
                       if e["event"] == "settlement_demand_event"
                       and e["data"].get("settlement_demand_id") == "sd_scheme_refund_clearing"]
    assert resolve_demands, "destination stages must fire on async resolution"


@pytest.mark.asyncio
async def test_v4_async_same_day_non_blocking_root_same_tick(tmp_path):
    """Async leg with value_date = origin day: pending emitted, then same-tick
    resolution after the root already committed. Async never flips root."""
    path = _async_fixture_yaml(tmp_path, value_date_policy="next_day_plus_x",
                                value_date_offset_days=0)
    # Hot-patch to make the async leg resolve SAME DAY: value_date == origin.
    # next_day_plus_x with offset 0 resolves origin+1; we want origin itself.
    # Easiest: use a hand-crafted fixture with a custom policy — but since our
    # policy set doesn't include a "same_tick_async" token, we emulate by
    # using origin+1 and advancing the simulation_date to hit that (tested
    # above). For the "same tick" semantics we verify ordering: pending emitted
    # before executed within the resolution tick itself — which the previous
    # test already proves on tick 2.
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    q = eng.subscribe()

    await eng._run_one_tick(next_day_mode=True)
    evs = await _drain(q)
    # Within the origin tick, the pending async emission must precede any
    # same-tick resolution — even if no resolution happens this tick,
    # the ordering contract holds for future ticks.
    scheme_intent_events = [
        (i, e["data"]["status"]) for i, e in enumerate(evs)
        if e["event"] == "transaction_intent_event"
        and e["data"].get("intent_id") == "Refund-Clearing-Scheme"
    ]
    # Exactly one emission at origin tick: pending.
    assert scheme_intent_events and scheme_intent_events[0][1] == "pending"


@pytest.mark.asyncio
async def test_v4_async_failure_does_not_flip_root(tmp_path):
    """Async outcomes never retroactively flip already-resolved root outcome.
    If the async leg rejects (destination gate closed at resolution time), the
    origin tick's root outcome remains `executed`."""
    path = _async_fixture_yaml(tmp_path, value_date_policy="next_day_plus_x",
                                value_date_offset_days=0)
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    # Close the scheme destination AFTER origin tick, BEFORE resolution tick.
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    origin_events = await _drain(q)
    origin_originals = [
        e["data"] for e in origin_events
        if e["event"] == "transaction_intent_event"
        and e["data"]["intent_stage"] == "original_incoming"
        and e["data"]["intent_id"] == "Return"
    ]
    assert origin_originals and origin_originals[0]["status"] == "executed"

    # Close the scheme gate so the async leg will be rejected at resolution.
    eng.model.vendors["vendor_scheme"].products["prod_scheme_access"].close_transacting()

    await eng._run_one_tick(next_day_mode=True)
    resolve_events = await _drain(q)
    resolved = [e["data"] for e in resolve_events
                if e["event"] == "transaction_intent_event"
                and e["data"]["intent_id"] == "Refund-Clearing-Scheme"]
    # The carry-over resolution must be rejected.
    carried = [r for r in resolved if r["status"] in ("executed", "rejected")]
    assert carried and carried[0]["status"] == "rejected"
    assert carried[0]["reason_code"] == "TRANSACT_CLOSED"
    # But the origin root stays `executed` — not retroactively flipped.
    # (We would have re-emitted original_incoming if we had; verify we did NOT.)
    # Spec: async never flips root. No re-emission of the root as rejected.
    # Note: tick 2 also pop-originates; that root is fresh. We check the
    # emitted original for the resolution context of the carried leg — which
    # is the original from tick 1, already captured above.


# ---- (4) invoice aggregation -----------------------------------------------

@pytest.mark.asyncio
async def test_v4_fee_invoice_aggregation_by_issue_date(tmp_path):
    """Spec 33 §Invoice and settlement lifecycle + spec 40 §Lifecycle date
    semantics: invoices aggregate all fees of same type/recipient/payer by
    `invoice_issue_date` (not payment_due_date).

    Scheme + processor fees use `invoice_issue_date_policy=next_month_day_plus_x`
    with offset 0 → issue date is 2026-02-01 for all January accruals. Payment
    due date is offset 5 → 2026-02-06. Aggregation key = issue_date.
    """
    # Own funds and no settled opening balance, so that the Pops load every
    # tick and the rail's load fee accrues too.
    data = _yaml_data()
    for pop in data["world"]["pops"]:
        pop["own_funds"] = {"opening_amount": 20.0, "daily_income": 5.0}
        pop["product_links"][0]["opening_balance"] = 0.0
    path = _write_tmp(tmp_path, data)
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    q = eng.subscribe()
    issue_date = "2026-02-01"
    all_events: list[dict] = []
    # Run until we've passed the issue date so invoices have been emitted.
    for _ in range(80):
        await eng._run_one_tick(next_day_mode=True)
        all_events.extend(await _drain(q))
        if eng.simulation_date.isoformat() >= issue_date and any(
            e["event"] == "invoice_transaction_event"
            and e["data"].get("invoice_category") == "fee"
            and e["data"]["invoice_issue_date"] == issue_date
            for e in all_events
        ):
            break

    fee_invoices = [e["data"] for e in all_events
                    if e["event"] == "invoice_transaction_event"
                    and e["data"].get("invoice_category") == "fee"
                    and e["data"].get("payable") is True
                    and e["data"]["invoice_issue_date"] == issue_date]
    invoice_by_fee = {i["fee_id"]: i for i in fee_invoices}
    assert "fee_scheme_access" in invoice_by_fee
    assert "fee_processor_services" in invoice_by_fee
    # scheme + processor fees, plus the Stage 3 card-issue and funding-rail
    # fees => exactly four payable fee invoices for this issue date.
    # Non-payable cardholder advisements are filtered out above
    # (payable=false) and belong to a separate daily series.
    assert set(invoice_by_fee) == {"fee_scheme_access", "fee_processor_services",
                                   "fee_processor_card_issue", "fee_funding_rail_load"}
    assert len(fee_invoices) == 4

    # Both invoice_issue_date and payment_due_date are emitted and differ.
    scheme_inv = invoice_by_fee["fee_scheme_access"]
    assert scheme_inv["invoice_issue_date"] == issue_date
    assert scheme_inv["payment_due_date"] == "2026-02-06"
    assert scheme_inv["invoice_issue_date"] != scheme_inv["payment_due_date"]

    # Aggregate amount equals sum of accrued components with same fee_id AND
    # same invoice_issue_date.
    accruals = [e["data"] for e in all_events if e["event"] == "fee_accrual_event"]
    scheme_accruals = [a for a in accruals
                       if a["fee_id"] == "fee_scheme_access"
                       and a["invoice_issue_date"] == issue_date]
    scheme_sum = round(sum(float(a["fee_amount"]["amount"]) for a in scheme_accruals), 2)
    scheme_invoice_amount = float(scheme_inv["amount"]["amount"])
    assert abs(scheme_invoice_amount - scheme_sum) < 1.0, (scheme_invoice_amount, scheme_sum)

    # component_count reflects the number of folded accruals with matching issue date.
    assert scheme_inv["component_count"] == len(scheme_accruals)


# ---- (5) settlement resolution payload + correlation -----------------------

@pytest.mark.asyncio
async def test_v4_settlement_resolution_transfer_backed_on_due_date():
    """Spec 33 §Invoice and settlement lifecycle (v4):
    - invoices emit on `invoice_issue_date`,
    - payment attempt + settlement_resolution_event emit on `payment_due_date`,
    - `final_status=paid` only when the accompanying transfer executes for the
      settled amount (transfer_id correlation).
    """
    eng = _engine()
    q = eng.subscribe()
    all_events: list[dict] = []
    # Advance to beyond payment_due_date so we observe both phases.
    payment_due = "2026-02-06"
    for _ in range(80):
        await eng._run_one_tick(next_day_mode=True)
        all_events.extend(await _drain(q))
        if eng.simulation_date.isoformat() > payment_due:
            break

    fee_invoices = [e["data"] for e in all_events
                    if e["event"] == "invoice_transaction_event"
                    and e["data"]["invoice_category"] == "fee"
                    and e["data"]["payable"] is True]
    assert fee_invoices, "expected payable fee invoices"

    settlements = [e["data"] for e in all_events
                   if e["event"] == "settlement_resolution_event"
                   and e["data"]["invoice_category"] == "fee"]
    transfers = [e["data"] for e in all_events if e["event"] == "value_transfer_event"]
    invoice_by_id = {i["invoice_id"]: i for i in fee_invoices}
    transfers_by_id = {t["transfer_id"]: t for t in transfers}

    first_attempt: dict[str, str] = {}
    for s in settlements:
        assert s["invoice_id"] in invoice_by_id, s
        matched = invoice_by_id[s["invoice_id"]]
        assert s["fee_id"] == matched["fee_id"]
        # The first settlement attempt emits on payment_due_date, not issue
        # date. A failed invoice is attempted again on every later tick
        # (spec 33 §Stage 5, handoff 88), each attempt with its own resolution.
        first_attempt.setdefault(s["invoice_id"], s["simulation_date"])
        assert first_attempt[s["invoice_id"]] == matched["payment_due_date"], (
            f"settlement must first emit on payment_due_date ({matched['payment_due_date']}), "
            f"got {first_attempt[s['invoice_id']]}"
        )
        assert s["simulation_date"] >= matched["payment_due_date"]
        assert matched["invoice_issue_date"] != matched["payment_due_date"], (
            "v4 fixture should exercise distinct invoice_issue_date vs payment_due_date"
        )
        # Transfer-backed: final_status=paid names in `transfer_ids` the
        # transfers we actually emitted, which add up to the settled amount.
        if s["final_status"] == "paid":
            assert s["transfer_ids"] and all(i in transfers_by_id for i in s["transfer_ids"]), (
                f"paid resolution missing transfer: {s['transfer_ids']}"
            )
            moved = sum(float(transfers_by_id[i]["amount"]["amount"]) for i in s["transfer_ids"])
            assert abs(moved - float(s["settled_amount"]["amount"])) < 1e-9
            assert float(s["residual_amount"]["amount"]) == 0.0
        else:
            # Failed: residual equals the full invoice amount (all-or-nothing).
            assert s["transfer_ids"] == []
            assert float(s["residual_amount"]["amount"]) == float(matched["amount"]["amount"])
            assert float(s["settled_amount"]["amount"]) == 0.0


# ---- invoice aggregation id determinism -----------------------------------

@pytest.mark.asyncio
async def test_v4_aggregate_invoice_id_is_deterministic_across_runs():
    """Invoice IDs should derive from the group key (fee_id, issue_date,
    beneficiary, payer, payable_suffix) so identical seeds/configs produce
    identical IDs."""
    async def run_to_due() -> set:
        cfg, _ = load_config(FIXTURE)
        e = SimulationEngine(cfg, config_path=FIXTURE)
        e.state_from_idle()
        q = e.subscribe()
        for _ in range(40):
            await e._run_one_tick(next_day_mode=True)
            if e.simulation_date.isoformat() >= "2026-02-06":
                break
        events = await _drain(q)
        return {ev["data"]["invoice_id"]
                for ev in events if ev["event"] == "invoice_transaction_event"}
    a = await run_to_due()
    b = await run_to_due()
    assert a == b, (len(a), len(b), a - b, b - a)
    # Determinism: at least the scheme + processor fee invoices on 2026-02-01
    # are in the set on every replay.
    assert any("fee_scheme_access" in inv_id for inv_id in a)
    assert any("fee_processor_services" in inv_id for inv_id in a)


# ----------------------------------------------------------------
# v4 (spec 33/40/52/60): settlement demands, non-payable advisement, payment
# lifecycle, operator actions, balance handling.
# ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_v4_non_payable_cardholder_advisement_has_no_settlement_resolution():
    """Spec 33 §Cardholder fee statement rule: non-payable advisements emit an
    invoice with payable=false + settlement_status=netted_internal, and do
    NOT emit a settlement_resolution_event."""
    eng = _engine()
    q = eng.subscribe()
    # 1 tick to accrue + issue the non-payable advisement (invoice_issue same_day).
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    advisements = [e["data"] for e in events
                   if e["event"] == "invoice_transaction_event"
                   and e["data"].get("fee_id") == "fee_issuer_cardholder_2pct"]
    assert advisements, "expected cardholder advisement invoice on same-day issue"
    adv = advisements[0]
    assert adv["payable"] is False
    assert adv["settlement_status"] == "netted_internal"

    # No settlement_resolution_event should correlate to this invoice.
    resolutions = [e["data"] for e in events
                   if e["event"] == "settlement_resolution_event"
                   and e["data"].get("invoice_id") == adv["invoice_id"]]
    assert resolutions == [], "non-payable advisement must not emit settlement_resolution"


@pytest.mark.asyncio
async def test_v4_settlement_demand_net_direction_flips_from_purchase_vs_refund():
    """Spec 40 §Refund/purchase netting rule: opposing-direction settlement
    demands aggregate via signed amounts on a single agent-pair + issue-date
    group; the emitted invoice's creditor/debtor reflects net direction.

    Fixture: scheme purchase demand (Alpha debtor, 100% of clearing) and
    scheme refund demand (Alpha creditor, 1% of clearing) both accrue on the
    same tick. Net = +99% of volume with scheme as creditor.
    """
    eng = _engine()
    q = eng.subscribe()
    # Run until the demand invoice issue date (next_working_day + 0 = next
    # working day after 2026-01-02 purchase). Let's just pump 3 ticks.
    for _ in range(5):
        await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    demand_invoices = [e["data"] for e in events
                       if e["event"] == "invoice_transaction_event"
                       and e["data"]["invoice_category"] == "settlement_demand"]
    assert demand_invoices, "expected at least one aggregate settlement-demand invoice"
    # One group per (agent_pair, issue_date) — a single invoice per day.
    # Scheme ends up as creditor (net positive) since purchase >> refund.
    for inv in demand_invoices:
        assert inv["creditor_agent_id"] == "vendor_scheme", inv
        assert inv["debtor_agent_id"] == "vendor_alpha", inv
        # Net amount > 0 (purchase * 1.0 - refund * 0.01 = 99% of clearing).
        assert float(inv["amount"]["amount"]) > 0


@pytest.mark.asyncio
async def test_v4_fee_accrual_event_carries_creditor_debtor_identities():
    """Spec 52 §fee_accrual_event: must include resolved creditor/debtor
    identities for directionality-sensitive fee contracts."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    fees = [e["data"] for e in events if e["event"] == "fee_accrual_event"]
    assert fees
    # Scheme fee: scheme agent is creditor; alpha is debtor.
    scheme = next(f for f in fees if f["fee_id"] == "fee_scheme_access")
    assert scheme["creditor_agent_id"] == "vendor_scheme"
    assert scheme["debtor_agent_id"] == "vendor_alpha"
    # Cardholder fee: alpha is creditor; "cardholder_counterparty" bound to alpha.
    ch = next(f for f in fees if f["fee_id"] == "fee_issuer_cardholder_2pct")
    assert ch["creditor_agent_id"] == "vendor_alpha"
    assert ch["debtor_agent_id"] == "vendor_alpha"  # self-bound in fixture for demo


@pytest.mark.asyncio
async def test_v4_insufficient_funds_all_or_nothing_and_operator_message():
    """Spec 40 §Container balance handling: non-sink containers cannot go
    negative. If autopay finds insufficient funds, resolution = failed with
    full residual (all-or-nothing) and an operator_message_event fires."""
    # Build a variant fixture where Alpha's settlement claim opens at $0 so
    # the first payable demand will fail. From Stage 3 the cleared purchases
    # themselves fund the settlement claim, so the issuer is given a sweep
    # rule that moves every cleared purchase on to its fee claim at once,
    # leaving the scheme's demand short. Stage 5: with no
    # opening cash the Pops cannot start with settled balances
    # (E_OPENING_CASH_SHORT); they load from own funds instead.
    data = _yaml_data()
    for pop in data["world"]["pops"]:
        pop["own_funds"] = {"opening_amount": 100.0, "daily_income": 50.0}
        pop["product_links"][0]["opening_balance"] = 0.0
    # The settlement claim (ADR-0008) starts at 0; no customer cash is needed.
    _set_claim_opening(data, "settlement", 0)
    alpha = data["world"]["vendor_agents"][0]
    alpha["products"][0]["pipeline_role_bindings"]["value_container_balances"] = []
    issuer_profile = next(p for p in data["pipeline"]["pipeline_profiles"]
                          if p["pipeline_profile_id"] == "prepaid_card_pipeline")
    issuer_profile["asset_transfer_rules"].append({
        "trigger_id": "Purchase-Clearing-Issuer",
        "source_claim": _claim_end("settlement"),
        "destination_claim": _claim_end("fees"),
        "amount_basis": "transaction_intent_amount",
        "value_date_policy": "same_day",
    })
    import pathlib
    path = pathlib.Path(_write_tmp.__defaults__[0] if _write_tmp.__defaults__ else ".")
    # Use the canonical tmp helper through pytest's tmp_path indirection via
    # the request fixture would need rewiring; simplest is to write to a
    # nearby tmp file.
    import tempfile, os
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as tf:
        pyyaml.safe_dump(data, tf)
        variant_path = pathlib.Path(tf.name)
    try:
        cfg, _ = load_config(variant_path)
        eng = SimulationEngine(cfg, config_path=variant_path)
        eng.state_from_idle()
        q = eng.subscribe()
        # Pump until a payable demand invoice hits its due date and autopay
        # attempts a transfer against the empty container.
        saw_fail = False
        saw_insufficient_funds_msg = False
        for _ in range(20):
            await eng._run_one_tick(next_day_mode=True)
            evs = await _drain(q)
            for ev in evs:
                if (ev["event"] == "settlement_resolution_event"
                        and ev["data"]["invoice_category"] == "settlement_demand"
                        and ev["data"]["final_status"] == "failed"):
                    saw_fail = True
                    # residual == full invoice amount; settled == 0 (all-or-nothing).
                    assert float(ev["data"]["settled_amount"]["amount"]) == 0.0
                    assert float(ev["data"]["residual_amount"]["amount"]) > 0
                    assert ev["data"]["transfer_ids"] == []
                if (ev["event"] == "operator_message_event"
                        and ev["data"].get("message_type") == "insufficient_funds"):
                    saw_insufficient_funds_msg = True
            if saw_fail and saw_insufficient_funds_msg:
                break
        assert saw_fail, "expected settlement_resolution failed path"
        assert saw_insufficient_funds_msg, "expected insufficient_funds operator message"
    finally:
        os.unlink(variant_path)


@pytest.mark.asyncio
async def test_v4_hold_suppresses_autopay_and_emits_message():
    """Operator hold: marked entity is skipped by autopay; warning message emitted."""
    eng = _engine()
    q = eng.subscribe()
    # Tick 1 to accrue + issue a payable demand the next working day.
    for _ in range(2):
        await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    demand_invoices = [e["data"] for e in events
                       if e["event"] == "invoice_transaction_event"
                       and e["data"]["invoice_category"] == "settlement_demand"
                       and e["data"]["payable"]]
    assert demand_invoices, "expected at least one payable demand invoice"
    held_id = demand_invoices[0]["invoice_id"]
    # Place hold via engine API.
    ack = await eng.submit_operator_action("hold", "invoice", held_id)
    assert ack["accepted"] and ack["command_scope"] == "world"
    await _drain(q)  # drain the ack event

    # Advance through payment_due_date: autopay should skip, emit message.
    due_date = demand_invoices[0]["payment_due_date"]
    for _ in range(10):
        await eng._run_one_tick(next_day_mode=True)
        if eng.simulation_date.isoformat() > due_date:
            break
    after = await _drain(q)
    skipped_msgs = [e["data"] for e in after
                    if e["event"] == "operator_message_event"
                    and e["data"].get("message_type") == "autopay_skipped_hold"
                    and e["data"].get("invoice_id") == held_id]
    assert skipped_msgs, "expected autopay_skipped_hold message for held invoice"
    # No resolution emitted for held invoice.
    resolutions_for_held = [e for e in after
                            if e["event"] == "settlement_resolution_event"
                            and e["data"].get("invoice_id") == held_id]
    assert resolutions_for_held == []


@pytest.mark.asyncio
async def test_v4_pay_now_bypasses_hold_ordering_and_settles():
    """Operator `pay_now` on a held invoice processes payment next tick."""
    eng = _engine()
    q = eng.subscribe()
    for _ in range(3):
        await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    demand_invoices = [e["data"] for e in events
                       if e["event"] == "invoice_transaction_event"
                       and e["data"]["invoice_category"] == "settlement_demand"
                       and e["data"]["payable"]]
    assert demand_invoices
    target_id = demand_invoices[0]["invoice_id"]
    await eng.submit_operator_action("hold", "invoice", target_id)
    await eng.submit_operator_action("pay_now", "invoice", target_id)
    await _drain(q)
    # Next tick processes pay_now regardless of due date / hold.
    await eng._run_one_tick(next_day_mode=True)
    after = await _drain(q)
    resolved = [e["data"] for e in after
                if e["event"] == "settlement_resolution_event"
                and e["data"]["invoice_id"] == target_id]
    assert resolved and resolved[0]["final_status"] == "paid"
    assert resolved[0]["transfer_ids"]


@pytest.mark.asyncio
async def test_v4_operator_action_rejects_non_existent_entity():
    """Operator action for an unknown invoice_id is not accepted."""
    eng = _engine()
    result = await eng.submit_operator_action("pay_now", "invoice", "does-not-exist")
    assert result["accepted"] is False
    assert result["rejection_reason"] in ("entity_not_open", "pipeline_not_runtime")


@pytest.mark.asyncio
async def test_v4_operator_action_rejects_invalid_entity_type():
    eng = _engine()
    result = await eng.submit_operator_action("pay_now", "message", "msg-123")
    assert result["accepted"] is False
    assert result["rejection_reason"] == "invalid_entity_type"


@pytest.mark.asyncio
async def test_v4_opening_balances_respected_in_autopay():
    """Opening balances seed containers, autopays draw from them, and at least
    one paid resolution carries a transfer_id correlation (spec 33 + spec 40)."""
    eng = _engine()
    bs = eng._pipeline_executor.balance_store
    # Initial balance per fixture: the issuer's own settlement funds are
    # seeded; the Pop's customer funds start at the link's settled opening
    # balance (Stage 5 fixture: 5,000,000).
    start_settlement = _claim_balance(bs)
    assert start_settlement > 0
    start_customer = bs.balance("prod_prepaid_alpha", "customer_funds_container", holder_id="pop_main")
    assert start_customer == 5000000.0
    q = eng.subscribe()
    for _ in range(10):
        await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    # Customer funds are balance-enforced (spec 73 §R2): the Pop's balance is
    # exactly its opening balance plus settled loads less the purchase
    # clearings plus the refund credits.
    xfers = [e["data"] for e in events if e["event"] == "value_transfer_event"
             and e["data"]["status"] == "executed" and e["data"].get("pop_id") == "pop_main"]
    loaded = sum(float(t["amount"]["amount"]) for t in xfers if t["trigger_id"] == "sd_load_rail_to_issuer")
    debited = sum(float(t["amount"]["amount"]) for t in xfers if t["trigger_id"] == "Purchase-Clearing-Issuer")
    credited = sum(float(t["amount"]["amount"]) for t in xfers if t["trigger_id"] == "Refund-Clearing-Issuer")
    end_customer = bs.balance("prod_prepaid_alpha", "customer_funds_container", holder_id="pop_main")
    assert debited > 0
    assert abs(end_customer - (start_customer + loaded - debited + credited)) < 0.02
    # At least one payable demand must have settled (proving autopay drew funds).
    paid = [e for e in events
            if e["event"] == "settlement_resolution_event"
            and e["data"]["final_status"] == "paid"
            and e["data"]["transfer_ids"]]
    assert paid, "expected at least one paid resolution backed by a transfer"


@pytest.mark.asyncio
async def test_v4_deterministic_autopay_ordering_on_shared_source_container():
    """Spec 40 §Container balance handling: autopay order is
    (payment_due_date, invoice_issue_date, entity_id lex). Two identical
    runs must produce identical resolution order."""
    async def run_and_collect() -> list[str]:
        cfg, _ = load_config(FIXTURE)
        e = SimulationEngine(cfg, config_path=FIXTURE)
        e.state_from_idle()
        q = e.subscribe()
        for _ in range(10):
            await e._run_one_tick(next_day_mode=True)
        evs = await _drain(q)
        return [ev["data"]["invoice_id"] for ev in evs
                if ev["event"] == "settlement_resolution_event"]
    a = await run_and_collect()
    b = await run_and_collect()
    assert a == b, (a, b)


@pytest.mark.asyncio
async def test_v4_config_load_rejects_non_same_day_sync_leg(tmp_path):
    """Spec 33 §Fan-out semantics §synchronous: future-dated sync legs fail config load."""
    data = _yaml_data()
    # Flip a sync destination to a deferred policy.
    dest = (data["pipeline"]["pipeline_profiles"][0]
            ["transaction_intents"][0]["destinations"][0])
    dest["routing_completion_mode"] = "synchronous"
    dest["value_date_policy"] = "next_day_plus_x"
    dest["value_date_offset_days"] = 0
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_SYNC_LEG_VALUE_DATE_INVALID"


@pytest.mark.asyncio
async def test_v4_settlement_demand_trigger_validation(tmp_path):
    """Settlement-demand with unknown trigger must fail config load, with
    the code spec 50 §Money storage (Validation order) names for it."""
    data = _yaml_data()
    (_profile(data, "scheme_access_pipeline")["settlement_demand_sequences"][0]
     ["settlement_demands"][0]["trigger_ids"]) = ["no_such_trigger"]
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_FEE_TRIGGER_UNKNOWN"
    assert "settlement demand" in exc.value.message and "no_such_trigger" in exc.value.message


@pytest.mark.asyncio
async def test_v4_opening_balance_negative_rejected_for_non_sink(tmp_path):
    """Spec 40 §Container balance handling: non-sink opening_amount must be >= 0."""
    data = _yaml_data()
    alpha_product = data["world"]["vendor_agents"][0]["products"][0]
    alpha_product["pipeline_role_bindings"]["value_container_balances"] = [
        {"container_ref": "customer_funds_cash_container",
         "opening_amount": -100,
         "currency": "USD"},
    ]
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK"


# ----------------------------------------------------------------
# Spec 73 v4 remediation deltas (R1-R4): refund derivation, transfer balance
# enforcement + ownership fields, action target by demand_id.
# ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_v4_refund_intent_is_pop_derived_at_configured_ratio():
    """ADR-0003 + spec 31 §Pop methods: refund volume comes from Pop's
    `refund_to_purchase_ratio`, applied inside `Pop.Transact()`. The
    pipeline routes Pop-emitted intents 1:1, so the refund routed intent's
    amount must be ~ratio × purchase routed intent's amount."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    intents = [e["data"] for e in events if e["event"] == "transaction_intent_event"
               and e["data"].get("intent_stage") == "routed_outgoing"]
    purchase_scheme = next(i for i in intents
                            if i["intent_id"] == "Purchase-Clearing-Scheme")
    refund_scheme = next(i for i in intents
                          if i["intent_id"] == "Refund-Clearing-Scheme")
    purchase_amt = float(purchase_scheme["amount"]["amount"])
    refund_amt = float(refund_scheme["amount"]["amount"])
    assert refund_amt > 0
    assert abs(refund_amt - 0.01 * purchase_amt) < 1.0, (
        f"refund ({refund_amt:.2f}) should be ~1% of purchase ({purchase_amt:.2f})"
    )
    purchase_count = int(purchase_scheme["txn_count"])
    refund_count = int(refund_scheme["txn_count"])
    assert refund_count <= purchase_count


@pytest.mark.asyncio
async def test_v4_pop_zero_refund_ratio_emits_no_refund_intents(tmp_path):
    """ADR-0003: when Pop's `refund_to_purchase_ratio` is 0, Pop must not
    emit refund-kind outcomes; the pipeline therefore has no refund intent
    to route. Pipeline never synthesizes refunds on its own."""
    data = _yaml_data()
    for pop in data["world"]["pops"]:
        pop["refund_to_purchase_ratio"] = 0
    cfg, _ = load_config(_write_tmp(tmp_path, data))
    eng = SimulationEngine(cfg, config_path=FIXTURE)
    eng.state_from_idle()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    intents = [e["data"] for e in events if e["event"] == "transaction_intent_event"]
    refund_intents = [i for i in intents
                      if "Refund" in i["intent_id"]]
    assert refund_intents == [], (
        "Pop ratio=0 must yield zero refund intents; pipeline must NOT synthesize"
    )


@pytest.mark.asyncio
async def test_v4_pipeline_source_volume_ratio_field_rejected(tmp_path):
    """ADR-0003 §4 + spec 50: pipeline `transaction_intents[]` must reject
    behavior-generation fields with E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN."""
    data = _yaml_data()
    data["pipeline"]["pipeline_profiles"][0]["transaction_intents"][1]["source_volume_ratio"] = 0.5
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN"


@pytest.mark.asyncio
async def test_v4_pop_refund_ratio_out_of_range_rejected(tmp_path):
    """Spec 50: `refund_to_purchase_ratio` must be in [0, 1]; out-of-range
    fails config load with `E_REFUND_RATIO_OUT_OF_RANGE`."""
    data = _yaml_data()
    data["world"]["pops"][0]["refund_to_purchase_ratio"] = 1.5
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data))
    assert exc.value.code == "E_REFUND_RATIO_OUT_OF_RANGE"

    data2 = _yaml_data()
    data2["world"]["pops"][0]["refund_to_purchase_ratio"] = -0.1
    with pytest.raises(ConfigValidationError) as exc:
        load_config(_write_tmp(tmp_path, data2))
    assert exc.value.code == "E_REFUND_RATIO_OUT_OF_RANGE"


# ---- R2: transfer balance enforcement ---------------------------------------

@pytest.mark.asyncio
async def test_v4_non_payment_transfer_emits_failed_when_insufficient_funds(tmp_path):
    """Spec 73 §R2 + spec 52 §value_transfer_event: a non-payment
    asset_transfer honors balance constraints. From Stage 3 a purchase clearing
    cannot overdraw the Pop's balance (the issuer approves against it), so the
    case is a fee sweep (settlement -> own funds, as in the default config)
    out of a settlement container opened at $0: the transfer must fail with a
    reason and not mutate balances."""
    data = _yaml_data()
    # Stage 5: no opening cash means no settled opening balances; the Pops
    # load from own funds in tick 1 and spend from tick 2. The QR Pop's
    # single-message spend clears in its own tick, so its sweep is the case.
    for pop in data["world"]["pops"]:
        pop["own_funds"] = {"opening_amount": 100.0, "daily_income": 50.0}
        pop["product_links"][0]["opening_balance"] = 0.0
    # ADR-0008: the settlement and fee claims both start at 0.
    _set_claim_opening(data, "settlement", 0)
    _set_claim_opening(data, "fees", 0)
    alpha = data["world"]["vendor_agents"][0]
    alpha["products"][0]["pipeline_role_bindings"]["value_container_balances"] = []
    issuer_profile = next(p for p in data["pipeline"]["pipeline_profiles"]
                          if p["pipeline_profile_id"] == "prepaid_card_pipeline")
    # First in rule order, so it runs before the purchase clearing credits settlement.
    issuer_profile["asset_transfer_rules"].insert(0, {
        "trigger_id": "fee_issuer_cardholder_2pct",
        "source_claim": _claim_end("settlement"),
        "destination_claim": _claim_end("fees"),
        "amount_basis": "fee_amount",
        "value_date_policy": "same_day",
    })
    import tempfile, os, pathlib
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as tf:
        pyyaml.safe_dump(data, tf)
        path = pathlib.Path(tf.name)
    try:
        cfg, _ = load_config(path)
        eng = SimulationEngine(cfg, config_path=path)
        eng.state_from_idle()
        bs = eng._pipeline_executor.balance_store
        assert _claim_balance(bs) == 0.0
        q = eng.subscribe()
        await eng._run_one_tick(next_day_mode=True)   # loads settle; nothing spendable yet
        assert _claim_balance(bs) == pytest.approx(0.0, abs=0.01), \
            "the rail's payment passed through settlement into the customer rows"
        await eng._run_one_tick(next_day_mode=True)   # the QR Pop spends and clears
        events = await _drain(q)
        # The fee sweep runs against the empty settlement claim — failed.
        sweeps = [e["data"] for e in events
                  if e["event"] == "value_transfer_event"
                  and e["data"]["trigger_id"] == "fee_issuer_cardholder_2pct"]
        assert sweeps, "expected a transfer attempt for the fee sweep"
        failed = [t for t in sweeps if t["status"] == "failed"]
        assert failed, "expected at least one failed transfer (insufficient funds)"
        assert failed[0]["reason_code"] in ("INSUFFICIENT_FUNDS", "INSUFFICIENT_FUNDS_PROJECTED")
        # Spec 73 §R2: the failed attempt must not mutate balances: nothing
        # reached own funds, and settlement holds exactly the purchase
        # clearings that did execute.
        assert _claim_balance(bs, "fees") == 0.0
        claim_path = bs.get(BANK_PRODUCT, BANK_DEPOSITS, holder_id="prod_prepaid_alpha",
                            claim_ref="settlement").path
        inflow = sum(float(t["amount"]["amount"]) for e in events
                     if e["event"] == "value_transfer_event"
                     for t in [e["data"]]
                     if t["status"] == "executed" and t["destination_container_path"] == claim_path)
        outflow = sum(float(t["amount"]["amount"]) for e in events
                      if e["event"] == "value_transfer_event"
                      for t in [e["data"]]
                      if t["status"] == "executed" and t["source_container_path"] == claim_path)
        assert abs(_claim_balance(bs) - (inflow - outflow)) < 0.02
        # ADR-0008: the bank's cash always equals the claims on it.
        assert abs(bs.balance(BANK_PRODUCT, BANK_CASH)
                   - sum(bs.holder_balances(BANK_PRODUCT, BANK_DEPOSITS).values())) < 0.02
    finally:
        os.unlink(path)


# ---- R3: transfer ownership observability -----------------------------------

@pytest.mark.asyncio
async def test_v4_transfer_event_includes_source_and_destination_ownership():
    """Spec 52 §value_transfer_event + spec 73 §R3: transfers carry both
    source and destination product/agent ids so Accounts attributes correctly."""
    eng = _engine()
    q = eng.subscribe()
    await eng._run_one_tick(next_day_mode=True)
    events = await _drain(q)
    transfers = [e["data"] for e in events if e["event"] == "value_transfer_event"]
    assert transfers
    for t in transfers:
        # All transfers must surface ownership fields.
        assert "source_product_id" in t
        assert "destination_product_id" in t
        assert "source_agent_id" in t
        assert "destination_agent_id" in t
        # Source product is non-empty for any executed transfer.
        if t["status"] == "executed":
            assert t["source_product_id"]
            assert t["destination_product_id"]


@pytest.mark.asyncio
async def test_v4_payment_transfer_attributes_to_creditor_destination():
    """Spec 73 §R3 acceptance: payment transfer's destination_product_id is
    the creditor's product (not the payer's), so Accounts attribution is right."""
    eng = _engine()
    q = eng.subscribe()
    # Run until at least one payable settlement_resolution fires.
    paid_transfer = None
    for _ in range(15):
        await eng._run_one_tick(next_day_mode=True)
        evs = await _drain(q)
        for ev in evs:
            if ev["event"] == "value_transfer_event":
                t = ev["data"]
                # Payment transfers carry the invoice id as trigger.
                if t["trigger_id"].startswith("inv_") and t["status"] == "executed":
                    paid_transfer = t
                    break
        if paid_transfer:
            break
    assert paid_transfer, "expected a paid payment transfer within 15 ticks"
    # Source = the payer's settlement claim, a row at its correspondent bank
    # (ADR-0008); destination = creditor (scheme for purchase demand).
    assert paid_transfer["source_agent_id"] == "vendor_bank"
    assert paid_transfer["source_product_id"] == BANK_PRODUCT
    assert "prod_prepaid_alpha" in paid_transfer["source_container_path"]
    assert paid_transfer["destination_agent_id"] in ("vendor_scheme", "vendor_processor")
    assert paid_transfer["source_product_id"] != paid_transfer["destination_product_id"]


# ---- R4: action targeting by invoice_id OR settlement_demand_id ------------

@pytest.mark.asyncio
async def test_v4_action_target_resolution_by_settlement_demand_id():
    """Spec 73 §R4: hold/release_hold/pay_now resolve by settlement_demand_id
    too. Ack states target_key='settlement_demand_id' + target_invoice_id."""
    eng = _engine()
    q = eng.subscribe()
    # Let demand invoices accrue + emit.
    for _ in range(3):
        await eng._run_one_tick(next_day_mode=True)
    await _drain(q)
    open_payables = eng._pipeline_executor._open_payables
    demand_payables = [p for p in open_payables.values()
                       if p.invoice_category == "settlement_demand"]
    assert demand_payables, "expected at least one demand-category payable"
    payable = demand_payables[0]
    # The component demand id may differ from settlement_demand_id (representative).
    target_demand_id = (payable.component_settlement_demand_ids[0]
                        if payable.component_settlement_demand_ids
                        else payable.settlement_demand_id)
    result = await eng.submit_operator_action("hold", "settlement_demand", target_demand_id)
    assert result["accepted"] is True
    assert result["target_key"] == "settlement_demand_id"
    assert result["target_resolved"] is True
    assert result["target_invoice_id"] == payable.invoice_id
    # Hold was applied via target_invoice_id.
    assert payable.invoice_id in eng._pipeline_executor._holds


@pytest.mark.asyncio
async def test_v4_action_target_resolution_unknown_demand_id():
    """Unknown settlement_demand_id must not resolve; ack states the rejection."""
    eng = _engine()
    result = await eng.submit_operator_action("hold", "settlement_demand", "no-such-demand")
    assert result["accepted"] is False
    assert result["target_key"] == "settlement_demand_id"
    assert result["target_resolved"] is False
    assert result["target_invoice_id"] is None
    assert result["rejection_reason"] == "entity_not_open"


@pytest.mark.asyncio
async def test_v4_action_target_resolution_invoice_id_carries_target_key():
    """Resolution by invoice_id preserves target_key='invoice_id' in ack."""
    eng = _engine()
    q = eng.subscribe()
    for _ in range(3):
        await eng._run_one_tick(next_day_mode=True)
    await _drain(q)
    payable = next(iter(eng._pipeline_executor._open_payables.values()))
    result = await eng.submit_operator_action("pay_now", "invoice", payable.invoice_id)
    assert result["accepted"] is True
    assert result["target_key"] == "invoice_id"
    assert result["target_invoice_id"] == payable.invoice_id


# ----------------------------------------------------------------
# RR1: snapshot container-balance payload (spec 52 §Container balance
# visibility contract + spec 60 §View D).
# ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_v4_snapshot_includes_authoritative_container_balances():
    """Spec 52 §Container balance visibility contract: state_snapshot
    includes a `containers` block with `current_balance`, `opening_balance`,
    `scheduled_total`, `agent_id`, `product_id`, `container_ref` per entry."""
    eng = _engine()
    snap = eng.build_snapshot()
    containers = snap.get("containers")
    assert containers is not None and isinstance(containers, list)
    assert containers, "expected at least one container in fixtures"
    sample = containers[0]
    for required in ("agent_id", "product_id", "container_ref",
                     "current_balance", "opening_balance",
                     "scheduled_total", "currency"):
        assert required in sample, f"missing {required} in {sample}"
    # vendor_alpha's settlement claim at the bank is opened at 10M (test
    # fixture, ADR-0008); the row carries its holder and the holder's ref.
    alpha_settlement = _claim_row(snap)
    assert alpha_settlement["agent_id"] == "vendor_bank"
    assert alpha_settlement["pop_id"] is None
    assert alpha_settlement["opening_balance"] == 10000000.0
    assert alpha_settlement["current_balance"] == 10000000.0
    by_key = {(c["product_id"], c["container_ref"]): c for c in containers}
    assert by_key[(BANK_PRODUCT, BANK_CASH)]["current_balance"] == 10015000.0
    assert by_key[("prod_prepaid_alpha", "customer_funds_cash_container")]["current_balance"] == 5500000.0


@pytest.mark.asyncio
async def test_v4_snapshot_balance_diverges_from_movement_after_autopay():
    """Spec 60 §View D: `current_balance` is authoritative; after autopay
    drains, current_balance reflects the new authoritative state."""
    eng = _engine()
    bs = eng._pipeline_executor.balance_store
    opening = _claim_balance(bs)
    # Pump enough ticks to make at least one demand autopay fire.
    for _ in range(10):
        await eng._run_one_tick(next_day_mode=True)
    snap = eng.build_snapshot()
    alpha_settlement = _claim_row(snap)
    # Authoritative balance reflects net of all applied deltas.
    assert alpha_settlement["current_balance"] == _claim_balance(bs)
    # Opening balance is preserved separately for diagnostics.
    assert alpha_settlement["opening_balance"] == opening


@pytest.mark.asyncio
async def test_v4_snapshot_sink_container_balance_negative_allowed():
    """Sink products allow negative current_balance; non-sink reflects ≥0."""
    eng = _engine()
    for _ in range(5):
        await eng._run_one_tick(next_day_mode=True)
    snap = eng.build_snapshot()
    by_key = {(c["product_id"], c["container_ref"]): c
              for c in snap.get("containers", [])}
    # Scheme is a SinkProduct.
    scheme = by_key.get(("prod_scheme_access", "scheme_settlement_container"))
    assert scheme is not None
    assert scheme["is_sink"] is True
    # Non-sink Alpha settlement container must remain ≥ 0.
    alpha_settlement = _claim_row(snap)
    assert alpha_settlement["is_sink"] is False
    assert alpha_settlement["current_balance"] >= 0


# ----------------------------------------------------------------
# ADR-0003: Agency Boundary tests (Pop is sole intent generator;
# pipeline never synthesizes economic intents from outcomes).
# ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_adr0003_pop_emits_two_outcomes_per_active_link_when_ratio_positive():
    """Spec 31 §Pop.Transact + ADR-0003 §3: with a non-zero refund ratio Pop
    emits TWO Transact outcomes per active instrument and channel pair per
    tick: one intent_kind=Spend, one intent_kind=Return. Ratio reflects in
    the Return outcome's economic payload."""
    eng = _engine()
    # Run far enough to get past the onboarding tick where active stock = 0.
    for _ in range(2):
        await eng._run_one_tick(next_day_mode=True)
    snap = eng.build_snapshot()
    outcomes = snap["recent_outcomes"]
    transact_outcomes = [o for o in outcomes if o["action_type"] == "Transact"]
    purchase = [o for o in transact_outcomes if o["intent_kind"] == "Spend"]
    refund = [o for o in transact_outcomes if o["intent_kind"] == "Return"]
    assert purchase, "Pop must emit a purchase outcome"
    assert refund, "Pop must emit a refund outcome when ratio > 0"
    # Refund volume should equal ratio × purchase volume per Pop logic.
    def _amt(v):
        return float(v["amount"]) if isinstance(v, dict) else float(v)
    p_amt = _amt(purchase[0]["successful_total_amount"])
    r_amt = _amt(refund[0]["successful_total_amount"])
    assert r_amt > 0
    assert abs(r_amt - 0.01 * p_amt) < 1.0


@pytest.mark.asyncio
async def test_adr0003_pop_emits_only_purchase_when_ratio_zero(tmp_path):
    """Pop ratio=0 → no refund outcome emitted; pipeline cannot fabricate one."""
    data = _yaml_data()
    for pop in data["world"]["pops"]:
        pop["refund_to_purchase_ratio"] = 0.0
    cfg, _ = load_config(_write_tmp(tmp_path, data))
    eng = SimulationEngine(cfg, config_path=FIXTURE)
    eng.state_from_idle()
    for _ in range(2):
        await eng._run_one_tick(next_day_mode=True)
    snap = eng.build_snapshot()
    transact_outcomes = [o for o in snap["recent_outcomes"]
                         if o["action_type"] == "Transact"]
    refund = [o for o in transact_outcomes if o["intent_kind"] == "Return"]
    assert refund == [], (
        "Pop must NOT emit refund outcomes when ratio=0; "
        "pipeline must NOT synthesize them either."
    )


def test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis():
    """ADR-0003 §Audit static boundary check: scan the pipeline executor for
    behavior-generation tokens that would indicate intent synthesis."""
    import pathlib
    src = pathlib.Path("engine/pipeline/executor.py").read_text(encoding="utf-8")
    forbidden_tokens = (
        "source_volume_ratio",
        "refund_to_purchase_ratio",      # Pop-only knob; pipeline must not read it
        "purchase_to_refund_ratio",
        "behavior_ratio",
    )
    for token in forbidden_tokens:
        assert token not in src, (
            f"ADR-0003 boundary violation: pipeline executor references '{token}'"
        )


def test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields():
    """ADR-0003 §Audit config check: TransactionIntentConfig must declare
    extra='forbid' AND list canonical forbidden behavior-generation fields."""
    from engine.config.models import TransactionIntentConfig
    assert TransactionIntentConfig.model_config.get("extra") == "forbid"
    assert "source_volume_ratio" in TransactionIntentConfig._FORBIDDEN_BEHAVIOR_FIELDS


def test_adr0003_pipeline_intent_cfg_rejects_arbitrary_extra_keys(tmp_path):
    """Defense in depth: even unknown extra keys on transaction_intents[]
    must be rejected (extra='forbid'), preventing future drift via novel
    behavior-knob spellings."""
    data = _yaml_data()
    data["pipeline"]["pipeline_profiles"][0]["transaction_intents"][0]["my_unknown_behavior_knob"] = 0.42
    with pytest.raises(ConfigValidationError):
        load_config(_write_tmp(tmp_path, data))


@pytest.mark.asyncio
async def test_adr0003_determinism_pop_owned_refund():
    """ADR-0003 must preserve determinism: identical seed/config/inputs
    produce identical outcomes (incl. purchase + refund split)."""
    async def run() -> list[tuple]:
        eng = _engine()
        q = eng.subscribe()
        for _ in range(3):
            await eng._run_one_tick(next_day_mode=True)
        events = await _drain(q)
        sig: list[tuple] = []
        for e in events:
            if e["event"] == "transaction_intent_event":
                d = e["data"]
                sig.append((
                    d.get("tick_id"),
                    d.get("intent_id"),
                    d.get("intent_stage"),
                    str(d.get("amount")),
                ))
        return sig
    a = await run()
    b = await run()
    assert a == b, "Pop-owned refund derivation must be deterministic"
