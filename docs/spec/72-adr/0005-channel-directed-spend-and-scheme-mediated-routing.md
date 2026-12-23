# ADR 0005: Channel-Directed Spend and Scheme-Mediated Routing

- **Status:** Proposed
- **Date:** 2026-12-23
- **Builds on:** ADR-0002 (pipeline runtime), ADR-0003 (agent-owned intent generation)
- **Acceptance:** Decisions 1–7 were stated by the project owner on 2026-12-23. Decisions 8–14 are derived by the architect to make 1–7 expressible and await owner review. The ADR becomes **Accepted** when the owner confirms 8–14. No implementation starts before that.

## Context

The running world (`configs/prototype_v3_runtime_example.yaml`) wires the card flow from the issuer outward:

- The pop sends `Onboard` and `Transact` to the issuer product. `Transact` is named and handled as purchase clearing.
- The issuer fans the clearing out to a scheme sink and a processor sink.
- There is no acceptance side: no merchant and no acquirer.

What this gets wrong:

- **Direction.** A consumer does not clear with an issuer. A consumer spends at a merchant; the merchant's acquirer submits to the scheme; the scheme reaches the issuer.
- **Pop vocabulary.** The pop speaks in network messages (clearing). A consumer knows nothing about authorization, capture or clearing, and the message pattern depends on the channel.
- **Issuer-directed activity.** Only onboarding exists, and it never enters the pipeline, so nothing can be charged on it. Offboarding, loading and withdrawing funds are absent. `customer_funds_container` is seeded with 100,000,000.00 because nothing funds it.
- **Counterparty identity.** Fee payers and settlement debtors are static role bindings; both sinks hard-wire `payer_role` to `vendor_alpha`. A second issuer cannot be served by the same scheme or processor product.
- **Decline point.** Issuer friction is applied at the pop→issuer call, before any network party is involved.

Runtime observations that constrain the change (read from `engine/`, not requirements):

- Routing commits one hop only. Planning recurses into a destination's synchronous sub-legs, but commit runs the destination's fees, demands, postings and transfers without forwarding further, and sub-legs are not matched to the incoming intent id.
- Purchase and refund contracts are told apart by the substring `refund` in `intent_id`.
- `SinkProduct` rejects all pop traffic.
- Synchronous legs are all-or-nothing gates; no partial acceptance flows back.
- The pop's outcome is fixed before routing runs. A root intent can be `rejected` by a synchronous leg while the pop outcome and issuer counters already record success.

## Decision

### Owner decisions (2026-12-23)

1. **Pop intents are split by counterparty.**
   - Issuer-directed: `Onboard`, `Offboard`, `Load`, `Withdraw`. `Load` and `Withdraw` also ride a practical rail (bank transfer, acquirer and similar).
   - Channel-directed: `Spend`. The pop addresses a channel (card-accepting merchant, ATM, QR merchant) and pays with an instrument it holds. A pop can spend at a channel only if it holds an instrument that channel accepts.
   - The pop never emits authorization, capture or clearing.

2. **Spend travels channel → acquirer → scheme → issuer.**
   - Merchants and acquirers are Rest-of-World sinks.
   - The message pattern (authorization and capture, single message and so on) originates at the merchant level, not at the pop and not at the issuer.

3. **The processor sits in the transaction path.** Scheme → processor → issuer. A processor that stops transacting declines everything for the issuers it serves. Card lifecycle (`Onboard`, `Offboard`) reaches the processor through the issuer.

4. **Spend is limited by loaded balances; pop funds and instrument balances are different stocks.**
   - **Pop own funds** is a macroeconomic stock of the pop, linked to what people earn. It is not a balance that can be spent through an instrument. (Cash on hand would be; cash is not modeled.)
   - **Instrument balance** is money held at the issuer on the pop's behalf, as customer funds. The pop can still reach it and tracks it as its available balance, but for the simulation it is a separate stock from the pop's own funds.
   - `Load` reduces the pop's own funds and moves that money to the issuer. `Withdraw` moves it back.
   - `Spend` through an instrument drains that instrument's balance and cannot exceed it.
   - The seeded customer-funds balance goes away.

5. **Refunds start at the merchant channel.** The pop emits a `Return` to the channel it spent at; the channel turns it into a refund that travels the same path as a purchase.

6. **`MAL` is a terminal sink, different in kind from the path sinks.**
   - `MAL` stands in for everything that is not simulated on the transacting side. It competes with resolved providers for pops.
   - A pop onboarded to `MAL` has its `Transact` intents absorbed by `MAL` with no further simulation. `MAL` takes market share and funds out of the pop's own funds, which makes both unavailable to resolved providers.
   - `MAL` plugs into nothing: no channel, no acquirer, no scheme, no issuer.
   - Merchant, acquirer, scheme and processor sinks are **path sinks**: unresolved parties that sit on a route and plug into resolved agents. `MAL` is not one of them and is not a channel.
   - `MAL` is not part of Stages 1–3 as written. Its stage is open (see Open questions).

7. **Delivery is staged.**
   - **Stage 1:** flip the topology with a single clearing message.
   - **Stage 2:** split authorization and clearing at the merchant.
   - **Stage 3:** `Load`, `Withdraw`, `Offboard`, pop own funds and instrument balances, lifecycle intents in the pipeline.

### Architect-derived decisions (await owner review)

8. **Schema gate `v5_runtime`.**
   - A new `pipeline_schema_version` value gates everything in this ADR.
   - `v3_runtime` configs, fixtures and tests keep their current behavior unchanged.
   - `scenario.id` stays `prototype_vendor_pop_v1`. Multi-scenario support remains deferred.

9. **Pop links are two lists.**
   - `product_links[]` keeps its shape and means *instruments held*.
   - New `channel_links[]` means *channels used*, each with a `spend_share`.
   - Spend demand is computed per instrument, as today, and split across the channels that accept that instrument. Share that falls on a channel that does not accept the instrument produces no intent; it is not redistributed.

10. **Intent context.** Every root intent and every derivative carries the pop, the instrument, the origin channel and the immediate upstream product. Context is set by the pop and copied hop by hop; pipeline config cannot alter it.

11. **Context-resolved roles.** A profile may reference `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream` and `ctx.origin` wherever it references a bound role. The scheme reaches the issuer's processor with `ctx.instrument.processor_services_product`; the processor bills `ctx.instrument`.

12. **Chained routing with exact intent matching.**
    - A routed intent arriving at a product is processed like a root intent: if the product's profile declares that `intent_id`, its destinations are forwarded, to any depth.
    - Matching is by exact `intent_id`. The `refund` substring convention does not apply under `v5_runtime`.
    - The root intents a pop emits have fixed ids: `Spend`, `Return` (Stage 1); `Onboard`, `Offboard`, `Load`, `Withdraw` (Stage 3).

13. **Acceptance ratio through the synchronous path.**
    - Each product on the path returns a ratio in `[0, 1]`: `0` for a closed gate, `1 − friction` for friction classes, `1` otherwise.
    - The root's ratio is the product of all ratios on its synchronous path.
    - Every product on the path commits the same accepted quantity, and the pop receives that quantity as its result. Pop outcome and root intent status always agree.

14. **Pop-facing sink class `SinkChannelProduct`.** A Rest-of-World product that accepts `Spend` and `Return` from pops and declares which instrument classes it accepts. Acceptance by instrument class is a Stage 1 simplification.

### Reading of ADR-0003

- The pop remains the sole generator of root intents. It decides that a spend exists, how much, with which instrument and at which channel.
- Turning a `Spend` into network messages is **transport**. Under Stage 1 that is a one-to-one relabelling done by routing config.
- From Stage 2, the choice of message pattern and any behavior parameter attached to it (capture rate, capture delay) belong to the **channel product class** and its product config. They must not appear as coefficients in `pipeline.pipeline_profiles[]`.
- No exception to ADR-0003 is taken.

## Staging

| Stage | Adds | Binding |
|---|---|---|
| 1 | `v5_runtime` gate, channel links, intent context, context roles, chained routing, acceptance ratio, `SinkChannelProduct`; `Spend` and `Return` as one synchronous same-day chain | Specified in `31`, `33`, `40`, `50`, `52`; handoff in `77` |
| 2 | Message pattern owned by the channel class: authorization as the synchronous chain, clearing as an asynchronous value-dated chain | Direction only; specified when Stage 1 is delivered |
| 3 | `Load`, `Withdraw`, `Offboard`; pop own funds and instrument balance as separate stocks; `Onboard`/`Offboard` as pipeline intents; funding-rail sink; seeded customer funds removed | Direction only; specified when Stage 2 is delivered |
| Not staged yet | `MAL` terminal sink competing for pops and pop funds | Direction only; stage to be decided |

Tick method order stays `["Onboard", "Transact"]` through all stages. Lifecycle intents run in `Onboard()`. Money intents run in `Transact()` in the fixed order `Load`, `Spend`, `Return`, `Withdraw`.

## Consequences

- **Positive:** The world matches the four-party model. Acquirers, merchants, a second issuer or a second scheme can be added as config, and any Rest-of-World sink can later be promoted to a resolved agent without rewiring the others.
- **Positive:** Scheme and processor products serve any number of issuers from one profile.
- **Positive:** Declines happen where they do in reality, and a failure anywhere on the path is visible to the pop in the same tick.
- **Positive:** Closes the inconsistency between pop outcome and root intent status.
- **Tradeoff:** Stage 1 is a larger runtime change than a config edit: chained routing, acceptance ratio and context resolution all land together, because the flipped topology cannot run without them.
- **Tradeoff:** Intermediate stages carry known simplifications: seeded customer funds until Stage 3, no authorization hold until Stage 2.
- **Tradeoff:** `v3_runtime` and `v5_runtime` semantics coexist until the older fixtures are retired.
- **Not addressed here:** interchange, merchant discount and settlement between Rest-of-World sinks. These belong to `21-fee-economics.md`. Until they exist the issuer earns no interchange.

## Open questions

| # | Question | Current assumption |
|---|---|---|
| 1 | Where is the instrument balance kept per pop segment? The issuer's customer-funds container is one aggregate across all pops. | The issuer keeps it, split per pop segment, and is the authority. The pop observes it as available balance and does not keep a stock of its own. Issuer-side debits (for example a cardholder fee) then reduce what the pop sees without extra bookkeeping. |
| 2 | What feeds the pop's own funds, and from which stage is it bounded? | A simple exogenous income inflow per pop, introduced with Stage 3 so that `Load` has a stock to draw from. |
| 3 | Is onboarding exclusive between `MAL` and resolved instruments? | Yes for a first cut: pop mass is partitioned across instruments including `MAL`, and onboarding to a resolved instrument moves mass out of `MAL`. Multi-homing and share of wallet come later. |
| 4 | In which stage does `MAL` arrive? | After Stage 3, because it draws on the pop's own funds. |
| 5 | What does `MAL` abbreviate? | Unknown; needed for the glossary in `00-overview.md`. |
| 6 | Should acceptance be by scheme brand rather than instrument class? | Class for Stage 1; revisit when a second scheme exists. |
| 7 | ATM cash-out and `Withdraw` overlap. | ATM cash-out is channel-directed (`Spend` at an ATM channel). `Withdraw` is issuer-directed redemption over a payout rail. |
| 8 | Refund volume basis: `31-agents.md` says share of the **prior** tick's purchases; the runtime uses the **same** tick's realised purchases. | `Return` keeps runtime parity: same tick, realised `Spend`. |
| 9 | World Builder (`74`) has no notion of channel links or context roles. | It must load `v5_runtime` configs through the shared validators; graph support is a separate follow-up. |

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of decisions 8–14; set Status to Accepted | Project owner | Open |
| 2 | Stage 1 implementation against `77-channel-routing-stage1-handoff.md` | Claude | Blocked on 1 |
| 3 | Stage 2 spec (message patterns, authorization hold) | Architect | After 2 |
| 4 | Stage 3 spec (funding intents, balances, lifecycle intents) | Architect | After 3 |
| 5 | Interchange and merchant discount in `21-fee-economics.md` | Architect | Open |
| 6 | World Builder support for channel links and context roles in `74` | Architect | Open |
| 7 | Spec for pop own funds, instrument balances and `MAL` (stocks in `32`, agents in `31`, scenario shape in `11`) once open questions 1–5 are answered | Architect | Open |
