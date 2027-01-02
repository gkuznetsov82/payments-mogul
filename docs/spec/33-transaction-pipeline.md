# Transaction Pipeline

**Status:** Draft
**Binding level:** Mixed (`v1` runtime-binding baseline, `v2` spec-only contract surface, `v3` runtime-binding for promoted pipeline scope; prototype v4 semantics execute under `v3_runtime` until a separate schema gate is introduced by ADR)

## Purpose

How **aggregate transaction activity** within a simulated **day** (one **tick**) becomes **fees**, **fund transfers**, and **ledger postings**; what is **stored** in **normal** vs **debug** play; and how this ties to UI and reporting.

Prototype sequencing note: Money/Calendar/FX schema work in v2 is documented in **`40-yaml-config.md`** as a spec-only foundation; pipeline implementation expansion is deferred to v3.

**Cross-references:** tick = one day, pause, modes **`30-architecture.md`**; fee rules **`21-fee-economics.md`**; rails and settlement **`20-payment-rails.md`**; institutions and sinks **`01-principles.md`**, **`31-agents.md`**; realtime payloads **`52-realtime-ui-protocol.md`**; config caps **`40-yaml-config.md`**.

---

## Versioning and promotion policy

- `v1` (`prototype_vendor_pop_v1`) remains the authoritative runtime behavior until an explicit promotion decision is recorded.
- `v2` additions in this chapter are normative **schema/contract language** only and are **non-runtime-binding**.
- `v3` is the first target where promoted pipeline stages become runtime-mandatory.
- V3 final-touch scope includes observability and contract clarity updates only.
- Prototype `v4` semantic scope promotes routed completion semantics (sync/async fan-out), root-intent success-gating, and invoice/settlement lifecycle behavior under current `v3_runtime` gate.
- Promotion from `v2` to `v3` requires:
  - contract parity between this chapter and **`40-yaml-config.md`**,
  - deterministic stage-order statement in **`30-architecture.md`**,
  - explicit acceptance criteria in a handoff backlog for implementation.
- Promotion note: transaction pipeline runtime promotion is approved in **ADR-0002** for profiles/configs that declare `pipeline_schema_version: v3_runtime`.
- Agency boundary note: economic intent generation authority is locked by **ADR-0003**.
- Topology note: **ADR-0005** (Accepted) redirects consumer spend from the issuer to acceptance channels. It replaces the earlier path in place: there is no separate schema gate, and the new semantics execute under `v3_runtime` like the v4 scope before them.

### Version gates

| Version | Binding | Scope |
|---|---|---|
| `v1` | Runtime-binding | Agent-owned onboarding/transact adjudication and minimal outputs |
| `v2_foundations` | Spec-only | Canonical pipeline objects, routing/posting/transfer/fee schema contracts |
| `v3_runtime` | Runtime-binding | Full transaction-intent -> fees -> postings -> asset transfers execution + invoice-triggered deferred fee collection; since **ADR-0005** also channel-directed spend, chained routing, acceptance ratio and context-resolved roles |

---

## What gets simulated (all modes)

- **Within a tick**, Pop agents materialize **aggregate transaction intents** (e.g. pop slice × counterparty institutions × key dimensions—not individual cardholder-level rows unless a scenario explicitly requires that granularity). Pipeline then executes these intents deterministically. These intents drive:
  - **Fee calculations** per **`21-fee-economics.md`** (and scenario knobs).
  - **Fund transfers** and settlement semantics per **`20-payment-rails.md`**.
  - **Aggregated accounting postings** to the **P&L and balance sheet** of relevant **institutions** and to **pop sinks** where the model attributes flows (**`01-principles.md`**).
- **Economic rules do not change** between normal and debug mode; only **retention and inspectability** change (**`30-architecture.md`**).

### Numeric typing and rounding (required)

- Person/population counts and transaction counts are **integers** in all externally visible pipeline outputs.
- Pipeline stages may compute fractional intermediates, but before stage handoff/output they must apply configured deterministic rounding (`simulation.count_rounding_mode` in **`40-yaml-config.md`**).
- Amount fields remain numeric and must be normalized to configured scale/rounding (`amount_scale_dp`, `amount_rounding_mode`) before emission/persistence.

---

## Normal play-through (storage)

- After each tick, persist **end-of-day summary data** sufficient for **statistics**, **reports**, and **KPIs** (**`23-metrics-kpis.md`**): aggregates, closing ledger balances, and scenario-facing counters—not a full durable **per-bucket transaction log** for the entire campaign history unless a separate product requirement is added later.

---

## Debug play-through (rolling window)

- The user configures a **rolling window** of **N ticks** (simulated days). For ticks inside the window, retain a **full per-aggregate / per-bucket log** for that day (Option A: complete bucket-level detail for the dimensions the engine uses—not a statistical sample). Ticks older than **N** **expire** from the detailed store as the simulation advances.
- **N** is **capped** by configuration (**`40-yaml-config.md`**) to protect resources.
- Detailed history should live in a **queryable persistence layer** (e.g. embedded relational store—**`30-architecture.md`**) so debug UIs can query by institution, bucket, time range, and fee line without scanning flat files.
- **Prototype sequencing note:** the pipeline now emits detailed data, and **ADR-0006** specifies its retention: an event history store that keeps `debug_history_max_ticks` ticks of stream events (**`30-architecture.md`** §Event history store). Handoff **`83`** is delivered, so `debug_history_*` is runtime-binding. Interactive debug-window controls stay deferred.

---

## Data for UI and charts

- The pipeline defines what **per-tick** and **per-stage** signals exist for **dashboards** and **drill-down** in debug mode; **throttling and coalescing** for realtime delivery **`52-realtime-ui-protocol.md`**.

### Transaction-intent log visibility contract (v3 final touch)

- For routed flows, logs/stream output must include both:
  - the original incoming transaction intent (pre-routing),
  - each routed outgoing derivative intent.
- Original and derivative records must be correlatable via a shared stable key (for example `root_intent_id`).
- This visibility requirement is observability-only for v3 and does not change execution semantics.

---

## Canonical pipeline artifacts (v2 contract, v3 runtime)

These artifacts formalize the unstructured transaction-pipeline notes and are not runtime-mandatory until promoted:

- `TransactionIntent`
  - aggregate instruction emitted from Pop-owned behavior execution.
  - may route to one or more destinations by `destination_role` (or `local` sink); routed derivatives are transport/handoff artifacts of an existing Pop-generated root intent.
  - supports deterministic value-date policy tokens (`same_day`, `next_day_plus_x`, `next_working_day_plus_x`, `next_month_day_plus_x`).
  - when a policy contains `plus_x`, an explicit integer offset parameter is required (`value_date_offset_days`).
- `FeeResult`
  - fee computed in configured sequence order.
  - may be triggered by transaction intents or prior fee results.
  - includes deterministic trigger filters and amount basis (`count_cost`, `amount_percentage`, or declared formula mode).
  - supports explicit settlement policy, including `next_month_day_plus_x` with required `value_date_offset_days`.
  - directionality is explicit and can flow either way between counterparties (`creditor`/`debtor` are runtime-resolved per rule outcome); example: interchange reimbursement can be payable to issuer or payable by issuer depending on net context.
- `SettlementDemandResult` (v4 runtime)
  - settlement claim accrual separate from fee economics.
  - may be triggered by configured settlement-demand rules and can reverse creditor/debtor direction based on net flow.
  - carries explicit creditor and debtor role resolution and amount basis.
  - feeds advisement/invoice envelope with category `settlement_demand`.
  - settlement policy/date primitives must use the same policy token family used elsewhere (`same_day`, `next_day_plus_x`, `next_working_day_plus_x`, `next_month_day_plus_x` with required offsets when `plus_x`).
  - opposing-direction accruals (for example purchase vs refund) net naturally by directional aggregation; special formula semantics are not required for this default path.
- `PostingEntry`
  - dual-entry accounting record with required `source` and `destination`.
  - source and destination must be role-resolved ledger references, not hardcoded product IDs or agent IDs.
  - amount must resolve to a single currency before posting.
  - value-date policy follows the same deterministic token set.
- `AssetTransfer`
  - movement between concrete value containers (not ledger accounts).
  - source and destination must be role-resolved container references, not hardcoded product IDs or agent IDs.
  - supports source/destination container refs, amount basis, and deterministic value-date policy.
- `ValueContainerMap`
  - reconciliation map linking ledger nodes to value containers.
  - supports aggregate mappings (for example, settlement-funds ledgers mapping to per-agent settlement containers).

### Role-based reference resolution (v2 contract, v3 runtime)

- Pipeline configuration must be reusable across product instances; therefore pipeline rules must reference roles rather than concrete `agent_id` or `product_id`.
- Resolution of roles to concrete IDs is owned by product-instance config in **`40-yaml-config.md`**.
- Role resolution must occur before generating `PostingEntry` and `AssetTransfer` artifacts for a tick.
- Ledger path construction for posting is defined by config-level ledger construction contracts in **`40-yaml-config.md`** (not only by ledger-to-container mapping).

### Product-owned pipelines and inter-product handoff (v2 contract, v3 runtime)

- Pipeline execution is attached **per product instance**. Each product owns one pipeline profile.
- A pipeline profile can be reused by multiple products, but execution context is always the owning product.
- When Product A emits outgoing `TransactionIntent` to Product B (via resolved destination role), Product B's attached pipeline becomes responsible for downstream fee and settlement logic for that intent.
- This preserves the agent-owned principle: each agent/product computes and executes its own obligations.
- Destination-product handoff contract:
  - destination product receives `Transact()` call with originating `vendor_id` in `client_id`,
  - remaining parameters carry the routed transaction-intent details (intent id, amounts, currency, value-date policy/offset, and other required metadata),
  - destination product pipeline executes from that received context.

### Agency boundary: generation vs execution (v4 runtime, normative)

- Per **ADR-0003**, pipeline does not own economic behavior generation.
- Pipeline must not synthesize new behavior intents (for example refund streams) from prior outcomes using pipeline-authored behavior coefficients.
- Pipeline may only:
  - validate and route already-generated intents,
  - run downstream stages (fees, postings, transfers, settlement lifecycle),
  - emit observability artifacts.
- Distinct intent families (purchase, refund, and future behavior-specific types) must be generated by Pop classes before pipeline execution.

### Destination gate-honor contract (v3 runtime)

- Destination handoff must honor destination vendor/product transact gates before running downstream stages.
- If destination adjudication returns non-success (`VENDOR_NOT_OPERATIONAL`, `PRODUCT_NOT_FOUND`, `TRANSACT_CLOSED`, or equivalent failure), destination-side downstream stages for that routed intent must not run.
- In that failure path:
  - the routed intent remains visible in observability output,
  - routed intent status/reason must indicate failure,
  - destination fees/postings/transfers for that failed routed intent must not be emitted.
- This is a gate-honor correctness requirement for current runtime behavior, not a v4 redesign of multi-provider routing semantics.

### Fan-out completion semantics (v4 runtime)

- Every routed destination leg should explicitly declare `routing_completion_mode`; if omitted, default is `synchronous`:
  - `synchronous`
  - `asynchronous`
- `synchronous` leg semantics:
  - the source/root intent may succeed only if all required synchronous legs (and any fanning out synchronous legs that it may have in turn - recursively to the end of the graph) succeed within the same tick execution boundary,
  - if a synchronous leg is value-dated beyond current tick it will result in config validation error and such model will not be loaded.
- `asynchronous` leg semantics:
  - root intent resolution does not wait across ticks for that leg,
  - routed leg is emitted as pending at origin tick and resolved on/after its value date,
  - destination-side downstream stages (fees, postings, transfers) run only after resolved successful handoff.
- Root intent success-gating:
  - evaluate only synchronous required legs for blocking success,
  - asynchronous leg outcomes do not retroactively flip already-resolved root outcome.
- Correlation requirements:
  - root and all routed derivatives keep a shared `root_intent_id`,
  - async resolution events for routed legs must preserve the same `root_intent_id` + `intent_id`.

### Invoice-triggered fee settlement (v2 contract, v3 runtime)

- For fee contracts that settle on `next_month_day_plus_x`, beneficiary side emits an `InvoiceTransactionEvent` on the due date.
- The invoice event triggers payer-side settlement handling in one of two modes:
  - pay invoice directly.
- Fee accrual and fee collection are separate lifecycle steps:
  - accrual occurs when fee is computed,
  - collection occurs when invoice event is generated/reconciled at due date.

### Invoice and settlement lifecycle (v4 runtime)

- Minimum lifecycle states:
  - fee: `accrued`
  - settlement demand: `accrued`
  - invoice: `invoiced`
  - settlement resolution: `paid` or `failed` (with residual when non-zero)
- Lifecycle date fields are explicit and non-interchangeable:
  - `accrual_date`: when fee or settlement-demand economics are recognized,
  - `invoice_issue_date`: when advisement/invoice is emitted,
  - `payment_due_date`: when payment is contractually due.
- Fee contracts and settlement-demand contracts both must define explicit issue-date and due-date policy behavior.
- Lifecycle ordering:
  1. fee/settlement-demand accrual at pipeline stages,
  2. invoice/advisement emission at `invoice_issue_date` (aggregating by category, recipient, product, and issue date),
  3. payment attempts up to/after `payment_due_date`,
  4. settlement resolution emitted after payment handling.
- Transfer-backed settlement rule:
  - `settlement_resolution_event.final_status = paid` is valid only if corresponding value transfer execution succeeds for settled amount.
  - If transfer fails or is partial, resolution must be non-paid with non-zero residual.
- Cardholder fee statement rule:
  - cardholder-facing fee disclosure should use the invoice/advisement envelope with `invoice_category=fee`, but may be marked non-payable when issuer self-serves from customer funds.
  - non-payable cardholder statements are informational (for cost visibility) and must not require payer-side payment action.
  - recommended status semantics: `payable=false` and settlement status `netted`/`netted_internal`.
- Settlement-demand issuer/obligor rule:
  - settlement demand is initiated by the issuing vendor/product, but creditor/debtor direction is determined by resolved roles.
  - when issuer is debtor (owes funds), recipient records receivable expectation and payment execution remains the issuer/debtor responsibility.
- Container-balance execution rule:
  - payment and transfer execution is balance-aware against payer-side source container balances.
  - transfer application to balances occurs on resolved value date (not on accrual date).
  - container balances are hard non-negative for non-sink agents; sink-agent negative balances remain scenario-governed.
- Insufficient-funds rule:
  - transfer execution is all-or-nothing in this phase (no partial transfer execution), including settlement-payment and pipeline asset-transfer paths,
  - insufficient funds results in failed payment attempt and unchanged source/destination balances,
  - residual remains full unsettled amount for the affected invoice/demand item.
- Transfer observability rule:
  - transfer events must expose both source and destination ownership context so Accounts view can attribute movements to actual owner products/agents.
  - failed transfer attempts must emit explicit failed transfer event payloads with reason code.
- Auto-pay deterministic ordering rule:
  - when multiple payable items compete for the same source container on the same processing date, apply in deterministic order:
    1. earliest `payment_due_date`,
    2. earliest `invoice_issue_date`,
    3. lexical entity ID (`invoice_id` / `settlement_demand_id`).
- Operator action binding:
  - operator commands (`pay_now`, `hold`, `release_hold`) target underlying `invoice_id` or `settlement_demand_id`,
  - message records are informational and do not own action execution state.
- For prototype v4 scope, direct-payment settlement remains allowed as the default path; settlement netting remains optional/deferred unless explicitly enabled by a later spec update.

### Iteration fee sinks profile (v2 spec-only)

- Introduce two sink-type vendor roles in pipeline contracts:
  - `payment_scheme` (with `scheme_access_product`)
  - `payment_processor` (with `processor_services_product`)
- Fee contracts for this iteration:
  - `processor_services`: fixed fee per transaction (`count_cost`)
  - `scheme_access`: fixed fee per transaction (`count_cost`) plus percent of transaction amount (`amount_percentage`)
- Settlement requirement for both fee contracts:
  - `settlement_value_date_policy = next_month_day_plus_x`
  - `settlement_value_date_offset_days = 5`

---

## Channel-directed spend and chained routing (ADR-0005)

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23; Stage 1 delivered 2026-12-25). This section is the path for every config: a Pop spends at a channel, and the spend reaches the issuer through acquirer, scheme and processor. There is no compatibility gate.

**Where the rest lives:** agent and product contracts **`31-agents.md`**; config surface **`40-yaml-config.md`**; validation **`50-validation-rules.md`**; event fields **`52-realtime-ui-protocol.md`**; party model **`20-payment-rails.md`**.

### Root intents

- A Pop emits root intents from a fixed vocabulary defined in **`31-agents.md`**.
  - Stage 1: `Spend` and `Return`, addressed to a **channel** product.
  - Stage 3: `Onboard`, `Load`, `Withdraw`, addressed to an **instrument** product.
  - Stage 4: pop mass on `MAL` has its spend absorbed by `MAL`. That is not a pipeline intent.
- A Pop never emits authorization, capture or clearing intents. Those are network messages and exist only downstream of a channel.

### Intent context

Every root intent and every derivative carries a context. The Pop sets it on the root; each hop copies it and replaces only `upstream`. Pipeline configuration cannot modify it.

| Field | Meaning |
|---|---|
| `root_intent_id` | Correlation key shared by the root and all derivatives (unchanged). |
| `root_kind` | The intent id of the root (`Spend`, `Return`, ...). |
| `pop_id` | The Pop that generated the root. |
| `instrument` | `(vendor_id, product_id)` of the instrument the Pop pays with. |
| `origin` | `(vendor_id, product_id)` of the product that received the root from the Pop. |
| `upstream` | `(vendor_id, product_id)` of the product that handed this intent to the current product. Absent on the root. |

### Incoming intent matching

- A product that receives intent `X`, from a Pop or from another product, looks in its own profile for `transaction_intents[].intent_id == X`.
- The match is exact. An `intent_id` that merely contains `refund` gets no special treatment.
- **Match found:** every `destinations[]` leg of that entry is materialized as an outgoing intent and handed to its resolved destination.
- **No match:** the product is the terminal for that intent. Nothing is forwarded.
- In both cases the product's own stages run for `X` (see "Stage execution along the path").

### Chained routing

- Forwarding applies at every hop, to any depth. A routed intent arriving at a product is processed exactly as a root intent arriving from a Pop.
- Destination legs are evaluated in the authoring order of `destinations[]`.
- `routing_completion_mode` keeps its meaning per leg. A synchronous chain completes within the tick; an asynchronous leg is emitted as pending and resolved on or after its value date.
- Routes must be acyclic. This is checked at config load (**`50-validation-rules.md`**, static route walk).
- Forwarding needs an executable pipeline. In a config with no `pipeline` section, or with `pipeline_schema_version: v2_foundations`, the channel is the terminal for every `Spend` and `Return`: the channel records the accepted quantity and the instrument product records nothing. Such a config loads with `W_SPEND_ROUTE_MISSES_INSTRUMENT`.

### Acceptance ratio

Acceptance of a synchronous leg is a ratio. This refines "Fan-out completion semantics" above.

- Each product that receives an intent returns an **own ratio** in `[0, 1]`:
  - `0` with a reason code when a gate fails (`VENDOR_NOT_OPERATIONAL`, `PRODUCT_NOT_FOUND`, `TRANSACT_CLOSED`),
  - `1 − friction` for product classes that apply transaction friction to that intent (**`31-agents.md`**),
  - `1` otherwise.
- The **path ratio** of an intent at a product is its own ratio multiplied by the path ratio of each of its synchronous legs, computed recursively. Asynchronous legs do not contribute.
- The **accepted quantity** of a root intent is its requested count and requested amount, each multiplied by the root's path ratio.
- **One quantity on the whole path.** Every product on the synchronous path commits the root's accepted quantity. No product records more than that.
  - Consequence for implementation: evaluation of the path and commitment of its result are separate steps. How they are separated is an implementation choice.
- **The Pop sees the path result.** The result returned to the Pop for a root intent is the accepted quantity. The Pop's `action_outcome` and the root `transaction_intent_event` must agree in count, amount and status.
- **Path ratio of zero:** the root is `rejected` and nothing is committed anywhere on the path.
  - The reason code is that of the first failing product in evaluation order.
  - A failure below the product that received the root keeps the existing `SYNC_SUBDEP_FAILED:<reason>` form.
- **Asynchronous legs** carry their parent's accepted quantity. Their later resolution follows the existing asynchronous semantics and never changes an already-resolved root.

### Stage execution along the path

- For each product on the path with a non-zero accepted quantity `Q`, the product's profile stages run once, with this trigger pool:
  - the incoming `intent_id` → `Q`,
  - each synchronous outgoing `intent_id` it forwarded → `Q`.
- Stage order inside a profile is unchanged: fees, settlement demands, postings, asset transfers.
- Order across products is fixed: a product's stages run **after** the stages of the products it routed to, legs in authoring order.

### Context-resolved role references

Wherever a profile references a role, it may reference the intent context instead. This applies to `destination_role`, `beneficiary_role`, `beneficiary_product_role`, `payer_role`, `creditor_role`, `debtor_role` and placeholders in `path_pattern`.

| Reference | Resolves to |
|---|---|
| `ctx.instrument` | The instrument product and its owning vendor. |
| `ctx.instrument.<role>` | `<role>` as bound in the **instrument product's** `pipeline_role_bindings.entity_roles`. |
| `ctx.upstream` | The product that handed the intent to this product, and its owning vendor. |
| `ctx.origin` | The product that received the root intent from the Pop, and its owning vendor. |

- A context reference is resolved per intent, at execution time, before any fee, demand, posting or transfer artifact is produced for that intent.
- A context reference resolves to both a product and an agent identity, so directional events carry both.
- In a `path_pattern`, a context placeholder expands to the resolved product id, for example `[Receivables][{self_product}][From-{ctx.instrument}]`.
- Role names that begin with `ctx.` are reserved and cannot be bound in `entity_roles`.
- Bound roles remain available and are preferred where the counterparty is fixed by contract, for example a merchant and its acquirer.

### Determinism

Pseudo-random draws occur in this order and no other:

1. Pops in stable sorted `pop_id` order.
2. For each Pop, instrument links in sorted `(vendor_id, product_id)` order.
3. For each instrument link, channel links in sorted `(vendor_id, product_id)` order.
4. For each instrument and channel pair, `Spend` before `Return`.
5. Within one root intent, products depth-first along the route, legs in authoring order.

A product draws friction at most once per incoming intent.

### Observability

- Every hop emits a `transaction_intent_event` carrying the intent context (**`52-realtime-ui-protocol.md`**).
- The root is emitted once with `intent_stage = original_incoming` at the origin product.
- Each forwarded intent is emitted once with `intent_stage = routed_outgoing` by the product that forwards it. It is not emitted again as `original_incoming` by the product that receives it.

### Stage 1 scope: single clearing message

- `Spend` and `Return` each travel as one synchronous, same-day chain: channel → acquirer → scheme → processor → issuer.
- Each hop relabels the intent through its `outgoing_intent_id`. No authorization message exists yet.
- The issuer's customer-funds movement, the scheme's fee and settlement demand, and the processor's fee are triggered by the intent id that arrives at each of them.

Not in Stage 1 (specified below as later stages):

- Authorization and clearing as separate messages (Stage 2).
- Pop own funds, instrument balances, `Load`, `Withdraw`, onboarding in the pipeline (Stage 3).
- `MAL` (Market At Large), the terminal sink (Stage 4), and multi-provider share of wallet (Stage 5).

Not specified in any stage yet:

- Interchange, merchant discount and settlement between Rest-of-World sinks (**`21-fee-economics.md`**).

### Later stages: how to read them

- Stages 2 and 3 were delivered on 2026-12-25 and are runtime-binding. Stage 4 was delivered on 2026-12-26 and is runtime-binding. Stage 5 is **specified, not yet delivered**. It becomes runtime-binding when handoff **`81`** is delivered.
- Until a stage is delivered, the rules of the stages before it apply. Stage 4 rules apply now.
- Each stage **replaces** the rules it names. Nothing older stays reachable (**`CLAUDE.md`**, no backward compatibility).
- Agent and product contracts for each stage are in **`31-agents.md`**; stocks and flows in **`32-variables-stocks-flows.md`**; config in **`40-yaml-config.md`**; validation in **`50-validation-rules.md`**; events in **`52-realtime-ui-protocol.md`**.

### Stage 2 — message patterns (handoff `78`)

**Replaces:** "Stage 1 scope: single clearing message" above, and the rule that issuer friction is keyed on `root_kind` alone.

#### Channel messages

- A channel does not look up the Pop's root id in its profile. It first turns the root into one or more **channel messages**. Each message is then matched and forwarded like any incoming intent (see "Incoming intent matching").
- Which messages a channel produces, and when, is decided by the channel product's `message_pattern` (**`31-agents.md`**). This is product behavior. It never appears in `pipeline.pipeline_profiles[]`.
- The pattern applies to **both** roots. At a dual-message channel a `Return` is authorized and then cleared, exactly like a `Spend`.
  - Owner, 2026-12-24: in the card schemes a refund is dual message. It needs an authorization and a clearing, and the authorization can be declined, for example when the card is closed.

| Root | Channel `message_pattern` | Message id (matched in the channel's profile) | `message_kind` | Produced |
|---|---|---|---|---|
| `Spend` | `single_message` | `Spend` | `financial` | in the tick of the `Spend` |
| `Spend` | `dual_message` | `Spend-Authorization` | `authorization` | in the tick of the `Spend` |
| `Spend` | `dual_message` | `Spend-Clearing` | `clearing` | `capture_delay_days` ticks later |
| `Return` | `single_message` | `Return` | `financial` | in the tick of the `Return` |
| `Return` | `dual_message` | `Return-Authorization` | `authorization` | in the tick of the `Return` |
| `Return` | `dual_message` | `Return-Clearing` | `clearing` | `capture_delay_days` ticks later |

- `message_kind` names the step. `root_kind` (`Spend` or `Return`) names the direction. Rules below that depend on both say so.
- Message ids are fixed and reserved. No `outgoing_intent_id` may equal a message id or a root id.
- A message is a derivative of its root: same `root_intent_id`, same context. It is transport, not a new economic intent (**ADR-0003**, **ADR-0005**).
- The root is still emitted once, as `original_incoming` with the root id. Legs forwarded from a message carry the message id as `parent_intent_id`.

#### Context additions

| Field | Meaning |
|---|---|
| `message_kind` | `financial`, `authorization` or `clearing`. Set by the channel, copied unchanged by every hop. Absent on intents of roots that no channel handles. |
| `root_tick_id` | The tick in which the Pop emitted the root. |

- `root_intent_id` now identifies **one root instance**. It is deterministic and unique per root tick, Pop, instrument, origin product and root kind.
- A clearing submitted in a later tick carries the `root_intent_id` and `root_tick_id` of its authorization.

#### Authorization chain

- Runs synchronously in the tick of the root, for a `Spend` and for a `Return` alike.
- It alone decides the root. Path ratio and accepted quantity are computed as in "Acceptance ratio", over the authorization chain. The accepted quantity is the **authorized quantity** and is what the Pop receives.
- An authorization moves no money by itself. A profile rule moves money or accrues a fee at authorization time only if it is triggered by an authorization intent id.
- For a `Spend`:
  - every product on the chain records the authorized quantity in its authorized counters, not in its successful counters (**`31-agents.md`**),
  - the instrument product opens a hold for the authorized amount.
- For a `Return`: no transact counter changes and no hold is opened. Nothing is reserved for a refund.
- The channel records an **open authorization**: the context, the authorized quantity and `capture_due_tick = root_tick_id + capture_delay_days`.

#### Clearing chain

- The channel, not the Pop, decides to capture. It submits the clearing in the first tick `>= capture_due_tick`, in the `Transact` phase, before any Pop transacts in that tick (**`30-architecture.md`**).
- Quantity:
  - `Spend`: authorized count and authorized amount, each multiplied by the channel's `capture_rate`.
  - `Return`: the authorized quantity in full. `capture_rate` does not apply to refunds.
- The clearing also carries the authorization quantity it closes (`authorized_txn_count`, `authorized_amount`). When the clearing is accepted, the instrument ends that authorization hold. The issuer posts the cleared amount from that Pop's `customer_funds` ledger to `settlement_funds` in the same tick. The correspondent asset transfer may wait. No pending-debit hold is placed.
- It is a synchronous chain inside its own tick. It does not use `routing_completion_mode: asynchronous`; that mechanism is unchanged and unused here.
- Own ratio of every product for a `clearing` message is `1` when its gates are open and `0` otherwise. No friction and no balance check apply. The path ratio is therefore `0` or `1`.
- **Path ratio 1:** every product runs its stages with the cleared quantity; for a `Spend`, every product also commits that quantity to its successful counters. The channel closes the open authorization.
- **Path ratio 0:** nothing is committed anywhere. The clearing stays open and is submitted again in the next tick. Each attempt emits `rejected` events with the reason.
- **Zero cleared quantity** (`capture_rate` of `0`): the clearing is still submitted. If its path ratio is `1`, the hold is released and the open authorization is closed; no counter changes and no stage runs.
- A clearing produces no `action_outcome`. The Pop already has its answer.

#### Single message

- Under `single_message`, a `Spend` or a `Return` is one `financial` message. One synchronous chain both decides the root and moves the money. This is the Stage 1 behavior.

#### What applies to each message

| `root_kind` | `message_kind` | Friction (classes that have it) | Transact counters | Hold at the instrument |
|---|---|---|---|---|
| `Spend` | `financial` | applied | successful | none |
| `Spend` | `authorization` | applied | authorized | opened for the authorized amount |
| `Spend` | `clearing` | not applied | successful | released for the authorization it closes |
| `Return` | `financial` | not applied | none | none |
| `Return` | `authorization` | not applied | none | none |
| `Return` | `clearing` | not applied | none | none |

- This table replaces the Stage 1 rule "friction is applied when `root_kind` is `Spend`".
- A product draws friction at most once per `Spend` root: on its `authorization` or on its `financial` message.
- A `Return` is never reduced by friction. Its approval message (`authorization` or `financial`) is declined only by gates.
  - A product on its route that is closed or not operational, the instrument included, rejects the refund. This is how "the card is closed" is expressed.
  - The Pop sees the rejection in the tick of the `Return`, and no clearing follows.

#### Stage execution

- The trigger pool of a chain holds the intent ids of that chain only.
- Rules triggered by authorization ids run in the authorization tick with the authorized quantity. Rules triggered by clearing ids run in the clearing tick with the cleared quantity.
- Accrual dates of fees and settlement demands follow the tick of the chain that triggered them.
- At a dual-message channel a refund therefore reaches the cardholder, and reverses scheme settlement, when it clears, not when it is authorized.

#### Determinism

- Clearing submissions are ordered by channel `vendor_id`, channel `product_id`, `root_tick_id`, `pop_id`, instrument `vendor_id`, instrument `product_id`, then `Spend` before `Return`.
- A clearing chain makes no pseudo-random draw. No message of a `Return` makes one.
- The draw order in "Determinism" above is otherwise unchanged.

#### Not in Stage 2

- Authorization expiry, reversals as separate messages, partial or multiple captures, capture above the authorized amount.
- Friction on refund authorizations, and pending credits shown to the cardholder before a refund clears.
- Spend limited by balance. The hold is recorded from Stage 2 and starts to limit spending in Stage 3.

### Stage 3 — issuer-directed intents and balances (handoff `79`)

**Replaces:** onboarding outside the pipeline; seeded customer-funds balances; spend that no balance limits; and the Stage 1 rule that accepts a `Spend` at a channel whose route does not reach the instrument.

#### Issuer-directed roots

- A Pop emits `Load` and `Withdraw` in `Transact()` and `Onboard` in `Onboard()`, each addressed to an **instrument** product.
- Context of all three: `instrument` and `origin` are both that product. `message_kind` is absent.
- They are processed like any root: exact match in the instrument's profile, legs forwarded, acceptance ratio along the synchronous path, stages in post-order.
- Quantity:
  - `Load`, `Withdraw`: count is the number of loads or withdrawals; amount is the money.
  - `Onboard`: count is **population**; amount is zero.
  - Count-based drivers (`count_cost`) apply to `Onboard`. Amount-based drivers yield zero on it.

Own ratio at the instrument product:

| Root | Own ratio |
|---|---|
| `Onboard` | `0` when `accepting_onboard` is false; otherwise `1 − onboarding friction` for classes that have it, `1` for others |
| `Load` | `0` when `accepting_transact` is false or the product has no balance container; otherwise `1` |
| `Withdraw` | `0` when `accepting_transact` is false, the product has no balance container, or available balance is less than the requested amount plus every fee that acceptance will take from that holder's `customer_funds`; otherwise `1` |

- Vendor `operational` applies to all three.
- Products downstream of the instrument apply gates only (`operational`, `accepting_transact`), as for any routed intent.
- The `Withdraw` row of the table applies whenever a `Withdraw`-rooted intent arrives at the instrument, including a later arrival of the same root. The shipped route needs no confirmation back to the instrument (ADR-0008 decision 108).

#### Instrument balance: a context-scoped container

- A value container whose `path_pattern` contains the placeholder `{ctx.pop}` is **context-scoped**. It holds one balance per Pop.
- A rule that references a context-scoped container uses the balance of the Pop in the triggering intent's context.
- An instrument product names its balance container with `balance_container_ref`. That container **is** the instrument balance. No second copy exists in product state or in Pop state.
- The non-negative rule for non-sink products applies to each Pop's balance separately.
- A context-scoped container cannot be seeded through `value_container_balances` and cannot be a settlement-payment source, because neither has a Pop context.
- A Pop's opening balance at an instrument is authored on the Pop's link (`product_links[].opening_balance`).

#### Pop own funds as a transfer endpoint

- `ctx.pop.own_funds` is a reserved container reference. It may be the source or the destination of an asset-transfer rule, and resolves to the own funds of the Pop in the intent's context.
- Own funds change in two ways only: income (**`31-agents.md`**) and executed transfers that name this endpoint. Stage 4 adds a third, absorption by `MAL`.
- Transfers that name it are `same_day`, all-or-nothing, and cannot take own funds below zero.

#### Money movements at the issuer

A complete issuer profile authors these asset-transfer rules:

| Trigger at the issuer | From | To |
|---|---|---|
| `Load` | `ctx.pop.own_funds` | balance container |
| `Withdraw` | balance container | `ctx.pop.own_funds` |
| purchase intent of kind `financial` or `clearing` | balance container | issuer settlement container |
| refund intent of kind `financial` or `clearing` | issuer settlement container | balance container |

- These are ordinary profile rules. Nothing moves unless a rule says so.
- The `Load` and `Withdraw` rules that name `ctx.pop.own_funds` are the structural exception in ADR-0005 decisions 23 and 28. Stage 5 retires them.
- Validation warns when an instrument has a balance container but no `Load` rule that funds it (**`50-validation-rules.md`**).

#### Available balance and the approval rule

- **Available balance** of a Pop at an instrument = that Pop's `customer_funds` ledger balance − the amount of its open authorization holds. An accepted `Spend` and an accepted `Withdraw` have already reduced the ledger. The correspondent asset transfer does not decide available balance. A clearing may drive the ledger row below zero. Available balance used for a later `Spend` or `Withdraw` is not below zero.
- The issuer profile posts an accepted purchase, of kind `financial` or `clearing`, from `customer_funds` to `settlement_funds`. The `customer_funds` path contains `{ctx.holder}`. That posting runs when the message is accepted, including when the correspondent cannot act.
- An accepted refund posts `settlement_funds` to that holder's `customer_funds` in the same tick. The correspondent asset transfer may wait.
- The load credit posts `settlement_funds` to that holder's `customer_funds` when `sd_load_rail_to_issuer` is paid. A link `opening_balance` opens the ledger row at that amount.
- An accepted `Withdraw` posts that holder's `customer_funds` to `settlement_funds` in the acceptance tick. The holder is the Pop of the `Withdraw`. The amount is the accepted amount. The `Withdraw` places no hold. The correspondent asset transfer may wait.
- When `sd_withdraw_issuer_to_rail` is `paid`, the issuer posts that amount from `settlement_funds` to `withdrawn_funds`. `withdrawn_funds` is product-wide and opens at `0`. A posting rule may use a settlement demand id as its `trigger_id`; the posting runs when that demand is `paid`.
- An unpaid `sd_withdraw_issuer_to_rail` stays unpaid and is retried on the next tick. The acceptance posting stays, and `settlement_funds` keeps the amount. A closed correspondent, a short settlement claim, a missing receipt, and an operator hold are retried the same way. This delivery does not reverse an accepted `Withdraw`.
- A fee the `Withdraw` takes from that holder's customer funds leaves that ledger when the fee is taken.
- A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same row. Otherwise it is rejected with `INSUFFICIENT_BALANCE`, and nothing posts. The instrument does not reduce the amount to leave room for the fee.
  - The fees counted are those accrued at the instrument in the acceptance tick, over the whole synchronous route of the `Withdraw`: triggered by the intent that arrives at the instrument, by a synchronous leg it forwards, or by an earlier fee of that stage, and for which a posting rule of the instrument's profile has the holder's `customer_funds` row as its source. Each such posting counts at the amount it will post, rounded to `amount_scale_dp`. A fee posted from another ledger, a fee with no posting, a fee of another product, and a fee on an asynchronous leg are not counted. The comparison is made once for the whole `Withdraw`, against available balance floored to `amount_scale_dp`.
  - Before it sends a `Withdraw`, the Pop may ask for a quote of those fees (**`31-agents.md`** §Withdraw pass, `QuoteWithdrawFees`). The pipeline prices the quote with the same fees and the same rounding, reading the synchronous route as if every gate were open. The quote accrues, posts and emits nothing. The pipeline does not choose the requested amount.
- For `authorization` and `financial` messages of a `Spend`, the instrument's own ratio is `(1 − friction) × min(1, available balance / requested amount)`. When the requested amount is zero the second factor is `1`.
- When the balance alone makes the ratio zero, the reason code is `INSUFFICIENT_BALANCE`.
- Known limit (**ADR-0005**, open question 7): the balance is one stock per Pop segment. A decline for insufficient balance therefore appears only when the segment's whole available balance falls short of one tick's demand. In reality some customers run dry while others do not, so the real signal is earlier and smoother. A spread of balances within a segment is not modeled.
- `clearing` is not checked against the balance; its authorization already reserved the money. The clearing posts the cleared amount even when that posting drives the holder's `customer_funds` ledger below zero. The matching asset transfer still draws the balance-container row. That row stays non-negative. When it cannot cover the cleared amount, the transfer fails whole and is not retried, and the ledger posting stays (ADR-0008 decision 107). No message of a `Return` is checked.
- **Approval needs the instrument.** An `authorization` or `financial` message of a `Spend` whose synchronous route does not include the instrument product has path ratio `0`, reason `INSTRUMENT_NOT_ON_ROUTE`.
  - This replaces the bullet under "Chained routing" about configs with no executable pipeline. Such a config still loads; its Pops onboard but cannot load or spend.
- An instrument with no balance container has a balance of zero for every Pop: every `Load` is rejected with `NO_BALANCE_CONTAINER` and every spend with `INSUFFICIENT_BALANCE`.

#### Funding rail

- The funding rail is a path sink (`SinkProduct`). The issuer forwards one synchronous leg of `Load` and of `Withdraw` to it.
- Its gates can stop a `Load` or a `Withdraw`. It can bill the issuer through `ctx.instrument`.
- In Stage 3 the money itself moves directly between Pop own funds and the balance container, same day. It does not rest in a rail container.

#### Determinism

- `Onboard` phase: Pops in sorted order; instrument links in sorted order; one `Onboard` each.
- `Transact` phase, per Pop: income; `Load` for every instrument link; `Spend` and `Return` per instrument and channel; `Withdraw` for every instrument link.
- No new pseudo-random draw is introduced. Onboarding friction is drawn at `Onboard`, as before.
- The instrument draws transaction friction for an `authorization` or `financial` message of a `Spend` whenever its gates are open, whatever the balance. The balance never changes how many draws are made.

#### Not in Stage 3

- `MAL` (Stage 4) and share of wallet (Stage 5).
- Value-dated funding (a load that lands the next day), interest, overdraft.
- Actual funding rails. One sink stands in for all of them (ideation: `unstructured-notes/Funding-Rails-2026-12-24.md`, non-authoritative).
- A spread of balances within a Pop segment.
- `Offboard`. Customers leave quietly, and issuer offboarding is not specified yet (**ADR-0005**, open question 8). Nothing lowers `onboarded_count`.
- Fair apportioning of a short balance across several channels in one tick. Intents are adjudicated in order, so earlier ones are served first.

### Stage 4 — `MAL` (handoff `80`)

`MAL` (Market At Large) is outside the pipeline.

- It never appears in a profile, a route, a role binding or an intent context.
- In Stage 4, absorption by `MAL` produces no `transaction_intent_event`, fee, settlement demand, posting or transfer. Its only effect on pipeline-visible state is that the Pop's own funds decrease by the absorbed amount. Stage 5 replaces that movement with a settlement demand.
- The cap on `Load` changes from "own funds" to "the share of own funds that belongs to pop mass on resolved instruments" (**`31-agents.md`**).

### Stage 5 — share of wallet (handoff `81`)

- The Pop assembles spend from its spending needs, then allocates each need across instruments and `MAL` by funds, before any root is emitted (**`31-agents.md`**).
- A `Spend` root carries `geography`, `category` and `presence` in its intent context. The Pop sets them. Pipeline configuration cannot change them.
- The channel adds `mcc` and `threeds_rate` when it forwards the spend. Every later hop copies those fields unchanged.
- A need with no matching channel never enters the pipeline. `MAL` absorbs it.
- Fees, settlement demands, postings and transfers do not yet read MCC or 3DS.

#### Settlement of funding and of `MAL`

Stage 5 replaces the Stage 3 asset transfers that name `ctx.pop.own_funds`, and the Stage 4 rule that `MAL` absorption moves own funds with no settlement demand.

- Each Pop has one built-in own-funds container and one built-in payment policy whose source is that container. `ctx.pop` is a settlement role and resolves to the Pop of the intent or of the demand. `ctx.pop.own_funds` is not a container reference.
- Income and the opening amount credit the Pop container. They are not settlement demands.
- `Load` is addressed to the instrument's `funding_rail_product`. The intent context names the instrument. The `Load` is rejected, and no settlement demand accrues, when the issuer is not `operational`, the instrument's `accepting_transact` is false, or the instrument has no balance container. The rail's own gates still apply. A rejected `Load` leaves own funds unchanged. An accepted `Load` accrues `sd_load_pop_to_rail`: creditor the rail, debtor `ctx.pop`, amount the accepted load. The rail receives the payment in its settlement container.
- `sd_load_rail_to_issuer` is triggered by `sd_load_pop_to_rail` becoming `paid`: creditor the issuer, debtor the rail, same amount. When that demand is `paid`, the issuer transfers that amount, inside its own profile, from its settlement container to that Pop's customer-funds row. The transfer is triggered by the demand, not by the `Load` intent.
- `Withdraw` is addressed to the issuer. The issuer forwards a leg to the rail, the rail may bill the issuer, and the issuer accrues `sd_withdraw_issuer_to_rail`. When the issuer pays the rail, the issuer transfers that amount from that Pop's customer-funds row to its settlement container. `sd_withdraw_rail_to_pop` is triggered by `sd_withdraw_issuer_to_rail` becoming `paid`. When the rail pays the Pop, own funds rise.
- If a payment in the chain fails, later demands of that chain do not accrue, and the balances stay where the last successful payment left them.
- `MAL` absorption accrues `sd_mal_absorb`: creditor `MAL`, debtor `ctx.pop`. `MAL` has a built-in sink container and no spend route. The Pop pays that demand from its own-funds container.
- The stand-in rail and `MAL` use `same_day` issue, due and settlement dates. Payment runs in the normal post-step pass. A demand accrued during `Transact()` is unpaid when that tick's `Spend` runs.
- The post-step pass repeats, in the existing payment order, until no demand that is due on that date and payable remains. A demand that accrues because an earlier demand was `paid` is paid in that same pass. A `Load` accepted in tick `T` is therefore settled in tick `T` and spendable from tick `T+1`. The pass has no fixed round cap. A cycle is the same settlement-demand id paid again in this pass for the same chain: root kind, Pop, instrument, tick and need. The pass then stops and emits `settlement_cycle_detected`. The same demand id paid for a different chain, including a backlog paid when a custodian reopens and that day's own payment, is not a cycle.
- A payable that failed in this pass is attempted again in a later round of the same pass only when its source container balance is higher than it was at that failure. A payable that has not yet been attempted in this tick is attempted in the ordinary order. The next tick attempts every unpaid due payable again.
- Netting is a property of the settlement demand, `netting` in `40-yaml-config.md`. A demand with `netting` false is invoiced and paid for its own amount. The shipped funding demands and `sd_mal_absorb` set `netting` false. Purchase and refund demands keep `netting` true. A netted invoice and a fee invoice name the product of each vendor side. Payment uses that product's claim or payment policy. Demands of two instruments of one vendor do not net together.
- An unpaid demand of which the Pop is debtor reserves that amount of own funds. An unpaid banked `Load` demand also reserves the Pop's own funds, even though the debtor is the custodian. Own funds cannot be promised twice. `F` in the share-of-wallet split is own funds minus that reserved amount.
- The issuer does not credit a customer balance before the rail has paid.

## Non-payment consequences (ADR-0007, handoff `91`)

**Binding.** Handoff `91` was delivered on 2026-12-27. Decisions: **`72-adr/0007-non-payment-consequences.md`**.

- After the post-step settlement pass of tick `T`, the engine evaluates each authored non-payment sequence. A payment that lands on that tick is counted before any step fires.
- The unpaid aggregate of a contract is the sum of residuals of its unpaid payable invoices whose `payment_due_date` has been reached, for one creditor product and one debtor. When the debtor is a vendor, the debtor is that vendor's product named on the invoice. Every such overdue unpaid invoice counts, including one that stayed unpaid because the creditor had no receipt. For `sd_load_pop_to_rail`, that debtor is the Pop of the demand, even when `load_payer` resolved to the custodian. An invoice that is issued and not yet due is outside that aggregate. Penalty invoices are excluded from that aggregate and do not start or advance a sequence. The owner ruled on 2026-12-27 that only overdue invoices count (ADR-0007 decision 18).
- A step fires only when its date, counted from `payment_due_date` of the oldest invoice in that aggregate, has been reached. When the step also authors `overdue_amount`, the aggregate must also be above that amount. Both criteria must hold.
- Contracts are evaluated in stable order of `(product_id, contract id)`, steps in authored order, debtors in stable id order.
- `warning` emits one `operator_message_event` with `message_type` `non_payment_warning`, severity `warning`, the authored `text`, and the aggregate still owed. The same step does not emit that message again while that aggregate remains unpaid. After the aggregate is paid, a later unpaid episode may fire the step again.
- `penalty` issues one fee invoice from the creditor to the debtor. The invoice is issued on the fire date. Its due date uses the originating contract's `payment_due_date_policy` and offset. A fixed amount fires once per unpaid episode, not once per invoice. A product debtor pays it with the fee payment policy. A Pop debtor pays it from own funds, unreserved claim first, then unreserved cash. The creditor product receives a Pop penalty in the cash container that product already uses for fee receipts. The amount is `amount_percentage` of the unpaid aggregate, `fixed_amount`, or the sum of the two, as the step authors.
- When `continue_while_unpaid` is false, a penalty step fires once per unpaid episode. When it is true, the step fires again on its recurrence date while the originating aggregate remains unpaid. Recurrence is that later firing of the same step. The recurrence date uses the existing date-policy tokens, counted from the previous penalty fire or from `payment_due_date`, as `recurrence_anchor` authors. Each recurrence issues another penalty invoice for the amount the step authors, including a fixed amount. Recurrence stops when the originating aggregate is paid. "Once per unpaid episode" means the first fixed charge is one invoice for that episode, not one invoice for each overdue bill.
- `disable_tx` closes the creditor product's gate for that debtor only. When the debtor is a vendor, the gate closes for the debtor product named on the overdue invoices. Another product of the same vendor continues. It does not change `accepting_transact`.
- A payment that settles the overdue aggregate of that `disable_tx` is accepted even when the gate is closed. Other services stay refused for that counterparty.
- The shipped default config and the pipeline fixture author no sequence. Their trajectories stay as they are. Tests that need a sequence author it on a fixture.

## Money storage (ADR-0008, handoff `92`)

**Binding** when handoff `92` is delivered. Decisions: **`72-adr/0008-money-storage.md`**. This section replaces the Stage 5 `Load` address, the Stage 5 debtor `ctx.pop` on `sd_load_pop_to_rail`, and the Stage 5 issuer transfers that name a settlement container.

- `{ctx.holder}` is the depositor of a context-scoped container. `{ctx.pop}` in a container path is retired.
- A payment from a claim instructs the custodian. The custodian moves the cash. The claim falls when that movement succeeds. A failed instruction leaves the claim unchanged. The same custodian gate applies to an asset-transfer claim end and to a creditor credit.
- A claim-then-cash payment uses internal float amounts. The claim leg is `min(unreserved claim, amount due)`. The cash leg is the remainder. The two legs sum to the amount due.
- `Load`, when the Pop has a custodian: addressed to the custodian. The custodian forwards `Load-Funding` to the instrument's `funding_rail_product`. The rail's gates and `fee_funding_rail_load` apply to `Load-Funding`. An accepted banked Load accrues `sd_load_pop_to_rail` with debtor `load_payer`, which resolves to `ctx.origin`. The bank pays `min(unreserved claim, accepted amount)` from the Pop deposit. The Pop pays any remainder from `pop_cash` in the same demand. If claim plus cash cannot cover the demand, the payment fails and neither stock falls. An unpaid banked `Load` demand reserves the Pop's own funds for the unpaid amount. The rail still pays the issuer. The issuer still credits the customer-funds row when that payment is `paid`.
- `Load`, when the Pop has no custodian: addressed to the rail as `Load` and paid from `pop_cash`. `load_payer` resolves to `ctx.pop`.
- One rail profile serves both banked and unbanked Pops. `sd_load_pop_to_rail` and `fee_funding_rail_load` trigger on `Load` and on `Load-Funding`. `Load-Funding` is not a reserved outgoing id.
- A settlement payment whose creditor is an issuer instrument with `correspondent_product` credits that instrument's `settlement_claim_ref` row and the correspondent cash. The credit uses the creditor product of the demand. When the correspondent cannot make that credit, the payment is not `paid`.
- `Withdraw`: unchanged route. The `Withdraw` is accepted only when available balance covers the accepted amount plus every fee that acceptance will take from the same `customer_funds` row. Otherwise it is rejected with `INSUFFICIENT_BALANCE`. Acceptance posts that Pop's `customer_funds` to `settlement_funds` and places no hold. Available balance falls with that ledger. When the issuer pays the rail, `settlement_funds` is posted to `withdrawn_funds`, cash leaves the correspondent, and the settlement claim falls. The customer-funds debit then moves cash from `customer_funds_cash_container` to the correspondent and raises the settlement claim. A successful rail payment to the Pop credits the bank claim when a custodian is bound, and cash otherwise. While that debit waits, a later `Withdraw` or `Spend` sees the reduced ledger. An unpaid payment to the rail is retried. This delivery does not reverse an accepted `Withdraw`.
- `sd_mal_absorb` is paid from own funds, claim first, then cash. When the claim pays, the bank instructs the payment.
- Issuer fee and settlement payments use `source_claim` and instruct the correspondent. The cash leaves the correspondent's books.
- Customer-funds cash stays at the issuer in `customer_funds_cash_container`. When the rail has paid the issuer, the load credit moves cash from the correspondent to that container, lowers the settlement claim, and raises the customer-funds row. A spend or refund does the reverse. The cardholder-fee sweep moves the settlement claim to the fee claim at the same correspondent; cash stays there.
- Issuer asset-transfer rules name those claim ends with `source_claim` or `destination_claim` `{custodian_role, claim_ref}`. The holder is the issuer instrument `product_id`. The custodian resolves the row by that holder and `claim_ref`.
- Path sinks and the stand-in rail keep cash vaults in this delivery.
- The retry rule of handoff `88` is unchanged: a failed payable is retried in a later round only when its source balance has risen. For a claim, the source balance is the claim the holder can pay from. A claim movement refused because the custodian cannot act is retried on a later tick, and in a later round of the same pass when the custodian can act again. A customer-funds debit that waits for that retry does not restore the ledger of the `Spend` or `Withdraw` that instructed it.
- An unpaid banked Load reserves the Pop of the demand, including when the custodian and the rail share a vendor.
- Non-payment evaluation still runs after the settlement pass. A product debtor pays a penalty with the fee payment policy, which may now be a claim. A Pop debtor pays a penalty from own funds, unreserved claim first, then unreserved cash. The creditor product receives that Pop penalty in the cash container it already uses for fee receipts.

---

## Prototype v1 pipeline subset (agent-owned flow)

Stage order below is the Stage 1 order. Spend requests go to a channel product and reach the issuer along the route ("Channel-directed spend and chained routing"). Onboarding stays outside the pipeline until Stage 3 of ADR-0005.

For `prototype_vendor_pop_v1`, pipeline execution starts only **after** `tick_user_inputs_processed` is complete for tick `T` (**`30-architecture.md`**).

### Stage order for tick `T` (fixed)

1. **Pop onboarding requests** generated during `Pop.Onboard()`.
2. **Vendor/Product onboarding decisions** (accept/reject) via vendor-owned methods.
3. **Pop spend requests** (`Spend`, then `Return`) generated during `Pop.Transact()` and addressed to a channel product.
4. **Channel, and then each product on the route,** adjudicate the request. The quantity returned to the Pop is the accepted quantity for the whole synchronous path.

This preserves the principle that each agent executes its own logic; external APIs do not execute counterpart transaction actions directly.

### Minimal outputs required for the prototype

- **Action outcomes** for each request/decision path (`accepted`, `rejected`, `success`, `failure` with reason code).
- **Aggregate counters** at tick close:
  - onboard requested / accepted / rejected
  - transact requested / succeeded / failed
  - successful transact amount total
- **Minimal posting placeholder** for successful transact:
  - one simplified posting entry (amount and counterpart identifiers) for integration-test assertions.

For this prototype, all listed counters are integer-valued after rounding policy application.

### Deferred in this slice

- Full fee taxonomy and line-item decomposition.
- Deep clearing/settlement stage modeling by rail.
- Rich decline hierarchies beyond basic reason codes.
- Aggregation of several destinations into one forwarded intent. Stage 1 routing is chained and specified above.
- Full posting and asset-transfer contracts from `v2_foundations`.
- Rail-level settlement-netting and dispute workflows beyond direct-payment settlement path.

---

## Contents still to detail (later)

- Decline reasons and propagation beyond the Stage 1 reason codes; failure modes vs P&L; exact bucket dimension list per scenario profile. Authorization and clearing as separate messages are specified in Stage 2 above and become runtime-binding when handoff `78` is delivered.
