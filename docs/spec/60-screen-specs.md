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
  - agent controls: onboarding/transacting commands with explicit agent/product target selection, and `DisableTx` / `EnableTx` with an explicit creditor product and one counterparty.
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
- **ADR-0008:** Pop block shows cash-in-hand, bank claim, and own funds. A `Load` line names the custodian when the Pop has one. Accounts shows custodian cash, issuer customer-funds cash, and one deposit row per `(holder_id, claim_ref)`.

No stage of ADR-0005 adds a view or a key binding. Section layout for a growing world is **§Section layout**.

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
  - invoice list (category-aware: `fee` vs `settlement_demand`) with lifecycle dates (`accrual_date`, `invoice_issue_date`, `payment_due_date`). A penalty invoice is a fee invoice and is listed with the other fees,
  - settlement-demand list with same date semantics and status/residual fields.
- Required actions (entity-bound):
  - `pay_now`, `hold`, `release_hold` on selected `invoice_id` / `settlement_demand_id`.
- Required interaction behavior:
  - selecting an agent and switching creditor/debtor perspectives must re-scope both invoice and settlement-demand lists,
  - `issued` and `received` lists must be available from both perspectives where data exists,
  - list must be vertically scrollable with consistent styling semantics used in other movement/event views (status color tags, selected-row highlight),
  - list rows must support horizontal overflow handling (horizontal scroll or equivalent) for long IDs/details without truncating critical identifiers,
  - if no actionable entity is selected, obligation action controls must be visibly disabled,
  - selected-row detail pane with the full invoice payload and its latest settlement, as in **§Selected-row detail**.

### View F — Messages

- Purpose: operator attention queue for informational/warning/critical system messages.
- Required blocks:
  - message list with `message_id`, `severity`, `message_type`, `agent_id`, timestamp, and correlation fields (`invoice_id` / `settlement_demand_id` when present),
  - message detail panel for the selected item, as in **§Selected-row detail**.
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

## Web client (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered and merged. The web client is the primary operator surface. It reaches parity with today’s TUI: the same sections, the same snapshot and history sources, the same commands. Charts stay out of handoff `93`. Filters, the merged World pane and the in-app links are handoff `94`, delivered and merged. The neighborhood diagram is handoff `95`, delivered and merged. Gate labels and container kinds are handoff `96`, delivered and merged. Flows navigation is handoff `103`, ready and not delivered.

### Shell

- `GET /` is the play page. The run strip stays visible: Pause, Resume, Next Day, speed, Reload, Shutdown, Exit, plus `tick_id`, `simulation_date`, `default_currency`, `run_mode`, speed and the single-budget countdown.
- Next Day is enabled only while paused.
- Reconnect is in the lifecycle banner and is shown whenever no stream is live.
- Exit disconnects this browser session and leaves Reconnect available.
- While no stream is live, including after Exit, between retries and while offline, run-strip commands, gate commands, obligation actions and Older are disabled. Exit and Reconnect stay available. The strip does not present a stale `running` mode as live.
- Sections: World, Pipeline, Books, Accounts, Obligations, Messages, Logs. Keys `1`–`7` switch them in that order. Those keys are ignored while a selector has focus. After handoff `94`, they are also ignored while a filter text box or tick box has focus. After handoff `95`, key `8` opens Flows.
- There is no Reconnect shortcut. The TUI `Ctrl+O` is not used.

### Session and history

- Connect order: `GET /snapshot`, fill from `GET /history/events`, then SSE `/events`. One unfiltered paged query may feed every windowed section. Join by `seq` and `last_event_seq` as **`52`** §Client use of history.
- Window depth is `config.debug_history_default_ticks`, clamped to `config.debug_history_max_ticks`. Line cap is 2000 per windowed list.
- Current state, `obligations[]`, `ledgers[]` and container `current_balance` / `movement_*` come from the snapshot. Books shows one ledger row per `ledgers[]` entry, including `holder_id` when the ledger is kept per holder.
- Older / Live apply to Logs, Pipeline, Books / Movements and Accounts / Movements, with the same rules as **§TUI history window** Stage 3.
- Windowed event names:
  - Pipeline: `transaction_intent_event`, `fee_accrual_event`, `invoice_transaction_event`, `settlement_demand_event`
  - Books / Movements: `posting_entry_event`, `settlement_resolution_event`
  - Accounts / Movements: `value_transfer_event`
  - Logs: `tick_intake_window_opened`, `tick_intake_window_closed`, `tick_user_inputs_processed`, `tick_committed`, `pause_requested`, `pause_cancelled`, `command_ack`, `action_outcome`, `operator_message_event`, `operator_action_ack_event`, `speed_changed`

### Sections

- World, Books and Accounts use the sub-tabs and scope selectors in **§Section layout**. After handoff `94`, web World uses Summary, Agents and Pops.
- World fields are those of **View A**, including later stage additions, shown when the snapshot carries them.
- Pipeline, Books, Accounts, Obligations, Messages and Logs follow Views B–F and **§Selected-row detail**.
- Obligations scoping matches today’s TUI: for the selected agent, creditor + issued keeps rows whose `creditor_agent_id` is that agent; creditor + received keeps rows whose creditor is that agent and whose debtor is not; debtor + issued keeps rows whose debtor is that agent and whose creditor is not; debtor + received keeps rows whose `debtor_agent_id` is that agent.
- Pay now, hold and release hold post to `/actions/pay_now`, `/actions/hold` and `/actions/release_hold` with `entity_type` `invoice` and `entity_id` equal to the selected `invoice_id`. A `settlement_demand_id` is shared by many open invoices and does not name one row.
- The Obligations and Messages agent selectors list vendors, then `MAL`, then Pops, all from the snapshot. The party rules above then apply to the selected id.
- Drill-through uses the message `invoice_id`. The `settlement_demand_id` is used only when the message names no invoice. When no matching obligation is found, the page stays in Messages and says so. A successful drill-through moves keyboard focus to the Obligations list. After handoff `94`, a closed retained obligation is a match: Obligations switches to `Closed` or `All` as needed and selects that row. A demand-only message matches as **§In-app links** states.
- A snapshot field is shown when present and omitted when absent, so the client runs before and after handoff `92`. A key whose value is `null`, undefined or an empty string counts as absent. Zero and `false` are shown. A container row with no `current_balance` shows no balance figure.
- Rates and cadences are shown as the literal number the snapshot carries.
- A message timestamp is the tick the message arrived in, with `simulation_date` when present.
- A list-line time is the client clock when the line was written. Filled and Older lines carry the fetch time.
- No vendor, product or Pop id is written into the client.

### Out of this handoff

Charts, new filters, compare-by-tick, hierarchical expand/collapse, a dedicated intent-trace view, View A expand/collapse and quick jump, View B filters and phase-order sort, View C and View D default-currency roll-ups, and View D `unmapped` / `unbalanced` highlighting. Filters, the merged World / Agents pane, and the in-app links are handoff `94`. The neighborhood diagram is handoff `95`.

## Web client filters and World layout (handoff `94`)

**Binding:** required when handoff **`94`** is delivered. Web client only. The TUI keeps the layout and lists of handoff `93`. In-app links are **§In-app links**.

### Filter rules

- A filter hides rows. It does not drop them from the client store, and it does not change snapshot totals.
- Filter options are built from the rows the section currently holds and from the snapshot. No vendor, product, Pop, fee, ledger or container id is written into the client.
- Every selector filter has an `All` value, which is the default. A `Clear filters` control restores every filter of that view to `All` and clears the text box and the tick bounds.
- On Obligations, Clear filters resets category, hold, due, the tick bounds and the text box. Status, Agent, Role and Queue stay as they are.
- On Messages, Clear filters also resets severity, agent and unread.
- When a selector is not `All`, a row matches only if at least one of the fields named for that filter equals the selected value. A row that carries none of those fields is hidden.
- A text box matches a case-insensitive substring of the row's visible line and of the payload ids named for that view. An empty text box matches every row. The client clock stamp at the start of a list line is not part of that match.
- A tick range is inclusive. An empty bound means no bound on that side. A row with no `tick_id` is hidden when either tick bound is set.
- The filter bar sits above the list and wraps. Changing a filter refreshes the list at once. A selected row hidden by a filter follows **§Selected-row detail**.
- Filters apply to the lines the section already holds, including Older blocks. They do not issue a new history query, except the closed-obligation read below.
- Older still fetches the section's event names. A fetched block is then subject to the same filters.
- A drill-through may set a filter to a value that no held row currently carries. The control shows that value. The list may be empty. Older still fetches that section's events.

### Books / Movements

Filters, in this order:

- product: `All`, or one `product_id`
- ledger: `All`, or one `source_ledger_ref` or `destination_ledger_ref` present on a held posting
- counterparty: `All`, or one `creditor_agent_id` or `debtor_agent_id` present on a held settlement
- category: `All`, `posting`, `fee`, `settlement_demand`. `posting` matches `posting_entry_event`. `fee` and `settlement_demand` match a `settlement_resolution_event` with that `invoice_category`
- status: `All`, or one `status` or `final_status` present on a held row
- tick from / tick to
- text: posting id, trigger id, ledger refs, ledger paths, invoice id, fee id, settlement demand id

### Accounts / Movements

Filters:

- product: `All`, or one `product_id`, `source_product_id` or `destination_product_id`
- container: `All`, or one `source_container_ref` or `destination_container_ref`
- counterparty: `All`, or one `source_agent_id` or `destination_agent_id`
- holder: `All`, or one `pop_id`, `source_holder_id` or `destination_holder_id`
- claim: `All`, or one `source_claim_ref` or `destination_claim_ref`
- status: `All`, or one `status` present on a held row
- tick from / tick to
- text: transfer id, container refs, paths, claim refs, `reason_code`, `backing_of_transfer_id`

### Pipeline

Filters:

- product: `All`, or one `product_id` or `destination_product_id`
- counterparty: `All`, or one id the held rows name in `creditor_agent_id`, `debtor_agent_id`, `beneficiary_agent_id`, `payer_agent_id`, `destination_vendor_id`, `instrument_vendor_id`, `instrument_product_id` or `pop_id`
- kind: `All`, `transaction_intent_event`, `fee_accrual_event`, `invoice_transaction_event`, `settlement_demand_event`
- root kind: `All`, or one `root_kind` present on a held intent
- message kind: `All`, or one `message_kind` present on a held intent
- category: `All`, `fee`, `settlement_demand`. `fee` matches a `fee_accrual_event` or an invoice or demand with `invoice_category = fee`. `settlement_demand` matches a `settlement_demand_event` or an invoice or demand with that category. An intent is hidden when category is not `All`
- status: `All`, or one `status` present on a held row
- root: `All`, or one `root_intent_id` present on a held intent
- tick from / tick to
- text: intent id, root intent id, fee id, invoice id, settlement demand id, trigger id, reason code

### Obligations

- A status switch: `Open` (default), `Closed`, `All`.
- Open rows are `obligations[]` from the snapshot. Current state still comes from the snapshot.
- Closed rows are reconstructed from `GET /history/events` with no `product_id`, no client-window tick limit, and event names `invoice_transaction_event` and `settlement_resolution_event`, paged by `next_after_seq` until `next_after_seq` is null. Records are applied in `seq` order. The latest invoice payload and the latest resolution are kept per `invoice_id`.
- An invoice is open when it is in `obligations[]`. An invoice is closed when it is not open, its latest retained `invoice_transaction_event` is present, and either that event has `payable = false` or a later resolution for that `invoice_id` has `final_status = paid`. A paid resolution with no retained invoice event does not invent a row. An invoice that is still in `obligations[]` stays open even if history is incomplete.
- Closed rows are not limited to the client history window. They last as long as the server retains the invoice event.
- The closed-obligation read runs on connect, on reconnect, and when the operator selects `Closed` or `All`. While `Closed` or `All` is shown, it also runs after each stream `state_snapshot`, so an invoice that has just left `obligations[]` appears as closed. It also runs when an invoice link or a Messages drill-through does not find its invoice among the held rows. The read is sent only while the stream is live. A late answer does not move an operator who has left the destination. A failed read is logged. Open rows stay visible. The view says that closed obligations could not be read.
- Between a snapshot and the closed read that follows it, an invoice paid in that tick may be absent from both lists for the length of that request.
- Closed rows outside retention are not shown. The view states `retained_from_tick`.
- Pay now, hold and release hold stay disabled on a closed row. A closed row is not held. A closed non-payable row may keep those three buttons, disabled, with the reason.
- `overdue` applies to a closed row as well: a paid invoice whose due date is earlier than the snapshot date matches `overdue`.
- A payable invoice that has left `obligations[]` and has no retained paid resolution is neither open nor closed and is listed nowhere.
- Existing agent, role-side and queue switches still apply to open and closed rows.
- Further filters: category (`All`, `fee`, `settlement_demand`), hold (`All`, `held`, `not held`), due (`All`, `overdue`, `not overdue`), tick from / tick to on the invoice `tick_id`, and text on invoice id, fee id and settlement demand id.
- `overdue` means `payment_due_date` is earlier than the snapshot `simulation_date`. A row with no due date is not overdue.
- A closed obligation's detail pane shows the invoice fields and the latest resolution when history has one.
- The list shows a status column so an open row and a closed row can be told apart when `All` is selected.

### Messages

Keep severity, agent and unread. Add:

- message type: `All`, or one `message_type` present on a held message
- tick from / tick to
- correlation: `All`, `with invoice or demand`, `without correlation`
- text: message type, body, invoice id, settlement demand id, message id

### Logs

Filters:

- event: `All`, or one event name of the Logs window, plus `client notice` for a line with no stream payload
- tick from / tick to
- text: the visible line and the payload ids

### World / Agents on the web client

The web World sub-tabs are Summary, Agents, Pops. There is no separate Controls sub-tab. The TUI keeps Summary, Agents, Pops, Controls.

- Agents keeps the vendor or `MAL` selector and the View A product rows.
- A product row is selectable. Selecting a product selects that product as the gate target. The target is explicit: no product is selected at the start of a session, and gate buttons stay disabled until a product of the selected vendor is selected. The selection is kept when the operator leaves World and returns. Changing the vendor clears the product selection and the counterparty. A world reset clears it. Selecting the already selected product does not clear it.
- The selected product opens a gate panel that names that product. Until handoff `96`, the panel shows the onboarding and transacting flags, Open/Close Onboarding, Open/Close Transacting, the disabled-counterparty list, a counterparty selector, and Disable Tx / Enable Tx. The counterparty starts unselected. `MAL` is not a counterparty. `MAL` itself has no product rows and no gate panel. Handoff `96` replaces those button labels with the two named groups in **§Gate actions and container kinds**.
- On a wide page the gate panel sits beside the product list. On a narrow page it sits under the selected product.
- Gate commands stay disabled while no stream is live.
- `Shift+Left` / `Shift+Right` move among the three web sub-tabs.

### In-app links (handoff `94`)

Web client only. A link is an in-app navigation. It is not a new browser page. Link text is the literal id or line label. A link is keyboard reachable. Enter activates it.

Activating a link switches section and sub-tab, sets the scopes and filters named below, sets every other filter of the destination view to `All`, and moves focus to the destination list or pane. An id that the snapshot does not carry leaves the operator where they are and says that the party or product is not in the snapshot.

The web hierarchy is party, then product, then ledger or container, then the movements of that line.

Id resolution uses the snapshot only:

- A vendor id opens Agents with that vendor selected.
- `mal_id` opens Agents with `MAL` selected.
- A Pop id opens Pops with that Pop selected.
- A vendor product id opens Agents with that product's vendor selected and that product selected. When two vendors carry the same product id, the first vendor in sort order is opened.
- A built-in container whose `product_id` equals a Pop id is that Pop. A built-in container whose `product_id` equals `mal_id` is `MAL`.
- A Books or Accounts product heading still filters Movements by the row's `product_id`, including a built-in Pop or `MAL` container.

#### Books

- A product heading on Ledgers opens Books / Movements with product set to that `product_id`.
- A ledger row opens Books / Movements with product set to that row's `product_id` and ledger set to that row's `ledger_ref`. The whole row is the link. The Ledgers list text is not selectable for copying. The same text stays copyable from the Movements detail pane.
- Those movements are the held postings whose source or destination ledger ref is that ledger. Settlements stay hidden while the ledger filter is set.

#### Accounts

- A product heading on Balances opens Accounts / Movements with product set to that `product_id`.
- A container row opens Accounts / Movements with product set to that row's `product_id` and container set to that row's `container_ref`. When the row carries `pop_id` or `holder_id`, holder is set to that id. When the row carries `claim_ref`, claim is set to that ref. The whole row is the link.
- If Balances is scoped to one Pop, a container-row link also sets holder to that Pop when the row names no other holder. The holder filter then hides every transfer that carries no holder field, so the Movements list can be empty.
- The Balances list text is not selectable for copying. The same text stays copyable from the Movements detail pane.

#### World

- A vendor id, Pop id or `MAL` id shown on Summary, Agents or Pops opens that party's World view: a vendor or `MAL` opens Agents with that party selected; a Pop opens Pops with that Pop selected.
- A vendor product id shown on World opens Agents with that product's vendor selected and that product selected, so the gate panel is open.
- On Agents, each id in `disabled_counterparties` is a party link.
- On Pops, the instrument-link vendor and product, the channel-link vendor and product, and the custodian vendor and product are links.
- The selected product on Agents offers three jumps: Pipeline with product set to that product, Books / Ledgers scoped to that product, and Accounts / Balances scoped to that product.
- `MAL` has a party link to its Agents row. It has no product jump.

#### Detail panes

- On Pipeline, Books / Movements, Accounts / Movements, Obligations and Messages, a party id, product id or invoice id in the detail pane is a link.
- A party id opens that party's World view. A product id opens Agents with that product selected. An invoice id uses the Obligations drill-through already specified, including a closed retained invoice.
- A detail-pane field is a link when its name is a party, product or invoice id: `agent_id`, `vendor_id`, `pop_id`, `mal_id`, `counterparty_id` and their `*_` forms; `product_id` and `*_product_id`; `invoice_id` and `*_invoice_id`. A `holder_id` resolves as a party or a product. `trigger_id` is not an invoice link. Accounts / Movements therefore has no invoice link from a payment transfer.
- Messages keeps its existing drill-through from the selected message. The invoice id in the detail pane is the same action.
- A message that names only a `settlement_demand_id` matches an open invoice of that demand first, then the closed retained invoice of that demand issued last.

---

## TUI history window (ADR-0006)

**Binding:** required (**`72-adr/0006-bounded-client-history-and-server-event-history.md`**). Stage 1, Stage 2 and Stage 3 rules apply now. Protocol side: **`52-realtime-ui-protocol.md`** §Event history.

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
- **Fill on connect.** After the first connect and after every reconnect, the client fills its window from `GET /history/events` before it shows live events. No event appears twice and none is missing between the fill and the live stream. The join uses `seq` and `last_event_seq` as **`52-realtime-ui-protocol.md`** §Client use of history states.
- **Older / Live.** Each of the Logs, Pipeline, Books and Accounts sections has two controls.
  - **Older** fetches the block of `N` ticks before the oldest tick held by that section and places it above. It is disabled, with a visible reason, when the server retains nothing older.
  - **Live** drops what **Older** fetched and returns the section to the window.
  - While a section holds fetched blocks, the tick window does not trim that section. The line cap still applies, oldest lines first.
  - When the cap is reached, **Older** is disabled until **Live** is used.
  - After an Older that found no event, the next Older looks further back only while the tick it started from is still in the window.
  - After the line cap has dropped a whole fetched block, the next Older starts before the oldest line actually held.
  - A list whose Older fetch is in flight is not trimmed by the window. Live pressed during a fetch discards the late block.
  - The web client does not have to move the view to the fetched block.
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
  - Logs, Pipeline, Books, Accounts, Obligations and Messages lists must support selected-row detail rendering in a dedicated pane/region (**§Selected-row detail**).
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
- After `tick_committed` the web client may keep the processing label and count `inter_tick_wait_ms`. "Processing: overrun" shows when the slice is spent before the commit.
- A client that connects in the middle of a phase shows no countdown until the next phase event.
- For a Next Day this client asked for, the web strip may stay `paused` through the tick so Next Day keeps focus.

### Date/currency display contract (prototype extension)

- Status/header row should include `simulation_date` beside tick id/run mode.
- Amount-bearing lines in event log and state blocks should render either:
  - `<amount> <currency>`, or
  - money-object equivalent formatting.
- Scalar-amount fallback behavior is intentionally not part of v2 foundations; realtime/API payloads must provide money-object currency context.

---

## Section layout

**Binding:** required when handoff **`90`** is delivered. The owner confirmed this layout on 2026-12-27. Applies to the TUI at every viewport class. Primary sections and their `F1`–`F7` bindings stay as in **§Minimum navigation contract**.

As the world grows, World, Books and Accounts must not present every vendor, Pop, ledger and container in one scroll. Each of those sections is split into sub-tabs. A sub-tab shows one kind of content. A scope selector limits a list to one vendor, product or Pop when the list would otherwise grow with the world.

### Sub-tabs

- A section with sub-tabs shows a sub-tab bar under the section title. One sub-tab is active. The others are hidden, not merely scrolled out of view.
- The active sub-tab of each section is kept for the client session. Leaving the section and returning shows the same sub-tab.
- `Shift+Left` and `Shift+Right` move to the previous and next sub-tab of the active section, and wrap. Both are listed in the footer while that section is active. The sub-tab bar is also keyboard reachable.
- A world reset returns every section to its first sub-tab and clears every scope selector.

| Section | Sub-tabs, in order | First sub-tab |
|---|---|---|
| World | Summary, Agents, Pops, Controls | Summary |
| Books | Ledgers, Movements | Ledgers |
| Accounts | Balances, Movements | Balances |

The TUI keeps those four World sub-tabs. The web client uses Summary, Agents, Pops, as **§Web client filters and World layout** states.

Pipeline, Obligations, Messages and Logs have no sub-tabs.

### Scope selectors

A scope selector is a dropdown built from the current snapshot. Its options are the ids the snapshot carries. No vendor, product or Pop id is fixed in the client.

- **World / Agents.** Selector: one vendor, or `MAL`. Default: the first vendor id in sort order. The sub-tab shows that vendor's label, operational flag and product rows, or the `MAL` row. It does not show the other vendors.
- **World / Pops.** Selector: one Pop. Default: the first Pop id in sort order. The sub-tab shows that Pop and its instrument links.
- **World / Summary.** No selector. World totals, simulation context and the `MAL` row.
- **World / Controls.** TUI only after handoff `94`. The existing agent-target selector and the gate buttons. Both the target and the counterparty start unselected. A second selector names the counterparty for `DisableTx` and `EnableTx`: one vendor or one Pop from the snapshot. Those two buttons stay disabled until both the creditor product and the counterparty are selected. `MAL` is not a counterparty option.
- **Books / Ledgers** and **Accounts / Balances.** Selector: `All`, or one product. Default: the first product id in sort order. `All` shows every product, grouped as today. One product shows only that product's rows.
- **Accounts / Balances**, when the selected product has containers scoped to a Pop. A second selector: `All Pops`, or one Pop. Default: the first Pop id that has a row on that product. `All Pops` shows every Pop row of that product. A product with no Pop-scoped container has no second selector. When one Pop is selected, the view shows rows whose `pop_id` or `holder_id` is that Pop, and rows that name no Pop. An issuer claim row names an instrument as `holder_id` and stays visible. Another Pop's row is hidden.
- **Movements** sub-tabs have no scope selector. The movement list stays the windowed log of that section. On the web client, handoff `94` adds the movement filters in **§Web client filters and World layout**.

A selector whose current value disappears from the snapshot moves to its default and stays there if the id returns. Changing a selector refreshes that sub-tab at once.

### What each World sub-tab shows

The fields are those already required by **View A**, including the ADR-0005 stage additions. This section only says which sub-tab shows them.

- **Summary:** simulation context; world totals the snapshot supports (population, onboarded, and the tick's income, loaded, withdrawn and absorbed amounts when those fields are present); the `MAL` row.
- **Agents:** the selected vendor or `MAL`, with the per-product rows of View A. On the web client, handoff `94` also puts the gate panel of the selected product on this sub-tab.
- **Pops:** the selected Pop, with own funds, share of wallet, and per instrument the balance, available balance, held amount, active count, dormant count and wallet share.
- **Controls:** the TUI target selector and Open/Close Onboarding and Transacting. The gate commands still require an explicit target. The web client has no Controls sub-tab.

### Books and Accounts

- **Ledgers** shows the ledger hierarchy of View C for the selected scope. **Movements** shows the posting list and its detail pane. On the web client, handoff `94` makes a product heading and a ledger row open Movements prefiltered by that line.
- **Balances** shows the container hierarchy of View D for the selected scope, with authoritative `current_balance` separate from `movement_net`. **Movements** shows the transfer list and its detail pane. On the web client, handoff `94` makes a product heading and a container row open Movements prefiltered by that line.
- The running totals themselves are unchanged. A scope selector hides rows. It does not drop them.

---

## Neighborhood flows (handoff `95`)

**Binding:** required. ADR-0011. Web client only. The TUI does not gain this section.

The operator focuses one node and sees the neighborhood within the current hop count. Stocks are the latest snapshot. Flows are the committed tick. The diagram does not invent a state between ticks.

### Focus and hops

- Nodes are vendors, products, Pops and `MAL`. Ids and labels come from the snapshot.
- A structural edge joins:
  - a vendor and each product it owns,
  - a Pop and each `product_links[]` product,
  - a Pop and each `channel_links[]` product,
  - a Pop and its `custodian_product_id` when that id is set,
  - a product and each `bound_products[].product_id`,
  - a container's `holder_id` and that container's `product_id` when the holder is a Pop or a product and the two ids differ,
  - `MAL` and every Pop.
- Two nodes joined by more than one of those rules still have one structural edge. The edge is undirected for hop counting.
- Hop distance is the shortest path on that graph.
- The focus is one node. Hop `0` is the focus. When the focus is a vendor, hop `0` also includes every product that vendor owns.
- Hop count `N` shows every node whose distance from the hop-`0` set is at most `N`, and every structural edge whose two ends are both shown.
- The hop control is labeled `Hops`. It shows the current integer and has a decrease and an increase control. The range is `0` through `8`. The default is `1`. Decrease is disabled at `0`. Increase is disabled at `8`.
- Changing the hop count redraws at once. The focus stays. The run may be paused or running. The change is client state. It is not a command and it is not written to the world.
- When a higher count adds no node, the view says the neighborhood is complete.
- Clicking a shown node makes that node the focus and redraws at the current hop count.
- The first focus, when the page opens, is the first vendor in snapshot order. Leaving Flows and returning keeps the focus and the hop count. A world reload keeps them when the focus id is still in the snapshot. Otherwise the focus returns to the first vendor and the hop count stays.

### Layers

Handoff `103` renames the operator labels. Money is **Transfers**. Settlement is **Payments**. The rules below stay.

- **Money** is on by default. Each shown node lists the stocks `52` §Neighborhood flows names for that node. A money edge is drawn when both ends of a committed-tick transfer resolve to shown nodes. The amount is the sum of those transfers. A transfer whose status is `failed` is omitted.
- A transfer end resolves to `source_holder_id` or `destination_holder_id` when that holder is a shown Pop or product. Otherwise it resolves to the end's product id. A product id that equals a Pop id is that Pop. A product id that equals `mal_id` is `MAL`.
- **Settlement** is on by default. A settlement edge is drawn for each committed-tick `settlement_resolution_event` with `final_status` `paid` whose two ends are shown. The payer end is `payer_product_id` when that product is shown, otherwise `debtor_agent_id`. The creditor end is `beneficiary_product_id` when that product is shown, otherwise `creditor_agent_id`. The amount is `settled_amount`. Edges with the same two ends are summed.
- **Population** is off by default. When it is on, a Pop–instrument structural edge shows that link's `onboarded_count` and `active_count`, and a Pop–`MAL` edge shows that Pop's absorbed amount of the committed tick.
- **Messages** is off by default. When it is on, each committed-tick `transaction_intent_event` whose `status` is not `rejected` draws an edge from `product_id` to `destination_product_id` when both products are shown. The engine emits `executed` and `pending` for an intent that was not rejected. Intents that share an `intent_id` and the same two products are one figure: the summed amount and the count. The label is `intent_id` and that amount. Rejected intents stay in Pipeline.
- Money and settlement figures are directed. A to B and B to A are two figures. A transfer whose two ends resolve to the same node is not drawn. A backing-cash transfer is drawn when both of its ends resolve to shown nodes.
- A product id that equals a Pop id is that Pop, and a product id that equals `mal_id` is `MAL`, for structure, stocks and flow ends.
- A vendor and a product may carry the same id. They are two nodes.
- A layer toggle redraws at once and keeps the focus and the hop count.

### Tick and missing history

- The frame is the latest `state_snapshot` and the events of that snapshot's `tick_id`.
- While the run is paused, the frame stays. Next Day replaces it with the next committed tick. Speed changes how often a new frame arrives. It does not change the figures.
- When the held window does not contain that `tick_id`, stocks and structural edges still show, flow edges do not, and the view says the flows of that tick are not held.
- Before the first commit, stocks show and flow edges do not.

### Clicks

- A stock on a product or container opens Accounts / Balances for that product. A stock on a Pop opens World / Pops for that Pop. A stock on `MAL` opens World / Agents with `MAL` selected. After handoff `96`, a Pop `cash in hand` stock and a Pop `bank claim` stock open the Balances rows named in **§Gate actions and container kinds**.
- A money edge opens Accounts / Movements with the tick range set to that tick. Product is the focus only when the focus is a product and every transfer the figure sums names that product as its own source or destination product id. Otherwise product stays `All`, so a transfer that reached the node through a holder id is not hidden.
- A settlement edge opens Books / Movements with the tick range set to that tick.
- A message edge opens Pipeline with the tick range set to that tick and text set to that `intent_id`.

### Empty and offline

- With no snapshot, the section says that no world is loaded.
- While no stream is live, the last frame stays visible and the hop control stays usable. Flow figures are the last held tick.
- A world reload keeps the focus and the hop count as **§Focus and hops** states. The layers return to their defaults.

### Review rulings (handoff `95`)

- The Messages layer draws every intent that is not `rejected`. The word `accepted` in the earlier text meant that.
- Key `8` is ignored while a selector or a filter box has focus, as keys `1`–`7` are.
- The hop buttons may use `aria-disabled` at the bounds so keyboard focus stays on the button.
- Label boxes may stack when several layers are on. Hover or focus on a label marks its line and its two ends. A wider layout is not required by this handoff.

---

## Flows navigation, layout and layer names (handoff `103`)

**Binding:** required when handoff **`103`** is delivered. Web client only. The TUI does not change. Handoff `95` stays in force except where this section replaces a rule.

The owner found the delivered Flows view hard to use: the focus can be changed only by clicking a node already on screen, the diagram cannot be zoomed or panned, boxes cannot be moved, hop layout is a fixed column, the words Money and Settlement do not say what moved, other screens do not open Flows, and the motion of a committed tick was left out of the first slice. World Builder already pans, zooms, fits and drags.

### Focus

- A control labeled `Focus` lists every vendor, product, Pop and `MAL` in the snapshot, grouped under those four headings, in snapshot order within each group. Each entry shows the label and the id.
- Typing in the control keeps the entries whose label or id contains the typed text, ignoring case. An empty filter shows every entry.
- Choosing an entry sets the focus, redraws at the current hop count, and fits the view on that node. The chosen node need not already be on screen.
- Clicking a shown node still sets the focus, as handoff `95` states, and fits the view on that node.
- The control shows the current focus. With no snapshot it is disabled.

### Canvas

- The diagram is a canvas. Dragging the background pans it. The wheel zooms it. Zoom stays between `0.1` and `2.5`.
- Controls labeled `Zoom in`, `Zoom out` and `Fit` are on the canvas. `Fit` shows every drawn node.
- A minimap shows the drawn nodes. Dragging the minimap pans the canvas.
- Dragging a node moves that node. The drop stays while that node remains in the shown set. A new tick does not move it.
- Changing the focus from the `Focus` control, from a node click, or from **Open in Flows** fits the view. A new tick, a hop change and a layer change keep the current pan and zoom, except that a hop change that adds a node runs `Fit` so the added node is on screen.
- Leaving Flows and returning keeps the pan, the zoom, the gaps and the dragged positions of nodes that are still shown.

### Spacing and layout

- Two controls, `Node gap` and `Layer gap`, each an integer from `16` through `320`. The defaults are `48` and `160`. Changing a gap redraws at once.
- `Reset layout` clears every dragged position and places every shown node again.
- The layout is layered, left to right. The hop-`0` set is the left layer. Each further hop is the next layer to the right. Within a layer, nodes are ordered to reduce edge crossings. No two node boxes overlap. An edge label sits on its edge and does not cover a node box.
- When the shown set changes, a node the operator dragged keeps its position if it is still shown. Every other shown node is placed by the layout and is not drawn on a dragged node.
- A new tick does not move a node.
- The column layout of handoff `95` is replaced by this layout.

### Layer names

The toggles and the legend use these words. The event rules of handoff `95` do not change.

- **Transfers**, on by default. It was labeled Money. It draws container balances that moved this tick, from `value_transfer_event`. A transfer edge opens Accounts / Movements, as handoff `95` states for a money edge.
- **Payments**, on by default. It was labeled Settlement. It draws invoices paid this tick, from `settlement_resolution_event` with `final_status` `paid`. A payment edge opens Books / Movements, as handoff `95` states for a settlement edge.
- **Population**, off by default. It shows onboarded and active counts on a Pop–instrument edge, and the absorbed amount on a Pop–`MAL` edge.
- **Messages**, off by default. It shows intents that were not rejected, from one product to another.
- A legend under the toggles states those four sentences. The words Money and Settlement do not appear on the Flows controls.
- A payment and the transfers that paid it are two layers. The same economic act may appear on both. The legend says so in one sentence: `A paid invoice and the balance transfers that paid it are shown separately.`

### Motion

- A toggle labeled `Motion` is on by default. When the browser asks for reduced motion, the toggle starts off.
- When a new committed tick arrives and Motion is on, each Transfers edge and each Payments edge with an amount shows a mark that travels once from the sending end to the receiving end. The travel lasts `600` ms, or until the next committed tick arrives, whichever is first.
- Stocks and edge amounts update when the tick commits. The mark does not change a stock, and it does not draw a balance between ticks.
- Pause starts no new mark. Population and Messages do not animate.
- Motion off draws the same edges with no traveling mark.

### Open in Flows

- The action is labeled `Open in Flows`. It switches to Flows, sets the focus to the named node, keeps the hop count when Flows has already been opened in this session and otherwise uses the default `1`, and fits the view.
- An id the snapshot does not carry leaves the operator where they are and says that the party or product is not in the snapshot.
- The action is offered on:
  - World / Agents, for the selected vendor, the selected product, and `MAL` when `MAL` is selected,
  - World / Pops, for the selected Pop,
  - Accounts / Balances, for the product of the selected row, and for the holder when that holder is a Pop,
  - Books / Ledgers, for the product of the selected row,
  - Pipeline, for the product of the selected intent,
  - a party id or a product id in a detail pane that handoff `94` already makes a link. The existing World link stays. `Open in Flows` is a second action beside it.

### Unchanged

- Hop range, structural edges, stock sources, flow sums, missing-history text, and the clicks that open Books, Accounts and Pipeline stay as handoff `95` and handoff `96` state them.
- A world reload keeps the focus and the hop count as handoff `95` states. It also keeps the gaps and the Motion choice. Dragged positions are cleared. Layers return to their defaults. Pan and zoom return to `Fit`.

---

## Gate actions and container kinds (handoff `96`)

**Binding:** required when handoff **`96`** is delivered. Web client only. The TUI keeps its current Controls labels and its current Accounts lines.

### Gate actions

The owner found Open / Close Transacting and Disable / Enable Tx unclear: both talk about transactions, and neither says whether the action hits the whole product or one counterparty.

The gate panel of the selected product has two groups. Each group names its scope in the heading and on every button.

**Everyone.** Heading: `This product, every counterparty`. The product label and id are in the panel title.
- Onboarding shows `open` or `closed` from `accepting_onboard`. The buttons are `Open onboarding for everyone` and `Close onboarding for everyone`.
- Transacting shows `open` or `closed` from `accepting_transact`. The buttons are `Open transacting for everyone` and `Close transacting for everyone`.
- The button that matches the current flag is disabled. Its label stays visible, so the current state is the disabled action.

**One counterparty.** Heading: `This product, one counterparty`.
- The counterparty selector comes first. It starts unselected. `MAL` is not offered.
- Until a counterparty is selected, the group says `Select a counterparty` and both buttons stay disabled.
- When a counterparty is selected, the group names that counterparty and says `allowed` or `disabled` from `disabled_counterparties`.
- The buttons are `Disable transactions with <counterparty id>` and `Enable transactions with <counterparty id>`. The button that matches the current state is disabled.
- The disabled-counterparty list stays. Each id is a party link.

The commands stay `OpenOnboarding`, `CloseOnboarding`, `OpenTransacting`, `CloseTransacting`, `DisableTx` and `EnableTx`. Only the words and the grouping change. A product-wide close and a counterparty disable are never shown as the same kind of control.

### Container kinds

The owner found no plain statement of which container is cash in hand, which is a claim, and who holds that claim.

Each Accounts / Balances row states its kind in words. The kind comes from the snapshot. No vendor, product or Pop id is written into the client. These container refs are contract tokens: `pop_cash`, `customer_funds_cash_container`, `custodian_cash_container`.

| Kind shown | When |
|---|---|
| Cash in hand | `product_id` equals a Pop id. The holder is that Pop. There is no custodian. |
| Claim | the row carries `holder_id` and `claim_ref`. The custodian is the row's `product_id`, and the vendor that owns that product when the snapshot names one. |
| Instrument balance | the row carries a holder and no `claim_ref`, and `product_id` is not a Pop. This is the Pop's balance on that instrument. |
| Customer-funds cash | `container_ref` is `customer_funds_cash_container` and the row has no holder. |
| Custodian cash | the product's `product_class` is `CustodianProduct`, the row has no holder, and the row is not a sink. |
| `MAL` sink | `product_id` equals `mal_id`. |
| Sink | `is_sink` is true and the row is not the `MAL` sink. |
| Cash | any other row with no holder. |

A claim row shows `Claim of <holder> · <claim_ref>, held at <custodian product>`. An instrument-balance row shows `Instrument balance of <holder>, held at <product>`. A cash-in-hand row shows `Cash in hand of <Pop>`. A customer-funds cash row shows `Customer-funds cash of <product>`. A custodian cash row shows `Custodian cash of <product>`. A sink shows `Sink of <product>`. Any other cash row shows `Cash of <product>`. The `MAL` sink shows `MAL sink`.

Links, in addition to the existing row link that opens Movements:
- The holder id opens that Pop's World view, or Agents with that product selected when the holder is a product.
- The custodian product opens Agents with that product selected.
- The vendor that owns the custodian opens Agents with that vendor selected.
- A claim row and an instrument-balance row offer `Backing cash`, which opens Balances on the same product and shows the cash row that backs the claim: the row of that product with no holder and `is_sink` not true. When several such rows exist, Balances stays on the product and the cash rows are the ones with no holder.
- On World / Pops, `cash in hand` opens Balances on that Pop's cash-in-hand row. `bank claim` opens Balances on the custodian product with the Pop selector set to that Pop. An instrument `balance` opens Balances on that instrument with the Pop selector set to that Pop.
- A Flows stock uses the same kind words. A Pop `cash in hand` stock opens the same Balances row as the World link. A Pop `bank claim` stock opens the custodian Balances row for that Pop.

The whole-row Movements link stays. A link inside the row does not also fire the Movements link.

### Review rulings (handoff `96`)

- A holder row with no `claim_ref` is an instrument balance. The kind table now names it.
- Until a counterparty is selected, the two buttons may read `Disable transactions with one counterparty` and `Enable transactions with one counterparty`.
- A gate button that matches the current state may use `aria-disabled`. A press does nothing.
- Between a press and the tick boundary the state word stays as the snapshot has it. The acknowledgement says the command is queued.
- A Pop instrument-balance stock on Flows still opens World / Pops. The same figure on World / Pops opens Balances.
- When a vendor and a Pop carry the same id, the counterparty selector cannot tell them apart. No shipped world does that. A later handoff can split those options.

---

## Selected-row detail

**Binding:** required when handoff **`90`** is delivered. The owner confirmed this contract on 2026-12-27.

Every list the operator can select has a detail pane in the same section. The pane shows the full record of the selected row. The row text stays compact.

| Section | Selected row | Detail pane shows |
|---|---|---|
| Pipeline | One log line | The event name and every field of that event's payload |
| Books / Movements | One posting or settlement line | The same, for that line's payload |
| Accounts / Movements | One transfer line | The same, including source and destination owner |
| Logs | One log line | The event name and every payload field when the line came from a stream event. A client notice with no stream payload shows the line text and states that it has no event payload |
| Obligations | One invoice | Every field of the invoice, and the latest settlement for that invoice when one exists |
| Messages | One message | Every field of the message, including `body`, `read` and the correlation ids |

Rules:

- With no row selected, the pane says that no row is selected.
- Fields are listed in a stable order, one field per line, as `key: value`. Nested values are shown in full.
- Payload text is shown literally. Brackets and other characters are never treated as markup.
- Selecting another row replaces the pane. A refresh that keeps the same selected row keeps the pane on that row.
- When the selected row leaves the list, the selection clears and the pane returns to no selection.
- A scope or filter change that hides the selected row shows no selection and disables row actions. The stored selection returns if that row is shown again. A row removed by a snapshot or by the window clears for real.
- The Obligations pane does not replace the action buttons. The buttons still act on the selected invoice. The Messages pane does not add payment actions.
- The pane is vertically scrollable when the record is taller than the pane.
