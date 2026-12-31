# Agents

**Status:** Draft

## Purpose

Institution and population **behavior contracts**: state, observations, actions, and who interacts with whom (Mesa-oriented). This chapter defines **payment-industry institutions**, the **corporate structure graph** (ownership, control, and group economics), and **stance / ideology** modifiers. Pop agents are summarized here only as interaction endpoints; pop mechanics are anchored in **`01-principles.md`**.

**Cross-references:** player identity, traits, diplomacy phasing **`10-player-journey.md`**; rails topology **`20-payment-rails.md`**; fees and transfer pricing **`21-fee-economics.md`**; KPIs and reporting views **`23-metrics-kpis.md`**; events and M&A timing **`34-events-scheduler.md`**.

---

## Design inspiration: Capitalism-style corporate depth

**Capitalism Lab** (successor to Capitalism II) treats the player’s empire as a **graph of companies** with **equity stakes**, not a single monolith. Useful patterns to echo (not to clone mechanically):

- **Threshold control** — High ownership (in Lab, **75%+** on a subsidiary) unlocks **operating control** distinct from minority investment.
- **Levels of control** — **Corporate** (strategy, capital, structure) vs **operating unit** (day-to-day levers); Payments Mogul may compress this into institution-level decisions per tick.
- **Intra-group commerce** — Trade and money flows **between controlled entities** are modeled as **internal** (special pricing, access, elimination in group views) vs **arm’s-length** deals with outsiders.
- **Structural change** — **Mergers**, absorbing subsidiaries, and **moving businesses** between controlled companies are first-class long-term actions.

Payments Mogul adapts this to **rails, regulation, and ledger truth**: the important parallel is **economic substance**—who actually bears cost and risk— not just UI grouping.

---

## Institution types (payment domain)

The engine recognizes **institution kinds** (extensible by scenario). Initial catalog (names may vary in YAML):

- **Payment scheme / network** (e.g. card network, domestic scheme—if present)
- **Issuer** (bank or licensed issuer of funds/payment credentials)
- **Acquirer** / **PSP** (merchant-facing acceptance, may be bank or non-bank)
- **BIN sponsor** / **sponsor bank** (when non-bank acquirers require a licensed partner—regime-dependent)
- **Program manager** (product/program ownership where modeled separately from issuer)
- **Regulator** (rule changes, audits, enforcement as scenario mechanics)
- **Optional:** processor, fraud vendor, marketplace platform, etc., when a scenario needs them

Each institution is typically a **legal entity** with its own **books** in the sim (see below). Some scenarios may attach **operating divisions** as sub-units without separate legal personality—specify per scenario.

---

## Prototype v1 minimal agent contracts (Vendor + Pop)

This subsection defines the **minimum authoritative contracts** for `prototype_vendor_pop_v1` (**`11-scenarios.md`**). It intentionally excludes broader governance, diplomacy, and multi-entity strategy.

### Contract conventions (prototype section)

- Field and method identifiers are written in monospace.
- All classes in this slice expose `Onboard()` and `Transact()` tick entrypoints.
- Engine method order per tick is fixed: `Onboard()` on all agents, then `Transact()` on all agents (**`30-architecture.md`**).
- External/API commands update control state only; they do not directly execute counterpart transaction actions.

### `VendorAgent` (prototype profile)

#### Properties

- `vendor_id` (`string`) - Stable identifier.
- `vendor_label` (`string`) - Human-readable label for logs/UI.
- `products` (`map<string, GenericProduct>`) - Product registry owned by this vendor, keyed by `product_id`.
- `operational` (`bool`) - High-level gate; if `false`, request handlers reject.

#### Methods

- `Onboard()` - Tick entrypoint. May be noop for this class.
- `Transact()` - Tick entrypoint. May be noop for this class.
- `HandleOnboardFromPop(pop_id, product_id, requested_pop_count)` - Routes pop onboarding request to owned product handler.
- `HandleTransactFromPop(pop_id, product_id, intent_id, instrument, requested_pop_count, requested_txn_count, requested_total_amount)` - Routes a Pop-emitted root to the owned product. `intent_id` is `Spend` or `Return` in Stage 1. `instrument` is the `(vendor_id, product_id)` the Pop pays with. The successful count and amount returned are the accepted quantity for the whole synchronous path (**`33-transaction-pipeline.md`**).
- `HandleTransactFromVendor(client_id, product_id, transaction_details)` - Routes upstream vendor-originated transaction-intent handoff to owned product pipeline.

#### Request-handler contract

- Vendor validates ownership (`product_id` belongs to `products`) and `operational == true`.
- Vendor delegates decision to product methods.
- Vendor returns normalized result payloads with counts/reason codes.

### `GenericProduct` (prototype profile)

#### Properties

- `product_id` (`string`) - Stable identifier.
- `product_label` (`string`) - Human-readable label.
- `owner_vendor_id` (`string`) - Owning `VendorAgent` id.
- `accepting_onboard` (`bool`) - Gate checked during onboarding decisions.
- `accepting_transact` (`bool`) - Gate checked during transact decisions.
- `onboarded_pop_count` (`integer`) - Aggregate stock currently onboarded to this product.
- `successful_transact_count` (`integer`) - Aggregate successful transaction count.
- `successful_transact_amount` (`number`) - Aggregate successful transaction amount.
- `last_action_result` (`object|null`) - Last decision summary emitted by this product.

#### Control methods (applied from intake commands)

- `CloseOnboarding()` - Sets `accepting_onboard = false`.
- `OpenOnboarding()` - Sets `accepting_onboard = true`.
- `CloseTransacting()` - Sets `accepting_transact = false`.
- `OpenTransacting()` - Sets `accepting_transact = true`.

Control methods are applied during `tick_user_inputs_processed` for the target tick (**`30-architecture.md`**, **`51-api-contract.md`**).

#### Decision methods (owner-internal)

- `OnboardProduct(pop_id, requested_pop_count)` -> `OnboardDecisionResult`
  - Checks `accepting_onboard`.
  - Returns accepted/rejected counts and reason code.
  - Increments `onboarded_pop_count` by accepted count.
- `TransactProduct(...)` -> `TransactDecisionResult`
  - Adjudicates a Pop-origin root. In Stage 1 the only Pop-origin roots are `Spend` and `Return`, and they arrive at a channel product (`SinkChannelProduct`), never at an instrument product.
  - Checks `accepting_transact`.
  - Returns the accepted quantity for the whole synchronous path, with a reason code.
  - Increments successful counters by that accepted quantity.
- `TransactProductFromUpstream(client_id, transaction_details)` -> `TransactDecisionResult`
  - Used for product-to-product handoff when destination product receives routed transaction intent.
  - `client_id` is upstream originating `vendor_id`.
  - `transaction_details` carries intent metadata and amount/value-date context.
  - Execution continues in destination product's attached pipeline profile.

#### Result payload shapes (normalized)

- `OnboardDecisionResult`:
  - `accepted_pop_count` (`integer`)
  - `rejected_pop_count` (`integer`)
- `TransactDecisionResult`:
  - `successful_txn_count` (`integer`)
  - `failed_txn_count` (`integer`)
  - `successful_total_amount` (`number`)
  - `failed_total_amount` (`number`)

Counts must follow the deterministic rounding policy from **`30-architecture.md`** / **`40-yaml-config.md`** before being returned in result payloads.

### `RetailPayment-Card-Prepaid` (extends `GenericProduct`)

#### Additional properties

- `onboarding_friction` (`range<float>`) - Per-tick conversion friction on requested onboarding population.
- `transaction_friction` (`range<float>`) - Per-tick decline friction on requested transaction flow.

This class is an instrument. Pops onboard to it. Spend reaches it from upstream, along the route, and `transaction_friction` reduces the accepted quantity of a `Spend`. A `Return` is not reduced by friction. The instrument receives no Pop-origin spend.

### `SinkProduct` (extends `GenericProduct`, pipeline sink profile)

`SinkProduct` is intended for Rest-of-World path parties such as the acquirer, `Scheme-Access` and `Processor-Services`, where value is captured from incoming routed intents rather than direct pop onboarding or spend.

#### Behavioral constraints

- `OnboardProduct(...)` rejects pop-origin traffic.
- `TransactProduct(...)` rejects pop-origin traffic. A Pop does not spend at a `SinkProduct`.
- `TransactProductFromUpstream(client_id, transaction_details)` is the operational path. Own ratio is `0` or `1` from the gates.
- Sink products compute their own fee accruals and emit invoice-triggered collections per attached pipeline profile.

### `SinkChannelProduct` (extends `SinkProduct`)

A Rest-of-World acceptance channel that Pops spend at.

- `accepted_instrument_classes` (`array[string]`) - Product classes of instruments this channel accepts.
- Accepts Pop-origin `Spend` and `Return` when the instrument's product class is listed.
- Rejects Pop-origin traffic for an instrument it does not accept with reason `CHANNEL_INSTRUMENT_NOT_ACCEPTED`.
- Rejects onboarding. A Pop does not hold a relationship stock with a channel.
- Own ratio is `1` when its gates are open. Optional `transaction_friction` models acceptance failures at the channel.
- Forwards according to its pipeline profile. Sink balance rules apply.

### `GenericPop` (prototype profile)

Pops are stock-flow objects representing aggregated segment mass, not individual persons.

#### Properties

- `pop_id` (`string`) - Stable identifier.
- `pop_label` (`string`) - Human-readable label.
- `pop_count` (`integer`) - Total population stock in this segment.
- `products` (`map<vendor_id, map<product_id, ProductLinkState>>`) - Instruments this Pop holds.
  - `ProductLinkState.known` (`bool`) - Whether this pop evaluates the instrument for onboarding.
  - `ProductLinkState.onboarded_count` (`integer`) - Segment mass currently onboarded to this vendor/product pair.
- `channels` (`map<vendor_id, map<product_id, ChannelLinkState>>`) - Channels this Pop spends at.
  - `ChannelLinkState.known` (`bool`) - Whether the Pop uses the channel.
  - `ChannelLinkState.spend_share` (`float`, `0..1`) - Share of the Pop's spend demand that occurs at this channel.
- `daily_onboard` (`float`) - Share of `pop_count` attempting onboarding per tick.
- `daily_active` (`float`) - Share of onboarded population attempting activity per tick.
- `daily_transact_count` (`number`) - Requested transaction count per active population unit.
- `daily_transact_amount` (`number`) - Requested total amount per active population unit.
- `refund_to_purchase_ratio` (`float`, `0..1`) - Pop behavior control for `Return` generation, as a share of accepted `Spend` for the same instrument and channel in the same tick.

#### Methods

- `Onboard()` - Pop-owned onboarding request generation.
  - Iterates known vendor/product links.
  - Computes requested onboarding mass from `daily_onboard`.
  - Calls `VendorAgent.HandleOnboardFromPop(...)`.
  - Updates `ProductLinkState.onboarded_count` with accepted result.
- `Transact()` - Pop-owned spend generation. For each instrument link with onboarded stock, in sorted order:
  - Computes spend demand from `daily_active`, `daily_transact_count` and `daily_transact_amount`.
  - For each known channel link, in sorted order, whose channel accepts the instrument, generates a `Spend` for `demand × spend_share` and calls `VendorAgent.HandleTransactFromPop(...)` on the channel's vendor.
  - When `refund_to_purchase_ratio > 0` and the `Spend` was accepted in part or in full, generates a `Return` for `accepted Spend × refund_to_purchase_ratio`, same instrument, same channel, same tick, and hands it to the same channel.
  - Records the outcome returned by the channel, which is the accepted quantity for the whole path.
  - Share that falls on a channel which does not accept the instrument generates no intent and is not redistributed.
  - A Pop does not call `HandleTransactFromPop` on an instrument product for spend. A Pop with no channel links generates no `Spend` and no `Return`.
  - The full contract, including intent context, is in "Channel-directed spend contracts" below.

#### Intent-generation authority boundary (normative)

- Per **ADR-0003**, only agent classes may generate economic transaction intents.
- "Generate" includes:
  - deciding whether an intent exists,
  - assigning transaction counts/amounts and directionality,
  - assigning behavior-specific metadata needed by downstream processing.
- Pipeline stages may route or transform transport envelopes for already-generated intents, but must not synthesize new economic behavior intents from other outcomes.
- Pop subclasses may implement distinct behavior models; intent-generation authority remains inside Pop subclasses and must not move to pipeline configuration logic.

### External command boundary (prototype)

- User/API commands in intake windows may modify control state (for example `CloseOnboarding(vendor_id, product_id)`).
- External commands do **not** call `OnboardProduct()` / `TransactProduct()` directly.
- Agent-owned execution path:
  - pops request through `Onboard()` / `Transact()`,
  - vendor/product entities adjudicate through their own methods.

### Prototype scope boundary

For this slice, command authority is limited to accepting valid control commands and enforcing preconditions above. Person traits, diplomacy, board effects, and broader corporate authority logic remain out of scope.

---

## Channel-directed spend contracts (ADR-0005)

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23; Stage 1 delivered 2026-12-25). This section is the Stage 1 contract. The prototype contracts above already state the same path. There is no compatibility gate.

Routing, acceptance ratio and context roles are defined in **`33-transaction-pipeline.md`**. This section defines who does what.

### Who talks to whom

| From | To | Intent | Stage |
|---|---|---|---|
| Pop | Channel product (merchant, ATM, QR merchant) | `Spend`, `Return` | 1 |
| Channel | Acquirer | forwarded purchase / refund | 1 |
| Acquirer | Scheme of the instrument | forwarded purchase / refund | 1 |
| Scheme | Processor of the instrument's issuer | forwarded purchase / refund | 1 |
| Processor | Issuer (instrument product) | forwarded purchase / refund | 1 |
| Pop | Instrument product (issuer) | `Onboard` | 1 (as in v1, outside the pipeline) |
| Channel | Acquirer | authorization, then clearing, for purchases and refunds (dual-message channels) | 2 |
| Pop | Instrument product (issuer) | `Onboard` (as a pipeline intent), `Load`, `Withdraw` | 3 |
| Issuer | Processor | card lifecycle leg of `Onboard` | 3 |
| Issuer | Funding rail | funding leg of `Load` / `Withdraw` | 3 |
| Pop | `MAL` | absorbed spend (no intent, no route) | 4 |

Merchants and acquirers are Rest-of-World sinks (**`01-principles.md`**). The scheme and processor remain sinks as in the current prototype. All four are **path sinks**: they sit on a route and plug into resolved agents.

`MAL` — Market At Large (**`11-scenarios.md`**) — is a different kind of sink. It is terminal: it absorbs the spend of pop mass that is on it and connects to nothing. It is not a channel and does not appear in this table. It arrives in Stage 4 with exclusive onboarding; Stage 5 lets pops onboard with many providers, with spend following `Load` (**ADR-0005**, decisions 6 and 7). Contracts: "Stage 4 contracts" and "Stage 5 contracts" below.

### Root intents

The ids below are fixed. A Pop emits no other root intent.

| `intent_id` | Addressed to | Generated in | Stage |
|---|---|---|---|
| `Spend` | channel product | `Transact()` | 1 |
| `Return` | channel product | `Transact()` | 1 |
| `Load` | instrument product | `Transact()` | 3 |
| `Withdraw` | instrument product | `Transact()` | 3 |
| `Onboard` | instrument product | `Onboard()` | 3 (as a pipeline intent) |

`Offboard` is not a consumer intent (owner, 2026-12-24). Customers rarely close an instrument; they leave quietly by moving their spend and withdrawing their funds. `Offboard` is the issuer's decision to shed customers. It is not specified in any stage yet and will come with dormancy and profitability rules (**ADR-0005**, open question 8).

Order inside `Transact()` once all stages exist: income, `Load`, `Spend` and `Return`, `Withdraw`, absorption by `MAL`.

### `GenericPop` (channel-directed)

#### Additional properties

- `channels` (`map<vendor_id, map<product_id, ChannelLinkState>>`) - Channels this Pop spends at.
  - `ChannelLinkState.known` (`bool`) - Whether the Pop uses the channel.
  - `ChannelLinkState.spend_share` (`float`, `0..1`) - Share of the Pop's spend demand that occurs at this channel.
- `products` keeps its shape and now means **instruments held**.

#### `Onboard()`

Unchanged in Stage 1: onboarding requests go to instrument products only. A Pop does not onboard to a channel.

#### `Transact()`

For each instrument link with onboarded stock, in sorted order:

1. Compute spend demand exactly as the v1 contract computes transact demand: active population, transaction count and total amount from `daily_active`, `daily_transact_count` and `daily_transact_amount`.
2. For each known channel link, in sorted order, whose channel accepts the instrument:
   - generate a `Spend` root intent for `demand × spend_share`, with the intent context of **`33-transaction-pipeline.md`**,
   - call `VendorAgent.HandleTransactFromPop(...)` on the **channel's** vendor,
   - record the outcome returned, which is the accepted quantity for the whole path.
3. If `refund_to_purchase_ratio > 0` and the `Spend` was accepted in part or in full:
   - generate a `Return` root intent for `accepted Spend × refund_to_purchase_ratio`, same instrument and same channel, same tick,
   - hand it to the channel's vendor like a `Spend` and record its outcome.

Rules:

- Share that falls on a channel which does not accept the instrument generates no intent. It is not redistributed to other channels.
- The sum of `spend_share` over a Pop's channel links may be below `1`; the remainder is spend outside the modeled channels.
- A Pop does not call `HandleTransactFromPop` on an instrument product for spend.

#### Intent-generation authority

Unchanged from **ADR-0003**, extended by **ADR-0005**: the Pop decides that a spend exists, its count and amount, the instrument used and the channel addressed. No product and no pipeline profile may originate a `Spend` or a `Return`.

### `VendorAgent` (channel-directed)

- `HandleTransactFromPop(pop_id, product_id, intent_id, instrument, requested_pop_count, requested_txn_count, requested_total_amount)`
  - `intent_id` is the Pop-emitted root id.
  - `instrument` is the `(vendor_id, product_id)` the Pop pays with.
  - Returns a `TransactDecisionResult` whose successful count and amount are the accepted quantity for the whole synchronous path.
- `HandleTransactFromVendor(client_id, product_id, transaction_details)`
  - `transaction_details` additionally carries the intent context.
  - Returns a `TransactDecisionResult` that reflects the path ratio of the intent at this product.
- Vendor gate checks (`operational`, product ownership) are unchanged and apply at every hop.

### Product classes (channel-directed)

#### `SinkChannelProduct` (extends `SinkProduct`)

A Rest-of-World acceptance channel that Pops can spend at.

- `accepted_instrument_classes` (`array[string]`) - Product classes of instruments this channel accepts.
- Accepts Pop-origin `Spend` and `Return` when the instrument's product class is listed.
- Rejects Pop-origin traffic for an instrument it does not accept with reason `CHANNEL_INSTRUMENT_NOT_ACCEPTED`. A conforming Pop never sends such traffic.
- Rejects onboarding: a Pop does not hold a relationship stock with a channel.
- Own ratio is `1` when its gates are open. Optional `transaction_friction` may be configured to model acceptance failures at the channel.
- Forwards according to its pipeline profile.
- Sink balance rules apply: its containers may go negative.

#### `SinkProduct`

- Pop-origin traffic stays rejected.
- Upstream traffic is adjudicated by gates only (own ratio `0` or `1`) and forwarded according to the product's profile.

#### `RetailPayment-Card-Prepaid`

- Is an **instrument**: Pops onboard to it and pay with it.
- Adjudicates intents that reach it from upstream:
  - gates apply to every intent,
  - `transaction_friction` is drawn and applied when `root_kind` is `Spend`,
  - no friction is applied when `root_kind` is `Return`.
- Receives no Pop-origin spend.
- `onboarding_friction` is unchanged.

#### Sink semantics

"Sink" balance rules (negative balances allowed, payments always succeed) apply to `SinkProduct` and every class that extends it.

### Control gates

`CloseTransacting` / `OpenTransacting` and vendor `operational` keep their meaning and are honored at every hop. Closing any product on the path makes the path ratio zero: the spend fails at the channel, and the Pop sees the failure in the same tick.

### Later stages: how to read them

- Stages 2 and 3 were delivered on 2026-12-25 and are runtime-binding. Stage 4 was delivered on 2026-12-26 and is runtime-binding. Stage 5 is **specified, not yet delivered**. It becomes runtime-binding when handoff **`81`** is delivered.
- Each stage replaces the rules it names, in place. No earlier behavior is kept behind a switch.
- Pipeline mechanics for each stage are in **`33-transaction-pipeline.md`**.

### Stage 2 contracts — message patterns (handoff `78`)

The channel product class decides how a `Spend` or a `Return` becomes network messages. The parameters of that decision live in the channel's product config, never in pipeline profiles.

#### `SinkChannelProduct`

Additional properties:

- `message_pattern` (`single_message` | `dual_message`) - Required. How a `Spend` or a `Return` becomes messages (**`33-transaction-pipeline.md`** §Channel messages).
- `capture_delay_days` (`integer`, `>= 1`) - Required for `dual_message`. Ticks between authorization and clearing, for purchases and refunds.
- `capture_rate` (`float`, `0..1`, default `1.0`) - For `dual_message`. Share of an authorized `Spend` that is cleared. A refund is cleared in full.
- Open authorizations (state) - One record per authorized root: intent context, authorized count and amount, `capture_due_tick`.

Additional behavior:

- On a Pop-origin `Spend` or `Return`, produces the channel messages of its pattern and forwards each according to its profile.
- `SubmitDueClearings()` - For each open authorization with `capture_due_tick <= current tick`, in the order of **`33-transaction-pipeline.md`** §Stage 2 Determinism, submits one clearing chain (`Spend-Clearing` or `Return-Clearing`). Closes the record when the chain is accepted; keeps it open otherwise.
- Capture is the channel's decision. A Pop never asks for it.
- Reports `open_authorization_count` and `open_authorization_amount` for purchases, and `open_refund_authorization_count` and `open_refund_authorization_amount` for refunds, in its snapshot.

#### `VendorAgent`

- `Transact()` - For each owned channel product, in sorted `product_id` order, calls `SubmitDueClearings()`.
  - Vendor `Transact()` runs before any Pop's `Transact()` (**`30-architecture.md`**). A clearing therefore settles before the same tick's new authorizations.
  - This is not intent generation in the sense of **ADR-0003**. The clearing is a derivative of a root that a Pop emitted.
- `HandleTransactFromPop(...)` - Unchanged signature. Under `dual_message` the quantity it returns is the **authorized** quantity.

#### All product classes

- New cumulative counters: `authorized_transact_count`, `authorized_transact_amount`. They count authorized `Spend`.
- `successful_transact_count` and `successful_transact_amount` count money-moving messages of a `Spend` only: `financial` and `clearing`.
- No message of a `Return` changes a transact counter.
- Own ratio by `root_kind` and `message_kind` follows **`33-transaction-pipeline.md`** §What applies to each message.

#### `RetailPayment-Card-Prepaid`

- `transaction_friction` is drawn and applied on `authorization` and `financial` messages of a `Spend`. It is not applied on `clearing`, nor on any message of a `Return`.
- A refund authorization is declined only by gates. A closed instrument, or a vendor that is not operational, rejects it.
- Holds (state) - Per Pop, the amount reserved on this product.
  - An accepted `Spend` authorization adds its authorized amount. That hold stays until the clearing is accepted, or until the authorization is released by a zero clearing.
  - An accepted `Spend` clearing ends that authorization hold. It places no pending-debit hold. The cleared amount leaves that Pop's `customer_funds` ledger in the same tick (ADR-0008 decision 93).
  - An accepted `Withdraw` places no hold. The accepted amount leaves that Pop's `customer_funds` ledger in the same tick and is posted to `settlement_funds` (ADR-0008 decision 94).
  - An accepted single-message `Spend` places no hold. The spent amount leaves that Pop's `customer_funds` ledger in the same tick.
  - A `Return` opens no hold.
  - The product reports `held_amount` (total over Pops) in its snapshot.
- Holds are product state. They are not a value container and have no ledger postings.
- Available balance is that Pop's `customer_funds` ledger balance minus that Pop's open authorization holds. An accepted `Spend` and an accepted `Withdraw` have already left that ledger, so neither needs a further hold. A clearing may drive the ledger row below zero. Available balance used for a later `Spend` or `Withdraw` is not below zero.
- The `customer_funds` ledger of an instrument is kept per holder. Its path contains `{ctx.holder}`. A link `opening_balance` opens that holder's ledger row at the same amount as the balance-container row.

#### `GenericPop`

- `Transact()` is unchanged. The outcome recorded for a `Spend` or a `Return` is the quantity the channel returned: authorized under `dual_message`, cleared under `single_message`.
- A `Return` is still generated in the same tick, for `accepted Spend × refund_to_purchase_ratio`. Under `dual_message` that basis is the authorized quantity. This is a known simplification.
- At a dual-message channel the refund is approved in that tick and reaches the cardholder when it clears.

### Stage 3 contracts — issuer-directed intents and balances (handoff `79`)

#### `GenericPop`

Additional properties:

- `own_funds` (`amount`) - The Pop's own money, in `money.default_currency`. A macroeconomic stock (**`32-variables-stocks-flows.md`**). Never negative.
- `own_funds_opening_amount` (`amount` per unit of `pop_count`) - `own_funds` at world start is `pop_count ×` this value.
- `daily_income` (`amount` per unit of `pop_count`) - Exogenous income added every tick.
- Per instrument link (`ProductLinkState`):
  - `load_target_amount` (`amount` per onboarded unit) - Available balance the Pop aims to keep at the instrument.
  - `loads_per_month` (`number`, `>= 0`, default `0`) - How many times per 30 ticks the active mass loads. The daily loading share is `min(1, loads_per_month / 30)`.
  - `withdraws_per_month` (`number`, `>= 0`, default `0`) - How many times per 30 ticks the active mass withdraws. The daily withdrawing share is `min(1, withdraws_per_month / 30)`.
  - `opening_balance` (`amount`, default `0`) - The Pop's balance at the instrument at world start.

The Pop does not store instrument balances. It reads balance and available balance from the issuer (**`33-transaction-pipeline.md`** §Instrument balance).

`Onboard()`, for each instrument link in sorted order:

- `Onboard`: count as in the v1 contract; amount zero. The accepted count increases `onboarded_count`.
- A request with zero count is not emitted.
- It goes through `VendorAgent.HandleOnboardFromPop(...)` on the instrument's vendor.

**A Pop does not offboard.** It leaves an instrument quietly:

- it loads less (`loads_per_month`, `load_target_amount`) and withdraws its balance (`withdraws_per_month`);
- from Stage 5, its spend moves to wherever it loads;
- its `onboarded_count` does not fall. Those customers stay on the issuer's books, dormant. Nothing removes them until issuer offboarding is specified.

`Transact()`, in this order. The load and withdraw cadence below is the runtime contract (handoff `89`, delivered 2026-12-27).

1. **Income.** `own_funds += pop_count × daily_income`.
2. **Load pass.** For each instrument link with active stock:
   - gap = `max(0, onboarded_count × load_target_amount − available balance)`,
   - loading share = `min(1, loads_per_month / 30)`,
   - requested amount = `gap × loading share`; requested count = `active_count × loading share`.
   - The share stands for customers who load on different days. The mass that loads on a tick closes that share of the gap, which is the aggregate form of those customers restoring the target.
   - If the requested amounts of all links together exceed `own_funds`, every request (amount and count) is scaled by the same factor so that they add up to `own_funds`.
   - A `Load` with zero amount is not emitted.
3. **Spend pass.** `Spend` and `Return` exactly as in Stage 2. The Pop does not cap its demand by the balance; the issuer does.
4. **Withdraw pass.** For each instrument link with active stock and `withdraws_per_month > 0`:
   - withdrawing share = `min(1, withdraws_per_month / 30)`,
   - requested count = `active_count × withdrawing share`,
   - requested amount = `available balance × withdrawing share`, floored to `amount_scale_dp`.
   - **Room for fees** (ADR-0008 decision 105). The Pop asks the issuer's vendor for the fees that a `Withdraw` of that count and amount would take from the same `customer_funds` row (`VendorAgent.QuoteWithdrawFees`). When amount plus quoted fees exceed available balance, the Pop requests the largest smaller amount, in whole units of `amount_scale_dp`, for which amount plus the fees quoted for that amount fit. Available balance in this comparison is floored to `amount_scale_dp`, as in the acceptance check. A request that already fits is unchanged. The count is unchanged. The Pop may find the amount by any deterministic search that treats amount plus fees as not falling when the amount rises, such as a binary search over whole units.
   - A `Withdraw` with zero amount is not emitted. That includes the case where no positive amount leaves room for the fees.

`Load` and `Withdraw` go through `VendorAgent.HandleTransactFromPop(...)` on the instrument's vendor, with the instrument as both `product_id` and `instrument`.

#### `VendorAgent`

- `HandleOnboardFromPop(pop_id, product_id, intent_id, requested_pop_count)`
  - `intent_id` is `Onboard`.
  - Returns the accepted quantity for the whole synchronous path, like `HandleTransactFromPop`.
- `HandleTransactFromPop(...)` additionally accepts `Load` and `Withdraw` for an instrument product.
- `QuoteWithdrawFees(pop_id, product_id, requested_txn_count, requested_total_amount)` (ADR-0008 decision 105)
  - Returns the total of the fees that accepting that `Withdraw` would take from the Pop's `customer_funds` row at the instrument `product_id`. The fees counted, and their pricing and rounding, are those of the acceptance check (**`33-transaction-pipeline.md`** §Available balance and the approval rule).
  - The quote reads the synchronous route as if every gate on it were open. A closed gate still rejects the `Withdraw` when it is sent.
  - The quote changes no state, emits no event and makes no draw. It returns a fee total only; the Pop chooses the amount it requests.

#### `RetailPayment-Card-Prepaid`

- `balance_container_ref` (`string`, optional) - The context-scoped container in its pipeline profile that holds Pop balances.
- Accepts Pop-origin `Onboard`, `Load` and `Withdraw`. Still receives no Pop-origin `Spend`.
- Own ratios follow **`33-transaction-pipeline.md`** §Issuer-directed roots and §Available balance and the approval rule.
- `onboarding_friction` is drawn on `Onboard`, as before.
- Reports `customer_balance_amount` (total over Pops) next to `held_amount` in its snapshot.

#### `SinkChannelProduct` and `SinkProduct`

- Both reject Pop-origin `Onboard`, `Load` and `Withdraw`.
- A `SinkProduct` bound as a funding rail adjudicates the funding leg by gates only.

#### Outcome reporting

- `ActionOutcome.action_type` stays the agent method: `Onboard` or `Transact`.
- `ActionOutcome.intent_kind` is the Pop's root id: `Onboard`, `Load`, `Spend`, `Return`, `Withdraw`.

### Stage 4 contracts — `MAL` (handoff `80`)

`MAL` (Market At Large) is the terminal sink (**`11-scenarios.md`**). Population and funds that go to `MAL` are outside the reach of resolved providers.

#### `MarketAtLarge` (agent)

- Exactly one per world. It exists in every world, whether or not the config mentions it.
- A Mesa agent. It is not a vendor, owns no products and has no pipeline profile.
- Properties:
  - `mal_id` (`string`, default `MAL`) - Stable identifier. Must differ from every `vendor_id`.
  - `mal_label` (`string`, default `Market At Large`).
  - Cumulative `absorbed_txn_count` and `absorbed_amount`, in total and per Pop.
- Methods:
  - `Onboard()`, `Transact()` - Do nothing. Iterated after vendors and before Pops.
  - `AbsorbFromPop(pop_id, pop_count, txn_count, amount)` - Accepts the full quantity and adds it to the counters. It has no gates, no friction and draws no random number.
- No control command addresses `MAL`. It cannot be closed or made non-operational.

#### `GenericPop`

- **`MAL` mass** of a Pop = `pop_count − Σ onboarded_count` over its instrument links. It is derived, not stored.
- **Exclusive onboarding:** a unit of population is on `MAL` or on exactly one resolved instrument. `Σ onboarded_count <= pop_count` always holds.

`Onboard()` changes:

- Population leaves `MAL` only by onboarding. Nothing returns it: issuer offboarding is not specified yet, and under exclusive onboarding a Pop cannot leave an instrument quietly for `MAL`. Stage 5 removes the second limit.
- `Onboard` requests are computed per link as before, then limited by the `MAL` mass at the start of the call.
  - If the requests of all links together exceed that mass, each is scaled by the same factor.
- There is no `Onboard` intent addressed to `MAL`.

`Transact()` changes:

- After income, the Pop fixes two limits for the tick, from `own_funds` at that moment:
  - resolved share `r = Σ onboarded_count / pop_count`,
  - **load limit** = `own_funds × r`,
  - **`MAL` limit** = `own_funds × (1 − r)`.
- Load pass: requests are scaled to the load limit instead of to `own_funds`.
- After the Withdraw pass, a **`MAL` pass**:
  - demand count = `MAL mass × daily_active × daily_transact_count`,
  - demand amount = `MAL mass × daily_active × daily_transact_amount`,
  - absorbed amount = `min(demand amount, MAL limit)`; absorbed count is scaled by the same factor,
  - the Pop calls `MarketAtLarge.AbsorbFromPop(...)` and reduces `own_funds` by the absorbed amount,
  - the Pop records one outcome: `action_type = Transact`, `intent_kind = Absorb`, `vendor_id = mal_id`, no `product_id`.
- No `Return` is generated for absorbed spend.
- A pass with zero demand records nothing.

### Stage 5 contracts — share of wallet (handoff `81`)

**Replaces:** exclusive onboarding, the load limit and the `MAL` limit of Stage 4, the per-instrument spend demand of Stage 1, and the single undifferentiated spend amount.

Owner, 2026-12-26: spending needs decide what people pay for. They do not depend on the instrument. Loaded funds still decide which instrument pays. A need with no matching channel is absorbed by `MAL`.

#### Spending needs

- A Pop declares `spending_needs[]`. Each line is one need:
  - `geography` (`domestic` | `overseas`)
  - `category` (author-chosen id, for example `grocery`, `fnb`, `travel`, `gambling`, `atm`)
  - `presence` (`in_person` | `e_com`)
  - `share` (`float`, `0..1`) - share of the Pop's spend amount
  - `avg_ticket` (`amount`, `> 0`)
- Shares sum to `1`.
- The Pop does not set MCC, 3DS or tokenization. Those appear only when a merchant codes the spend.
- In-person is not tied to one instrument. A matching channel may be card or QR; the instrument still has to be one the channel accepts.

#### `GenericPop`

- A Pop may be onboarded to several instruments at once. Each link's `onboarded_count` is limited by `pop_count` on its own.
- `Onboard` requests are limited per link, as in Stage 3. The Stage 4 limit by `MAL` mass is retired.
- Every unit of population can also spend through `MAL`. `MAL` mass is no longer a quantity; `MAL` competes through funds only.
- Own funds are the balance of the Pop's own-funds container. Income credits that container.
- `Load` is addressed to the funding-rail product bound as `funding_rail_product` on the instrument. The instrument is named in the intent context. The Pop is debtor to the rail for the accepted amount. An accepted `Load` does not raise the instrument balance. The `Load` is rejected when the issuer is not operational, the instrument is not accepting transact, or the instrument has no balance container.
- Load pass: requests are scaled to own funds not reserved by unpaid demands of which the Pop is debtor, and not reserved by unpaid banked `Load` demands of that Pop. The gap still uses the available balance as it stands.
- `Withdraw` stays addressed to the issuer. A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row. Otherwise it is rejected with `INSUFFICIENT_BALANCE`. The instrument does not reduce the amount to leave room for the fee. The Pop leaves that room when it sizes the request (Withdraw pass, ADR-0008 decision 105). An accepted `Withdraw` posts that Pop's `customer_funds` ledger to `settlement_funds` in the acceptance tick. It does not itself move the balance-container row or own funds. The row moves when the issuer has paid the rail. Own funds rise when the rail has paid the Pop. An unpaid payment to the rail is retried. This delivery does not reverse an accepted `Withdraw`.
- The Pop's own-funds container and its payment policy are built in. The world does not author a Pop pipeline profile.
- `Spend` reads the instrument balance as it stands. A `Load` whose settlement has not been paid does not raise that balance.
- `daily_transact_amount` remains the Pop's spend amount per active person per tick. `daily_transact_count` is retired; the count of a need is its amount divided by `avg_ticket`.

Per instrument link, two stocks:

- `active_count` - onboarded mass that still transacts. Starts equal to `onboarded_count`.
- `dormant_count` - onboarded mass that no longer transacts, by the Pop's own attrition.

`onboarded_count` = `active_count` + `dormant_count`.

Attrition, once per tick, after `Withdraw`, for each link with `daily_attrition > 0`:

- moved = `active_count × daily_attrition`,
- `active_count` falls by moved, `dormant_count` rises by moved,
- `onboarded_count` does not change.
- Dormant mass does not `Load`, `Spend` or `Withdraw` through that instrument. Its balance stays.
- Resurrection of dormant mass is not in Stage 5.

Onboarding denial:

- Rejected `Onboard` mass is not offboarded. It returns to the mass that has not onboarded on that link.
- A later `Onboard` request on that link may include that mass again, within `pop_count − onboarded_count`.
- Owner, 2026-12-26: denied onboarding is not offboarding. Offboarding stays unspecified (ADR-0005, open question 8).

Spend, after the Load pass:

1. Active population for demand is the Pop's `pop_count`. Needs are product-agnostic. An instrument pays only if its `active_count` is above zero.
2. For each need, amount = `pop_count × daily_active × daily_transact_amount × share`; count = amount / `avg_ticket`.
3. Funds, read after the Load pass, over instruments with `active_count > 0`:
   - `B_i` = available balance at instrument `i`,
   - `F` = own funds minus unpaid settlement demands of which the Pop is debtor,
   - `W` = `Σ B_i + F`.
4. If `W` is zero, nothing is spent in this tick.
5. Each need is split by those funds, for count and amount alike:
   - instrument `i` receives `need × B_i / W`,
   - `MAL` receives `need × F / W`.
6. The instrument's slice of a need is sent to channels that match the need's geography, category and presence, and that accept the instrument. Matching channels split that slice by `spend_share`. `Return` follows accepted `Spend` as before, and carries the same need.
7. A need with no matching channel is absorbed by `MAL` in full, including the part the funds split would have given to instruments. `MAL` also absorbs its funds share of every matched need.
8. `MAL` absorbs `min(its total, F)`, with `F` the unreserved own funds above. The count is scaled by the same factor.

Consequences:

- If the Pop has loaded 30% of its instrument funds on instrument 1 and 70% on instrument 2, each need is pro-rated 30/70, and the category mix of the need is preserved.
- An instrument with no available balance, or with no active customers, receives no spend.
- `onboarded_count` still sizes the `Load` target. Only `active_count` can spend.
- When demand exceeds `W`, each issuer approves what its balance covers and `MAL` absorbs what own funds cover.

#### `SinkChannelProduct`

Additional Stage 5 config:

- `served_needs[]` - each entry is `geography`, `category`, `presence`. A channel with no entries matches nothing, and needs it would have served go to `MAL`.
- `coding_table` - keyed by `category`, plus a required `default` entry. Each entry has `mcc` (four digits) and `threeds_rate` (`0..1`).
- On a `Spend`, the channel writes `mcc` and `threeds_rate` from the need's category, or from `default` when the category is absent from the table. It copies `geography`, `category` and `presence` unchanged.
- `threeds_rate` is carried on the intent. Stage 5 does not run a separate 3DS challenge and does not draw a random number for it.
- Fees do not yet vary by MCC or 3DS. The fields are on the intent so a later fee spec can use them.

#### `MarketAtLarge`

- Unchanged, except that it no longer holds a share of population.
- It absorbs unmatched needs and its funds share of matched needs. It still emits no spend-route event.
- Absorption accrues a settlement demand: creditor `MAL`, debtor the Pop. Own funds fall when that demand is paid. `MAL` holds the received amount in its sink container.

## Non-payment consequences (ADR-0007, handoff `91`)

**Binding.** Handoff `91` was delivered on 2026-12-27. Decisions: **`72-adr/0007-non-payment-consequences.md`**. Pipeline timing and invoice rules: **`33-transaction-pipeline.md`**. Config: **`40-yaml-config.md`**.

- A creditor product may author a non-payment sequence on each fee contract and each settlement-demand contract it issues. An omitted sequence means that contract has no non-payment consequences.
- `DisableTx(vendor_id, product_id, counterparty_id)` and `EnableTx(vendor_id, product_id, counterparty_id)` are control commands. They change the per-counterparty gate of that product. They do not change `accepting_transact`. They follow the intake-window timing of the other agent commands.
- While that gate is closed for a counterparty, the product refuses the service it delivers to that counterparty. Other counterparties of the same product continue.
- On a scheme or processor product, the counterparty of a routed intent is the issuer of `ctx.instrument`. On a funding-rail product, the counterparty of a `Load` or `Load-Funding` is the Pop, and the counterparty of a `Withdraw` leg is the issuer. On an issuer instrument, the counterparty of `Onboard`, `Load` and `Withdraw` is the Pop. On a custodian product, the counterparty of a Pop `Load` or of a Pop claim instruction is the Pop, and the counterparty of an issuer claim instruction is the issuer vendor that owns the instrument. `DisableTx` and `EnableTx` name that vendor. The claim row stays keyed by the instrument `product_id`.
- If a processor has disabled a past-due issuer, every root that routes through that processor for that issuer is refused, including `Spend`, `Return`, their clearing, and `Onboard`.
- A refused intent uses reason `COUNTERPARTY_TX_DISABLED`. A dual-message clearing that is refused for that reason stays open and is retried on a later tick, as a clearing stopped by a gate already does.
- When the debtor is a vendor, sequence `disable_tx` closes the creditor product for the debtor product named on the overdue invoices. Another product of that vendor continues. Operator `DisableTx` still names a vendor or a Pop.
- Paying the unpaid aggregate of the originating contract lifts a sequence `disable_tx` for that debtor. That aggregate counts only overdue invoices (spec `33`). `EnableTx` also lifts it. On a later tick, if the `disable_tx` step's time and amount conditions still hold, the sequence closes the gate again.
- A payment that settles that overdue aggregate is accepted even when the gate is closed, so the payment can lift it. Other services of that product stay refused for that counterparty.
- For `sd_load_pop_to_rail`, the non-payment debtor is the Pop of the demand, even when `load_payer` resolved to the custodian. The Pop pays a penalty of that contract from own funds, unreserved claim first, then unreserved cash. The rail receives that penalty in the cash container it already uses for fee receipts.
- `MAL` is not addressable by `DisableTx` or `EnableTx`.

## Money storage (ADR-0008, handoff `92`)

**Binding** when handoff `92` is delivered. Decisions: **`72-adr/0008-money-storage.md`**. Pipeline mechanics: **`33-transaction-pipeline.md`**. Config: **`40-yaml-config.md`**.

### Custody

- Cash-in-hand is a container the holder keeps. An e-money claim is a balance kept at a named custodian. The holder reads the claim and keeps no second cash copy of it.
- A `CustodianProduct` names its own containers. Those names are unique within its profile. It declares exactly one context-scoped deposit container. It holds one deposit row per `(holder_id, claim_ref)`. `claim_ref` is the holder's reference. The custodian does not interpret that reference as settlement or fees. Each deposit path contains `{ctx.holder}`. The holder of an issuer claim is the issuer instrument `product_id`. The holder of a Pop claim is the `pop_id`.
- An instrument balance remains a claim: holder the Pop, custodian the issuer. Its path uses `{ctx.holder}`.
- A Pop's cash-in-hand is the built-in container `pop_cash`. The built-in vault `pop_own_funds` is retired.
- Snapshot `own_funds` is cash plus the Pop's claims at its custodian. `F` is unreserved cash plus unreserved claims the Pop can pay from. A claim counts in `F` only when its custodian can act. When the custodian is closed, cash remains payable for `MAL` and other own-funds payments.

### `GenericPop`

- `own_funds.custodian_product` (`(vendor_id, product_id)`, optional) - the `CustodianProduct` that holds the Pop's claim. Omitted means the Pop holds cash only.
- `own_funds.cash_share` (`float`, `0..1`, default `1` when no custodian is bound, otherwise required) - share of opening amount and of daily income that lands as cash. The rest lands as a claim.
- `own_funds.claim_ref` (`string`, default `own_funds`) - the Pop's reference for its claim at the custodian.
- Income still enters from outside the model. It is split by `cash_share`.
- Payments from own funds draw the unreserved claim first, then unreserved cash. The claim leg is `min(unreserved claim, amount due)` in internal float precision. The cash leg is the remainder. The two legs sum to the amount due.
- When a custodian is bound and `cash_share` is below `1`, the Pop opens with the custodian row for `(pop_id, claim_ref)`. That row's opening amount is `(1 - cash_share) × own_funds.opening_amount × pop_count`.
- When a custodian is bound, `Load` is addressed to that custodian product. The instrument stays in the intent context. The bank pays the funding rail. When no custodian is bound, `Load` is addressed to the rail and paid from cash.
- A successful `Withdraw` credits the bank claim when a custodian is bound, and cash otherwise.
- `MAL` absorption is paid from own funds by the same draw order.

### `CustodianProduct`

- Ordinary vendor product. Gates: vendor `operational`, product `accepting_transact`, and the per-counterparty gate of ADR-0007.
- Accepts a Pop `Load`, forwards `Load-Funding` to the instrument's `funding_rail_product`, and pays the rail from that Pop's deposit row. If the claim is short, the Pop pays the remainder from `pop_cash` in the same demand. An unpaid banked `Load` demand reserves that Pop's own funds for the unpaid amount.
- Holds issuer claims when an issuer binds it as `correspondent_product`. Deposit opening rows are authored on this product, keyed by `holder_id` and `claim_ref`. The custodian cash container pays every claim instruction.
- A closed, non-operational or counterparty-disabled custodian fails every claim movement, including a payment, an asset-transfer claim end, and a creditor credit. The claim does not change. The failed movement is retried under the existing settlement retry rule. A waiting customer-funds debit does not restore the `customer_funds` ledger. An accepted `Spend` or `Withdraw` has already left that ledger.
- A banked `Load` fails entirely when the bank is closed.
- The shipped default bank is an ordinary vendor. The engine does not special-case its ids.

### Issuer

- Settlement cash and fee cash are claims at `correspondent_product`. The issuer declares those claims as `claims[]` and names `settlement_claim_ref` and `fee_claim_ref`, each `{custodian_role, claim_ref}` matching an entry of `claims[]`. The issuer profile does not declare the correspondent's deposit containers. Payment policies pay from those claims with `source_claim` `{custodian_role, claim_ref}`. The holder of each claim is the issuer instrument `product_id`. `custodian_role` is a bound role.
- Customer-funds cash stays at the issuer in `customer_funds_cash_container`. The issuer is custodian of those claims. Opening cash is authored on the issuer product and covers `opening_balance` on links to that instrument.
- The customer-funds credit still runs only when the rail has paid the issuer. The rail payment credits that instrument's `settlement_claim_ref` and the correspondent cash. The rail payment is not `paid` when the correspondent cannot make that credit. The credit then moves cash from the correspondent to `customer_funds_cash_container`, lowers the settlement claim, and raises the customer-funds row. A spend moves cash from the issuer to the correspondent and raises the settlement claim. An accepted `Withdraw` posts that holder's `customer_funds` to `settlement_funds` in the acceptance tick. When the issuer pays the rail, `settlement_funds` is posted to `withdrawn_funds`, the customer-funds debit moves cash the same way as a spend, and the issuer pays the rail from the settlement claim. An unpaid payment to the rail is retried. This delivery does not reverse an accepted `Withdraw`.

---

## Person agents (player and NPCs)

**Person agents** are **finite**, named actors (the **player character**, **VCs**, **shareholders**, **prominent executives**, board figures). They are **not** pops: they interact through **events, agreements, and governance**, not as millions of identical units.

- **Player person** — Natural-person representation (name, demographics, portrait); may gain **traits** (modifiers) in mid-term versions (**`10-player-journey.md`**).
- **Executives** — Hired as **employees** (higher recurring cost, stronger operational modifiers) or invited to the **board** (lower cash cost, stronger **ideology / stance** pull on the institution).
- **Investors / VCs / notable shareholders** — Capital, expectations, and conflict hooks; may align or clash with player traits and institution stance.

**Modifier stacking:** Traits and person-level effects **aggregate into** the institution(s) they **control, employ, or govern**, subject to caps and scenario rules (document tunables in **`41-balance-knobs.md`**).

---

## Player and AI decisions (control authority and tick boundary)

### Who may decide what

- **Operational and strategic decisions** (e.g. **pricing**, **cashback / rewards**, **risk policy**, **marketing campaigns**, **termination or exclusion of user or merchant categories**, **re-routing** among available **payment rails**) are **scoped** by:
  - The **corporate control graph** (ownership, voting control, and scenario-defined **operating authority**), and
  - **Scenario allowlists** in early versions (**hardcoded** per scenario) expanding to full **validation** rules later (**`50-validation-rules.md`**).
- The **player** may only issue decisions for institutions (or units) they **control** under that graph; **AI institutions** follow their behavior contracts in **`31`** and scenario config.

### When decisions take effect

- Decisions are submitted from the **control panel** while **paused** or during **between-tick** intervals in **continuous** play (**`10-player-journey.md`**, **`12-ui-ux-spec.md`**). They **always take effect starting the next simulated tick** (next simulated day) that the engine runs—after **Next Day** or when **Resume** advances the clock—**never** retroactively altering the tick that just completed.

### Mid-term: scheduled and unattended actions

- **Later**, the same decision types may be **scheduled** for future ticks (e.g. marketing start date, rail migration) so simulations can run **unattended**; scheduling and triggers **`34-events-scheduler.md`**, payloads and validation **`50-validation-rules.md`**.

---

## Agreements, diplomacy, and regulatory licenses

**Diplomacy** (game-facing term) means **negotiated relationships and contracts** between institutions (and, where modeled, key persons as representatives).

- **Early implementations** may restrict actions with **hardcoded** allow-lists per scenario.
- **Mid-term** introduces **agreement** objects: duration, terms, fees, **termination** and **breach** conditions, **renegotiation** triggers.

**Regulatory license** as agreement:

- Obtaining a license is an **agreement with the Regulator agent** (investment of time/money/compliance capacity—exact costs in **`21-fee-economics.md`** / scenario YAML).
- **Revocation or suspension** follows **events** (e.g. failed audit, enforcement—**`22-regulatory-pressure.md`**, **`34-events-scheduler.md`**), creating **strategic holes** the player must fill via **alternate rails** (e.g. **BIN sponsorship**), **M&A**, or **exit** (**`10-player-journey.md`**, M&A in this chapter).

Commercial rails agreements (sponsor, scheme membership) remain tied to **`20-payment-rails.md`**; **negotiation difficulty** and **relationship scores** live here or in **`41-balance-knobs.md`** until a dedicated diplomacy chapter exists.

---

## Corporate structure: ownership, subsidiaries, investments

### Graph model

Model the corporate world as a **directed graph**:

- **Nodes** — Institutions (legal entities or scenario-defined units).
- **Edges** — **Equity ownership** (percentage of voting or economic stake—pick one convention per scenario or define both), optional **debt / funding** edges if needed later.

Derived concepts:

- **Parent / subsidiary** — Declared or inferred when ownership crosses a scenario’s **control threshold** (default suggestion: align with strong control at **>50%** voting; **effective control** band for gameplay at **≥75%** mirroring Capitalism Lab’s subsidiary DLC—exact numbers live in **`40-yaml-config.md`** / **`41-balance-knobs.md`**).
- **Minority investment** — Non-controlling stake: influences **dividends, board pressure, or ideology alignment** before full control mechanics apply.
- **Conglomerate / group** — Connected component of institutions under a **common ultimate parent** or **player-designated group** (for reporting).

### What relationships affect (near-term → long-term)

- **Investment / stake** — Dividend flows, voting pressure, unlock of “friendly” negotiations, information sharing (scenario-dependent).
- **Subsidiary / control** — Player (or AI) sets aligned strategy; **intercompany pricing** rules; consolidated reporting eligibility.
- **Ideology / stance** (below) — Modifies **trust, cooperation, conflict**, and reaction to **regulatory** or **scheme** pressure—even between non-affiliated institutions.
- **M&A (long-term)** — Create/destroy nodes, merge books or run **purchase accounting** simplifications, migrate portfolios (merchants, BIN ranges, programs).

Exact formulas and event payloads belong in **`21-fee-economics.md`**, **`33-transaction-pipeline.md`**, and **`34-events-scheduler.md`**.

---

## Stances and ideologies

**Ideology** (or **stance**) is orthogonal to equity: it describes **how** an institution prefers to operate—risk appetite, scheme loyalty, merchant aggressiveness, regulatory posture, “growth at all costs” vs “margin discipline,” etc.

Use stances to drive:

- **Negotiation outcomes** (scheme fees, sponsor terms, referral deals)
- **Coalition behavior** (lobbying blocks, joint ventures)
- **Friction** with institutions that have **opposing** stances, even without competitive overlap

Stances can be **discrete enums** (e.g. `conservative`, `aggressive`, `merchant-centric`) or **numeric vectors**; choose per implementation phase. **`41-balance-knobs.md`** should list tunables that map stance → behavior.

---

## Legal-entity books vs group consolidation

### Legal entity (default)

Every resolved institution maintains **its own ledger** (P&L and balance sheet per **`01-principles.md`**). Intercompany flows post as **explicit lines** (sponsor fees, internal processing charges, dividends, capital injections) so audits and scenario debugging remain traceable.

### Consolidated group view (mid-term target)

For a defined **control group** (same economic owner as the player, or AI conglomerate):

- Provide **rollup reporting**: revenue, expense, and balance sheet **aggregated across group members**.
- Apply **intercompany elimination** rules (simplified IFRS-style intent): fees paid **from one group entity to another** are **not** double-counted as external cost at group level—they are **transfer pricing** or **internal service income** that nets out in consolidation.

**Economic substance rule:** consolidation reflects **who bears the economic reality**, not invoice labels. If the player **controls both** payer and payee of a fee, the group view treats that payment as **internal** (eliminated in rollup). If the payer and payee are **not** in the same control group, the fee is **external** and hits group P&L like any third-party cost.

### Example: BIN sponsor inside vs outside the group

- **Player group** includes a **bank (issuer/BIN sponsor)** and a **non-bank acquirer** that uses that bank as **BIN sponsor**. Sponsor fees, reserve requirements, and similar cash flows between acquirer and bank are **intercompany** for consolidation: **not** “left pocket / right pocket” at group level—rollup shows **net** economic effect (subject to elimination rules in **`21-fee-economics.md`**).
- **Player** runs the same non-bank acquirer but the **BIN sponsor is an independent bank** outside the group. Sponsor fees are **third-party expense** (and the sponsor’s revenue). Group P&L for the player **includes** that cost; no elimination.

Commercial **sponsorship agreements** (rails) are specified in **`20-payment-rails.md`**; **which posts eliminate on consolidation** is specified in **`21-fee-economics.md`** and reporting in **`23-metrics-kpis.md`**.

---

## Mergers and acquisitions (long-term)

Target capabilities (phased):

- **Acquisition** of equity stakes up to full control; **delisting** or absorption of subsidiaries into parent **legal** entities (or scenario simplification: merged single node).
- **Portfolio transfer** — Merchant contracts, programs, BIN ranges move between entities with **migration shocks** (churn, compliance review).
- **Antitrust / regulatory** gates as scenario hooks (**`22-regulatory-pressure.md`**).

Each M&A pattern should emit **events** and **ledger adjustments** per **`34-events-scheduler.md`** and **`33-transaction-pipeline.md`**, with ADRs for simplifications (**`72-adr/`**).

---

## Interaction matrix (who touches whom)

For the consumer card flow, see "Who talks to whom" under **Channel-directed spend contracts (ADR-0005)** above.

_To complete as a compact table or list:_ scheme ↔ issuer ↔ acquirer ↔ sponsor ↔ regulator ↔ program manager; **agreements** and **diplomacy** channels between institutions; **person agents** (player, execs, investors) attached to governance and hiring; pop-facing volume as **aggregate** into acquirer/issuer path; **employee** labor pool (mid-term) affecting capacity and cost.

Emergent outcomes to document when rules exist: price wars, sponsor switching, regulatory cascade, scheme bifurcation, **license loss → sponsor hunt**, board coups or investor crises (when modeled).

---

## Phasing summary

- **Early** — Institutions as nodes; **explicit** sponsor and scheme relationships; **legal-entity** books only; simple stance tags if any; **hardcoded** allowed actions; player **cosmetics** only (**`10-player-journey.md`**).
- **Mid** — **Ownership graph**, control thresholds, **group consolidation**; **agreements** and **diplomacy**; **person agents** with traits; **employee** pops or structured labor; **regulatory license** lifecycle.
- **Long** — **M&A** events, dynamic graph changes, ideology-driven coalitions; **operating assets / outsourcing** depth (**`10-player-journey.md`**); reliability and **out-of-service** shocks tied to vendor and asset choices (**`34-events-scheduler.md`**).
