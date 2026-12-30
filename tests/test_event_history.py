"""Event history store, `GET /history/events` and the snapshot additions
(handoff 83, ADR-0006 Stage 2; spec 30 §Event history store, spec 51 §Event
history query, spec 52 §Event history). Criteria 1–22. Criteria 23–25 (the
TUI depth) are in tests/test_tui.py.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest
from engine import yamlio

import engine.api.server as server
from engine.config.loader import load_config
from engine.simulation.engine import SimulationEngine
from engine.simulation.history import (
    UNRECORDED_EVENTS,
    EventHistoryStore,
    SnapshotAccumulator,
)

FIXTURE = Path(__file__).parent / "fixtures" / "v3_pipeline_full.yaml"
V0 = Path(__file__).parent.parent / "configs" / "prototype_v0.yaml"


# ---------------------------------------------------------------- helpers

def _engine(path: Path = FIXTURE) -> SimulationEngine:
    cfg, _ = load_config(path)
    eng = SimulationEngine(cfg, config_path=path)
    eng.state_from_idle()
    return eng


def _drain(q: asyncio.Queue) -> list[dict]:
    """Every envelope already queued. `_run_one_tick` is awaited to the end
    and the queue is unbounded, so nothing is still in flight."""
    out: list[dict] = []
    while True:
        try:
            out.append(q.get_nowait())
        except asyncio.QueueEmpty:
            return out


async def _run(eng: SimulationEngine, ticks: int, q: asyncio.Queue | None = None) -> list[dict]:
    q = q or eng.subscribe()
    for _ in range(ticks):
        await eng._run_one_tick(next_day_mode=True)
    return _drain(q)


def _with_history(tmp_path: Path, max_ticks: int, default_ticks: int) -> Path:
    data = yamlio.load(FIXTURE.read_text(encoding="utf-8"))
    data["simulation"]["debug_history_max_ticks"] = max_ticks
    data["simulation"]["debug_history_default_ticks"] = default_ticks
    p = tmp_path / "cfg.yaml"
    p.write_text(yamlio.dump(data), encoding="utf-8")
    return p


def _wire(data: dict) -> dict:
    """The payload as the stream carries it (spec 52): after JSON."""
    return json.loads(json.dumps(data))


def _recorded(envelopes: list[dict]) -> list[dict]:
    return [e for e in envelopes if e["event"] not in UNRECORDED_EVENTS]


def _client(eng: SimulationEngine) -> httpx.AsyncClient:
    server._engine = eng
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                             base_url="http://history.test")


async def _page_all(client: httpx.AsyncClient, **params) -> list[dict]:
    out: list[dict] = []
    after = None
    while True:
        q = dict(params)
        if after is not None:
            q["after_seq"] = after
        r = await client.get("/history/events", params=q)
        assert r.status_code == 200, r.text
        body = r.json()
        out.extend(body["events"])
        after = body["next_after_seq"]
        if after is None:
            return out


def _amount(value) -> float:
    return float(value["amount"]) if isinstance(value, dict) else float(value)


# ---------------------------------------------------------------- sequence numbers (criteria 1–3)

@pytest.mark.asyncio
async def test_every_envelope_carries_seq_rising_by_one_from_one():
    """Criterion 1: `seq` is 1 for the first event of a world generation and
    rises by one per event, in emission order."""
    eng = _engine()
    envelopes = await _run(eng, 3)
    assert envelopes and all("seq" in e for e in envelopes)
    assert [e["seq"] for e in envelopes] == list(range(1, len(envelopes) + 1))
    assert all(set(e.keys()) == {"event", "data", "seq"} for e in envelopes)


@pytest.mark.asyncio
async def test_snapshot_last_event_seq_is_the_seq_of_the_event_before_it():
    """Criterion 2: the snapshot event's own `seq` is not included; a fresh
    generation reports 0; `GET /snapshot`-style builds after the event agree
    with the event (criterion 22)."""
    eng = _engine()
    assert eng.build_snapshot()["last_event_seq"] == 0
    assert eng.last_event_seq == 0
    envelopes = await _run(eng, 3)
    snapshots = [e for e in envelopes if e["event"] == "state_snapshot"]
    assert len(snapshots) == 3
    for snap in snapshots:
        assert snap["data"]["last_event_seq"] == snap["seq"] - 1
        assert envelopes[snap["seq"] - 2]["event"] != "state_snapshot"
    # Building the snapshot again emits nothing and gives the same value as
    # the latest state_snapshot event, not that event's own seq.
    latest = snapshots[-1]
    assert eng.build_snapshot()["last_event_seq"] == latest["data"]["last_event_seq"]
    assert eng.build_snapshot()["last_event_seq"] == latest["seq"] - 1
    assert eng.last_event_seq == latest["seq"] - 1
    # A later event moves it on, by its own seq.
    await eng._emit("probe_event", {"tick_id": 3})
    assert eng.build_snapshot()["last_event_seq"] == latest["seq"] + 1


@pytest.mark.asyncio
async def test_seq_starts_again_at_one_after_a_world_reload():
    """Criterion 3: the lifecycle events of the old generation keep counting;
    the new generation starts at 1 with `world_restarted`."""
    eng = _engine()
    q = eng.subscribe()
    before = await _run(eng, 2, q)
    last_old = before[-1]["seq"]
    result = await eng.reload_config()
    assert result["accepted"]
    after = _drain(q)
    names = [e["event"] for e in after]
    assert names == ["server_shutdown", "world_restarting", "world_restarted", "state_snapshot"]
    assert [e["seq"] for e in after] == [last_old + 1, last_old + 2, 1, 2]
    restarted = after[2]
    assert restarted["event"] == "world_restarted"
    # The snapshot embedded in world_restarted is built before it is emitted:
    # nothing of the new generation has been emitted yet.
    assert restarted["data"]["snapshot"]["last_event_seq"] == 0
    # The state_snapshot that follows carries the seq of world_restarted.
    assert after[-1]["data"]["last_event_seq"] == restarted["seq"] == 1
    assert eng.build_snapshot()["last_event_seq"] == 1
    more = await _run(eng, 1, q)
    assert more[0]["seq"] == 3


# ---------------------------------------------------------------- store and retention (criteria 4–8)

@pytest.mark.asyncio
async def test_store_records_every_event_in_full_except_the_lifecycle_ones():
    """Criterion 4 and 13: each recorded event carries the whole payload as
    the stream sent it; `state_snapshot` and the lifecycle events are absent."""
    eng = _engine()
    envelopes = await _run(eng, 2)
    expected = _recorded(envelopes)
    assert any(e["event"] == "state_snapshot" for e in envelopes)
    records = eng.history.query(limit=5000).events
    assert len(records) == len(expected) == len(eng.history)
    for rec, env in zip(records, expected):
        assert rec["seq"] == env["seq"]
        assert rec["event"] == env["event"]
        assert rec["data"] == _wire(env["data"])
    assert not any(r["event"] in UNRECORDED_EVENTS for r in records)
    # Every event family of the run is there, in full.
    families = {r["event"] for r in records}
    assert {"tick_intake_window_opened", "tick_committed", "action_outcome",
            "transaction_intent_event", "fee_accrual_event", "posting_entry_event",
            "value_transfer_event", "invoice_transaction_event"} <= families


@pytest.mark.asyncio
async def test_record_tick_id_is_the_payload_tick_else_the_in_progress_else_the_last_committed():
    """Criterion 5 (spec 52 §History store)."""
    eng = _engine()
    envelopes = await _run(eng, 2)
    records = {r["seq"]: r for r in eng.history.query(limit=5000).events}
    for env in _recorded(envelopes):
        tick = env["data"].get("tick_id")
        if isinstance(tick, int):
            assert records[env["seq"]]["tick_id"] == tick
    # No tick in the payload and no tick in progress: the last committed tick.
    await eng._emit("probe_without_tick", {"note": "between ticks"})
    rec = eng.history.query(events=["probe_without_tick"]).events[-1]
    assert rec["tick_id"] == eng.tick_id == 2
    # No tick in the payload while a tick is in progress: that tick.
    eng._in_progress_tick_id = 3
    try:
        await eng._emit("probe_without_tick", {"note": "inside tick 3"})
    finally:
        eng._in_progress_tick_id = None
    rec = eng.history.query(events=["probe_without_tick"]).events[-1]
    assert rec["tick_id"] == 3


@pytest.mark.asyncio
async def test_retention_keeps_the_last_max_ticks_and_drops_the_rest(tmp_path):
    """Criterion 6: with M = 2, after tick T commits the store holds no
    record of a tick <= T - 2 and every record of the ticks after it."""
    eng = _engine(_with_history(tmp_path, max_ticks=2, default_ticks=1))
    q = eng.subscribe()
    seen: list[dict] = []
    for t in range(1, 6):
        seen.extend(await _run(eng, 1, q))
        expected = [e for e in _recorded(seen)
                    if (e["data"].get("tick_id") if isinstance(e["data"].get("tick_id"), int) else t) > t - 2]
        records = eng.history.query(limit=5000).events
        assert [r["seq"] for r in records] == [e["seq"] for e in expected], f"tick {t}"
        assert all(r["tick_id"] > t - 2 for r in records)
        assert eng.history.retained_range() == (max(1, t - 1), t)


@pytest.mark.asyncio
async def test_a_world_reload_empties_the_store():
    """Criterion 7."""
    eng = _engine()
    await _run(eng, 2)
    assert len(eng.history) > 0
    assert (await eng.reload_config())["accepted"]
    assert len(eng.history) == 0
    assert eng.history.retained_range() == (None, None)
    page = eng.history.query()
    assert page.events == [] and page.next_after_seq is None


@pytest.mark.asyncio
async def test_reading_history_heavily_does_not_change_the_trajectory():
    """Criterion 8 (spec 30 §Determinism: nothing in the simulation reads it)."""
    def strip(envelopes: list[dict]) -> list:
        out = []
        for e in envelopes:
            if e["event"] == "state_snapshot":
                continue
            d = dict(e["data"])
            d.pop("committed_at", None)
            out.append((e["seq"], e["event"], json.dumps(d, sort_keys=True)))
        return out

    quiet = _engine()
    quiet_events = await _run(quiet, 4)

    busy = _engine()
    q = busy.subscribe()
    busy_events: list[dict] = []
    async with _client(busy) as client:
        for _ in range(4):
            busy_events.extend(await _run(busy, 1, q))
            for _ in range(3):
                busy.history.query(limit=5000)
                busy.history.query(events=["value_transfer_event"], product_id="prod_prepaid_alpha")
                await _page_all(client, limit=50)
                busy.build_snapshot()
    assert strip(busy_events) == strip(quiet_events)


# ---------------------------------------------------------------- endpoint (criteria 9–15)

@pytest.mark.asyncio
async def test_no_parameters_return_the_oldest_records_in_seq_order_at_most_500():
    """Criterion 9."""
    eng = _engine()
    envelopes = await _run(eng, 5)
    expected = _recorded(envelopes)
    assert len(expected) > 500
    async with _client(eng) as client:
        r = await client.get("/history/events")
    assert r.status_code == 200
    body = r.json()
    assert body["world_generation"] == 0
    assert len(body["events"]) == 500
    assert [e["seq"] for e in body["events"]] == [e["seq"] for e in expected[:500]]
    assert body["next_after_seq"] == body["events"][-1]["seq"]
    assert body["retained_from_tick"] == 1 and body["retained_to_tick"] == 5


@pytest.mark.asyncio
async def test_following_next_after_seq_returns_every_record_exactly_once():
    """Criterion 10, and criterion 13 for every record."""
    eng = _engine()
    envelopes = await _run(eng, 4)
    expected = _recorded(envelopes)
    async with _client(eng) as client:
        got = await _page_all(client, limit=97)
    assert [e["seq"] for e in got] == [e["seq"] for e in expected]
    assert len({e["seq"] for e in got}) == len(got)
    for rec, env in zip(got, expected):
        assert rec["data"] == _wire(env["data"])
        assert rec["event"] == env["event"]


@pytest.mark.asyncio
async def test_from_tick_and_to_tick_bound_the_result_inclusively():
    """Criterion 11."""
    eng = _engine()
    envelopes = await _run(eng, 4)
    async with _client(eng) as client:
        got = await _page_all(client, from_tick=2, to_tick=3, limit=5000)
        only_from = await _page_all(client, from_tick=4, limit=5000)
        only_to = await _page_all(client, to_tick=1, limit=5000)
    assert got and {e["tick_id"] for e in got} == {2, 3}
    expected = [e["seq"] for e in _recorded(envelopes) if e["data"].get("tick_id") in (2, 3)]
    assert [e["seq"] for e in got] == expected
    assert only_from and {e["tick_id"] for e in only_from} == {4}
    assert only_to and {e["tick_id"] for e in only_to} == {1}


@pytest.mark.asyncio
async def test_event_and_product_id_filters():
    """Criterion 12: `event` once or several times; `product_id` on the payload."""
    eng = _engine()
    envelopes = await _run(eng, 3)
    recorded = _recorded(envelopes)
    async with _client(eng) as client:
        one = await _page_all(client, event="tick_committed", limit=5000)
        r = await client.get("/history/events?event=tick_committed&event=tick_intake_window_opened&limit=5000")
        two = r.json()["events"]
        none = await _page_all(client, event="no_such_event", limit=5000)
        product = await _page_all(client, product_id="prod_prepaid_alpha", limit=5000)
        both = await _page_all(client, event="value_transfer_event",
                               product_id="prod_prepaid_alpha", limit=5000)
    assert [e["seq"] for e in one] == [e["seq"] for e in recorded if e["event"] == "tick_committed"]
    assert len(one) == 3
    assert [e["seq"] for e in two] == [e["seq"] for e in recorded
                                       if e["event"] in ("tick_committed", "tick_intake_window_opened")]
    assert none == []
    assert product and all(e["data"].get("product_id") == "prod_prepaid_alpha" for e in product)
    assert [e["seq"] for e in product] == [e["seq"] for e in recorded
                                           if e["data"].get("product_id") == "prod_prepaid_alpha"]
    assert both and all(e["event"] == "value_transfer_event"
                        and e["data"]["product_id"] == "prod_prepaid_alpha" for e in both)


@pytest.mark.asyncio
async def test_a_range_outside_retention_is_not_an_error(tmp_path):
    """Criterion 14: HTTP 200 with the retained part and the retained bounds;
    an empty store reports both bounds as null."""
    eng = _engine(_with_history(tmp_path, max_ticks=2, default_ticks=1))
    async with _client(eng) as client:
        r = await client.get("/history/events", params={"from_tick": 0, "to_tick": 10})
        assert r.status_code == 200
        body = r.json()
        assert body["events"] == [] and body["next_after_seq"] is None
        assert body["retained_from_tick"] is None and body["retained_to_tick"] is None
        await _run(eng, 5)
        wholly_outside = await client.get("/history/events", params={"from_tick": 1, "to_tick": 2})
        partly_outside = await client.get("/history/events", params={"from_tick": 2, "to_tick": 4, "limit": 5000})
    assert wholly_outside.status_code == 200
    body = wholly_outside.json()
    assert body["events"] == []
    assert (body["retained_from_tick"], body["retained_to_tick"]) == (4, 5)
    body = partly_outside.json()
    assert body["events"] and {e["tick_id"] for e in body["events"]} == {4}
    assert (body["retained_from_tick"], body["retained_to_tick"]) == (4, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("query, reason", [
    ("from_tick=-1", "invalid_tick_range"),
    ("to_tick=-5", "invalid_tick_range"),
    ("from_tick=3&to_tick=2", "invalid_tick_range"),
    ("from_tick=abc", "invalid_tick_range"),
    ("limit=0", "invalid_limit"),
    ("limit=5001", "invalid_limit"),
    ("limit=many", "invalid_limit"),
    ("after_seq=-1", "invalid_cursor"),
    ("after_seq=x", "invalid_cursor"),
])
async def test_invalid_parameters_return_400_with_the_rejection_reason(query, reason):
    """Criterion 15 (spec 51 §Event history query)."""
    eng = _engine()
    await _run(eng, 1)
    async with _client(eng) as client:
        r = await client.get(f"/history/events?{query}")
    assert r.status_code == 400
    assert r.json()["detail"]["rejection_reason"] == reason


@pytest.mark.asyncio
async def test_limit_bounds_are_accepted_and_the_query_is_read_only():
    """Spec 51: `limit` 1..5000; the query never queues anything for a tick."""
    eng = _engine()
    await _run(eng, 1)
    async with _client(eng) as client:
        assert (await client.get("/history/events?limit=1")).status_code == 200
        assert (await client.get("/history/events?limit=5000")).status_code == 200
    assert eng._pending == [] and eng._current == []


# ---------------------------------------------------------------- snapshot additions (criteria 16–22)

@pytest.mark.asyncio
async def test_snapshot_config_carries_the_history_settings(tmp_path):
    """Criterion 16."""
    eng = _engine(_with_history(tmp_path, max_ticks=9, default_ticks=4))
    snap = eng.build_snapshot()
    assert snap["config"]["debug_history_default_ticks"] == 4
    assert snap["config"]["debug_history_max_ticks"] == 9
    default = _engine()
    assert default.build_snapshot()["config"]["debug_history_max_ticks"] == 30
    assert default.build_snapshot()["config"]["debug_history_default_ticks"] == 7


def _open_from_stream(envelopes: list[dict]) -> dict[str, dict]:
    """Payable invoices without a paid settlement, from the stream itself."""
    invoices: dict[str, dict] = {}
    last: dict[str, dict] = {}
    for e in envelopes:
        d = e["data"]
        if e["event"] == "invoice_transaction_event" and d.get("payable"):
            invoices[d["invoice_id"]] = d
        elif e["event"] == "settlement_resolution_event" and d["invoice_id"] in invoices:
            if d["final_status"] == "paid":
                del invoices[d["invoice_id"]]
            else:
                last[d["invoice_id"]] = d
    return {k: {"invoice": v, "last": last.get(k)} for k, v in invoices.items()}


@pytest.mark.asyncio
async def test_obligations_are_exactly_the_payable_invoices_not_yet_paid():
    """Criterion 17: each entry carries the invoice fields, `on_hold` and
    `last_resolution`; criterion 18: a paid invoice leaves the next snapshot."""
    eng = _engine()
    q = eng.subscribe()
    seen: list[dict] = []
    paid_seen = False
    for _ in range(8):
        tick_events = await _run(eng, 1, q)
        seen.extend(tick_events)
        snap = [e for e in tick_events if e["event"] == "state_snapshot"][-1]["data"]
        expected = _open_from_stream(seen)
        got = {o["invoice_id"]: o for o in snap["obligations"]}
        assert set(got) == set(expected)
        for inv_id, row in got.items():
            for key, value in expected[inv_id]["invoice"].items():
                assert row[key] == _wire(value), key
            assert row["on_hold"] is False
            assert row["last_resolution"] == expected[inv_id]["last"]
        paid_ids = {e["data"]["invoice_id"] for e in tick_events
                    if e["event"] == "settlement_resolution_event"
                    and e["data"]["final_status"] == "paid"}
        if paid_ids:
            paid_seen = True
            assert not paid_ids & set(got)
    assert paid_seen, "the fixture must pay at least one invoice in 8 ticks"
    assert any(e["event"] == "invoice_transaction_event" and e["data"]["payable"] for e in seen)


@pytest.mark.asyncio
async def test_failed_settlement_keeps_the_obligation_and_on_hold_follows_the_actions():
    """Criterion 18: a failed settlement stays with
    `last_resolution.final_status = failed`; `on_hold` follows `hold` and
    `release_hold`."""
    eng = _engine()
    q = eng.subscribe()
    seen: list[dict] = []
    for _ in range(8):
        seen.extend(await _run(eng, 1, q))
        if eng.build_snapshot()["obligations"]:
            break
    snap = eng.build_snapshot()
    assert snap["obligations"], "the fixture must leave an invoice open"
    target = snap["obligations"][0]
    inv_id = target["invoice_id"]
    # A failed settlement for that invoice, as the engine would emit it.
    failed = {k: v for k, v in target.items() if k not in ("on_hold", "last_resolution")}
    failed.update({"settled_amount": {"amount": "0.00", "currency": "USD"},
                   "residual_amount": target["amount"], "mode": "failed",
                   "final_status": "failed", "transfer_ids": []})
    await eng._emit("settlement_resolution_event", failed)
    row = next(o for o in eng.build_snapshot()["obligations"] if o["invoice_id"] == inv_id)
    assert row["last_resolution"]["final_status"] == "failed"
    assert row["last_resolution"] == _wire(failed) or row["last_resolution"] == failed
    # Hold and release.
    ack = await eng.submit_operator_action("hold", "invoice", inv_id)
    assert ack["accepted"]
    row = next(o for o in eng.build_snapshot()["obligations"] if o["invoice_id"] == inv_id)
    assert row["on_hold"] is True
    others = [o for o in eng.build_snapshot()["obligations"] if o["invoice_id"] != inv_id]
    assert all(o["on_hold"] is False for o in others)
    ack = await eng.submit_operator_action("release_hold", "invoice", inv_id)
    assert ack["accepted"]
    row = next(o for o in eng.build_snapshot()["obligations"] if o["invoice_id"] == inv_id)
    assert row["on_hold"] is False
    # A paid settlement closes it.
    paid = dict(failed)
    paid.update({"settled_amount": target["amount"],
                 "residual_amount": {"amount": "0.00", "currency": "USD"},
                 "mode": "paid", "final_status": "paid", "transfer_ids": ["xfer-test"]})
    await eng._emit("settlement_resolution_event", paid)
    assert inv_id not in {o["invoice_id"] for o in eng.build_snapshot()["obligations"]}


@pytest.mark.asyncio
async def test_ledger_totals_equal_the_sums_over_all_postings_since_tick_0():
    """Criterion 19, in every tick, in the shape of spec 52 §Snapshot
    additions (ADR-0008 decision 99): one entry per ledger row, keyed
    `(product_id, ledger_ref, holder_id)`; `net_amount` is the row's opening
    amount plus the net of its postings. In this fixture every row has one
    expanded path, so the events are summed per path."""
    eng = _engine()
    cfg = eng.cfg
    # The rows the world opens: each link's `opening_balance` opens the
    # holder's `customer_funds` row of that instrument.
    opening = {(link.product_id, pop.pop_id): float(link.opening_balance)
               for pop in cfg.world.pops for link in pop.product_links}
    q = eng.subscribe()
    seen: list[dict] = []
    for _ in range(5):
        tick_events = await _run(eng, 1, q)
        seen.extend(tick_events)
        snap = [e for e in tick_events if e["event"] == "state_snapshot"][-1]["data"]
        posted: dict[tuple[str, str], list] = {}
        for e in seen:
            if e["event"] != "posting_entry_event":
                continue
            d = e["data"]
            amt = _amount(d["amount"])
            for ref_key, path_key, sign in (("destination_ledger_ref", "destination_ledger_path", 1),
                                            ("source_ledger_ref", "source_ledger_path", -1)):
                row = posted.setdefault((d["product_id"], d[path_key]),
                                        [0.0, 0, d[ref_key], d["amount"]["currency"]])
                row[0] += sign * amt
                row[1] += 1
        got = {(l["product_id"], l["path"]): l for l in snap["ledgers"]}
        assert len(got) == len(snap["ledgers"]), "one entry per ledger row"
        order = [(l["product_id"], l["ledger_ref"], l["holder_id"] is not None, l["holder_id"] or "")
                 for l in snap["ledgers"]]
        assert order == sorted(order)
        opened = {key for key, row in got.items() if row["holder_id"] is not None
                  and (row["product_id"], row["holder_id"]) in opening
                  and row["ledger_ref"] == "customer_funds"}
        assert set(got) == set(posted) | opened
        assert {(got[k]["product_id"], got[k]["holder_id"]) for k in opened} == set(opening)
        for key, row in got.items():
            net, count, ref, currency = posted.get(key, [0.0, 0, row["ledger_ref"], "USD"])
            start = opening[(row["product_id"], row["holder_id"])] if key in opened else 0.0
            assert abs(_amount(row["net_amount"]) - round(start + net, 2)) < 1e-6, key
            assert row["posting_count"] == count
            assert row["ledger_ref"] == ref and row["currency"] == currency
            # A per-holder row names its holder; its path carries the id.
            assert row["holder_id"] is None or row["holder_id"] in row["path"]
    assert snap["ledgers"], "the fixture must post to a ledger within 5 ticks"


@pytest.mark.asyncio
async def test_container_movement_totals_equal_the_sums_over_non_failed_transfers():
    """Criterion 20, in every tick."""
    eng = _engine()
    q = eng.subscribe()
    seen: list[dict] = []
    for _ in range(5):
        tick_events = await _run(eng, 1, q)
        seen.extend(tick_events)
        snap = [e for e in tick_events if e["event"] == "state_snapshot"][-1]["data"]
        expected: dict[tuple[str, str], list] = {}
        for e in seen:
            if e["event"] != "value_transfer_event" or e["data"]["status"] == "failed":
                continue
            d = e["data"]
            amt = _amount(d["amount"])
            # A backing-cash movement names only the side whose cash moved
            # (spec 52 §Money storage); the other side is null.
            for side, sign in (("destination", 1.0), ("source", -1.0)):
                if d[f"{side}_container_path"] is None:
                    assert d[f"{side}_product_id"] is None and d[f"{side}_container_ref"] is None
                    continue
                total = expected.setdefault((d[f"{side}_product_id"], d[f"{side}_container_path"]), [0.0, 0])
                total[0] += sign * amt
                total[1] += 1
        rows = {(c["product_id"], c["path"]): c for c in snap["containers"]}
        assert set(expected) <= set(rows), "every moved container has a snapshot row"
        for key, row in rows.items():
            net, count = expected.get(key, (0.0, 0))
            assert abs(_amount(row["movement_net"]) - round(net, 2)) < 1e-6, key
            assert row["movement_count"] == count
    assert any(c["movement_count"] > 0 for c in snap["containers"])


@pytest.mark.asyncio
async def test_a_world_without_a_runtime_pipeline_has_empty_obligations_and_ledgers():
    """Criterion 21."""
    eng = _engine(V0)
    envelopes = await _run(eng, 2)
    snap = [e for e in envelopes if e["event"] == "state_snapshot"][-1]["data"]
    assert snap["obligations"] == [] and snap["ledgers"] == []
    assert snap["last_event_seq"] == envelopes[-1]["seq"] - 1
    assert eng.build_snapshot()["last_event_seq"] == envelopes[-1]["seq"] - 1
    assert all("movement_net" in c and "movement_count" in c for c in snap["containers"])
    assert len(eng.history) == len(_recorded(envelopes)) > 0


@pytest.mark.asyncio
async def test_new_fields_follow_the_numeric_typing_contract_and_get_snapshot_matches():
    """Criterion 22: counts are integers, amounts at `amount_scale_dp`;
    `GET /snapshot` returns the same additions as the `state_snapshot` event."""
    eng = _engine()
    envelopes = await _run(eng, 4)
    event_snap = [e for e in envelopes if e["event"] == "state_snapshot"][-1]["data"]
    async with _client(eng) as client:
        r = await client.get("/snapshot")
    assert r.status_code == 200
    rest_snap = r.json()
    for snap in (event_snap, rest_snap):
        for ledger in snap["ledgers"]:
            assert isinstance(ledger["posting_count"], int)
            assert ledger["net_amount"]["amount"].count(".") == 1
            assert len(ledger["net_amount"]["amount"].split(".")[1]) == 2
        for c in snap["containers"]:
            assert isinstance(c["movement_count"], int) and not isinstance(c["movement_count"], bool)
            assert len(c["movement_net"]["amount"].split(".")[1]) == 2
        for o in snap["obligations"]:
            assert isinstance(o["on_hold"], bool)
            assert len(o["amount"]["amount"].split(".")[1]) == 2
        assert isinstance(snap["last_event_seq"], int)
    for key in ("obligations", "ledgers", "containers", "config", "last_event_seq"):
        assert rest_snap[key] == _wire(event_snap[key]), key
    # No event was emitted after the latest state_snapshot event: GET
    # /snapshot returns that event's last_event_seq, not its own seq.
    latest = [e for e in envelopes if e["event"] == "state_snapshot"][-1]
    assert rest_snap["last_event_seq"] == latest["data"]["last_event_seq"] == latest["seq"] - 1


# ---------------------------------------------------------------- unit: the store and the accumulator

def test_store_paging_filters_and_prune_directly():
    store = EventHistoryStore()
    for seq in range(1, 11):
        store.record(seq, (seq + 1) // 2, "a" if seq % 2 else "b",
                     {"product_id": "p1" if seq <= 5 else "p2", "n": seq})
    assert len(store) == 10 and store.retained_range() == (1, 5)
    page = store.query(limit=4)
    assert [e["seq"] for e in page.events] == [1, 2, 3, 4] and page.next_after_seq == 4
    page = store.query(after_seq=4, limit=4)
    assert [e["seq"] for e in page.events] == [5, 6, 7, 8] and page.next_after_seq == 8
    page = store.query(after_seq=8, limit=4)
    assert [e["seq"] for e in page.events] == [9, 10] and page.next_after_seq is None
    assert [e["seq"] for e in store.query(events=["a"], product_id="p2").events] == [7, 9]
    assert [e["seq"] for e in store.query(from_tick=2, to_tick=3).events] == [3, 4, 5, 6]
    assert store.query(events=[]).events == []
    assert store.prune(3) == 6
    assert store.retained_range() == (4, 5) and len(store) == 4
    store.clear()
    assert len(store) == 0 and store.retained_range() == (None, None)


def test_accumulator_tracks_obligations_and_movements():
    acc = SnapshotAccumulator()
    usd = lambda v: {"amount": f"{v:.2f}", "currency": "USD"}
    acc.on_event("invoice_transaction_event", {"invoice_id": "i1", "payable": True, "amount": usd(10)})
    acc.on_event("invoice_transaction_event", {"invoice_id": "i2", "payable": False, "amount": usd(5)})
    acc.on_event("invoice_transaction_event", {"invoice_id": "i3", "payable": True, "amount": usd(7)})
    assert [o["invoice_id"] for o in acc.open_obligations(holds={"i3"})] == ["i1", "i3"]
    assert [o["on_hold"] for o in acc.open_obligations(holds={"i3"})] == [False, True]
    acc.on_event("settlement_resolution_event", {"invoice_id": "i1", "final_status": "failed"})
    acc.on_event("settlement_resolution_event", {"invoice_id": "i3", "final_status": "paid"})
    rows = acc.open_obligations(holds=())
    assert [o["invoice_id"] for o in rows] == ["i1"]
    assert rows[0]["last_resolution"] == {"invoice_id": "i1", "final_status": "failed"}
    acc.on_event("value_transfer_event", {"product_id": "p", "status": "executed", "amount": usd(4),
                                          "source_product_id": "p", "source_container_path": "[S]",
                                          "destination_product_id": "q", "destination_container_path": "[D]"})
    acc.on_event("value_transfer_event", {"product_id": "p", "status": "failed", "amount": usd(9),
                                          "source_product_id": "p", "source_container_path": "[S]",
                                          "destination_product_id": "q", "destination_container_path": "[D]"})
    assert (acc.movement_total("p", "[S]").net_amount, acc.movement_total("p", "[S]").movement_count) == (-4.0, 1)
    assert (acc.movement_total("q", "[D]").net_amount, acc.movement_total("q", "[D]").movement_count) == (4.0, 1)
    assert acc.movement_total("x", "[Y]").movement_count == 0
    acc.clear()
    assert acc.open_obligations(()) == [] and acc.movement_total("p", "[S]").movement_count == 0


def test_the_per_family_tables_are_gone():
    """Criterion 26: the retired store has no module and no engine attribute."""
    import importlib
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("engine.pipeline.store")
    eng = _engine()
    assert not hasattr(eng, "_pipeline_store")
    assert not (Path(__file__).parent.parent / "engine" / "pipeline" / "store.py").exists()
