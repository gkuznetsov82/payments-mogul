# ADR 0006: Bounded Client History and Server Event History

- **Status:** Closed
- **Date:** 2026-12-25
- **Builds on:** ADR-0001 (SSE transport), ADR-0002 (queryable debug observability store)
- **Acceptance:** Decisions 1–5 were stated by the project owner on 2026-12-25. Decisions 6–16 were derived by the architect to make them expressible.
- **Amended 2026-12-25:** the owner reviewed decisions 6–16 and accepted them as written.
- **Closed 2026-12-27:** Stage 3 was delivered in `30fde73`. The owner closed Stage 3 and this ADR the same day. Open questions 1–5 stay outside this close.

## Context

The TUI becomes unusable in a long run. At tick 455 of the default config, switching sections takes many seconds. Restarting the client cures it, because the server does not replay past events to a new stream.

Measured by replaying 455 ticks of `configs/prototype_v3_runtime_example.yaml` into the real client, headless at `120x36`:

- **Stream volume is flat.** About 37 events per tick; 17,019 events in total.
- **The client keeps everything.** At tick 455 the four logs hold 8,249 (Pipeline), 3,681 (Books), 1,861 (Accounts) and 2,318 (Logs) lines, a payload copy of each line, 514 invoices and 496 settlements.
- **First opening of a section freezes the client.** 10.3 s for Pipeline, 4.9 s for Books, 2.8 s for Accounts, 2.1 s for Logs. A log in a section that was never shown queues every line and renders all of them when first shown. The cost grows linearly with ticks.
- **Memory is not the limit.** The process grows from 149 MB to between 163 MB and 293 MB. The cost is in rendering what is retained.
- **One cost does not depend on history.** The Books and Accounts summaries are rebuilt on every posting and transfer, about 11 times per tick. Ledger and container paths are written in brackets (`[Funds][OwnFunds][vendor_alpha]`), and the client renders them as markup. This took about 60% of client time in the profile, from tick 1.
- **The same cause is a display bug.** Bracketed path segments are missing from the summaries and partly missing from log lines.
- **Not measured:** the Obligations list with a busy agent selected. It is rebuilt in full on every invoice event, every settlement event and every snapshot.

Server side:

- `engine/pipeline/store.py` already writes pipeline events to SQLite. It is in memory, never pruned, has no reader, keeps a subset of each payload, and skips settlement demands, outcomes, messages and lifecycle events.
- `simulation.debug_history_max_ticks` and `simulation.debug_history_default_ticks` are validated and unused.
- Chapters `30`, `33`, `40`, `51`, `52` and `60` defer the debug history window until the pipeline emits detailed data. It does now.

## Decision

### Owner decisions (2026-12-25)

1. **The client truncates old events.** It holds only what can realistically be displayed.

2. **Balances survive truncation.** The client keeps the balances of accounts and of other buckets, whatever the depth of event history.

3. **The depth is configurable.** The default comes from the server's `simulation.debug_history_default_ticks`. The TUI accepts an override, `--history-ticks`.

4. **No client-side database.** Older events are kept by the server and are fetched through an API call for a period.

5. **Delivery is in three stages,** in order, one handoff each:
   - Stage 1 — bounded history in the TUI, client only (`82-tui-bounded-history-stage1-handoff.md`).
   - Stage 2 — server event history store, history endpoint and snapshot additions (`83-event-history-store-stage2-handoff.md`).
   - Stage 3 — the TUI reads history from the server (`84-tui-history-browse-stage3-handoff.md`).

### Architect-derived decisions (owner-reviewed 2026-12-25)

6. **The depth is counted in ticks, backed by a line cap.**
   - The window is the last `N` ticks. When tick `T` commits, entries of ticks `<= T - N` are dropped.
   - Each list also has a line cap, because lines per tick grow with the size of the world. The cap is a client setting, `--history-max-lines`.
   - The depth is set when the client starts. There is no control to change it during a session.

7. **Two kinds of entry are exempt from the tick window.**
   - An **open obligation**: an invoice that is payable and not settled as `paid`. It stays until it is closed, because it can still be acted on.
   - An **unread message**. It stays until it is read, or until the line cap removes it.

8. **Display work must not grow with elapsed ticks.**
   - The work for one event, for one tick and for showing a section depends on the window, never on how long the run has lasted.
   - A section that is not on screen may be rendered late, provided it is complete when shown.
   - Summary blocks and lists are refreshed once per tick, on the post-commit snapshot, and at once on an operator action.

9. **Payload text is displayed literally.** Identifiers, paths and free text from events are never interpreted as markup.

10. **The server records every stream event in full.**
    - One record per emitted event: a sequence number `seq`, the tick, the event name and the whole payload.
    - `state_snapshot`, `server_shutdown` and the `world_*` lifecycle events are not recorded.
    - The per-family tables of `engine/pipeline/store.py` are retired. They have no reader and drop fields.

11. **Server retention is `debug_history_max_ticks`.**
    - The store holds the in-progress tick and the last `debug_history_max_ticks` committed ticks. Older records are removed at tick commit.
    - The store is in memory, belongs to one world generation, and is emptied when a new world is initialized.
    - No file path is configured. Retention bounds the size.
    - The prototype always runs with this detailed window on. A switch between normal and debug play (`30-architecture.md`) stays deferred.

12. **`debug_history_default_ticks` is the client's default depth.** A client clamps its depth to `debug_history_max_ticks`, so a client never holds a window the server cannot refill.

13. **History is read with `GET /history/events`.**
    - Filters: tick range, event names, product.
    - Paged by `seq`. Records carry the same payloads as the live stream.
    - A range outside retention is not an error. The response states which ticks are retained.

14. **The snapshot carries the state a new client cannot rebuild from a window.**
    - History settings and the last `seq`.
    - Open obligations.
    - Ledger totals, and movement totals per container, accumulated by the engine since tick 0.
    - Every stream envelope carries `seq`.

15. **A client fills its window when it connects** (Stage 3). After a start or a reconnect it shows the last `N` ticks, not an empty log.

16. **Older history is reached by stepping back** (Stage 3). Each log section has **Older** and **Live** controls. The TUI has no control to jump to an arbitrary period; the endpoint serves any retained period to other tools.

Normative wording lives in `30-architecture.md`, `33-transaction-pipeline.md`, `40-yaml-config.md`, `51-api-contract.md`, `52-realtime-ui-protocol.md`, `60-screen-specs.md` and `12-ui-ux-spec.md`.

## Alternatives considered

- **A SQLite file in the client that the views read from.** Rejected by the owner (decision 4). It duplicates the server store, cannot cover the time the client was disconnected, and is outside the mandatory stack.
- **A write-only session recording file in the client.** Not chosen. The endpoint of decision 13 gives other tools the same data.
- **Truncating by line count only.** Rejected. A tick is the unit the operator reasons in and the unit the server retains.
- **Replaying the retained history on every stream connect.** Rejected. It puts the cost of a full window on every reconnect and mixes past and live events on one channel.

## Consequences

- **Positive:** the cost of running the TUI is set by the window, not by the length of the run. A restart is no longer a remedy the operator needs.
- **Positive:** a client that starts late or reconnects shows the same recent history as one that stayed connected (after Stage 3).
- **Positive:** the reserved `debug_history_*` keys get a meaning without a new config key or error code.
- **Positive:** determinism is unaffected. The store, the endpoint and the client window read simulation output; none of them feeds it.
- **Tradeoff:** events older than `debug_history_max_ticks` are gone. Raising the key is the remedy; memory grows with it.
- **Tradeoff:** the snapshot grows by the open obligations and the ledger totals.
- **Tradeoff:** Accounts movement totals and Books totals become engine state. Until Stage 3 the TUI still shows totals accumulated since it connected.
- **Tradeoff:** the `seq` field is added to the stream envelope. Clients that ignore unknown fields are unaffected.

## Relation to ADR-0005

- Stage 1 of this ADR changes the client only and may start at once.
- Stage 2 changes `engine/simulation/engine.py`, which Stage 1 of ADR-0005 also changes. It starts after that stage is committed.
- The stages of ADR-0005 add event and snapshot fields. The store keeps whole payloads, so it needs no change when they land.

## Open questions

1. A file-backed store, for history that outlives the server process.
2. Filters by simulation date and by agent on the history endpoint.
3. A download format for whole periods (for example JSON Lines).
4. A control to change the depth during a session, and a control to jump to a period.
5. The normal and debug play modes of `30-architecture.md`: whether normal play keeps no detailed window at all.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of decisions 6–16 | Project owner | Closed 2026-12-25. The owner accepted the decisions as written. |
| 2 | Deliver Stage 1 (`82`) | Claude | Delivered 2026-12-27 (`05b800c`), client only, with handoff `90`. Architect review accepted. Release notes: `docs/RELEASE-NOTES.md`. |
| 3 | Deliver Stage 2 (`83`), after Stage 1 of ADR-0005 is committed | Claude | Delivered 2026-12-27 (`195b834`, clarification `95f3f27`). Architect review accepted. Closed by the owner the same day. |
| 4 | Deliver Stage 3 (`84`) | Claude | Delivered 2026-12-27 (`30fde73`), client only. Architect review accepted. Closed by the owner the same day. ADR-0006 closed. |
| 5 | Measure the Obligations list with a busy agent selected, as part of Stage 1 acceptance | Claude | Closed 2026-12-27. Reference replay of handoff `82` (default config, 455 ticks in next-day mode, 123,971 events, about 272 per tick, fed to the real client at 120x36, depth 7, cap 2000), with `vendor_scheme` selected as creditor, issued: time to handle one tick (median of the five ticks ending at the point) 0.166 s at tick 20 and 0.184 s at tick 455, ratio 1.11; first show of a section at tick 20 / 455: Pipeline 2.82 / 2.42 s, Books 1.71 / 1.00 s, Accounts 0.97 / 0.82 s, Logs 0.46 / 0.45 s; the Obligations list held 16 rows at tick 20 and 20 at tick 455, 51 and 59 invoices in all (open ones plus closed ones inside the window). With the default selection the tick time was 0.097 / 0.092 s (ratio 0.95) and no first show took longer at 455 than at 20. The window holds about 1,290 Pipeline lines, 340 Books lines, 190 Accounts lines and 150 Logs lines at either point: the first show of Pipeline costs about 2.5 s because of those lines, not because of the run's length. Criteria 9–11 of handoff `82` hold. |
