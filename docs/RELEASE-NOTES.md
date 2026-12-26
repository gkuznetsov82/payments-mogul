# Release Notes

Release notes are kept per delivered stage. Every entry carries the **Agency
Boundary Audit** required by `docs/spec/72-adr/0003-agent-owned-intent-generation-and-release-audit.md`;
a stage is not delivered while any audit check fails.

---

## ADR-0005 Stage 2 — Message patterns

**Handoff:** `docs/spec/78-message-patterns-stage2-handoff.md` (ADR-0005 decisions
16–21, reviewed by the owner 2026-12-24).
**Delivered:** 2026-12-25.

### What changed

- Every channel (`SinkChannelProduct`) declares a **`message_pattern`**:
  `single_message` or `dual_message`. There is no default. `dual_message`
  requires `capture_delay_days` (integer `>= 1`) and accepts `capture_rate`
  (`0..1`, default `1.0`). Pattern parameters are channel product config and
  never appear in pipeline profiles.
- The channel turns a Pop's `Spend` / `Return` into **channel messages** with
  reserved ids, and its profile is matched against those ids: `Spend` /
  `Return` (`financial`) under `single_message`; `Spend-Authorization`,
  `Spend-Clearing`, `Return-Authorization`, `Return-Clearing` under
  `dual_message`. A profile may carry all six entries and serve both patterns.
- **Authorization chain** (dual message, tick of the root): decides the root,
  moves no money, records the authorized quantity in the new
  `authorized_transact_count` / `authorized_transact_amount` counters of every
  product on the chain, opens a **hold** at the instrument for a `Spend`
  (`RetailPayment-Card-Prepaid.held_amount`, per Pop), and leaves an **open
  authorization** at the channel. The Pop receives the authorized quantity.
- **Clearing chain** (dual message, `capture_delay_days` ticks later): submitted
  by the channel from `VendorAgent.Transact()`, before any Pop transacts, as
  its own synchronous chain. Stopped only by gates, makes no pseudo-random
  draw. Clears `authorized × capture_rate` for a `Spend` (a `Return` clears in
  full), commits it to the successful counters, runs the rules triggered by
  clearing ids with the clearing tick's accrual dates, and releases the hold
  of the authorization in full. A clearing stopped by a closed gate stays open
  and is resubmitted every tick (each attempt emits `rejected` events); it
  clears exactly once after the gate reopens. A clearing of zero quantity
  still releases the hold and closes the authorization.
- **Refunds follow the channel's pattern.** At a dual-message channel a
  `Return` is authorized in the tick of the `Spend` (declined only by gates,
  the instrument included; never reduced by friction; no hold) and cleared in
  full after the delay. At a single-message channel it stays one `financial`
  chain.
- **Friction** applies to the approval message of a `Spend` only
  (`authorization` or `financial`), never to a clearing or to a `Return`. The
  Stage 1 rule "friction when `root_kind` is `Spend`" is retired.
- **Events and snapshots** (spec 52 §Stage 2): `transaction_intent_event` carries
  `message_kind` and `root_tick_id`, and on clearings `authorized_txn_count` /
  `authorized_amount`; a clearing repeats the `root_intent_id` of its
  authorization and is emitted as `original_incoming` with `intent_id =
  Spend-Clearing` / `Return-Clearing`. `action_outcome` carries
  `message_pattern`. Product snapshots carry the authorized counters; channel
  snapshots `message_pattern`, `capture_delay_days`, `capture_rate` and open
  (refund) authorization count and amount; instrument snapshots `held_amount`.
  `tick_committed` reports `spend_authorized_*`, `spend_cleared_*`,
  `return_authorized_*`, `return_cleared_*`.
- **Validation** (spec 50 §Stage 2): `E_CHANNEL_MESSAGE_PATTERN_INVALID`,
  `E_CHANNEL_CAPTURE_PARAM_INVALID`, `E_PIPELINE_INTENT_ID_RESERVED`; the
  static route walk starts from the channel messages of the pattern, each
  walked separately; `W_SPEND_ROUTE_MISSES_INSTRUMENT` is evaluated on the
  `Spend-Authorization` walk and the new `W_CLEARING_ROUTE_MISSES_INSTRUMENT`
  on the clearing walks.
- **Engine:** a `PipelineExecutor` is wired for every config. Without an
  executable pipeline it treats the channel as the terminal and emits no
  pipeline event, which replaces the vendor-side fallback path.
- **Migrated in place:** `configs/prototype_v3_runtime_example.yaml` (server
  default) is dual message with `capture_delay_days: 1`, `capture_rate: 1.0`;
  the acquirer, scheme and processor forward the authorizations; the issuer's
  customer-funds debit and cardholder fee, the scheme's fee and settlement
  demand, and the processor's fee are triggered by clearing ids; the
  refund-side rules by refund clearing ids. `tests/fixtures/v3_pipeline_full.yaml`
  carries a dual-message card channel and a single-message QR channel with a
  second Pop. `configs/prototype_v0.yaml` and
  `configs/prototype_v2_foundations_example.yaml` declare `single_message`.
- **TUI** View A rows show authorized and cleared totals side by side, the
  channel's pattern and open authorizations, and the instrument's held
  amount; the Pipeline log shows the message kind.

### Retired (no flag, no fallback)

- Issuer friction keyed on `root_kind`; a `root_intent_id` shared by every
  instance of a root; a channel without `message_pattern`; a `Return` that
  travels as one message at a dual-message channel; same-day money movement
  and scheme/processor charges in the default world; the vendor's
  no-executor transact path.

### Known Stage 2 simplifications (replaced by later stages)

- The `Return` basis is the authorized `Spend` of the same tick.
- Holds are recorded but do not limit spending (Stage 3).
- No authorization expiry, reversals, partial or multiple captures.
- Seeded customer funds; no `Load` / `Withdraw` (Stage 3); no `MAL` and no
  share of wallet (Stages 4 and 5).

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` routes roots it receives from `VendorAgent.handle_transact_from_pop` and clearings of authorizations the channel recorded from those roots; it reads no Pop knob and carries no capture rate or delay (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). `capture_rate` / `capture_delay_days` are channel product behavior, read from the channel product, never from a profile. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §GenericPop (channel-directed) and §Stage 2 §GenericPop define `Spend` / `Return` generation; `SubmitDueClearings()` is a derivative of a Pop-emitted root (ADR-0005 decision 18, spec 31 §Stage 2 §VendorAgent). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `refund_to_purchase_ratio`, `daily_active`, `daily_transact_*`, `channel_links[].spend_share` live on `world.pops[]`; `message_pattern`, `capture_delay_days`, `capture_rate` live on the channel product (`world.vendor_agents[].products[]`). `TransactionIntentConfig` keeps `extra="forbid"` (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_message_patterns.py::test_clearing_events_correlate_with_their_authorization` (a clearing produces no `action_outcome` and repeats the Pop root's `root_intent_id`), `::test_capture_parameters_do_not_change_the_authorization_series`, `tests/test_channel_routing.py::test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend`, `tests/test_pipeline.py::test_adr0003_pop_emits_only_purchase_when_ratio_zero`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event`, authorization and clearing alike, shares the `root_intent_id` and `root_tick_id` of a Pop-emitted root and carries the Pop's context (`tests/test_message_patterns.py::test_authorization_chain_emits_five_events_with_one_root`, `::test_root_intent_ids_are_unique_per_root_instance`, `::test_events_and_snapshots_carry_stage2_fields`). |

Full suite at delivery: 367 passed.

---

## ADR-0005 Stage 1 — Channel-directed spend and scheme-mediated routing

**Handoff:** `docs/spec/77-channel-routing-stage1-handoff.md` (ADR-0005, accepted 2026-12-23).
**Delivered:** 2026-12-25.

### What changed

- The Pop spends at a **channel** (`SinkChannelProduct`) with an instrument it
  holds. The spend travels channel → acquirer → scheme → processor → issuer as
  one synchronous, same-day clearing chain. The pop→issuer transact path is
  retired for every config; there is no schema gate and no fallback.
- `world.pops[].channel_links[]` (channels used, with `spend_share`) joins
  `product_links[]` (instruments held). `Spend` and `Return` are the fixed
  Pop-emitted root ids.
- Every intent carries an **intent context** (root kind, pop, instrument,
  origin, upstream). Profiles may name parties through `ctx.instrument`,
  `ctx.instrument.<role>`, `ctx.upstream` and `ctx.origin`; the scheme and
  processor bill whichever issuer's card was used.
- **Chained routing** with exact `intent_id` matching to any depth. The
  `refund` substring convention is retired.
- **Acceptance ratio** along the synchronous path replaces all-or-nothing
  gating: one accepted quantity is committed on every product of the route and
  returned to the Pop, so Pop outcome and root intent always agree. A closed
  product anywhere on the route fails the spend at the channel in the same tick
  (`SYNC_SUBDEP_FAILED:<reason>`).
- `root_intent_id` is unique per root instance (tick, Pop, instrument, origin,
  root kind).
- New validation set (spec 50): ten hard codes, three warnings, and a static
  route walk with cycle detection.
- Shipped configs and the test fixture were migrated in place
  (`configs/prototype_v3_runtime_example.yaml` stays the server default).

### Known Stage 1 simplifications (replaced by later stages)

- Single clearing message; no authorization (Stage 2).
- Seeded customer funds; no `Load` / `Withdraw`; spend is not limited by
  balances (Stage 3).
- No `MAL` and no share of wallet (Stages 4 and 5).
- A `Spend` whose route does not reach the instrument is still accepted at the
  channel (`W_SPEND_ROUTE_MISSES_INSTRUMENT`); Stage 3 rejects it.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` only routes roots it receives from `VendorAgent.handle_transact_from_pop`; it reads no Pop knob (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). The `refund` substring branch was removed. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §GenericPop (channel-directed) defines `Spend` / `Return` generation; routing config only relabels (ADR-0005 §Reading of ADR-0003). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `refund_to_purchase_ratio`, `daily_active`, `daily_transact_*`, `channel_links[].spend_share` live on `world.pops[]`. `TransactionIntentConfig` keeps `extra="forbid"` and `E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN` (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields`, `::test_v4_pipeline_source_volume_ratio_field_rejected`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_channel_routing.py::test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend`, `::test_return_volume_equals_accepted_spend_times_ratio_same_tick_same_channel`, `tests/test_pipeline.py::test_adr0003_pop_emits_only_purchase_when_ratio_zero`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` shares the `root_intent_id` of a Pop-emitted root and carries the Pop's context (`tests/test_channel_routing.py::test_one_spend_produces_five_intent_events_sharing_one_root`, `::test_events_and_snapshots_carry_channel_directed_fields`). |

Full suite at delivery: 319 passed.
