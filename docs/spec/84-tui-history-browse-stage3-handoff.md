# TUI History Browse Stage 3 Handoff

**Status:** Ready for implementation. Stage 2 of **ADR-0006** (`83`) was delivered on 2026-12-27 (`195b834`, clarification `95f3f27`) and closed the same day. The owner reviewed decisions 15–16 on 2026-12-25.
**Binding level:** Process-binding handoff; behavior is governed by chapters `51`, `52` and `60`.

## Problem

After Stage 2 the server keeps recent history and the state a new client needs, but the TUI does not read them:

- A client that starts or reconnects shows empty logs until new events arrive.
- Obligations issued before it connected are missing from the Obligations list and cannot be acted on.
- Books totals and Accounts movement totals count only what the client saw.
- Events that left the window cannot be looked at again.

## Scope

Client only: `client/tui.py`, `client/widgets.py` and `tests/test_tui.py`. No engine or API change.

- Obligations, Books totals and Accounts movement totals taken from the snapshot.
- The window filled from the server on connect.
- **Older** and **Live** controls in the Logs, Pipeline, Books and Accounts sections.

Read first:

- `72-adr/0006-bounded-client-history-and-server-event-history.md`
- `60-screen-specs.md` §TUI history window — "Stage 3 — history from the server"
- `52-realtime-ui-protocol.md` §Event history — "Client use of history (Stage 3)", "Sequence numbers" and "Snapshot additions"
- `51-api-contract.md` §Event history query

## Must be retired

- Accumulation of open obligations, Books totals and Accounts movement totals from stream events in the client. The snapshot is their only source.

## Must not change

- The window, cap and display rules delivered in Stage 1, and the Stage 2 depth and clamp.
- The section layout, scope selectors, detail panes and click-to-select delivered with handoffs `90` and `82`.
- Reconnect and exit behavior (`76-tui-reconnect-handoff.md`). A client still holds at most one event stream.
- The actions on obligations and what they send.
- The engine, the API and the configs.

## Notes on the current client

Observations, offered as orientation. They are not requirements.

- `_sse_worker` opens the stream and then schedules `_refresh_snapshot`. Events may arrive before the snapshot does.
- `_record_book_movement` and `_record_account_movement` build the totals that the snapshot now supplies.
- `_invoices` and `_resolutions` feed the Obligations list, the action buttons and the drill-through from Messages.
- Each section already maps event names to its list; the same mapping selects the `event` filter for a fetch.
- Read state of a message is client-local. It is not in any server payload.
- `last_event_seq` is the highest `seq` already reflected in the snapshot. A recorded event with a higher `seq` is not yet in that snapshot. After a reload the snapshot inside `world_restarted` carries `0`; the `state_snapshot` that follows carries the `seq` of `world_restarted`.
- `GET /history/events` pages by `seq`. A fill or an **Older** fetch follows `next_after_seq` until it is null.
- The Stage 1 performance test currently replays 152 ticks. Criterion 18 restores the handoff `82` reference of at least 455 ticks.

## Acceptance criteria

### State from the snapshot

1. A client that connects at tick `T` lists every open obligation of the world, including those issued before it connected, and can act on them.
2. The Books totals and the Accounts movement totals of a client that connects at tick `T` equal those of a client connected since tick 0.
3. An obligation on hold is shown as held after a reconnect.
4. A closed obligation of the last `N` ticks is listed after a connect at tick `T`. An open obligation comes from `obligations[]`, whatever its age.

### Fill on connect

5. A client that connects at tick `T` with depth `N` shows, in each windowed list, the lines of the last `N` ticks that the server retains. Messages of those ticks are filled as well.
6. With the simulation running during the connect, every event appears exactly once and in `seq` order: none is duplicated and none is missing between the fill and the live stream. The client uses `last_event_seq` as the join: a recorded event with `seq` `<= last_event_seq` is already reflected in the snapshot, and a live event already applied is not applied again.
7. After an unexpected stream loss and a reconnect to the same world, the lists are complete for the window, with no duplicate line.
8. After a reconnect that follows `server_shutdown`, or a change of `world_generation`, nothing of the previous world remains. A history response whose `world_generation` differs from the snapshot is discarded, and the snapshot is read again.
9. If the history request fails, the client logs the reason, keeps the live stream and shows what it has.
10. Messages filled from history are unread.

### Older / Live

11. **Older** places the block of `N` ticks before the section's oldest held tick above the existing lines, in order, using only that section's event names.
12. **Older** is disabled, with a visible reason, when `retained_from_tick` shows nothing older, and when the line cap is reached.
13. **Live** removes the fetched blocks and returns the section to the window.
14. While a section holds fetched blocks, the tick window does not trim it; the line cap does, oldest lines first.
15. Fetched lines can be selected and copied, and show their payload in the detail pane.
16. Both controls are keyboard reachable at `120x36` and in the compact layouts. The run-controls strip is unchanged.
17. Using **Older** in one section does not change the other sections.

### Bounded work

18. Criteria 9–11 of handoff `82` still hold with the fill on connect in place. The reference is a replay of at least 455 ticks, as handoff `82` wrote it.
19. The client does not block for input while a fill or an **Older** fetch is in progress.

### Delivery

20. No file under `engine/` or `configs/` changes. The full test suite passes.
21. Tests cover criteria 1–19.
22. `CLAUDE.md` is updated where it describes the client.

## Out of scope

- A control to jump to an arbitrary tick or date period.
- Export of history to a file from the TUI.
- Browsing closed obligations or read messages older than the window.
- Persisting message read state.
- **Older** / **Live** on Messages or Obligations.
- The web UI.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/84-tui-history-browse-stage3-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Take open obligations, Books totals and Accounts movement totals from the snapshot. Fill the window from `GET /history/events` on connect and on reconnect, and join the fill to the live stream by `seq` and `last_event_seq`. Add **Older** and **Live** to Logs, Pipeline, Books and Accounts. Do not change the engine, the API or the configs. Keep the Stage 1 window, the Stage 2 depth and clamp, the handoff `90` layout, and click-to-select.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
