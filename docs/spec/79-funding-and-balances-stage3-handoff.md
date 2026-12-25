# Funding and Balances Stage 3 Handoff

**Status:** Ready for implementation once Stage 2 (`78-message-patterns-stage2-handoff.md`) is delivered. Rests on **ADR-0005** decisions 22–28, derived by the architect. The owner reviewed 24 and 27 on 2026-12-24 and this note reflects that review; 22, 23, 25, 26 and 28 await review, and if the owner amends them this note is updated before work starts.
**Binding level:** Process-binding handoff; behavior is governed by chapters `20`, `30`, `31`, `32`, `33`, `40`, `41`, `50`, `51`, `52` and `60`.

## Problem

After Stage 2 the issuer's customer funds are a seeded 100,000,000.00 that nothing replenishes, and spending is limited by nothing. Pops have no money of their own. Onboarding never enters the pipeline, so nothing can be charged on it, and an issuer cannot shed customers.

Stage 3 gives the Pop its own funds and an income, lets it load and withdraw, and makes the instrument balance held at the issuer the limit on spending. It also turns `Onboard` into a pipeline intent and adds `Offboard`, the issuer's decision to shed customers.

The owner's rule (ADR-0005 decision 4): the Pop's own funds and the instrument balance are **different stocks**. The issuer holds the balance, per Pop, and is the authority for it. The Pop only observes it.

The owner's rule on leaving (2026-12-24): customers leave quietly, by moving their spend and withdrawing their funds. They do not offboard. `Offboard` is an issuer policy decision.

**Stage 3 replaces Stage 1 and Stage 2 rules in place** (ADR-0005 decision 8; `CLAUDE.md` "No backward compatibility").

## Scope

- Pop own funds with exogenous income.
- Pop-emitted roots `Load`, `Withdraw` and `Onboard`, and the issuer-emitted root `Offboard`, through the pipeline.
- Context-scoped value containers (one balance per Pop) and the instrument's `balance_container_ref`.
- `ctx.pop.own_funds` as an asset-transfer endpoint.
- Available balance (balance − holds) as a factor of the issuer's approval ratio.
- The rule that an approval needs the instrument on its route.
- A funding-rail sink in the default world.
- Removal of the seeded customer-funds balance.
- Validation, event and snapshot fields, View A additions.
- Migration of shipped configs, fixtures and tests.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 4 and 22–28)
- `32-variables-stocks-flows.md` §Consumer funds: two stocks, not one
- `33-transaction-pipeline.md` §Stage 3 — issuer-directed intents and balances
- `31-agents.md` §Stage 3 contracts
- `40-yaml-config.md` §Later stages of ADR-0005: config surface, Stage 3
- `50-validation-rules.md` §Later stages of ADR-0005: validation, Stage 3
- `52-realtime-ui-protocol.md` §Later stages of ADR-0005, Stage 3
- `30-architecture.md` §Tick order for channel-directed spend
- `20-payment-rails.md` §Money flow and §Funding rail
- `41-balance-knobs.md` §Consumer funds and message-pattern knobs
- `60-screen-specs.md` §View A additions by stage of ADR-0005

## Must be retired

- Onboarding adjudicated outside the pipeline.
- The opening balance of the issuer's customer-funds container, in every shipped config and fixture.
- Spend that no balance limits.
- Acceptance of a `Spend` whose synchronous route does not reach the instrument (Stage 1 handoff, criterion 4). Such a spend is rejected.
- `ActionOutcome.intent_kind` values other than the five Pop-emitted root ids.
- Any test that asserts one of the above. Rewrite it, or delete it when the behavior it covered no longer exists.

Do not add a schema value, a config flag, a fallback branch or a shim that keeps any of this reachable. In particular, a Pop without `own_funds` is a config error, not a Pop with unlimited money.

## Must not change

- Stage 2 message patterns, holds, clearing submission and counters.
- Spend demand computation and channel split in the Pop. The Pop does not reduce its demand to fit the balance.
- The rule that non-sink containers never go negative, and all-or-nothing transfers.
- Settlement payments and autopay. They keep using ordinary containers.
- Fee, settlement-demand, invoice and posting semantics.
- Tick lifecycle, agent method order, command and pause semantics. No third agent method is added.
- Determinism contract. Stage 3 adds no pseudo-random draw, and the balance never changes how many draws are made.
- ADR-0003: only the Pop originates `Load`, `Withdraw` and `Onboard`; only the issuer's vendor agent originates `Offboard`. Behavior parameters live on the Pop or on the product that owns the behavior, never in profiles.

## Notes on the current engine

Observations from reading `engine/` before Stage 1 was implemented. Earlier stages will have changed some of them. They are orientation, not requirements.

- `ContainerBalanceStore` is keyed by `(product_id, container_ref)`. It has no Pop dimension.
- `try_debit` is all-or-nothing and returns `INSUFFICIENT_FUNDS`, `INSUFFICIENT_FUNDS_PROJECTED` or `CONTAINER_NOT_REGISTERED`.
- `PipelineExecutor._maybe_transfer` supports transfers between two containers of one product only. Cross-product movement exists only in the settlement-payment path.
- Opening balances are read from `pipeline_role_bindings.value_container_balances`.
- `VendorAgent.Onboard()` does nothing today. It runs before any Pop's `Onboard()`.
- `GenericPop.Onboard()` calls the vendor handler directly. Onboarding outcomes are not routed, and the executor runs after `model.step()`.
- Onboarding attempts are `pop_count × daily_onboard`, capped by `pop_count − onboarded_count` per link.
- `PopConfig.daily_transact_amount` already accepts a scalar or a money object `{amount, currency}`.
- `ActionOutcome.action_type` is `Onboard` or `Transact`; `intent_kind` defaults to `purchase`.
- Postings are events only. There is no ledger balance store.

## Acceptance criteria

### Config and validation

1. The default config, extended as in `40` §Stage 3 (own funds, link parameters, `balance_container_ref`, context-scoped customer-funds container, funding rail, no customer-funds seed), loads with no hard error and none of the warnings of `50` §Stage 3.
2. Each hard-error code in `50` §Stage 3 is returned, exactly as written, by a config that violates only that rule.
3. Each warning code in that set is returned without blocking the run.

### Own funds and load

4. A Pop starts with `own_funds = pop_count × opening_amount`. Every tick adds `pop_count × daily_income` before any `Load` of that tick.
5. A `Load` is requested for `max(0, onboarded_count × load_target_amount − available balance) × daily_load`. No `Load` is emitted when that is zero.
6. An accepted `Load` moves exactly its amount from the Pop's own funds to that Pop's balance in the issuer's balance container. It produces the `Load` root event at the instrument, the funding leg event, and the transfer event.
7. With two instruments whose load requests together exceed own funds, both are scaled by the same factor and own funds end at zero, not below.
8. With the funding rail closed, the `Load` is rejected with `SYNC_SUBDEP_FAILED:` and the rail's reason. No money moves.
9. A `Load` to an instrument without a balance container is rejected with `NO_BALANCE_CONTAINER`.

### Spend against balance

10. With available balance at or above the requested amount, spend quantities equal Stage 2.
11. With issuer friction fixed at `f` and available balance equal to half the requested amount, the authorized quantity is requested × `(1 − f)` × `0.5`, on every product of the route and for the Pop.
12. With available balance of zero, the spend is rejected with `INSUFFICIENT_BALANCE`. The friction draw is still made.
13. An authorization of amount `X` lowers the available balance by `X` until its clearing. A `Withdraw` in between cannot take that money.
14. The clearing moves the cleared amount from the Pop's balance to the issuer's settlement container. A `single_message` spend does so in its own tick.
15. A `Return` credits the Pop's balance.
16. Two Pops on one instrument have separate balances. One Pop's spend, hold or withdrawal never draws on the other's.
17. A `Spend` whose synchronous route does not reach the instrument is rejected with `INSTRUMENT_NOT_ON_ROUTE`. In a config with no `pipeline` section, Pops onboard and never spend.

### Withdraw

18. A `Withdraw` is requested for `available balance × daily_withdraw`. An accepted `Withdraw` moves its amount from the Pop's balance to its own funds. A Pop with `daily_load` of zero and `daily_withdraw` above zero empties its balance and stops spending through the instrument, while its `onboarded_count` stays unchanged.

### Lifecycle intents

19. `Onboard` is a root intent: a root event at the instrument and one event per forwarded leg. Its count is population and its amount is zero. Onboarding friction draws are made in the same order as in Stage 2.
20. With the processor's transacting closed and an `Onboard` leg to the processor, onboarding fails with `SYNC_SUBDEP_FAILED:` and the processor's reason.
21. A `count_cost` fee at the processor, triggered by the card-issue leg, bills the issuer once per onboarded unit.
22. An instrument with `daily_offboard` of `d` emits, in its vendor's `Onboard()` and before any Pop onboards, one `Offboard` root per Pop with onboarded stock, for `onboarded_count × d`. The accepted count lowers that Pop's `onboarded_count` and the product's onboarded counter. No Pop ever emits `Offboard`, and no `action_outcome` is produced for it.
23. An accepted `Offboard` moves `available balance × offboard count / onboarded_count` from that Pop's balance to its own funds.
24. `CloseOnboarding` on the instrument stops `Onboard` and does not stop `Offboard`. A vendor that is not operational offboards nobody. With `daily_offboard` of zero, no `Offboard` is ever emitted.

### Conservation

25. In every committed tick, the change in (all Pops' own funds + all container balances) equals that tick's income. Money in a transfer that has left one container and not yet reached the other, if the engine has such a state, is counted.
26. The issuer's customer-funds container has no opening balance. In the default world from a cold start, nothing can be spent before something has been loaded.

### Determinism and observability

27. Same seed, same config, same command stream gives an identical trajectory, including with two Pops and two instruments that compete for one Pop's own funds.
28. `action_outcome.intent_kind` is one of the five Pop-emitted root ids; `action_type` stays `Onboard` or `Transact`.
29. Events and snapshots carry the fields in `52` §Stage 3.
30. Counts are integers and amounts are at `amount_scale_dp` on every new field. Own funds and balances keep float precision internally.

### Delivery

31. `configs/prototype_v3_runtime_example.yaml` is changed in place to match criterion 1 and adds the funding-rail vendor of `11` §World shape by stage.
32. `tests/fixtures/v3_pipeline_full.yaml` is changed in place.
33. No shipped file, test or engine path depends on retired behavior (see "Must be retired"). The full test suite passes.
34. The TUI renders the migrated world without errors and shows the Stage 3 additions of `60` §View A additions. The Accounts view lists one row per Pop for a context-scoped container.
35. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture. `{ctx.pop}` and `ctx.pop.own_funds` are not reported as unresolved references.
36. Tests cover criteria 1–30.
37. `CLAUDE.md` is updated: the new and extended codes in the error table, the emission boundaries in the numeric typing contract, the module layout, and the "intentionally deferred" list.
38. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- `MAL` (Stage 4, handoff `80`) and share of wallet (Stage 5, handoff `81`). In Stage 3 nothing outside resolved instruments absorbs own funds.
- Value-dated funding, money resting on the funding rail, settlement of the rail.
- Interest, overdraft, balance limits, dormancy rules.
- Closure of an instrument by the customer. Customers leave quietly.
- Selection of which customers the issuer offboards, and a run-time command that changes `daily_offboard` (ADR-0005 open question 8).
- A spread of balances within a Pop segment. Declines for insufficient balance appear only when the segment's whole available balance is short (ADR-0005 open question 7).
- Fair apportioning of a short balance across several channels in one tick.
- ATM cash-out as a route for `Withdraw`.
- Ledger postings for `Load` and `Withdraw`. A profile may author them; none is required.
- Income that varies over time or by event.
- Interchange, merchant discount, and settlement between Rest-of-World sinks.
- Renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
