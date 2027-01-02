# Realtime UI Protocol

**Status:** Draft

## Purpose

Streaming contract between engine and dashboard: snapshots, deltas, throttling, and **simulation control** events (pause, speed, debug settings).

**Cross-references:** API control plane **`51-api-contract.md`**; tick and pause semantics **`30-architecture.md`**; player UX **`12-ui-ux-spec.md`**.

---

## Control messages (outline)

- **Pause requested** — If tick `T` is still in progress, server enters **pause_pending** and pauses after current tick commit. If the current tick has already committed, server pauses immediately.
- **Resume** — From **paused**, resumes continuous play. From **pause_pending**, cancels the pending pause and continuous play continues.
- **Next day** — Client requests **single** tick while **paused**; server runs **one** tick, emits **paused** again with updated tick id (**no** inter-tick speed wait after the step—**`30-architecture.md`**).
- **Set speed** — **1×**, **2×**, **3×** (or multiplier); affects **wait only** between ticks in **continuous** mode, not simulation math.
- **Set debug rolling window** — No runtime control message. The server retains `debug_history_max_ticks` ticks of events, and a client chooses its own depth when it starts (**§Event history**, **ADR-0006**).
- **Decision submitted** — Acknowledge with target/processing tick metadata; same-tick vs next-tick processing follows intake-close timing rules (**`30-architecture.md`**, **`31-agents.md`**).
- **Config reload + world restart** — Client can request server config re-read and world restart; stream emits restart lifecycle events and fresh snapshot boundary.
- **Server shutdown request** — Client can request graceful shutdown via control API; stream emits `server_shutdown` before close.

---

## Prototype v1 tick lifecycle events

For `prototype_vendor_pop_v1`, realtime stream should expose the control/simulation boundary explicitly:

- `tick_intake_window_opened`
- `tick_intake_window_closed`
- `tick_user_inputs_processed`
- `tick_committed`

### Event semantics (minimum)

- `tick_intake_window_opened`: server begins accepting control commands for tick `T`.
- `tick_intake_window_closed`: intake for tick `T` has ended; the command set for tick `T` is locked.
- `tick_user_inputs_processed`: accepted commands for tick `T` were applied; simulation run for `T` has not yet committed.
- `tick_committed`: simulation for tick `T` has completed and state changes are committed.

Tick time model semantics for clients:

- `tick_wall_clock_base_ms` is total tick budget at 1x; `intake_window_ms` is contained within that budget.
- Client countdowns must treat intake and processing as phases of one tick timeline, not two additive timelines.

Count and quantity fields inside lifecycle/outcome/snapshot payloads must follow numeric typing policy:

- Person and transaction counts are emitted as integers.
- Amount fields use configured amount scale/rounding from **`40-yaml-config.md`**.

Date and currency visibility fields are required for TUI/operator readability:

- `simulation_date` (`YYYY-MM-DD`) should be present in `tick_committed` and `state_snapshot`.
- `default_currency` (ISO 4217 alpha-3) should be present in `state_snapshot` (or nested config block).
- Amount-bearing events should include explicit currency context via money objects.

### Additional prototype events

- `command_ack` (accepted/rejected + target tick metadata)
- `action_outcome` (request/decision outcomes for onboard/transact)
- `state_snapshot` (post-commit state for text UI and tests)
- `world_restarting` (reload requested and accepted; old world draining)
- `world_restarted` (new world initialized; includes new baseline tick/snapshot generation id)
- `server_shutdown` (server is intentionally going down; includes reason, reconnect hint, and restart intent)
- `pause_requested` (a pause was accepted)
  - `tick_id` is the tick at whose commit boundary the run stops: the in-progress tick when the run is pause-pending, the last committed tick when the pause is immediate.
  - An immediate pause must be followed by a `state_snapshot` with `run_mode = paused`.
- `pause_cancelled` (**Resume** cancelled a pending pause)
  - `tick_id` is the in-progress tick.
  - Clients must return to the `running` presentation on receipt, without waiting for the next snapshot.

Retired by **`72-adr/0004-pause-completes-current-tick-no-intake-freeze.md`** — servers must not emit these and clients must not depend on them:

- events `intake_countdown_paused` and `intake_countdown_resumed`
- `state_snapshot.intake_frozen` and `state_snapshot.intake_remaining_ms`
- `pause_requested.freeze_intake`

### Pipeline observability event family (required for TUI operator views)

To support pipeline/ledger observability sections in **`60-screen-specs.md`**, stream must expose compact events (or equivalent snapshot substructures) for:

- `transaction_intent_event`
  - intent creation/routing details, source product, destination role/product, value date policy + resolved date.
  - must include `intent_stage` (`original_incoming` or `routed_outgoing`) so operators can see both original and derivative intents in logs.
  - must include a stable correlation reference (`root_intent_id`) shared by the original intent and all routed derivatives.
  - for routed intents, payload should include:
    - `routing_completion_mode` (`synchronous` | `asynchronous`)
    - execution status (`pending` | `executed` | `rejected`)
    - reason code for non-success paths.
- `fee_accrual_event`
  - fee id, amount components (`count_cost`, `amount_percentage`), accrual status.
  - must include resolved creditor/debtor identities for directionality-sensitive fee contracts.
- `settlement_demand_event`
  - settlement-demand accrual details with explicit creditor/debtor roles and amount.
  - if issuer is debtor, counterparty recipient view must represent receivable expectation while payment execution remains debtor-side.
- `value_transfer_event`
  - `transfer_id`, source/destination container refs, amount, value date policy + resolved date, execution status.
  - must include source/destination ownership context for correct Accounts attribution:
    - `source_product_id`, optional `source_agent_id`,
    - `destination_product_id`, optional `destination_agent_id`.
  - when an end is a claim row, that end also carries `source_holder_id` and `source_claim_ref`, or `destination_holder_id` and `destination_claim_ref`. Those fields are null on an ordinary container. Snapshot rows keep the unprefixed names `holder_id` and `claim_ref`.
  - a backing-cash movement is its own `value_transfer_event`. Its `transfer_id` is the stock transfer's id with `_cash`, and `backing_of_transfer_id` names that stock transfer. `backing_of_transfer_id` is null on every other transfer.
  - an asset-transfer `transfer_id` includes the owning `product_id` and a per-tick serial, starting at `1`, in emission order among the transfers of that product, trigger, tick and Pop. The serial is present on every asset-transfer id.
  - when transfer fails (for example insufficient funds), event must indicate failed execution status and include failure reason (`reason_code` or equivalent explicit failure field).
- `posting_entry_event`
  - source/destination ledger refs, debit/credit amount, posting date/status.
- `invoice_transaction_event`
  - emitted on invoice issue date from accrued artifacts (`fee` or `settlement_demand`), representing aggregate advisement group for same category/recipient/issue-date tuple.
  - must include explicit lifecycle date fields: `accrual_date`, `invoice_issue_date`, `payment_due_date`.
  - should include payable semantics:
    - `payable` (`true` | `false`)
    - optional settlement mode/status token (for example `netted_internal`) for non-payable informational statements.
- `settlement_resolution_event`
  - emitted after invoice handling with final settlement outcome (`paid` or `failed`) and residual amount.
  - `final_status=paid` must only occur when transfer execution succeeded for settled amount.
  - `transfer_ids` (`array` of strings) - the `transfer_id` of each stock transfer of that payment, in draw order: the claim transfer, then `pop_cash`. A one-leg payment has one id. Backing-cash events are not in this list. The singular resolution `transfer_id` is retired.

Event payloads should include consistent correlation keys for cross-view drill-down:

- `tick_id`
- `simulation_date`
- `pipeline_profile_id`
- `product_id`
- one or more of `intent_id`, `trigger_id`, `fee_id`, `invoice_id`
- `root_intent_id` when intent fan-out/routing occurs
- `invoice_category` where advisement/resolution events are emitted (`fee` | `settlement_demand`)

For async fan-out paths, `transaction_intent_event` resolution emissions should reuse the same `intent_id` + `root_intent_id` as the original pending routed emission.

### Channel-directed spend fields (ADR-0005)

**Binding:** required (**ADR-0005**, Accepted 2026-12-23). Not gated by schema version. Semantics: **`33-transaction-pipeline.md`** §Intent context.

- `transaction_intent_event` must additionally carry the intent context:
  - `root_kind`
  - `pop_id`
  - `instrument_vendor_id`, `instrument_product_id`
  - `origin_vendor_id`, `origin_product_id`
  - `upstream_vendor_id`, `upstream_product_id` (absent on the root)
- `transaction_intent_event` count and amount are the **accepted** quantity. A rejected intent carries the requested quantity with `status = rejected` and its reason code.
- The root is emitted once (`original_incoming`, at the origin product). Each forwarded intent is emitted once (`routed_outgoing`, by the forwarding product).
- `action_outcome` for `Transact`:
  - `vendor_id` / `product_id` identify the **channel**,
  - `instrument_vendor_id` / `instrument_product_id` identify the instrument,
  - `intent_kind` is the Pop-emitted root id (`Spend` or `Return`),
  - successful and failed counts and amounts reflect the whole synchronous path and agree with the root `transaction_intent_event`.
- `state_snapshot` Pop entries must include `channel_links` (`vendor_id`, `product_id`, `known`, `spend_share`) next to `product_links`.
- Fee, settlement-demand, posting and transfer events need no new fields: parties named through context references appear as resolved agent and product ids.

### Later stages of ADR-0005: event and snapshot fields

Stages 2 and 3 were delivered on 2026-12-25 and their fields are required. Stage 4 was delivered on 2026-12-26 and its fields are required. Stage 5 is **specified, not yet delivered**. Its fields become required when handoff **`81`** is delivered. Semantics: **`33-transaction-pipeline.md`**, **`31-agents.md`**. The numeric typing contract applies to every new count and amount.

#### Stage 2 — message patterns

- `transaction_intent_event` must additionally carry:
  - `message_kind` (`financial` | `authorization` | `clearing`); together with `root_kind` it tells a purchase authorization from a refund authorization,
  - `root_tick_id`,
  - on `clearing` events: `authorized_txn_count`, `authorized_amount` (the authorization being closed).
- `root_intent_id` is unique per root instance. A clearing emitted in a later tick repeats the `root_intent_id` of its authorization.
- A clearing chain emits the channel's event as `original_incoming` with `intent_id = Spend-Clearing` or `Return-Clearing`, then `routed_outgoing` events per hop.
- `action_outcome` for a `Spend` or a `Return` additionally carries `message_pattern` of the channel. Its counts and amounts are the authorized quantity under `dual_message`.
- No `action_outcome` is emitted for a clearing.
- `state_snapshot` product entries must include:
  - every product: `authorized_transact_count`, `authorized_transact_amount`,
  - channel products: `message_pattern`, `open_authorization_count`, `open_authorization_amount`, `open_refund_authorization_count`, `open_refund_authorization_amount`,
  - instrument products: `held_amount`.
- `tick_committed` summary must report authorized and cleared totals separately, for purchases and for refunds.

#### Stage 3 — issuer-directed intents and balances

- `action_outcome`:
  - `intent_kind` is one of `Onboard`, `Load`, `Spend`, `Return`, `Withdraw`,
  - for `Onboard`, `Load` and `Withdraw`, `vendor_id` / `product_id` and `instrument_vendor_id` / `instrument_product_id` all identify the instrument,
  - `Onboard` outcomes report population in the count fields.
- `transaction_intent_event` is emitted for `Onboard`, `Load` and `Withdraw` and their legs, with `message_kind` absent.
- `state_snapshot` Pop entries must include:
  - `own_funds` (money object),
  - per `product_links[]` entry: `instrument_balance`, `available_balance`, `held_amount`, and the link parameters `load_target_amount`, `loads_per_month`, `withdraws_per_month`.
- `state_snapshot` instrument product entries must include `customer_balance_amount`.
- Container balance payloads for a context-scoped container carry `pop_id`, one row per Pop.
- `tick_committed` summary must report, per tick: income, loaded amount, withdrawn amount.

#### Stage 4 — `MAL`

- `state_snapshot` must include a top-level `mal` object: `mal_id`, `mal_label`, cumulative `absorbed_txn_count` and `absorbed_amount`, and the same two for the committed tick.
- `state_snapshot` Pop entries must include `mal_count` (population on `MAL`).
- `action_outcome` for absorbed spend: `action_type = Transact`, `intent_kind = Absorb`, `vendor_id = mal_id`, `product_id` null, no instrument fields, reason `OK_MAL_ABSORBED`.
- No `transaction_intent_event` or other pipeline event is emitted for absorbed spend.
- `tick_committed` summary must report absorbed totals separately from transact totals of resolved products.

#### Stage 5 — share of wallet

- `state_snapshot` Pop entries:
  - `mal_count` is removed,
  - add `wallet_funds_total` (`W`), `mal_wallet_share` (`F / W`), and per `product_links[]` entry `wallet_share` (`B_i / W`), as used for the committed tick's allocation. Shares are emitted as floats in `[0, 1]`; all are `0` when `W` is zero.
  - per `product_links[]` entry: `active_count`, `dormant_count`.
- `transaction_intent_event` for a `Spend` or `Return` carries `geography`, `category`, `presence`, and, from the channel onward, `mcc` and `threeds_rate`.
- `action_outcome` for absorbed spend carries the need's `geography`, `category` and `presence` when the absorption is of one need. A funds-share absorption that covers several needs may omit them and report the total.
- `Load` outcomes name the funding rail as `vendor_id` / `product_id`, and the instrument as `instrument_vendor_id` / `instrument_product_id`.
- Settlement events carry the Stage 5 demand ids: `sd_load_pop_to_rail`, `sd_load_rail_to_issuer`, `sd_withdraw_issuer_to_rail`, `sd_withdraw_rail_to_pop`, `sd_mal_absorb`.
- Pop own funds are the Pop container balance. The `MAL` snapshot includes its container balance.

### Non-payment consequences (ADR-0007)

- `operator_message_event` for a `warning` step uses `message_type` `non_payment_warning`, severity `warning`, and carries the authored `text` and the unpaid aggregate as a money object. That aggregate counts only overdue invoices (spec `33`).
- `state_snapshot` product entries include `disabled_counterparties`: the counterparty ids whose gate is closed on that product. The list is empty when none are closed.

### Money storage (ADR-0008)

- `state_snapshot` Pop entries keep `own_funds` as cash plus claims, and add `cash_in_hand` and `bank_claim`.
- Container rows for a `{ctx.holder}` container carry `holder_id` and `claim_ref`. For a Pop claim, `holder_id` is the `pop_id` and `pop_id` remains populated. For an issuer claim, `holder_id` is the issuer instrument `product_id` and `pop_id` is null. `claim_ref` is the holder's reference. Those two fields are the claim identity. A path may also contain `claim_ref`.
- A two-stock payment emits one `settlement_resolution_event` and one `value_transfer_event` per stock. The resolution `transfer_ids` lists those stock-transfer ids, the claim transfer first, then `pop_cash`. A backing-cash movement emits its own `value_transfer_event` and is not listed in `transfer_ids`.
- When a claim row is a transfer end, that end carries `source_holder_id` and `source_claim_ref`, or `destination_holder_id` and `destination_claim_ref`. Its product id is the custodian product and its agent id is the custodian vendor, on every code path that moves that row.
- A custodian refusal uses the existing gate reason or payment-failure message. No new operator message type is added.
- A `Load` outcome names the custodian as `vendor_id` / `product_id` when the Pop has a custodian, and the instrument as `instrument_vendor_id` / `instrument_product_id`.
- `containers[]` includes custodian cash, deposit rows, Pop `pop_cash`, and issuer `customer_funds_cash_container`.
- A refused intent carries reason `COUNTERPARTY_TX_DISABLED`.
- Penalty invoices appear as ordinary fee invoices. They are not marked as part of the originating contract's unpaid aggregate.

### Message and action acknowledgement contract

- Message events (`operator_message_event`) are informational and should include:
  - `message_id`, `severity` (`info` | `warning` | `critical`), `message_type`, `agent_id`,
  - entity correlation fields (`invoice_id` and/or `settlement_demand_id` where applicable).
- Required message triggers include at minimum:
  - unpaid item at/after `payment_due_date`,
  - `non_payment_warning` when a warning step fires,
  - auto-pay skipped because item is on hold,
  - auto-pay failure (insufficient funds / missing container mapping),
  - unsolicited advisement with no mapping.
- A failure or a hold skip emits its message when that condition first holds for the invoice. The same message is emitted again only when the condition changes: a different reason, a different residual, or the item leaving that condition. A later round of the same tick, and a later tick in which the same condition continues, do not emit it again. Every payment attempt still emits its `settlement_resolution_event`.
- Operator action acknowledgements (`operator_action_ack_event`) must reference underlying entity IDs and action type (`pay_now`, `hold`, `release_hold`).
- Operator actions are not bound to `message_id`; they are bound to `invoice_id` / `settlement_demand_id`.
- Action acknowledgement payload must indicate which entity key was used (`invoice_id` or `settlement_demand_id`) and whether target resolution succeeded.
- Non-payable informational advisements (`payable=false`) must not expose payment actions in operator UIs.

### Container balance visibility contract

- `state_snapshot` should include container balances sufficient for Accounts/Obligations diagnostics.
- Optional `container_balance_event` may be emitted on balance changes; if omitted, snapshot deltas must still provide full observability.
- Minimum container balance payload for Accounts diagnostics should include:
  - owner identity (`agent_id` where applicable),
  - `product_id`,
  - `container_ref`,
  - `current_balance`,
  - optional `opening_balance`,
  - optional `scheduled_total` / pending-delta summary.

### Event history (ADR-0006)

**Binding:** required (**`72-adr/0006-bounded-client-history-and-server-event-history.md`**). The client rule, the server rules and Stage 3 client use apply now. Endpoint: **`51-api-contract.md`** §Event history query. TUI behavior: **`60-screen-specs.md`** §TUI history window.

#### Client rule (Stage 1)

- The stream is not replayed. A client receives events from the moment it connects.
- A client must bound what it keeps from the stream. It must not keep every event of a run.
- Balances and other current state come from `state_snapshot`, not from kept events.

#### Sequence numbers (Stage 2)

- Every stream envelope carries `seq` beside `event` and `data`: `{ "event": ..., "data": ..., "seq": ... }`.
- `seq` is an integer. It starts at `1` for each world generation and rises by one per emitted event, in emission order.
- `state_snapshot` carries `last_event_seq`: the `seq` of the last event emitted before it. The snapshot event's own `seq` is not included. When no event of this world generation has been emitted yet, `last_event_seq` is `0`.
- `GET /snapshot` returns the `seq` of the last event emitted so far in the current world generation, snapshot events not included. In the middle of a tick that value is higher than the `last_event_seq` of the latest `state_snapshot`. Reading the snapshot emits nothing and does not change `last_event_seq`. The two values agree immediately after a `state_snapshot` and before any later event.
- The snapshot embedded in `world_restarted` follows the same rule. It is built before `world_restarted` is emitted, so after a reload its `last_event_seq` is `0`. The `state_snapshot` that follows has `last_event_seq` equal to the `seq` of `world_restarted`.

#### History store (Stage 2)

- The server records every stream event except `state_snapshot`, `server_shutdown`, `world_restarting`, `world_restarted` and `world_restart_failed`.
- A record holds `seq`, `tick_id`, `event` and the whole `data` payload, unchanged.
- The record's `tick_id` is the payload's `tick_id` when it has one. Otherwise it is the in-progress tick, or the last committed tick when no tick is in progress.
- **Retention:** the in-progress tick and the last `debug_history_max_ticks` committed ticks. When tick `T` commits, records of ticks `<= T - debug_history_max_ticks` are removed.
- The store belongs to one world generation. It is emptied when a new world is initialized and is lost when the server exits.
- Recording and reading history never change simulation outcomes.

#### Snapshot additions (Stage 2)

- `config.debug_history_default_ticks` and `config.debug_history_max_ticks`.
- `last_event_seq`, as defined under Sequence numbers.
- `obligations` (`array`): every open obligation, that is every invoice that is payable and has no settlement with `final_status = paid`. Each entry carries:
  - the fields of its `invoice_transaction_event`,
  - `on_hold` (`boolean`),
  - `last_resolution`: the payload of its latest `settlement_resolution_event`, or null when there has been none.
- `ledgers` (`array`): one entry per ledger row. A product-wide ledger is one row, keyed `(product_id, ledger_ref)`, with `holder_id` null. A ledger whose path contains `{ctx.holder}` is one row per holder, keyed `(product_id, ledger_ref, holder_id)`. Each entry carries `product_id`, `ledger_ref`, `holder_id`, `path`, `currency`, `net_amount` and `posting_count`.
  - `net_amount` is the opening amount of that row, plus the sum of postings into it, minus the sum of postings out of it, over the world generation. A `customer_funds` row opens at the link `opening_balance`. Every other ledger row, product-wide rows included, opens at `0`. No config field authors another opening amount. `net_amount` may be negative.
  - A row is listed once a link `opening_balance` opened it, including at `0`, or a posting moved it. A declared ledger that neither has touched is not listed.
  - A product-wide ledger whose path pattern has a context placeholder is still one row. Its `path` is the first path posted, and `net_amount` and `posting_count` cover every expanded path.
- `containers[]` entries additionally carry `movement_net` and `movement_count`, over every `value_transfer_event` of the world generation whose status is not `failed`.
- The numeric typing contract applies to every new count and amount.

#### Client use of history (Stage 3)

- On connect, a client fills its window from the history endpoint and then continues with the live stream.
- It uses `seq` to join the two: an event is applied once, and no event between the fill and the live stream is skipped. `last_event_seq` on the snapshot the client just read is the highest `seq` already reflected in that snapshot. A recorded event with a higher `seq` is not yet in that snapshot.
- A client that finds a different `world_generation` in a history response than in its snapshot discards the response and reads the snapshot again.

### Payload minimums for date/currency visibility

- `tick_committed` minimum extension:
  - `tick_id`
  - `simulation_date`
  - amount-bearing fields with explicit currency context
- `state_snapshot` minimum extension:
  - `tick_id`
  - `simulation_date`
  - `scenario_start_date_resolved`
  - `default_currency`
  - `config.amount_scale_dp`
  - `config.amount_rounding_mode`

### Ordering requirement

For a given tick `T`, lifecycle events must preserve order:

1. `tick_intake_window_opened`
2. `tick_intake_window_closed`
3. `tick_user_inputs_processed`
4. `tick_committed`

Command and outcome events may interleave by phase, but must not violate this lifecycle order.

For asynchronous routed legs, cross-tick ordering should follow:

1. origin tick emits routed intent as `pending`,
2. resolution tick emits routed intent as `executed` or `rejected`,
3. if resolved `executed`, destination-side fee/posting/transfer events may follow in that same resolution tick.

When pause is requested during intake-open for tick `T`:

1. `tick_intake_window_opened`
2. `pause_requested`
3. `tick_intake_window_closed`
4. `tick_user_inputs_processed`
5. `tick_committed`

If pause-pending is still active at step 5, next state snapshot must indicate `paused`.

`pause_requested` may equally arrive between steps 3 and 5 (after intake close); the remaining order is unchanged.

When a pending pause is cancelled by **Resume** during tick `T`:

1. `pause_requested`
2. `pause_cancelled`
3. remaining lifecycle events for tick `T` in normal order; the post-commit state snapshot must indicate `running` and tick `T+1` starts as usual.

When pause is requested after tick `T` has committed (inter-tick wait):

1. `tick_committed` for tick `T`
2. `pause_requested` with `tick_id = T`
3. `state_snapshot` indicating `paused`

`tick_intake_window_opened` for tick `T+1` must not be emitted until the run is resumed or **Next Day** is requested.

---

## Shutdown and reconnect contract (prototype requirement)

- Server must emit `server_shutdown` to SSE subscribers before intentionally closing event streams.
- `server_shutdown` payload should include at least:
  - `reason` (for example: `manual_shutdown`, `config_reload_restart`, `deploy`)
  - `grace_period_ms` (time before stream termination when possible)
  - `reconnect_after_ms` (recommended client retry delay)
  - `will_restart` (boolean)
- After emitting `server_shutdown`, server may close SSE connections.
- Clients should treat stream close without prior `server_shutdown` as unexpected failure and apply exponential backoff reconnect.
- Clients should treat stream close after `server_shutdown` as expected transition and reconnect using provided delay hint.
- Clients should not surface a transport-error banner for expected close after `server_shutdown`; UI should show an expected lifecycle transition instead.
- `server_shutdown.will_restart == true` is required for reload-driven restarts (`reason=config_reload_restart`).
- When `server_shutdown.will_restart == false`, clients may switch from reconnect loop to explicit "server offline" state after bounded retries. That offline notice uses the warning tone.
- `world_restarted` and `world_restart_failed` end the expectation that a reload will close the stream.

### Manual reconnect (required)

The "server offline" state must not be terminal for the client session. The operator must be able to request a connection attempt whenever no event stream is live.

- **Available:** while offline (retries halted) and while waiting between automatic retries. In the second case it skips the remaining wait.
- **No-op:** while the stream is live or an attempt is already in progress. A client must never hold more than one event stream or retry loop.
- **Attempt:** starts immediately, with a bounded connect timeout (at most 10 seconds) on each request of that attempt. The open stream itself has no read timeout.
- **Retry budget:** a manual request resets the retry count and backoff delay. If the attempt fails, the automatic policy above resumes with that fresh budget, so a `will_restart=false` client may return to "server offline", where manual reconnect is available again.
- **Success:** leave the offline state, clear the lifecycle banner, and rebuild displayed state from a new `/snapshot`. If the client had received `server_shutdown`, treat the server as a new session and clear accumulated world state (logs, books, accounts, obligations, messages) first, even if tick id and world generation do not show a change.
- A client also treats the world as replaced, and clears accumulated state, when `world_generation` changes, when `tick_id` moves backwards, or when the new snapshot's `last_event_seq` is below a `seq` the client already applied. A server replaced with no `server_shutdown`, whose tick and `last_event_seq` are both at or above what the client applied, cannot be told from the same world. A server instance id is deferred.
- **Failure:** keep the previously displayed state and logs.
- Each manual request and its outcome, including the failure reason, is logged.

---

### Neighborhood flows (ADR-0011)

**Binding:** required when handoff `95` is delivered. The diagram contract is `60-screen-specs.md` §Neighborhood flows. This section names the snapshot and event fields that diagram reads.

- Each `state_snapshot` product entry carries `bound_products` (`array`). Each element is `{ "role": <role name>, "product_id": <product id> }` for a `pipeline_role_bindings` entry that names a product. A role that names only an agent is omitted. A context reference is omitted. The array is ordered by `role` ascending. It is empty when the product binds no product.
- `bound_products` is observability. It does not change routing, settlement or any other simulation outcome. The TUI ignores it.
- Stocks the Transfers layer shows, from the latest snapshot. Handoff `95` called this layer Money. The fields do not change:
  - a Pop: `cash_in_hand`, `bank_claim`, and each `product_links[]` `instrument_balance` and `held_amount`,
  - a product: each `containers[]` row of that `product_id`, `current_balance`, and `held_amount` when the product carries it,
  - `MAL`: `mal.container_balance`,
  - a vendor: no stock of its own. Its products carry the stocks.
- A Transfers flow uses `value_transfer_event` of the committed `tick_id`: `amount`, `status`, `source_product_id`, `destination_product_id`, `source_holder_id`, `destination_holder_id`.
- A Payments flow uses `settlement_resolution_event` of that tick: `final_status`, `settled_amount`, `payer_product_id`, `beneficiary_product_id`, `debtor_agent_id`, `creditor_agent_id`. Handoff `95` called this layer Settlement. The fields do not change.
- A population absorption uses `action_outcome` of that tick with `intent_kind` `Absorb`: `pop_id` and `successful_total_amount`.
- A message edge uses `transaction_intent_event` of that tick: `status`, `product_id`, `destination_product_id`, `intent_id`, `amount`. An intent is drawn when `status` is not `rejected`.

## Web client (ADR-0009)

**Binding:** required. Handoff **`93`** is delivered and merged.

- The web client uses the same SSE stream, snapshot, history fill and `seq` join as the TUI (**§Event history**, **§Manual reconnect**).
- Commands stay on the existing HTTP endpoints. The stream remains one-way (ADR-0001).
- A browser `EventSource` on the same origin as `GET /` is the play transport. No CORS headers are required for this slice.

## Contents (to complete)

- Channel(s): WebSocket vs SSE
- Message types: full snapshot vs patch (including post-tick snapshots)
- Throttling / coalescing rules
- Client reconnection and resume (must recover tick id, paused state, speed; recent history is covered by **§Event history**)
