# Screen Specifications

**Status:** Draft

## Purpose

Per-screen UI blueprint: components, data bindings, states.

**Cross-references:** simulation controls and control panel **`12-ui-ux-spec.md`**; realtime **`52-realtime-ui-protocol.md`**.

---

## Contents (to complete)

- **Text simulation shell** — **Pause**, **Resume**, **Next Day**, speed controls, **Shutdown**, and **Exit**; current tick id and run state in text.
- **Text simulation shell** — must also show current `simulation_date` and active currency context (at minimum `default_currency`).
- **Text intake status line** — show lifecycle phase in text:
  - `intake_window_opened`
  - `pause_requested` (pause pending until current tick commits)
  - `pause_cancelled` (pending pause cancelled by Resume; run state returns to running)
  - `intake_window_closed`
  - `user_inputs_processed`
  - `tick_committed`
- **Text command input panel** — split controls into:
  - world controls: `ReloadConfigAndRestartWorld`, `ShutdownServer`,
  - client session controls: `ReconnectClient`, `ExitClient`,
  - agent controls: onboarding/transacting commands with explicit agent/product target selection.
- **Text client exit** — `ExitClient` leaves the TUI, restores the terminal, and does not call reload or shutdown APIs. After exit, the operator is back at the shell in the same terminal window. `ExitClient` is available in every run mode, including `shutting_down` and `offline`.
- **Text client reconnect** — `ReconnectClient` follows **`52-realtime-ui-protocol.md`** §Manual reconnect.
  - Control: a button labeled **Reconnect** in the lifecycle banner row, not the run-controls strip. It is visible only while no event stream is live, and disabled while an attempt is in progress (status shows that it is connecting).
  - Shortcut: **`Ctrl+O`**, listed in the footer. It works from any section and focus position.
  - The banner is shown whenever the button is, including after an unexpected stream loss. The offline message names both ways to act, for example: `Server offline (will not restart). Press Ctrl+O or Reconnect.`
  - The button is keyboard reachable in all viewport classes.
- **Text command log** — append `command_ack` events with accepted/rejected and target tick fields.
- **Text outcome log** — append `action_outcome` lines for onboarding/transact request/decision results.
- **Text log copyability requirement** — operator-visible logs (command, lifecycle, pipeline, books/accounts movement logs) must be selectable and copyable with standard keyboard flow (including Ctrl+C) so errors can be extracted verbatim.
- **Text log resilience requirement** — rendering of command acknowledgements and lifecycle lines must not raise UI type/runtime errors; log surfaces must keep accepting new lines after command events.
- **Text snapshot block** — latest post-commit values for key pop/vendor/product counters and gates.
- **Text snapshot block** — must show:
  - `simulation_date`
  - `scenario_start_date_resolved`
  - `default_currency`
  - amount values with explicit currency label (not unlabeled numerics).
- **Numeric presentation rule** — render population/transaction counts as whole numbers (no fractional display); render amounts with configured decimal scale.
- **Text lifecycle banner** — show `world_restarting`, `world_restarted`, and `server_shutdown` transitions so stream disconnect is not surfaced as an unexplained error.
- **Text reconnect status** — display countdown to reconnect using server hint when `server_shutdown.reconnect_after_ms` is provided.
- **History window** — the TUI holds a bounded window of recent events (**§TUI history window**, **ADR-0006**). The depth is set when the client starts; no control changes it during a session.

---

## TUI observability views (required for pipeline readiness)

Text-first presentation remains valid, but operator workflow must include focusable views (tabs or equivalent panes) that expose pipeline and accounting state.

### View A — World overview (comprehensive)

- Purpose: quickly assess world-wide health and per-agent/per-product status.
- Required blocks:
  - world summary totals (population, onboarded, transact requested/succeeded/failed),
  - vendor/agent roster with role labels (issuer, scheme, processor, other),
  - per-product status row (attached `pipeline_profile_id`, control gates, region, operational status),
  - simulation context (`tick_id`, `simulation_date`, mode, speed, default currency).
- Required interactions:
  - keyboard navigation across vendor -> product hierarchy,
  - expand/collapse for per-product detail,
  - quick jump to fee/transaction/ledger views for selected product.

#### View A additions by stage of ADR-0005

Each applies when its stage is delivered. Field sources: **`52-realtime-ui-protocol.md`**.

- **Stage 2:** per-product row shows authorized and cleared totals side by side; channel rows show the message pattern and open authorizations; instrument rows show the held amount.
- **Stage 3:** Pop block shows own funds and, per instrument, balance and available balance; instrument rows show total customer balance; world summary shows income, loaded and withdrawn amounts for the tick.
- **Stage 4:** a `MAL` (Market At Large) row is shown apart from the vendor roster, with its population share and absorbed spend; it has no gates and no drill-down.
- **Stage 5:** Pop block shows share of wallet per instrument and for `MAL`; the `MAL` row no longer shows a population share. Per instrument, the Pop block shows active and dormant counts. A spend line in the pipeline log shows category, presence and geography, and MCC once the channel has coded it. The Obligations view lists the Stage 5 funding and `MAL` settlement demands. A `Load` line names the funding rail.

No stage adds a view or a key binding.

### View B — Pipeline activity (fees / transactions / value transfers)

- Purpose: verify transactional flow and fee lifecycle in execution order.
- Required stream/log groups:
  - transaction intents (incoming/outgoing, source product, destination role/product),
  - original incoming intents and routed derivatives shown together with shared correlation key,
  - fee accrual records (fee id, beneficiary role/product, amount components),
  - settlement-demand accrual records (creditor/debtor role, amount, category),
  - value transfer records (source/destination container refs, amount, value date).
- Required columns/fields:
  - `tick_id`, `simulation_date`, `product_id`, `pipeline_profile_id`,
  - `trigger_id` / `intent_id` / `root_intent_id` / `fee_id`,
  - `value_date_policy` + offset and resolved due date,
  - status (`accrued`, `executed`, `failed`).
- Required interactions:
  - filter by product, counterparty role, fee id, date range,
  - phase-order sort (intent -> fee -> posting -> transfer),
  - drill from one row into linked downstream records,
  - selectable log row with detail panel (full event payload) so row text stays compact.

### View C — Books (ledger hierarchy)

- Purpose: accounting-first view of hierarchical ledger balances and movements.
- Required blocks:
  - hierarchical books tree (group -> product -> sub-account),
  - ledger movement table (debit/credit entries by ledger ref/path),
  - aggregate roll-ups converted to default currency for display.
- Required interactions:
  - compare-by-tick and compare-by-date modes,
  - expand/collapse by hierarchy level,
  - jump from aggregate line to contributing posting rows,
  - selectable movement row with detail panel (full posting payload).

### View D — Accounts (value containers)

- Purpose: operational-funds view of container balances and value movement.
- Required blocks:
  - value-container hierarchy by owner/product/counterparty where applicable,
  - value-container movement table (transfers by container ref/path),
  - aggregate roll-ups converted to default currency for display.
- Balance presentation requirement:
  - Accounts must show authoritative container `current_balance` (from state/snapshot balance data) separately from movement-derived net (`movement_net`) for the selected range.
  - Movement net is diagnostic and must not be presented as the authoritative current balance.
- Required interactions:
  - compare-by-tick and compare-by-date modes,
  - highlight mismatches (`unmapped`, `unbalanced`),
  - jump from account line to contributing transfer rows,
  - selectable movement row with detail panel (full transfer payload including source/destination owner context).

### View E — Obligations (invoices and settlement demands)

- Purpose: operational management of payables/receivables and settlement-demand lifecycle.
- Required controls:
  - agent selector dropdown (required scope selector for this view),
  - role-side switch (`creditor` | `debtor`) for selected agent perspective,
  - queue switch (`issued` | `received`) for selected role-side.
- Required blocks:
  - invoice list (category-aware: `fee` vs `settlement_demand`) with lifecycle dates (`accrual_date`, `invoice_issue_date`, `payment_due_date`),
  - settlement-demand list with same date semantics and status/residual fields.
- Required actions (entity-bound):
  - `pay_now`, `hold`, `release_hold` on selected `invoice_id` / `settlement_demand_id`.
- Required interaction behavior:
  - selecting an agent and switching creditor/debtor perspectives must re-scope both invoice and settlement-demand lists,
  - `issued` and `received` lists must be available from both perspectives where data exists,
  - list must be vertically scrollable with consistent styling semantics used in other movement/event views (status color tags, selected-row highlight),
  - list rows must support horizontal overflow handling (horizontal scroll or equivalent) for long IDs/details without truncating critical identifiers,
  - if no actionable entity is selected, obligation action controls must be visibly disabled.

### View F — Messages

- Purpose: operator attention queue for informational/warning/critical system messages.
- Required blocks:
  - message list with `message_id`, `severity`, `message_type`, `agent_id`, timestamp, and correlation fields (`invoice_id` / `settlement_demand_id` when present),
  - message detail panel for selected item.
- Required filters:
  - severity,
  - agent,
  - unread/all.
- Required interactions:
  - mark message as read,
  - drill-through from correlated message to Obligations view with referenced entity pre-selected.
- Action boundary:
  - payment/control actions must not execute from message rows,
  - Messages view is informational/navigation-only; actions remain entity-bound in Obligations.
- Control behavior:
  - message controls are selection-scoped (operate only on selected `message_id`),
  - controls requiring correlated entity must be disabled when selected message has no `invoice_id`/`settlement_demand_id`.

### Minimum navigation contract

- Views must be keyboard-switchable as primary sections (tabs or equivalent).
- Baseline required sections:
  - `Run` (timing controls always visible in this section/header region)
  - `World`
  - `Pipeline`
  - `Books`
  - `Accounts`
  - `Obligations` (agent-scoped invoices and settlement demands; issued/received, creditor/debtor views)
  - `Messages` (operator attention queue with correlation drill-through)
  - `Logs` (command/outcome/event stream; not required to be always visible).
- If viewport is constrained, section switching may become paged, but all required sections remain reachable.

This prototype UI remains text-first and does not require graphical chart rendering for this phase gate.

---

## TUI history window (ADR-0006)

**Binding:** required (**`72-adr/0006-bounded-client-history-and-server-event-history.md`**). Stage 1 rules apply now. Stage 2 and Stage 3 rules apply when their handoffs (**`83`**, **`84`**) are delivered. Protocol side: **`52-realtime-ui-protocol.md`** §Event history.

### What the client holds

| Kind | Examples | Rule |
|---|---|---|
| Current state | World blocks, gates, container `current_balance` | Replaced by each snapshot. Never accumulated. |
| Running totals | Books net per ledger path, Accounts `movement_net` per container | One entry per path. Not subject to the window. |
| Windowed history | Lines of the Logs, Pipeline, Books and Accounts lists and their detail payloads; closed obligations; read messages | Last `N` ticks. |
| Exempt entries | Open obligations; unread messages | Kept until closed or read. |

- **Window.** When tick `T` commits, the client drops every windowed entry of a tick `<= T - N`.
  - An event belongs to its `tick_id`.
  - A line with no tick (command acknowledgements, connection and client notices) belongs to the tick that was current when it was written.
- **Line cap.** Each list holds at most `--history-max-lines` lines (default `2000`). When the cap is reached, the oldest lines go first, even inside the window.
- **Open obligation.** An invoice that is payable and has no settlement with `final_status = paid`.
  - It is never dropped by the window or by the cap.
  - A closed obligation belongs to the tick that closed it: the tick of the `paid` settlement, or the issue tick when `payable = false`.
- **Unread message.** Never dropped by the window; dropped by the cap only, oldest first. The Messages list is bounded by that cap. A read message belongs to the tick in which it arrived.
- **Detail payloads** are dropped together with their lines.
- A world reset (restart, reload, reconnect after `server_shutdown`) still clears everything, as before.

### Depth

- `--history-ticks N` (`integer`, `>= 1`) sets the depth. An invalid value stops the client at startup with a usage error.
- **Stage 1:** the default is `7`.
- **Stage 2:** the default is `config.debug_history_default_ticks` from the snapshot. A depth above `config.debug_history_max_ticks` is clamped to it, and the client logs the clamp.
- Each windowed list states the depth and that older entries are not held.

### Display rules

- **Bounded work.** The work to handle one event, to complete one tick and to show a section depends on the window. It must not grow with the number of ticks the client has received.
- **Sections not on screen** may be rendered late. A section is complete and current when it is shown.
- **Once per tick.** World blocks, the Books and Accounts summaries and the Obligations and Messages lists are refreshed once per tick, on the post-commit snapshot. A filter change, a selection and an operator action refresh the affected block at once.
- **Stable lists.** A refresh does not change the selected row and does not move the scroll position, unless the selected row left the list.
- **Selection follows the line.** When older lines are dropped, a selection or cursor in a log stays on the same line and its detail pane stays correct. If the selected line is dropped, the selection clears and the detail pane shows no selection.
- **Literal text.** Identifiers, ledger and container paths and other payload text are shown exactly as received. Brackets and other characters in them are never treated as markup.
- **Copy** covers what the client holds. It keeps working for a log in a section that was never shown.

### Stage 3 — history from the server

- **State from the snapshot.** The Obligations list takes open obligations from `obligations[]`. Books totals come from `ledgers[]`, and Accounts movement totals from `containers[]`. The client no longer accumulates these from events.
- **Fill on connect.** After the first connect and after every reconnect, the client fills its window from `GET /history/events` before it shows live events. No event appears twice and none is missing between the fill and the live stream.
- **Older / Live.** Each of the Logs, Pipeline, Books and Accounts sections has two controls.
  - **Older** fetches the block of `N` ticks before the oldest tick held by that section and places it above. It is disabled, with a visible reason, when the server retains nothing older.
  - **Live** drops what **Older** fetched and returns the section to the window.
  - While a section holds fetched blocks, the tick window does not trim that section. The line cap still applies, oldest lines first.
  - When the cap is reached, **Older** is disabled until **Live** is used.
  - Both controls are keyboard reachable. Fetched lines are selectable and show their payload in the detail pane like live lines.
- A failed fetch is logged with its reason. The section keeps what it showed.
- The TUI has no control to jump to an arbitrary period.

---

## TUI layout parameters (required)

- **Baseline target size:** `120x36` (columns x rows).
- **Status/header row:** fixed top row; must always remain visible.
- **Main area split (baseline):**
  - top run-controls strip remains visible (Pause/Resume/Next Day/speed + Reload + Shutdown + Exit + tick/date),
  - active section content consumes remaining viewport,
  - logs are hosted in dedicated `Logs` section/tab.
- **Logs section sizing:**
  - minimum visible event list height: `12` rows,
  - must be vertically scrollable.
- **Structured detail pane requirement:**
  - Logs/Pipeline/Books/Accounts event lists must support selected-row detail rendering in a dedicated pane/region.
  - Compact row text should prioritize scanability; full payload should be available only in the detail pane.

### Responsive behavior by viewport

- `>=120x36`: tabbed/sectioned layout with always-visible run-controls strip and full section content.
- `100x28` to `119x35`: keep sectioned layout; collapse low-priority blocks and allow content scrolling.
- `80x24` to `99x27`: compact sectioned layout; prioritize run controls and current section data with explicit paging hints.
- `<80x24`: compact fallback mode with explicit warning; run controls and **Exit** remain visible and sections become paged.

### Accessibility and operability constraints

- Active section content and logs view are independently focusable scroll regions.
- If any control group overflows, render visible scroll hints (`more above/below` or equivalent indicator).
- Tab order priority: run controls -> section switcher -> active section controls -> active section content.
- `ShutdownServer` must be keyboard reachable in all viewport classes.
- `ExitClient` must be keyboard reachable in all viewport classes.
- `ExitClient` must be discoverable without prior knowledge of framework defaults: the TUI must show a labeled **Exit** control and a visible shortcut hint.
- Activating `ExitClient` must not require closing the terminal window.

### Tick timing display contract

- Status line countdown must reflect one tick budget:
  - intake phase countdown: remaining `intake_window_ms` slice (speed-adjusted),
  - processing phase countdown: remaining `tick_wall_clock_base_ms - intake_window_ms` slice (speed-adjusted).
- Do not display intake and full tick as additive independent waits.

### Date/currency display contract (prototype extension)

- Status/header row should include `simulation_date` beside tick id/run mode.
- Amount-bearing lines in event log and state blocks should render either:
  - `<amount> <currency>`, or
  - money-object equivalent formatting.
- Scalar-amount fallback behavior is intentionally not part of v2 foundations; realtime/API payloads must provide money-object currency context.
