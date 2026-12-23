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
- `HandleTransactFromPop(pop_id, product_id, requested_pop_count, requested_txn_count, requested_total_amount)` - Routes pop transact request to owned product handler.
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
- `TransactProduct(pop_id, requested_pop_count, requested_txn_count, requested_total_amount)` -> `TransactDecisionResult`
  - Checks `accepting_transact`.
  - Checks `requested_pop_count` against onboarded availability for the pop segment.
  - Returns success/failure counts and amounts with reason code.
  - Increments successful counters/amounts.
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

`GenericProduct` accepts all valid requests under gate checks, while this subclass applies friction to reduce acceptance/success outcomes.

### `SinkProduct` (extends `GenericProduct`, pipeline sink profile)

`SinkProduct` is intended for products such as `Scheme-Access` and `Processor-Services` where value is captured from incoming routed intents rather than direct pop onboarding/transacting.

#### Behavioral constraints

- `OnboardProduct(...)` should reject or noop for pop-origin traffic.
- `TransactProduct(...)` for pop-origin traffic should reject or noop.
- `TransactProductFromUpstream(client_id, transaction_details)` is the primary operational path.
- Sink products compute their own fee accruals and emit invoice-triggered collections per attached pipeline profile.

### `GenericPop` (prototype profile)

Pops are stock-flow objects representing aggregated segment mass, not individual persons.

#### Properties

- `pop_id` (`string`) - Stable identifier.
- `pop_label` (`string`) - Human-readable label.
- `pop_count` (`integer`) - Total population stock in this segment.
- `products` (`map<vendor_id, map<product_id, ProductLinkState>>`) - Relationship graph to known products.
  - `ProductLinkState.known` (`bool`) - Whether this pop evaluates the product for onboarding/transacting.
  - `ProductLinkState.onboarded_count` (`integer`) - Segment mass currently onboarded to this vendor/product pair.
- `daily_onboard` (`float`) - Share of `pop_count` attempting onboarding per tick.
- `daily_active` (`float`) - Share of onboarded population attempting activity per tick.
- `daily_transact_count` (`number`) - Requested transaction count per active population unit.
- `daily_transact_amount` (`number`) - Requested total amount per active population unit.
- `refund_to_purchase_ratio` (`float`, `0..1`) - Pop behavior control for refund intent generation as a share of prior tick purchase intent volume.

#### Methods

- `Onboard()` - Pop-owned onboarding request generation.
  - Iterates known vendor/product links.
  - Computes requested onboarding mass from `daily_onboard`.
  - Calls `VendorAgent.HandleOnboardFromPop(...)`.
  - Updates `ProductLinkState.onboarded_count` with accepted result.
- `Transact()` - Pop-owned transact request generation. **Superseded by ADR-0005:** requests go to channel products, not to the instrument's vendor; see "Channel-directed spend contracts" below. The demand computation in this list still applies.
  - Iterates known links with non-zero onboarded stock.
  - Computes requested transacting population and transaction flow from `daily_active`, `daily_transact_count`, `daily_transact_amount`.
  - Generates root transaction intents (including purchase/refund mixes) and assigns intent payload details before handing off to vendor/product handlers.
  - Applies pop behavior knobs such as `refund_to_purchase_ratio` when producing refund intents.
  - Calls `VendorAgent.HandleTransactFromPop(...)`.
  - Records outcome summaries for diagnostics/realtime.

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

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23). This section **replaces** the parts of the prototype contracts above in which a Pop's `Transact` is addressed to the instrument product. There is no compatibility gate; the earlier path is retired. Where the prototype section disagrees with this section, this section wins.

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
| Pop | Instrument product (issuer) | `Offboard`, `Load`, `Withdraw` | 3 |
| Issuer | Processor | card lifecycle | 3 |
| Issuer | Funding rail | funding leg of `Load` / `Withdraw` | 3 |

Merchants and acquirers are Rest-of-World sinks (**`01-principles.md`**). The scheme and processor remain sinks as in the current prototype. All four are **path sinks**: they sit on a route and plug into resolved agents.

`MAL` (**`11-scenarios.md`**) is a different kind of sink. It is terminal: it absorbs the `Transact` intents of pops onboarded to it and connects to nothing. It is not a channel and does not appear in this table. It arrives in Stage 4 with exclusive onboarding; Stage 5 lets pops onboard with many providers, with spend following `Load` (**ADR-0005**, decisions 6 and 7).

### Pop-emitted root intents

The ids below are fixed. A Pop emits no other root intent.

| `intent_id` | Addressed to | Generated in | Stage |
|---|---|---|---|
| `Spend` | channel product | `Transact()` | 1 |
| `Return` | channel product | `Transact()` | 1 |
| `Load` | instrument product | `Transact()` | 3 |
| `Withdraw` | instrument product | `Transact()` | 3 |
| `Onboard` | instrument product | `Onboard()` | 3 (as a pipeline intent) |
| `Offboard` | instrument product | `Onboard()` | 3 |

Order inside `Transact()` once all stages exist: `Load`, `Spend`, `Return`, `Withdraw`.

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

### Message pattern ownership (Stage 2, direction only)

The channel product class decides how a `Spend` becomes network messages. Parameters of that decision are product-class behavior and live in the channel's product config, not in pipeline profiles.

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
