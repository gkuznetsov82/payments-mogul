# Release Notes

Release notes are kept per delivered stage. Every entry carries the **Agency
Boundary Audit** required by `docs/spec/72-adr/0003-agent-owned-intent-generation-and-release-audit.md`;
a stage is not delivered while any audit check fails.

---

## ADR-0005 Stage 4 — Market At Large

**Handoff:** `docs/spec/80-market-at-large-stage4-handoff.md` (ADR-0005 decisions 6, 7,
29 and 30; 29–30 accepted by the owner 2026-12-24).
**Delivered:** 2026-12-26.

### What changed

- **`MAL` (Market At Large) exists in every world** (spec 11 §MAL, spec 31
  §Stage 4 contracts). It is a built-in `mesa.Agent`, exactly one per world,
  iterated after the vendors and before the Pops in both phases; its own turn
  does nothing. Optional `world.mal` names it (`mal_id` default `MAL`,
  `mal_label` default `Market At Large`). It is not a vendor: no products, no
  profile, no gates, no control command, no random draw, not in any command
  target list. It is the **terminal** sink: it plugs into nothing, unlike the
  path sinks that sit on a route.
- **`MAL` mass is derived**: `pop_count − Σ onboarded_count` over a Pop's
  instrument links (`GenericPop.mal_count`). It is never stored.
- **Exclusive onboarding** (decision 29). A unit of population is on `MAL` or
  on exactly one resolved instrument. The `Onboard` requests of one
  `Onboard()` call are computed per link as before and then limited by the
  `MAL` mass at the start of the call; if together they exceed it, every link
  is scaled by the same factor. `Σ onboarded_count <= pop_count` holds at
  config load (`E_ONBOARDED_TOTAL_INVALID`) and at every tick. Once `MAL` is
  empty the Pop emits no onboarding traffic. Nothing returns population to
  `MAL`.
- **Own funds are shared per capita** (decision 30). After income the Pop fixes
  two limits from own funds at that moment, with `r = Σ onboarded_count /
  pop_count`: the loads of the tick are scaled to the **load limit**
  `own_funds × r`, and `MAL` absorbs at most the **`MAL` limit**
  `own_funds × (1 − r)`.
- **The `MAL` pass** runs last in each Pop's `Transact()` (after income,
  `Load`, `Spend`/`Return`, `Withdraw`): demand is `MAL mass × daily_active ×
  (daily_transact_count, daily_transact_amount)` at the Pop's own parameters;
  the absorbed amount is `min(demand amount, MAL limit)` and the count is
  scaled by the same factor. The Pop calls `MarketAtLarge.AbsorbFromPop`,
  reduces its own funds and records one outcome (`action_type = Transact`,
  `intent_kind = Absorb`, `vendor_id = mal_id`, `product_id` null, no
  instrument fields, reason `OK_MAL_ABSORBED`). A pass with zero demand
  records nothing. No `Return` follows, and no intent, fee, settlement demand,
  posting or transfer is produced: the pipeline does not know `MAL`.
- **Conservation** (spec 32): money is created only by income and destroyed
  only by absorption. Every tick, Δ(all Pops' own funds + all container
  balances) = income − absorbed; the cumulative `MAL` amount closes the
  identity.
- **Validation** (spec 50 §Stage 4): `E_MAL_ID_INVALID` (empty `mal_id`, or
  equal to a `vendor_id`), `E_ONBOARDED_TOTAL_INVALID` (links together exceed
  `pop_count`; a single oversized link still gives `E_ONBOARDED_COUNT_INVALID`).
  A link that names `mal_id` as its vendor fails with the existing
  target-missing codes; a control command addressed to `mal_id` is ignored
  like one for an unknown vendor.
- **Events and snapshots** (spec 52 §Stage 4): `state_snapshot` gains a
  top-level `mal` object (`mal_id`, `mal_label`, cumulative and committed-tick
  `absorbed_txn_count` / `absorbed_amount`, plus `mal_count`, `pop_count`,
  `population_share` and per-Pop rows for the View A row) and `mal_count` on
  every Pop entry; `tick_committed` reports `absorbed_txn_count` /
  `absorbed_amount` apart from the `transact_*` totals of resolved products.
  Counts are integers, amounts at `amount_scale_dp` (money objects in v2 mode).
- **TUI** (spec 60 §View A, Stage 4): a `Market At Large (MAL)` row apart from
  the vendor roster shows population on `MAL` with its share and the absorbed
  spend (cumulative and for the tick); it has no gates and no drill-down and
  is not in the command-target list. The Pop block shows `on_mal=`; the
  `tick_committed` log line shows `absorbed=`.
- **Configs.** The default config and the fixture run unchanged: every shipped
  Pop starts wholly on `MAL` (`onboarded_count: 0`), so from a cold start
  `MAL` absorbs spend in the first tick and its population share falls as the
  issuer onboards (default world: 95.9% → 91.9% → 87.7% over three ticks).

### Implementation choices worth knowing

- The emitted `mal_count` of a Pop is `pop_count − Σ emitted onboarded_count`,
  so the identity holds in integers on the wire; internally it is the float
  complement.
- `MarketAtLarge.snapshot` carries `mal_count`, `pop_count` and
  `population_share` (a float in `[0, 1]`, the same convention as the Stage 5
  shares) beyond the fields spec 52 lists, so the TUI need not derive them.
- The `MAL` limit is additionally capped by own funds at the time of the pass
  (a no-op by construction, since loads cannot exceed the load limit); the
  absorbed amount keeps float precision internally like every other stock.
- The per-link cap `min(pop_count × daily_onboard, remaining)` of Stage 3 is
  subsumed by the `MAL` mass limit and no longer appears separately.

### Retired (no flag, no fallback)

- Onboard requests limited only per link; loads limited by the whole of own
  funds; a world in which the sum of a Pop's `onboarded_count` can exceed
  `pop_count`; the Stage 3 own-funds identities that ignored absorption
  (`tests/test_funding_and_balances.py` now nets out the `Absorb` outcomes).

### Known Stage 4 simplifications (replaced by Stage 5 or open)

- Exclusive onboarding: a Pop cannot leave an instrument quietly for `MAL`,
  and pop mass never returns to `MAL` (issuer offboarding is ADR-0005 open
  question 8).
- `MAL` has no attractiveness, pricing or marketing model; it competes through
  population and the per-capita share of own funds only.
- No refunds of absorbed spend; one `MAL` per world.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/` is untouched by Stage 4. `MAL` mass, the load / `MAL` limits and the absorbed demand are computed in `engine/agents/pop.py` only; `engine/agents/mal.py` only accumulates what it is handed (`tests/test_market_at_large.py::test_absorbed_spend_is_one_outcome_and_no_pipeline_event`). |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §Stage 4 §GenericPop defines the onboarding limit, the two limits and the `MAL` pass; `MarketAtLarge` adjudicates nothing (`AbsorbFromPop` accepts the full quantity, no gate, no friction). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | Stage 4 adds no Pop parameter: `MAL` absorbs at the Pop's own `daily_active`, `daily_transact_count`, `daily_transact_amount`. `world.mal` carries only `mal_id` / `mal_label`. No profile key changed. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_market_at_large.py::test_onboard_requests_are_limited_by_mal_mass_and_scaled_together`, `::test_own_funds_are_split_per_capita_between_loads_and_mal`, `::test_mal_absorbs_demand_at_pop_parameters_capped_by_its_limit`, `::test_mal_absorption_makes_no_pseudo_random_draw`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Absorbed spend emits exactly one `action_outcome` per Pop and tick and no pipeline event; every `transaction_intent_event` still carries one of the five Pop root kinds (`::test_absorbed_spend_is_one_outcome_and_no_pipeline_event`, `::test_events_and_snapshots_carry_stage4_fields`). |

Full suite at delivery: 442 passed.

---

## ADR-0005 Stage 3 — Funding and balances

**Handoff:** `docs/spec/79-funding-and-balances-stage3-handoff.md` (ADR-0005 decisions
4 and 22–28, reviewed by the owner 2026-12-24; 27 changed: no offboarding).
**Delivered:** 2026-12-25.

### What changed

- **Two stocks, not one** (spec 32). Every Pop has **own funds** (`own_funds`
  is required config: `opening_amount` and `daily_income` per unit of
  `pop_count`), fed by exogenous income at the start of every `Transact()`.
  The **instrument balance** is held at the issuer, per Pop, as the Pop's row
  of the instrument's `balance_container_ref`: a **context-scoped** value
  container whose path contains `{ctx.pop}`. The Pop reads balance and
  available balance from the issuer and stores no copy.
- **Five Pop-emitted roots.** `Onboard` in `Onboard()`; then in `Transact()`,
  per Pop and in fixed order: income, `Load` for every instrument link,
  `Spend`/`Return`, `Withdraw`. `Onboard`, `Load` and `Withdraw` are addressed
  to the instrument (`instrument` = `origin` = the instrument, `message_kind`
  absent), matched in its profile, forwarded and adjudicated like any root.
  `Onboard` carries population as its count and zero amount; count-based
  drivers apply to it, amount-based drivers yield zero and emit nothing.
- **Load and Withdraw** follow the Pop's link parameters (`load_target_amount`,
  `daily_load`, `daily_withdraw`, `opening_balance`). The loads of one tick
  are scaled by one factor so that together they never exceed own funds.
  `ctx.pop.own_funds` is the asset-transfer endpoint for the Pop's own funds:
  same-day, all-or-nothing, never below zero. The issuer's profile authors the
  movements: `Load` own funds → balance, `Withdraw` balance → own funds, and
  the purchase and refund clearings between the balance and the issuer's
  settlement container.
- **The issuer approves against the available balance** (balance − holds):
  own ratio for a `Spend` approval is `(1 − friction) × min(1, available /
  requested)`. The friction draw is made whenever the gates are open, whatever
  the balance; a short balance gives `INSUFFICIENT_BALANCE`. A `Return` and a
  clearing are never checked against the balance. `Withdraw` is limited to the
  available balance; `Load` to an instrument without a balance container is
  `NO_BALANCE_CONTAINER`.
- **Approval needs the instrument.** A `Spend` approval whose synchronous
  route does not include the instrument is rejected with
  `INSTRUMENT_NOT_ON_ROUTE`. A config without a pipeline still loads; its
  Pops onboard and never spend.
- **Funding rail.** A fifth Rest-of-World sink (`vendor_funding_row` /
  `prod_bank_transfer`) receives one synchronous leg of every `Load` and
  `Withdraw`; its gates can stop them and it bills the issuer per load. The
  money itself moves same-day between own funds and the balance.
- **No offboarding.** Customers leave quietly through `daily_load` and
  `daily_withdraw`; nothing lowers `onboarded_count` (ADR-0005 decision 27).
- **Events and snapshots** (spec 52 §Stage 3): `action_outcome.intent_kind` is
  one of the five root ids, with `vendor_id`/`product_id` naming the instrument
  for issuer-directed roots; `transaction_intent_event` for `Onboard`, `Load`,
  `Withdraw` and their legs; `value_transfer_event.pop_id` when an endpoint is
  the Pop's balance or own funds; Pop snapshots carry `own_funds`,
  `daily_income` and per link `instrument_balance`, `available_balance`,
  `held_amount`, `load_target_amount`, `daily_load`, `daily_withdraw`;
  instrument snapshots carry `customer_balance_amount`; container rows carry
  `pop_id` (one row per Pop for a context-scoped container); `tick_committed`
  carries `income_amount`, `loaded_count/amount`, `withdrawn_count/amount`,
  `onboarded_count`.
- **Validation** (spec 50 §Stage 3): `E_POP_OWN_FUNDS_INVALID`,
  `E_POP_LINK_AMOUNT_INVALID`, `E_BALANCE_CONTAINER_INVALID`,
  `E_CONTEXT_CONTAINER_MISUSE`, `E_POP_FUNDS_REF_INVALID`,
  `E_OPENING_BALANCE_WITHOUT_CONTAINER`; `E_RATE_OUT_OF_RANGE`,
  `E_AMOUNT_CURRENCY_*` and `E_PIPELINE_INTENT_ID_RESERVED` extended;
  `W_INSTRUMENT_NO_BALANCE_CONTAINER`, `W_BALANCE_NOT_FUNDED`,
  `W_POP_NEVER_LOADS`; `W_SPEND_ROUTE_MISSES_INSTRUMENT` now means every such
  spend is rejected. The static route walk also walks `Onboard`, `Load` and
  `Withdraw` from every known instrument link.
- **Engine.** `ContainerBalanceStore` is keyed `(product_id, container_ref,
  pop_id)`; products read balances through a bound store; asset transfers
  resolve endpoints (ordinary container, Pop row, own funds); the executor
  tallies loaded and withdrawn totals; zero-amount postings and transfers are
  not emitted.
- **Migrated in place:** `configs/prototype_v3_runtime_example.yaml` (own
  funds 200 per unit and income 30 per unit per tick, target balance 100 per
  onboarded unit loaded at 25% of the gap per tick, no customer-funds seed,
  funding rail with a per-load fee, processor card-issue fee);
  `tests/fixtures/v3_pipeline_full.yaml` (both Pops load fully each tick);
  `configs/prototype_v0.yaml` and `configs/prototype_v2_foundations_example.yaml`
  (own funds; their Pops onboard and never spend). The TUI shows own funds and
  per-instrument balances in the Pop block, the customer balance on
  instrument rows, income / loaded / withdrawn on the tick line, and one
  Accounts row per Pop.

### Implementation choices worth knowing

- The Pop floors requested `Load` and `Withdraw` amounts to `amount_scale_dp`,
  and the instrument floors the available balance before computing the
  balance factor, so an approved amount never exceeds the stock it is drawn
  from once the transfer rounds it. Everything else keeps float precision
  internally.
- `GenericProduct` is treated as an instrument class too (it may carry
  `balance_container_ref`); sink classes never are.

### Retired (no flag, no fallback)

- Onboarding adjudicated outside the pipeline (`onboard_product`); the seeded
  customer-funds balance in every shipped config and fixture; spend that no
  balance limits; acceptance of a `Spend` whose route misses the instrument;
  `intent_kind` values other than the five root ids.

### Known Stage 3 simplifications (replaced by later stages or open)

- The instrument balance is one stock per Pop segment, so declines for
  insufficient balance appear only when the whole segment runs short
  (ADR-0005 open question 7).
- One sink stands in for every funding rail; funding is same-day and never
  rests on the rail. No interest, overdraft, value-dated funding.
- No `MAL` and no share of wallet (Stages 4 and 5). No offboarding.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` routes the roots it receives and the clearings of recorded authorizations; it reads no Pop knob (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). `daily_load`, `load_target_amount`, `daily_withdraw`, `daily_income` are read only in `engine/agents/pop.py`. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §Stage 3 §GenericPop defines `Onboard`, `Load`, `Spend`, `Return` and `Withdraw` generation; the issuer only adjudicates (spec 33 §Issuer-directed roots). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `own_funds.*` and `product_links[].load_target_amount` / `daily_load` / `daily_withdraw` / `opening_balance` live on `world.pops[]`; profiles carry only routing and money-movement rules. `TransactionIntentConfig` keeps `extra="forbid"`. |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_funding_and_balances.py::test_load_request_follows_target_gap_and_zero_is_not_emitted`, `::test_withdraw_empties_the_balance_and_quietly_stops_the_spend`, `::test_onboard_is_a_root_intent_with_population_count_and_zero_amount`, `::test_no_offboard_exists_and_onboarded_count_never_falls`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` of the five roots shares the `root_intent_id` and `root_tick_id` of a Pop-emitted root; every `value_transfer_event` is an authored profile rule triggered along such a root (`::test_events_and_snapshots_carry_stage3_fields`, `::test_money_is_conserved_every_tick`). |

Full suite at delivery: 416 passed.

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
