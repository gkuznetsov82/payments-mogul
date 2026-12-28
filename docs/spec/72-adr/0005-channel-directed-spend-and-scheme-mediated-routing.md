# ADR 0005: Channel-Directed Spend and Scheme-Mediated Routing

- **Status:** Closed
- **Date:** 2026-12-23
- **Builds on:** ADR-0002 (pipeline runtime), ADR-0003 (agent-owned intent generation)
- **Acceptance:** Decisions 1–9 were stated by the project owner on 2026-12-23. Decisions 10–15 were derived by the architect to make them expressible and were accepted by the owner the same day. An earlier draft proposed a `v5_runtime` schema gate; the owner rejected it (decision 8).
- **Amended 2026-12-23:** `MAL` is Market At Large (owner). Stages 2–5 are specified; decisions 16–31 were derived by the architect for them.
- **Amended 2026-12-25:** Stage 1 delivered (`0015cad`). Follow-ups 2 and 7 closed. Stage 2 delivered (`3d5f639`). Stage 3 delivered (`b26bbdd`).
- **Amended 2026-12-24:** owner review of decisions 24, 27 and 31. `Offboard` is an issuer decision, not a pop intent (decisions 1, 13 and 27 changed). Declines for insufficient balance come from the issuer (24 confirmed, with a known limit). Unloaded funds are `MAL`'s share of wallet (31 confirmed).
- **Amended 2026-12-24 (second review):** the owner deferred offboarding. No `Offboard` in Stage 3; it will be specified later, with dormancy and profitability rules (open question 8). The spread of balances within a segment stays out of Stage 3 (open question 7).
- **Amended 2026-12-24 (third review):** the owner reviewed the remaining decisions. 16 changed: a refund follows the channel's pattern and is authorized and cleared at a dual-message channel. 17–23, 25, 26 and 28–30 accepted. Decisions 16–31 are now all owner-reviewed.
- **Amended 2026-12-26:** the owner factored `unstructured-notes/Pop-and-merchant-ideation-2026-12-25.md` into Stage 5. Spending needs decide what is paid for; loaded funds still decide which instrument pays; a need with no channel goes to `MAL`. Decisions 34 and 35 accepted. Decision 36 corrected: denied onboarding is not offboarding.
- **Amended 2026-12-26 (funding-rail review):** Stage 4 delivered (`5a1e287`). Decisions 23 and 28 are named as one structural exception. The owner accepted them on 2026-12-24 without that trade-off named. Review note: `85-funding-rail-settlement-review-handoff.md`.
- **Amended 2026-12-26 (settlement ruling):** the owner ruled that the Pop settles like any other agent. Decisions 37–40. Decisions 23 and 28 are retired when Stage 5 is delivered. The ruling is factored into Stage 5, handoff `81`.
- **Amended 2026-12-26 (settlement review):** the owner accepted decisions 41–43.
- **Amended 2026-12-26 (decision 44):** the owner accepted decision 44. Both legs of a `same_day` funding chain settle in the same tick, after `Spend`. Handoff `81` is ready for implementation.
- **Amended 2026-12-26 (Stage 5 review):** Stage 5 was implemented in `4dec444`. The owner ruled that netting is a settlement-demand option, and that a `Load` is rejected when the instrument or the issuer cannot take it. Remediation handoff: `86-stage5-remediation-handoff.md`. Stage 5 was delivered with that remediation in `83cb572`.
- **Amended 2026-12-27:** The owner accepted decisions 47 and 48 and asked to close ADR-0005 here. The retry and message rules are handoff `88`. Cadence and the funds-share calibration are handoff `89`. ADR-0005 closes when `89` is delivered. ADR-0007 is accepted. Handoff `91` is ready and is not part of this close.
- **Closed 2026-12-27:** Handoff `89` was delivered in `52a9612`. The starting targets Alpha `130` and Beta `78` measured a funds share of `0.1565` on `2026-02-01`. The owner confirmed Alpha `200` and Beta `120` at two loads a month. The shipped world measured `0.2411`. Open questions 7 and 8, and follow-ups 6, 10 and 11, stay outside this close.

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
   - Issuer-directed: `Onboard`, `Load`, `Withdraw`. `Load` and `Withdraw` also ride a practical rail (bank transfer, acquirer and similar).
   - `Offboard` is not a pop intent (owner, 2026-12-24; it was listed here before). Customers leave quietly: they redistribute their spend and withdraw their funds, and rarely bother to offboard. `Offboard` is an issuer policy decision, taken when the issuer sheds clients. It is not part of any stage yet.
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

6. **`MAL` (Market At Large) is a terminal sink, different in kind from the path sinks.**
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
   - **Stage 3:** `Load`, `Withdraw`, pop own funds and instrument balances, onboarding in the pipeline. (`Offboard` was listed here; deferred by the owner 2026-12-24.)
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
    - The root intents a pop emits have fixed ids: `Spend`, `Return` (Stage 1); `Onboard`, `Load`, `Withdraw` (Stage 3). `Offboard` is not a pop intent and is not part of any stage yet (decision 27).

14. **Acceptance ratio through the synchronous path.**
    - Each product on the path returns a ratio in `[0, 1]`: `0` for a closed gate, `1 − friction` for friction classes, `1` otherwise.
    - The root's ratio is the product of all ratios on its synchronous path.
    - Every product on the path commits the same accepted quantity, and the pop receives that quantity as its result. Pop outcome and root intent status always agree.

15. **Pop-facing sink class `SinkChannelProduct`.** A Rest-of-World product that accepts `Spend` and `Return` from pops and declares which instrument classes it accepts. Acceptance by instrument class is a Stage 1 simplification.

### Architect-derived decisions for Stages 2–5 (2026-12-23; reviewed by the owner 2026-12-24)

These make owner decisions 2–7 and 9 implementable. Full contracts are in the numbered chapters; each line here records the choice and why.

Owner review, 2026-12-24: 16 changed; 17–23 accepted; 24 confirmed; 25 and 26 accepted; 27 changed; 28–30 accepted; 31 confirmed. Owner review, 2026-12-26: 34 and 35 accepted; 36 corrected; 41–44 accepted. Nothing awaits review.

Stage 2 — message patterns:

16. **The channel turns a root into channel messages with fixed ids, for `Spend` and `Return` alike** (changed by the owner 2026-12-24; the first version sent a `Return` as one message under every pattern).
    - Single message: `Spend`, `Return`.
    - Dual message: `Spend-Authorization` then `Spend-Clearing`; `Return-Authorization` then `Return-Clearing`.
    - Owner: refunds are dual message in the card schemes. They need an authorization and a clearing, and can be unsuccessful, for example when the card is closed. If the pattern set by the channel is dual message, `Spend` and `Return` each spawn their messages.
    - The channel's profile is matched against message ids. Why: the profile stays pure routing, and the pattern stays product behavior (decision 2, ADR-0003).
    - Architect-derived detail: a refund authorization is declined only by gates, the instrument's included; friction is not applied to it, it opens no hold, and it is cleared in full (`capture_rate` applies to purchases only).
17. **Pattern parameters are channel product config:** `message_pattern`, `capture_delay_days`, `capture_rate`.
18. **The clearing is submitted by the channel in a later tick, as its own synchronous chain.** This replaces the earlier direction "clearing as an asynchronous value-dated chain".
    - Why: an asynchronous leg carries its parent's accepted quantity and so cannot express a capture rate; it re-checks one destination gate, not a whole path; and it exists per leg, not per chain.
    - The vendor's `Transact()` entrypoint, which runs before any Pop, submits the clearings that are due. A clearing that meets a closed gate stays open and is retried each tick.
    - Owner, 2026-12-24: capture is the channel's decision, not the pop's.
19. **Friction and balance checks apply to the approval message of a `Spend` only** (`authorization` or `financial`). A clearing is stopped only by gates. Counters split into authorized and successful.
20. **The issuer keeps holds per Pop as product state.** An authorization opens a hold; its clearing releases it. Holds are not a value container and have no postings.
21. **`root_intent_id` identifies one root instance**, so a clearing in a later tick correlates with its authorization.

Stage 3 — issuer-directed intents and balances:

22. **Instrument balance is a context-scoped value container** at the issuer: a container whose path contains `{ctx.pop}` holds one balance per Pop. Why: decision 4 asks for the issuer to hold the balance per pop segment, and the existing container store, transfer rules and Accounts view then apply unchanged.
23. **Exception: Pop own funds is an asset-transfer endpoint**, `ctx.pop.own_funds`. `Load` and `Withdraw` move the principal by an asset-transfer rule in the issuer's profile, same day, between the Pop stock and the issuer's customer-funds container.
    - **Rule:** an asset transfer moves value between containers of one profile. Money between agents moves by settlement demand and payment policy.
    - **Why the exception was taken:** the Pop has no profile, no containers and no payment policy, so it cannot be creditor or debtor. The movement stayed an authored rule.
    - **Integrity compromised:** the issuer's customer-funds liability rises with no settlement from the funding rail. The rail never holds or owes the principal. Settlement obligations do not show the load. A later rail delay, return or float has no principal to attach to.
    - **What removes it:** the principal between the rail and the issuer becomes a settlement demand, and the issuer books the customer-funds liability by an asset transfer inside its own profile after the cash arrives. The Pop stock still changes; that change is a Pop stock flow, like income, and is not an asset transfer.
    - Accepted by the owner 2026-12-24. The trade-off was named on 2026-12-26. The owner removed the exception the same day (decisions 37–40). Stage 5 retires it.
24. **The issuer approves against available balance.** Own ratio for an approval message is `(1 − friction) × min(1, available / requested)`, where available = balance − holds. The Pop does not cap its own demand; declines for insufficient balance are therefore visible as such.
    - **Confirmed by the owner 2026-12-24:** declines come from the issuer.
    - Known limit, raised by the owner: the balance is one stock per pop segment, so the whole segment balance must fall short of a tick's demand before any decline appears. The signal is later and sharper than in reality (open question 7).
25. **Approval needs the instrument.** A spend whose synchronous route does not reach the instrument is rejected. The Stage 1 tolerance for that case is retired.
26. **Pop funding behavior is a target balance.** Per instrument link: `load_target_amount`, `daily_load`, `daily_withdraw`; per Pop: `own_funds.opening_amount`, `own_funds.daily_income`. Loads together never exceed own funds.
27. **`Onboard` is a pipeline intent with population as its count. `Offboard` is deferred** (changed by the owner 2026-12-24; the first version had the pop emit `Offboard` at a daily rate).
    - `Onboard` is emitted by the pop. Why in the pipeline: the card-issue leg to the processor and per-customer fees become expressible (decision 3).
    - A pop does not offboard. It leaves quietly: it loads less and withdraws, and from Stage 5 its spend follows its loads elsewhere. Its `onboarded_count` does not fall; those customers stay on the issuer's books, dormant.
    - `Offboard` is an issuer policy decision. The owner deferred it: it is in no stage, and will be specified with dormancy and profitability rules (open question 8).
    - Until then nothing lowers `onboarded_count`.
28. **Exception: the funding rail is a path sink on a synchronous leg** of `Load` and `Withdraw`, with no settlement demand for the principal. It can stop a load or a withdrawal and bill a fee. The principal does not rest on the rail.
    - **Rule:** the party that owes the loaded money settles it with the issuer.
    - **Integrity compromised:** the rail is a gate and a fee party, and it is not the debtor of the load. Decisions 23 and 28 are one exception seen from two sides.
    - **What removes it:** a settlement demand for the principal, with the rail as debtor on `Load` and creditor on `Withdraw`. The stand-in rail can settle the same day. Actual rail timing stays a later release.
    - Owner, 2026-12-24: acceptable for now as a stand-in for actual rails. The missing settlement of the principal was named on 2026-12-26 and removed the same day (decisions 37–40). Stage 5 retires it. Ideation of actual rails stays in `docs/spec/unstructured-notes/Funding-Rails-2026-12-24.md` (non-authoritative).

Stage 4 — `MAL`:

29. **`MAL` is a built-in singleton agent outside the pipeline.** Population on `MAL` is derived: `pop_count − Σ onboarded_count`. Onboarding draws from it. Nothing returns to it until issuer offboarding is specified.
30. **Own funds are shared per capita between `MAL` mass and resolved mass.** Loads are limited to the resolved share; `MAL` absorbs at most the `MAL` share, at the Pop's own activity and ticket parameters. Why: with exclusive onboarding, a unit of population and its money go together.

Stage 5 — share of wallet:

31. **Spend demand is computed once per Pop and allocated in proportion to funds.** Instrument `i` receives `D × B_i / W`; `MAL` receives `D × F / W`, with `B_i` the available balance, `F` own funds and `W` their sum. Why: this is decision 7 stated as a formula; money the Pop has not loaded anywhere is `MAL`'s share of wallet. **Confirmed by the owner 2026-12-24.** Amended 2026-12-26: the same funds split is applied inside each spending need, so the need's category mix is preserved (decision 32).

Stage 5 — spending needs and pop state (owner 2026-12-26):

32. **Spending needs decide what people pay for. They do not choose the instrument.** Each need has geography, category, presence, share and average ticket. If loaded funds stand 30/70 across two instruments, each need is pro-rated 30/70. **Owner.**
33. **A need that no channel serves is absorbed by `MAL`.** **Owner.**
34. **The merchant codes the spend.** The Pop does not set MCC or 3DS. The channel writes `mcc` and `threeds_rate` from its coding table and the need's category, and later hops copy them. Stage 5 carries the fields and does not yet price fees from them. **Accepted by the owner 2026-12-26.**
35. **Onboarded mass splits into active and dormant.** `daily_attrition` moves active mass to dormant each tick. Dormant mass does not transact. Resurrection is later. **Accepted by the owner 2026-12-26.**
36. **Denied onboarding is not offboarding.** Rejected `Onboard` mass returns to those who have not onboarded on that link and may apply again. **Owner, 2026-12-26.** The earlier draft that turned a denial into offboarding is withdrawn. Offboarding stays unspecified (question 8).

Stage 5 — settlement (owner 2026-12-26):

37. **The Pop is a settlement party.** It has one own-funds container and can be creditor or debtor. `ctx.pop` names it. `ctx.pop.own_funds` is retired. **Owner.**
38. **A `Load` is two settlement demands.** The Pop pays the funding rail. When that demand is `paid`, the rail pays the issuer. The issuer credits that Pop's customer-funds row only when the rail's payment is `paid`. **Owner.**
39. **Settlement follows the rail's dates.** Payment stays on the normal lifecycle. If the cash has not arrived when `Spend` runs, the balance is unchanged. The stand-in rail uses `same_day` dates. **Owner.**
40. **A `Withdraw` is addressed to the issuer.** The issuer pays the rail's fee and settles with the rail. **Owner.**
41. **The rail pays the Pop when the issuer's withdrawal payment is `paid`.** Without that demand the withdrawn cash does not return to own funds. **Accepted by the owner 2026-12-26.**
42. **`MAL` absorption is a settlement demand**, creditor `MAL`, debtor the Pop. `MAL` receives it in a sink container and stays off every spend route. **Accepted by the owner 2026-12-26.**
43. **An unpaid demand of which the Pop is debtor reserves that amount of own funds** until the demand is paid or fails. Income and the opening amount credit the Pop container from outside the model. **Accepted by the owner 2026-12-26.**
44. **A `same_day` chain finishes in the post-step pass of the tick in which it starts.** The pass repeats, in the existing payment order, until no demand that is due on that date and payable remains. A demand that accrues because an earlier demand in the chain was `paid` is paid in that same pass. `Spend` has already run, so a `Load` accepted in tick `T` is spendable from tick `T+1`. **Accepted by the owner 2026-12-26.**
45. **Netting is a settlement-demand option.** `netting` on the demand decides whether it joins signed aggregation. The engine does not exclude demands by id. The shipped funding demands and `sd_mal_absorb` set `netting` false, so each is invoiced and paid for its own amount. **Owner, 2026-12-26.**
46. **A `Load` is rejected when the instrument cannot take it.** If the issuer is not operational, the instrument is not accepting transact, or the instrument has no balance container, the `Load` fails and own funds do not leave. **Owner, 2026-12-26.** A later money-storage design may let the cash leave and withhold the balance credit. That is not this stage.
47. **Load and Withdraw cadence is times per 30 ticks.** `loads_per_month` and `withdraws_per_month` replace `daily_load` and `daily_withdraw`. Each tick the active mass loads or withdraws the share `min(1, times / 30)`. The loading share closes that share of the gap to the target. **Owner, 2026-12-27.** Decision 26's daily rates are retired. Handoff `89` delivered them in `52a9612`. The owner confirmed the default-world targets Alpha `200` and Beta `120` on 2026-12-27.
48. **A failed payable is retried in a later round of the same pass only when its source balance has risen.** Failure messages are emitted when the condition starts and when it changes, not on every attempt. **Owner, 2026-12-27.**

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
| 2 | Message pattern owned by the channel class: authorization as the synchronous chain on the day of the spend or refund, clearing as a later chain submitted by the channel; holds at the issuer | Specified in `20`, `30`, `31`, `33`, `40`, `50`, `52`; handoff in `78` |
| 3 | `Load`, `Withdraw`; pop own funds with exogenous income; instrument balance at the issuer per pop segment; `Onboard` as a pipeline intent; funding-rail sink; seeded customer funds removed | Specified in `20`, `30`, `31`, `32`, `33`, `40`, `41`, `50`, `52`; handoff in `79` |
| 4 | `MAL` terminal sink; exclusive partition of pop mass across `MAL` and resolved instruments | Delivered 2026-12-26 (`5a1e287`); handoff in `80` |
| 5 | Multi-provider onboarding; spending needs; share of wallet; merchant coding; active and dormant stocks; Pop, rail, issuer and `MAL` settlement | Specified in `11`, `31`, `32`, `33`, `40`, `50`, `52`, `60`; handoff in `81` |

Stages are delivered in order. A stage is implemented only after the one before it is delivered, and each replaces earlier contracts in place (decision 8).

Tick method order stays `["Onboard", "Transact"]` through all stages. `Onboard` runs in `Onboard()`. In `Transact()`, vendors submit due clearings first; then each Pop runs, in fixed order: income, `Load`, `Spend` and `Return`, `Withdraw`, absorption by `MAL`.

## Consequences

- **Positive:** The world matches the four-party model. Acquirers, merchants, a second issuer or a second scheme can be added as config, and any path sink can later be promoted to a resolved agent without rewiring the others.
- **Positive:** Scheme and processor products serve any number of issuers from one profile.
- **Positive:** Declines happen where they do in reality, and a failure anywhere on the path is visible to the pop in the same tick.
- **Positive:** Closes the inconsistency between pop outcome and root intent status.
- **Positive:** One model in the engine. No dual code paths, no gate logic in the loader.
- **Tradeoff:** Stage 1 is a larger runtime change than a config edit: chained routing, acceptance ratio and context resolution all land together, because the flipped topology cannot run without them.
- **Tradeoff:** Existing configs, fixtures and the tests that assert the old path are rewritten in Stage 1. Trajectories recorded before Stage 1 are not reproducible afterwards.
- **Tradeoff:** Intermediate stages carry known simplifications: seeded customer funds until Stage 3, no authorization hold until Stage 2, exclusive onboarding until Stage 5.
- **Tradeoff:** Each stage rewrites the shipped configs and the trajectories recorded before it. Stage 3 in particular changes every spend number, because balances start to limit spending.
- **Known simplifications that remain after Stage 5:** no authorization expiry or reversal; refunds are generated in the tick of the spend, on the authorized quantity; refund authorizations are declined only by gates; funding is same-day over one stand-in rail; a short balance is served in channel order, not apportioned; `MAL` has no attractiveness model of its own; the instrument balance is one stock per pop segment, so declines for insufficient balance appear late; there is no offboarding, so `onboarded_count` never falls and instruments accumulate dormant customers; under exclusive onboarding (Stage 4 only) pop mass never returns to `MAL`.
- **Not addressed here:** interchange, merchant discount and settlement between path sinks. These belong to `21-fee-economics.md`. Until they exist the issuer earns no interchange.

## Open questions

| # | Question | Current assumption |
|---|---|---|
| 1 | What does `MAL` abbreviate? | **Closed 2026-12-23:** Market At Large (owner). Recorded in the glossary of `00-overview.md`. |
| 2 | Should acceptance be by scheme brand rather than instrument class? | Class for Stage 1; revisit when a second scheme exists. |
| 3 | ATM cash-out and `Withdraw` overlap. | ATM cash-out is channel-directed (`Spend` at an ATM channel). `Withdraw` is issuer-directed redemption over a payout rail. |
| 4 | Refund volume basis: `31-agents.md` says share of the **prior** tick's purchases; the runtime uses the **same** tick's realised purchases. | `Return` keeps runtime parity: same tick, realised `Spend`. |
| 5 | Should a Pop limit its own spend attempts to the balance it sees, instead of being declined by the issuer? | **Closed 2026-12-24:** no. Declines come from the issuer (owner). |
| 6 | In Stage 5, is unloaded money `MAL`'s share of wallet, or should `MAL` have its own attractiveness parameter? | **Closed 2026-12-24:** unloaded money is `MAL`'s share (owner). A parameter can be added when provider attractiveness is modeled. |
| 7 | With one balance per pop segment, declines for insufficient balance appear only when the whole segment balance is nearly drained. Should balances be spread within a segment? | Owner 2026-12-24: not in Stage 3; one balance per segment stays. Open. Direction if wanted: a dispersion parameter on the pop's instrument link, so that the approved share falls smoothly as the average balance per customer falls toward the average ticket. |
| 8 | How does an issuer choose whom and when to offboard? | **Deferred by the owner 2026-12-24.** Stage 5 adds dormant by attrition. Denied onboarding is not offboarding (owner, 2026-12-26). |

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of the architect-derived decisions | Project owner | Closed 2026-12-23: accepted, with the schema gate replaced by decision 8 |
| 2 | Stage 1 implementation against `77-channel-routing-stage1-handoff.md` | Claude | Closed 2026-12-25: delivered in `0015cad` |
| 3 | Stage 2 spec (message patterns, authorization hold) | Architect | Closed 2026-12-23: specified; handoff `78-message-patterns-stage2-handoff.md` |
| 4 | Stage 3 spec (funding intents, own funds, instrument balances, lifecycle intents) | Architect | Closed 2026-12-23: specified; handoff `79-funding-and-balances-stage3-handoff.md` |
| 5 | Stage 4 and Stage 5 specs (`MAL`; share of wallet) | Architect | Closed 2026-12-23: specified; handoffs `80-market-at-large-stage4-handoff.md`, `81-share-of-wallet-stage5-handoff.md` |
| 6 | Interchange and merchant discount in `21-fee-economics.md` | Architect | Open |
| 7 | Rewrite the pre-ADR narrative in `31`, `33` and `40` so those chapters describe the Stage 1 path | Architect | Closed 2026-12-25 |
| 8 | Owner review of decisions 16–31 | Project owner | Closed 2026-12-24: all reviewed; 16 and 27 changed |
| 9 | Implementation of Stages 2–5 against handoffs `78`–`81`, in order | Claude | Closed 2026-12-26: Stage 5 and remediation `86` delivered in `83cb572` |
| 10 | Specify issuer offboarding with dormancy and profitability rules | Architect | Open; not scheduled. Outside the ADR-0005 close. |
| 12 | Owner review of Stage 5 decisions 34–36 | Project owner | Closed 2026-12-26: 34 and 35 accepted; 36 corrected |
| 11 | Actual funding rails in place of the single stand-in sink; promote from the ideation note when scheduled | Architect | Open; future release. Outside the ADR-0005 close. |
| 13 | Owner ruling on the funding-rail exception (decisions 23 and 28) and on the order against Stage 5 and ADR-0006 | Project owner | Closed 2026-12-26: Pop settles with the rail, rail settles with the issuer; factored into Stage 5 |
| 14 | Owner review of Stage 5 decisions 41–43 | Project owner | Closed 2026-12-26: accepted |
| 15 | Owner review of Stage 5 decision 44 | Project owner | Closed 2026-12-26: accepted |
| 16 | Stage 5 remediation against handoff `86` | Claude | Closed 2026-12-26: delivered in `83cb572` |
| 17 | Flood remediation against handoff `88` | Claude | Closed 2026-12-27: delivered in `b1aeb51` |
| 18 | Load cadence and funds share against handoff `89` | Claude | Closed 2026-12-27: delivered in `52a9612`. Owner confirmed Alpha `200` and Beta `120`. ADR-0005 closed. |
