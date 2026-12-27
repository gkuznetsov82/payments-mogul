# TUI Bounded History Stage 1 Handoff

**Status:** Delivered 2026-12-27 (`05b800c`), with handoff `90`. **ADR-0006** was accepted on 2026-12-25, and the owner reviewed decisions 6–9 the same day. The architect review accepted the recorded reference replay in ADR-0006 follow-up 5 and the delivery note of 530 passed. Opening Pipeline still takes about 2.5 seconds; that cost is the window, and it does not grow with the run.
**Binding level:** Process-binding handoff; behavior is governed by chapters `12`, `52` and `60`.

## Problem

The TUI keeps every event it receives. In a long run it stops responding: at tick 455 of the default config, opening a section for the first time blocks the client for up to 10 seconds. Restarting the client is the only remedy today.

Stage 1 bounds what the client holds and what it renders. It needs no server change. Stage 2 (handoff `83`) adds the server event history, and Stage 3 (`84`) lets the TUI read it.

## Scope

Client only: `client/tui.py`, `client/widgets.py` and `tests/test_tui.py`. No engine, API or config change.

- A history window counted in ticks, with a line cap.
- Open obligations and unread messages exempt from the window.
- Display work that does not grow with elapsed ticks.
- Payload text displayed literally.
- The `--history-ticks` and `--history-max-lines` options.

Read first:

- `72-adr/0006-bounded-client-history-and-server-event-history.md`
- `60-screen-specs.md` §TUI history window — "What the client holds", "Depth" (Stage 1 line) and "Display rules"
- `52-realtime-ui-protocol.md` §Event history — "Client rule (Stage 1)"
- `12-ui-ux-spec.md` — History window

## Must not change

- The sections, their key bindings and the run-controls strip.
- Reconnect, exit and world-reset behavior (`76-tui-reconnect-handoff.md`).
- Line selection, copy and the detail panes, other than the rules in `60` §TUI history window.
- What each event line shows, other than bracketed text now appearing in full.
- Any server behavior. The client sends no new request in this stage.

## Notes on the current client

Observations from reading and profiling `client/`, offered as orientation. They are not requirements.

- The four `SelectableRichLog` widgets are created without a line limit.
- A log in a section that has never been shown has no size. Every write to it is queued and rendered when the section is first shown. This is the 10-second block.
- `_log_payloads` mirrors log lines by index, and `SelectableRichLog.cursor_line` is a line index. Dropping old lines shifts both.
- `_refresh_obligations` removes and re-creates every row on each `invoice_transaction_event`, each `settlement_resolution_event` and each snapshot. `_refresh_messages` does the same on each message.
- `_render_books_tree` and `_render_accounts_tree` run on every `posting_entry_event` and `value_transfer_event`, about 11 times per tick.
- Ledger and container paths look like `[Funds][OwnFunds][vendor_alpha]`. The summaries and the logs render text as markup, so the segments are consumed as tags. Each unknown tag also costs a style lookup; this was about 60% of client time in the profile.
- `_invoices`, `_resolutions` and `_messages` are never trimmed.
- `_log_to_plain_text` reads queued writes of a log that has never been shown; `test_tui_copy_focused_log_handles_deferred_content` covers it.
- The default Obligations agent is the first vendor id in sort order (`vendor_acquirer_row`), which has no invoices. `vendor_scheme` as creditor has about 485.

### Reference replay

The measurements in ADR-0006 came from this method. It is a suggested basis for the tests of criteria 9–11.

1. Build a `SimulationEngine` from `configs/prototype_v3_runtime_example.yaml`, subscribe to it, and step it with `_run_one_tick(next_day_mode=True)`. Collect the envelopes of each tick.
2. Run `MogulApp` under `run_test(size=(120, 36))` with the event stream worker and the snapshot poll disabled.
3. Feed each tick's envelopes to `on_server_event`, then let the app settle.

## Acceptance criteria

### Window

1. With depth `N`, after tick `T` commits, no list line and no detail payload of a tick `<= T - N` is held. This holds for the Logs, Pipeline, Books and Accounts lists.
2. No list ever holds more lines than the line cap.
3. An obligation that is payable and not settled as `paid` stays listed and actionable after its issue tick leaves the window. It leaves once the tick that closed it is outside the window.
4. An unread message stays listed after its tick leaves the window. A message marked read leaves once its tick is outside the window. The Messages list never holds more lines than the line cap; when the cap is reached, the oldest messages leave first, unread or not.
5. Container balances, the Books totals and the Accounts movement totals are the same as with an unlimited window.
6. Each windowed list states the depth and that older entries are not held.

### Options

7. `--history-ticks` and `--history-max-lines` set the depth and the cap. Without them the depth is `7` and the cap is `2000`.
8. A value below `1`, or one that is not an integer, stops the client at startup with a usage error.

### Bounded work

Criteria 9–11 use the reference replay, or an equivalent stream of at least 455 ticks, with the default depth.

9. The time to handle one tick at tick 455 is at most twice the time at tick 20.
10. The time to show a section for the first time at tick 455 is at most twice the time to show that section for the first time at tick 20. This holds for each of Pipeline, Books, Accounts and Logs.
11. Criteria 9 and 10 also hold with `vendor_scheme` selected as creditor in Obligations.
12. After a tick's events and its snapshot, the World blocks, the Books and Accounts summaries and the Obligations and Messages lists reflect every event of that tick.
13. A filter change, a selection and an operator action update the affected block without waiting for the next tick.

### Display

14. A ledger path and a container path with brackets, for example `[Funds][OwnFunds][vendor_alpha]`, appear in full in the Books and Accounts summaries, in the log lines and in the detail panes.
15. A refresh of the Obligations or Messages list keeps the selected row and the scroll position, unless the selected row left the list.
16. With a line selected in a log, dropping older lines leaves the selection on the same line and the detail pane on the same payload. When the selected line is dropped, the selection clears and the detail pane shows no selection.
17. Copy returns the held lines of a log, including for a log in a section that was never shown.

### Delivery

18. A world restart, a reload and a reconnect after `server_shutdown` clear all held state, as before.
19. No file under `engine/` or `configs/` changes. The full test suite passes.
20. Tests cover criteria 1–18.
21. The usage text at the top of `client/tui.py` names the two options.
22. The result for criterion 11 is recorded against follow-up 5 of ADR-0006.

## Out of scope

- Reading older events from the server, and filling the window on connect (Stage 3).
- Taking the default depth from the server (Stage 2).
- A control to change the depth during a session.
- New sections, filters or key bindings.
- The web UI.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
