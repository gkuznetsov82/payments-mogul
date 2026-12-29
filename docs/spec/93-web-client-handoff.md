# Web Client Handoff

**Status:** Delivered on `web-client` 2026-12-28 (`45f8113`). Not merged to `main`. Architect review the same day accepted the delivery with two follow-ups: disable commands while no stream is live, and move focus on a successful drill-through. ADR-0009 decisions 1–16 are accepted.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0009 and chapters `12`, `51`, `52`, `60`, `62` and `70`.

## Problem

The TUI is the only client that can watch and steer a running world. The browser UI required by the stack does not exist: `frontend/` is still the Vite starter, and the simulation server does not serve a UI.

## Scope

- Build the React app in `frontend/` with Vite.
- Serve the build from the simulation server at `GET /` and `/ui/`.
- Session: `GET /snapshot`, SSE `/events`, history fill, `seq` join, reconnect, lifecycle banners.
- Always-visible run strip: Pause, Resume, Next Day, speed, Reload, Shutdown, Exit, Reconnect.
- Operator sections that match today’s TUI: World, Pipeline, Books, Accounts, Obligations, Messages, Logs.
- Sub-tabs and snapshot-built scope selectors on World, Books and Accounts.
- Selected-row detail on every selectable list.
- Obligation actions: pay now, hold, release hold.
- Message filters, mark read, drill-through to Obligations.
- History window, fill on connect, Older / Live on Logs, Pipeline, Books and Accounts.
- World gates: onboarding, transacting, `DisableTx` / `EnableTx`.
- Industrial tokens from `62`.
- Frontend tests and a server test that `GET /` serves the UI or the missing-build page.
- Release notes.

Work is committed on branch `web-client`. Specs stay on `main`.

Read first:

- `72-adr/0009-web-client-primary-ui.md`
- `12-ui-ux-spec.md` §Web client, §Simulation controls, §Realtime robustness
- `51-api-contract.md` §Web client serving, §Event history query
- `52-realtime-ui-protocol.md` §Event history, §Shutdown and reconnect, §Manual reconnect, §Message and action acknowledgement contract
- `60-screen-specs.md` §Web client, Views A–F, §TUI history window, §Section layout, §Selected-row detail
- `62-design-tokens.md` §Web client tokens
- `70-test-strategy.md` §Web client

## Must not change

- Simulation rules, configs, validation codes, and API request or response shapes, other than serving the built UI.
- The TUI. This handoff does not edit `client/`.
- World Builder.
- Charts. Recharts stays unused in this handoff.
- CORS. Same origin is the contract.
- Filters, compare-by-tick, hierarchical expand/collapse, and a dedicated intent-trace view. Those stay later web work.

## Acceptance criteria

1. `npm run build` in `frontend/` produces a production build. The simulation server serves `GET /` as that UI when the build is present. Built assets load from `/ui/`. API routes keep their current paths and responses.
2. When the build is absent, `GET /` returns a page that names the build command. API routes still work.
3. Opening `/` connects to the same origin: `GET /snapshot`, then `GET /history/events` for each windowed section, then SSE `/events`. An event is applied once. No event between the fill and the live stream is skipped. A history response for another `world_generation` is discarded and the snapshot is read again.
4. The run strip shows `tick_id`, `simulation_date`, `default_currency`, `run_mode`, speed, and the intake or processing countdown from the single-budget rule in `12`. Pause, Resume, Next Day, speed `1×` / `2×` / `3×`, Reload and Shutdown call the existing control endpoints and reflect the returned `run_mode` and `effect`. Next Day is enabled only while paused.
5. Pause pending, `pause_cancelled`, `world_restarting`, `world_restarted`, and `server_shutdown` follow `12` and `52`. Expected close after `server_shutdown` is not shown as a transport error. Reconnect is available whenever no stream is live, sends no control command, and rebuilds from a new snapshot.
6. Exit disconnects this browser session, sends no reload or shutdown, and leaves Reconnect available. The server may keep running.
7. World has sub-tabs Summary, Agents, Pops and Controls. Summary shows simulation context, world totals the snapshot and last `tick_committed` support, and the `MAL` row. Agents shows one vendor or `MAL` chosen from the snapshot, with the View A product fields the snapshot carries. Pops shows one Pop and its instrument links, including the View A Pop fields the snapshot carries. Controls sends `OpenOnboarding`, `CloseOnboarding`, `OpenTransacting`, `CloseTransacting`, `DisableTx` and `EnableTx` with an explicit target. `DisableTx` and `EnableTx` stay disabled until a creditor product and a counterparty are selected. `MAL` is not a counterparty option.
8. Pipeline lists `transaction_intent_event`, `fee_accrual_event`, `invoice_transaction_event` and `settlement_demand_event`. A selected line shows the full payload. Lines that share a `root_intent_id` show that id.
9. Books has Ledgers and Movements. Ledgers shows `ledgers[]` for All or one product. Movements shows `posting_entry_event` and `settlement_resolution_event`. Totals come from the snapshot.
10. Accounts has Balances and Movements. Balances shows `containers[]` with authoritative `current_balance` separate from `movement_net`, scoped by All or one product, and by All Pops or one Pop when that product has Pop-scoped rows. Movements shows `value_transfer_event`.
11. Obligations lists open obligations from `obligations[]`, scoped by agent, creditor or debtor, and issued or received, using the same party rules as today’s TUI. Pay now, hold and release hold act on the selected invoice or settlement demand through `/actions/pay_now`, `/actions/hold` and `/actions/release_hold`. A non-payable advisement exposes no payment action. Held items are marked. The detail pane shows the invoice and `last_resolution` when one exists.
12. Messages lists `operator_message_event` items with severity, agent and unread filters. Mark read is client-local. Drill-through opens Obligations with the correlated entity selected. Message rows have no payment actions.
13. Logs lists the lifecycle, command, outcome, message, acknowledgement and speed events named in `60` §Web client. Each windowed list keeps the last `debug_history_default_ticks` ticks, clamped to `debug_history_max_ticks`, and a line cap of 2000. Older fetches the previous `N` ticks for that section’s event names and places them above. Live drops fetched blocks. Older is disabled, with the reason visible, when the server retains nothing older or the line cap is reached.
14. Every selectable list has a detail pane. The pane shows the event or record fields as literal `key: value` text. A client notice with no stream payload says so. With no row selected, the pane says that no row is selected.
15. Current state comes from the snapshot. The client does not accumulate balances, obligations or ledger totals from events. A snapshot field is shown when present and omitted when absent. A world reset clears sections, selectors, fetched blocks and message read state.
16. No vendor, product or Pop id is written into the client. Selectors are built from the snapshot.
17. The page uses the web tokens in `62`: dark industrial palette, monospace type, sharp borders. Counts render as integers. Amounts render with currency and `amount_scale_dp`. Payload text is never treated as markup.
18. Keyboard can reach the run strip, section switcher, selectors, lists and action buttons. Focus is visible. `1`–`7` switch World, Pipeline, Books, Accounts, Obligations, Messages and Logs.
19. `frontend` tests cover criteria 3–16 and 18 with mocked `fetch` and `EventSource`. A pytest covers criterion 1 or 2 against the FastAPI app. The existing Python test suite still passes.
20. Release notes record the handoff. The Agency Boundary Audit of ADR-0003 still passes: the client generates no economic intent.

## Out of scope

- Charts.
- New history filters, compare-by-tick, hierarchical expand/collapse, dedicated intent-trace view.
- Slimming the TUI.
- CORS, a required Vite dev server, save/load, player chrome.
- Handoff `92` implementation. Show ADR-0008 fields when the snapshot carries them.

## Review follow-ups (2026-12-28)

The delivery note is `docs/93-web-client-delivery-note.md` on `web-client`. Specs stay on `main`. The delivery note stays on `web-client`.

Required before merge:

1. While no stream is live, disable run-strip commands, gate commands, obligation actions and Older. Exit and Reconnect stay available. Do not present a stale `running` mode as live.
2. A successful Messages drill-through moves keyboard focus to the Obligations list.

Also required when `web-client` absorbs handoff `92` from `main`:

3. Accounts, one Pop selected: show rows whose `pop_id` or `holder_id` is that Pop, and rows that name no Pop. Hide another Pop's rows. Issuer claim rows stay visible.

Confirmed as built: `GET /snapshot` `last_event_seq` is the live counter; View D roll-ups and mismatch highlighting stay out of this handoff; Obligations and Messages list vendors, `MAL` and Pops; obligation actions address the invoice; a drill-through miss stays in Messages; a filter-hidden selection returns; Controls start unselected; `null` counts as absent.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Work on branch `web-client`. Read the updated specs from `origin/main`: `CLAUDE.md`, `docs/spec/93-web-client-handoff.md`, and the chapters listed under Read first. Merge or rebase current `main` into `web-client` so the client sees handoff `92` snapshot fields. Do not copy spec files onto `web-client` as a substitute for that merge.

Apply the three review follow-ups in that handoff: disable commands while no stream is live; move focus to the Obligations list after a successful drill-through; scope Accounts holder rows as `60` §Scope selectors now states. Keep the confirmed behaviors. Do not add charts, CORS, or new observability. Do not change simulation rules or the TUI. Do not merge to `main`.

Commit on `web-client` and push `origin/web-client`. If a follow-up needs behavior these specs do not describe, stop and name the chapter and section.
