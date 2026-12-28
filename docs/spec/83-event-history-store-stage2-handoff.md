# Event History Store Stage 2 Handoff

**Status:** Delivered 2026-12-27 (`195b834`), except the `last_event_seq` rule clarified the same day. That clarification is ready for implementation with this handoff. Stage 1 of **ADR-0006** (`82`) was delivered on 2026-12-27 (`05b800c`), and Stage 1 of **ADR-0005** (`77`) is committed. The owner reviewed decisions 10–14 on 2026-12-25.
**Binding level:** Process-binding handoff; behavior is governed by chapters `30`, `33`, `40`, `51`, `52` and `60`.

## Problem

After Stage 1 the TUI holds a bounded window, and what falls out of it is gone. The server records pipeline events, but the store has no reader, is never pruned and keeps only part of each payload. A client that starts late has no way to learn the open obligations or the ledger totals.

Stage 2 makes the server the keeper of recent history and of the state a client cannot rebuild from a window.

## Scope

- An event history store that records stream events in full, with a sequence number.
- Retention by `simulation.debug_history_max_ticks`.
- `GET /history/events`.
- `seq` on every stream envelope.
- Snapshot additions: history settings, `last_event_seq`, open obligations, ledger totals, container movement totals.
- TUI: the default depth and the clamp come from the snapshot.
- Removal of the per-family tables.

Read first:

- `72-adr/0006-bounded-client-history-and-server-event-history.md`
- `52-realtime-ui-protocol.md` §Event history — "Sequence numbers", "History store", "Snapshot additions"
- `51-api-contract.md` §Event history query
- `30-architecture.md` §Event history store
- `40-yaml-config.md` §Simulation and observability
- `60-screen-specs.md` §TUI history window — "Depth" (Stage 2 line)

## Must be retired

- The per-family tables of `engine/pipeline/store.py` (`intents`, `fees`, `postings`, `transfers`, `invoices`, `settlements`) and their insert methods.
- Any test that reads those tables. Rewrite it against the event history store or the endpoint.

Do not keep the old tables beside the new store, and do not add a flag that selects between them (`CLAUDE.md`, "No backward compatibility").

## Must not change

- The payload of any existing event. `seq` is added to the envelope, beside `event` and `data`.
- Existing snapshot fields.
- Validation of `debug_history_*`. No config key and no error code is added.
- Tick lifecycle, command semantics and pause semantics.
- Determinism: same seed, config and command stream give the same trajectory, with the same `seq` for every event.
- The Stage 1 window, line cap, literal text and display rules (handoff `82`), and the section layout, scope selectors and detail panes (handoff `90`). Stage 2 changes the TUI only for criteria 23–25.

## Notes on the current engine and client

Observations from reading `engine/` and `client/`, offered as orientation. They are not requirements.

- `SimulationEngine._emit` is the single point through which every stream event passes. The envelope today is `{event, data}`.
- `SimulationEngine._buffer_pipeline_event` writes pipeline events to `PipelineStore` during the step, before they are emitted after the step. Recording history at emit time keeps `seq` in stream order.
- The pipeline store is created as `PipelineStore(":memory:")` only when the config has a runtime pipeline, and it is re-created on world reload. The event history store belongs to every world, including one with no pipeline.
- `tests/test_pipeline.py` `test_pipeline_sqlite_store_records_events` is the test that reads `eng._pipeline_store`.
- `_pause_boundary_tick_id` already returns "the in-progress tick, else the next one". The record rule in `52` needs "the in-progress tick, else the last committed one".
- The engine keeps no ledger totals. Postings exist only as emitted events.
- `ContainerBalanceStore.snapshot()` feeds `containers[]`. A row carries `product_id`, `container_ref`, `pop_id`, `path`, `currency`, `is_sink`, `current_balance`, `opening_balance`, `scheduled_total` and `scheduled_count`. It has no movement totals.
- `PipelineExecutor` holds the open payables that autopay walks (`_open_payables`) and the hold set (`_holds`).
- `build_snapshot` assembles the `config` block. It does not yet carry `debug_history_default_ticks` or `debug_history_max_ticks`. The shipped default config sets them to `7` and `30`.
- The Stage 1 replay of the default config recorded about 272 events per tick, and 123,971 events over 455 ticks (ADR-0006 follow-up 5). The earlier figure of about 37 events per tick is from before ADR-0005.
- The TUI starts with depth `7` unless `--history-ticks` is given (`client/tui.py`). Stage 2 takes an omitted flag from the first snapshot, and clamps a depth above `debug_history_max_ticks`.
- The TUI does not call `/history/events`. Stage 3 adds that read.
- A click on a log line selects that line, and `Shift+click` extends the range (`0c04ba7`). Stage 2 keeps that.

## Acceptance criteria

### Sequence numbers

1. Every stream envelope carries `seq`. It is `1` for the first event of a world generation and rises by one per event, in emission order.
2. `state_snapshot.last_event_seq` equals the `seq` of the last event emitted before that snapshot. It is `0` when no event of this world generation has been emitted yet. The snapshot event's own `seq` is not included.
3. After a world reload, `seq` starts again at `1`. The snapshot embedded in `world_restarted` has `last_event_seq` `0`. The `state_snapshot` that follows has `last_event_seq` equal to the `seq` of `world_restarted`.

### Store and retention

4. Every emitted event is recorded with its whole payload, except `state_snapshot`, `server_shutdown`, `world_restarting`, `world_restarted` and `world_restart_failed`.
5. A record's `tick_id` follows the rule in `52` §History store, including for an event with no `tick_id` in its payload.
6. With `debug_history_max_ticks = M`, after tick `T` commits, the store holds no record of a tick `<= T - M` and holds every record of the ticks after it.
7. A world reload empties the store.
8. A run with the store read heavily during play has the same trajectory as a run in which it is never read.

### Endpoint

9. `GET /history/events` with no parameters returns the oldest retained records, ordered by `seq`, at most `500`.
10. Following `next_after_seq` until it is null returns every retained record exactly once, in `seq` order.
11. `from_tick` and `to_tick` bound the result to that tick range, inclusive.
12. `event` given once or several times returns only those event names. `product_id` returns only events with that payload `product_id`.
13. Each returned `data` equals the payload that was sent on the stream for that `seq`.
14. A range that lies wholly or partly outside retention returns HTTP `200` with the retained part, and `retained_from_tick` / `retained_to_tick` state what exists. An empty store returns both as null.
15. Each invalid parameter in `51` §Event history query returns HTTP `400` with the `rejection_reason` listed there.

### Snapshot additions

16. `config.debug_history_default_ticks` and `config.debug_history_max_ticks` equal the loaded config.
17. `obligations[]` lists exactly the invoices that are payable and have no settlement with `final_status = paid`. Each entry carries the fields of its `invoice_transaction_event`, `on_hold`, and `last_resolution`.
18. An invoice settled as `paid` is absent from the next snapshot. One that failed to settle stays, with `last_resolution.final_status = failed`. `on_hold` follows `hold` and `release_hold`.
19. `ledgers[]` has one entry per `(product_id, ledger_ref)` posted to. In every tick its `net_amount` and `posting_count` equal the sums over all `posting_entry_event`s emitted since tick 0.
20. `containers[].movement_net` and `movement_count` equal, in every tick, the sums over all `value_transfer_event`s emitted since tick 0 whose status is not `failed`.
21. With a config that has no runtime pipeline, `obligations` and `ledgers` are present and empty.
22. Counts are integers and amounts are at `amount_scale_dp` on every new field. `GET /snapshot` returns the same additions as the latest `state_snapshot` event, including the same `last_event_seq`. A `GET /snapshot` after that event, with no later event emitted, returns that event's `last_event_seq`, not the snapshot event's own `seq`.

### TUI

23. Without `--history-ticks`, the TUI uses `config.debug_history_default_ticks` from the first snapshot. An explicit `--history-ticks` stays the depth, subject to criterion 24.
24. A depth above `config.debug_history_max_ticks` is clamped to it, and the clamp is logged once.
25. The TUI accepts the `seq` field and the new snapshot fields without error. It does not yet use them for anything else. The Stage 1 window and the handoff `90` layout stay as delivered.

### Delivery

26. The retired tables are gone. No engine path, test or tool depends on them.
27. Tests cover criteria 1–25. The full test suite passes.
28. `CLAUDE.md` is updated: the module layout, the `debug_history_*` meaning, and the deferred list.
29. Release notes state the new endpoint, the envelope field and the snapshot additions.

## Out of scope

- The TUI reading history: fill on connect, **Older** / **Live**, Obligations and totals from the snapshot (Stage 3).
- A file-backed store, and history that outlives the server process.
- Filters by date or by agent; download formats.
- A runtime control to change retention.
- A switch between normal and debug play.
- The web UI.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement the `last_event_seq` clarification in `docs/spec/83-event-history-store-stage2-handoff.md`. Read `CLAUDE.md` and `52-realtime-ui-protocol.md` §Event history before changing code.

`last_event_seq` is the `seq` of the last event emitted before the snapshot was built. It is `0` when this world generation has emitted nothing yet. `GET /snapshot` returns the same `last_event_seq` as the latest `state_snapshot` event. The snapshot embedded in `world_restarted` has `last_event_seq` `0` after a reload. Update the tests for criteria 2, 3 and 22. Do not start handoff `84`.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
