# ADR 0005: Channel-Directed Spend and Scheme-Mediated Routing

- **Status:** Accepted
- **Date:** 2026-12-23
- **Builds on:** ADR-0002 (pipeline runtime), ADR-0003 (agent-owned intent generation)
- **Acceptance:** Decisions 1–9 were stated by the project owner on 2026-12-23. Decisions 10–15 were derived by the architect to make them expressible and were accepted by the owner the same day. An earlier draft proposed a `v5_runtime` schema gate; the owner rejected it (decision 8).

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
     - It is a bounded stock, fed by a simple exogenous income per pop, from Stage 3.
   - **Instrument balance** is money held at the issuer on the pop's behalf, as customer funds. The pop can still reach it and tracks it as its available balance, but for the simulation it is a separate stock from the pop's own funds.
     - The issuer keeps it, split per pop segment, and is the authority for it. The pop observes it and keeps no balance stock of its own for the instrument.
   - `Load` reduces the pop's own funds and moves that money to the issuer. `Withdraw` moves it back.
   - `Spend` through an instrument drains that instrument's balance and cannot exceed it.
   - The seeded customer-funds balance goes away.

5. **Refunds start at the merchant channel.** The pop emits a `Return` to the channel it spent at; the channel turns it into a refund that travels the same path as a purchase.

6. **`MAL` is a terminal sink, different in kind from the path sinks.**
   - `MAL` stands in for everything that is not simulated on the transacting side. It competes with resolved providers for pops.
   - A pop onboarded to `MAL` has its `Transact` intents absorbed by `MAL` with no further simulation. `MAL` takes market share and funds out of the pop's own funds, which makes both unavailable to resolved providers.
   - `MAL` plugs into nothing: no channel, no acquirer, no scheme, no issuer.
   - Merchant, acquirer, scheme and processor sinks are **path sinks**: unresolved parties that sit on a route and plug into resolved agents. `MAL` is not one of them and is not a channel.
   - `MAL` arrives in Stage 4.

7. **Exclusive onboarding is a staged simplification, not the end state.**
   - First cut (Stage 4): a unit of pop is either on `MAL` or on a resolved instrument. Onboarding to a resolved instrument moves pop mass out of `MAL`.
   - End state (Stage 5): pops can onboard with many providers at once. Where spend follows is determined by `Load`: a pop spends through an instrument what it has loaded onto it. `MAL` gets its share of wallet on the same terms as every other provider.

8. **No schema gate and no backward compatibility.**
   - There are no users and no releases, so the old model is not carried forward. Preserving it would cost effort and complicate the engine for nothing.
   - The channel-directed model **replaces** the pop→issuer transact path in place, for every config. No `v5_runtime` value is introduced, and no flag selects the old behavior.
   - Shipped configs, fixtures and tests are migrated to the new model or deleted. None may depend on retired behavior.
   - Schema gating is held back until at least the first release, when backward compatibility starts to matter. The standing rule is recorded in `CLAUDE.md`.

9. **Delivery is staged.**
   - **Stage 1:** flip the topology with a single clearing message.
   - **Stage 2:** split authorization and clearing at the merchant.
   - **Stage 3:** `Load`, `Withdraw`, `Offboard`, pop own funds and instrument balances, lifecycle intents in the pipeline.
   - **Stage 4:** `MAL`, with exclusive onboarding.
   - **Stage 5:** multi-provider onboarding with share of wallet driven by `Load`.

### Architect-derived decisions (accepted by the owner 2026-12-23)

10. **Pop links are two lists.**
    - `product_links[]` keeps its shape and means *instruments held*.
    - New `channel_links[]` means *channels used*, each with a `spend_share`.
    - Spend demand is computed per instrument, as today, and split across the channels that accept that instrument. Share that falls on a channel that does not accept the instrument produces no intent; it is not redistributed.

11. **Intent context.** Every root intent and every derivative carries the pop, the instrument, the origin channel and the immediate upstream product. Context is set by the pop and copied hop by hop; pipeline config cannot alter it.

12. **Context-resolved roles.** A profile may reference `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream` and `ctx.origin` wherever it references a bound role. The scheme reaches the issuer's processor with `ctx.instrument.processor_services_product`; the processor bills `ctx.instrument`.

13. **Chained routing with exact intent matching.**
    - A routed intent arriving at a product is processed like a root intent: if the product's profile declares that `intent_id`, its destinations are forwarded, to any depth.
    - Matching is by exact `intent_id`. The `refund` substring convention is retired.
    - The root intents a pop emits have fixed ids: `Spend`, `Return` (Stage 1); `Onboard`, `Offboard`, `Load`, `Withdraw` (Stage 3).

14. **Acceptance ratio through the synchronous path.**
    - Each product on the path returns a ratio in `[0, 1]`: `0` for a closed gate, `1 − friction` for friction classes, `1` otherwise.
    - The root's ratio is the product of all ratios on its synchronous path.
    - Every product on the path commits the same accepted quantity, and the pop receives that quantity as its result. Pop outcome and root intent status always agree.

15. **Pop-facing sink class `SinkChannelProduct`.** A Rest-of-World product that accepts `Spend` and `Return` from pops and declares which instrument classes it accepts. Acceptance by instrument class is a Stage 1 simplification.

### What is retired (decision 8)

- A Pop's `Transact` addressed to an instrument product for spend.
- The issuer as the origin of routing toward scheme and processor.
- Matching purchase and refund contracts by the substring `refund`.
- All-or-nothing synchronous gating, replaced by the acceptance ratio.
- Sink bindings that name one fixed payer for all traffic. Bound roles remain valid; the example world no longer uses them for payers.

`pipeline_schema_version` keeps its existing values. `v3_runtime` remains the only runtime value; it is a historical label and carries no compatibility promise. Renaming it is deferred to the first release, together with gating.

### Reading of ADR-0003

- The pop remains the sole generator of root intents. It decides that a spend exists, how much, with which instrument and at which channel.
- Turning a `Spend` into network messages is **transport**. Under Stage 1 that is a one-to-one relabelling done by routing config.
- From Stage 2, the choice of message pattern and any behavior parameter attached to it (capture rate, capture delay) belong to the **channel product class** and its product config. They must not appear as coefficients in `pipeline.pipeline_profiles[]`.
- No exception to ADR-0003 is taken.

## Staging

| Stage | Adds | Binding |
|---|---|---|
| 1 | Channel links, intent context, context roles, chained routing, acceptance ratio, `SinkChannelProduct`; `Spend` and `Return` as one synchronous same-day chain; old path retired; configs and fixtures migrated | Specified in `31`, `33`, `40`, `50`, `52`; handoff in `77` |
| 2 | Message pattern owned by the channel class: authorization as the synchronous chain, clearing as an asynchronous value-dated chain | Direction only; specified when Stage 1 is delivered |
| 3 | `Load`, `Withdraw`, `Offboard`; pop own funds with exogenous income; instrument balance at the issuer per pop segment; `Onboard`/`Offboard` as pipeline intents; funding-rail sink; seeded customer funds removed | Direction only; specified when Stage 2 is delivered |
| 4 | `MAL` terminal sink; exclusive partition of pop mass across `MAL` and resolved instruments | Direction only |
| 5 | Multi-provider onboarding; spend follows `Load`; `MAL` takes share of wallet like any provider | Direction only |

Tick method order stays `["Onboard", "Transact"]` through all stages. Lifecycle intents run in `Onboard()`. Money intents run in `Transact()` in the fixed order `Load`, `Spend`, `Return`, `Withdraw`.

## Consequences

- **Positive:** The world matches the four-party model. Acquirers, merchants, a second issuer or a second scheme can be added as config, and any path sink can later be promoted to a resolved agent without rewiring the others.
- **Positive:** Scheme and processor products serve any number of issuers from one profile.
- **Positive:** Declines happen where they do in reality, and a failure anywhere on the path is visible to the pop in the same tick.
- **Positive:** Closes the inconsistency between pop outcome and root intent status.
- **Positive:** One model in the engine. No dual code paths, no gate logic in the loader.
- **Tradeoff:** Stage 1 is a larger runtime change than a config edit: chained routing, acceptance ratio and context resolution all land together, because the flipped topology cannot run without them.
- **Tradeoff:** Existing configs, fixtures and the tests that assert the old path are rewritten in Stage 1. Trajectories recorded before Stage 1 are not reproducible afterwards.
- **Tradeoff:** Intermediate stages carry known simplifications: seeded customer funds until Stage 3, no authorization hold until Stage 2, exclusive onboarding until Stage 5.
- **Not addressed here:** interchange, merchant discount and settlement between path sinks. These belong to `21-fee-economics.md`. Until they exist the issuer earns no interchange.

## Open questions

| # | Question | Current assumption |
|---|---|---|
| 1 | What does `MAL` abbreviate? | Unknown; needed for the glossary in `00-overview.md`. |
| 2 | Should acceptance be by scheme brand rather than instrument class? | Class for Stage 1; revisit when a second scheme exists. |
| 3 | ATM cash-out and `Withdraw` overlap. | ATM cash-out is channel-directed (`Spend` at an ATM channel). `Withdraw` is issuer-directed redemption over a payout rail. |
| 4 | Refund volume basis: `31-agents.md` says share of the **prior** tick's purchases; the runtime uses the **same** tick's realised purchases. | `Return` keeps runtime parity: same tick, realised `Spend`. |

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of the architect-derived decisions | Project owner | Closed 2026-12-23: accepted, with the schema gate replaced by decision 8 |
| 2 | Stage 1 implementation against `77-channel-routing-stage1-handoff.md` | Claude | Open |
| 3 | Stage 2 spec (message patterns, authorization hold) | Architect | After 2 |
| 4 | Stage 3 spec (funding intents, own funds, instrument balances, lifecycle intents) | Architect | After 3 |
| 5 | Stage 4 and Stage 5 specs (`MAL`; share of wallet) | Architect | After 4 |
| 6 | Interchange and merchant discount in `21-fee-economics.md` | Architect | Open |
| 7 | Rewrite the pre-ADR narrative in `31`, `33` and `40` that still describes the retired path (currently marked superseded) | Architect | After 2 |
