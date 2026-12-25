# Market At Large Stage 4 Handoff

**Status:** Ready for implementation once Stage 3 (`79-funding-and-balances-stage3-handoff.md`) is delivered. Rests on **ADR-0005** decisions 29–30, which the architect derived and the owner has not yet reviewed; if the owner amends them, this note is updated before work starts.
**Binding level:** Process-binding handoff; behavior is governed by chapters `11`, `20`, `30`, `31`, `32`, `33`, `40`, `50`, `51`, `52` and `60`.

## Problem

After Stage 3 a Pop's money can only go to the resolved issuer. Population that has not onboarded does nothing, and its share of the Pop's own funds waits to be loaded later. A resolved provider therefore faces no competition for pops or for their money.

`MAL` — Market At Large — is that competition. It stands in for everything on the transacting side that the scenario does not simulate. Population that is not on a resolved instrument is on `MAL`, and `MAL` absorbs its spend straight out of the Pop's own funds, with no route behind it.

The owner's rule (ADR-0005 decision 6): `MAL` is a **terminal** sink. It is different in kind from the merchant, acquirer, scheme, processor and funding-rail sinks, which sit on a route. It is not a channel and plugs into nothing.

Stage 4 uses exclusive onboarding: a unit of population is on `MAL` or on exactly one resolved instrument. Stage 5 (handoff `81`) replaces that with share of wallet.

## Scope

- A built-in `MarketAtLarge` agent, one per world, with optional `world.mal` naming.
- `MAL` mass as a derived quantity of each Pop.
- Exclusive onboarding: onboard requests limited by `MAL` mass; population offboarded by an issuer returns to `MAL`.
- Per-capita split of own funds into a load limit and a `MAL` limit.
- The `MAL` pass at the end of each Pop's `Transact()`.
- Validation, event and snapshot fields, View A additions.
- Tests; the default config needs no change.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 6, 7, 29, 30)
- `11-scenarios.md` §`MAL` — Market At Large, the terminal sink
- `31-agents.md` §Stage 4 contracts — `MAL`
- `32-variables-stocks-flows.md` §Consumer funds: two stocks, not one
- `33-transaction-pipeline.md` §Stage 4 — `MAL`
- `40-yaml-config.md` §Later stages of ADR-0005: config surface, Stage 4
- `50-validation-rules.md` §Later stages of ADR-0005: validation, Stage 4
- `52-realtime-ui-protocol.md` §Later stages of ADR-0005, Stage 4
- `30-architecture.md` §Tick order for channel-directed spend
- `60-screen-specs.md` §View A additions by stage of ADR-0005

## Must be retired

- Onboard requests limited only per link. They are limited by `MAL` mass as well.
- Loads limited by the whole of own funds. They are limited by the resolved share.
- A world in which the sum of a Pop's `onboarded_count` can exceed `pop_count`.
- Any test that asserts one of the above.

Do not add a config switch that turns `MAL` off. `MAL` exists in every world.

## Must not change

- The pipeline. `MAL` appears in no profile, route, role binding or intent context, and absorbed spend emits no pipeline event.
- Spend through resolved instruments: demand per instrument link, channel split, message patterns, balance check.
- `Load`, `Withdraw`, `Offboard` and `Onboard` mechanics of Stage 3, other than the two limits named above.
- The vendor roster, control commands and gates. `MAL` is not a vendor and has no gates.
- Tick lifecycle and agent method order.
- Determinism contract. `MAL` makes no pseudo-random draw.
- The Mesa rule in `CLAUDE.md`: `MAL` is a `mesa.Agent`, iterated by the model in a fixed position.

## Notes on the current engine

Observations from reading `engine/` before Stage 1 was implemented. Earlier stages will have changed some of them. They are orientation, not requirements.

- `PaymentsMogulModel.step()` iterates vendors, then Pops, for `Onboard()`, and again for `Transact()`, each in stable sorted id order.
- Vendor and Pop agents are found by `vendor_id` and `pop_id`. There is no third agent kind today.
- Control commands address `(vendor_id, product_id)`.
- `SimulationEngine._build_summary` and the snapshot builders are the emission boundaries for rounding.

## Acceptance criteria

### Config and validation

1. A config without `world.mal` runs with `mal_id = "MAL"` and `mal_label = "Market At Large"`. A config with `world.mal` uses the authored values.
2. Each hard-error code in `50` §Stage 4 is returned, exactly as written, by a config that violates only that rule.
3. A link that names `mal_id` as its vendor fails with the existing target-missing code. A control command addressed to `mal_id` is rejected like one for an unknown vendor.

### Population

4. For every Pop and every committed tick, `mal_count = pop_count − Σ onboarded_count`, and `Σ onboarded_count <= pop_count`.
5. Onboard requests of one `Onboard()` call never exceed the `MAL` mass at the start of that call. With two instruments whose requests together exceed it, both are scaled by the same factor.
6. Population that an issuer offboards appears in `mal_count` in the same tick, and is part of the `MAL` mass that limits that tick's onboard requests. A Pop that only stops loading stays on its instrument.

### Funds

7. After income, with resolved share `r = Σ onboarded_count / pop_count`: the tick's loads together do not exceed `own_funds × r`, and `MAL` absorbs at most `own_funds × (1 − r)`.
8. `MAL` absorbs `min(MAL mass × daily_active × daily_transact_amount, MAL limit)`. The count is `MAL mass × daily_active × daily_transact_count`, scaled by the same factor when the limit binds.
9. The absorbed amount leaves the Pop's own funds and is added to `MAL`'s cumulative counters, in total and for that Pop.
10. With onboarding closed and no population onboarded, nothing is loaded, no `Spend` is emitted, and `MAL` absorbs from the first tick.
11. With the whole Pop onboarded, `MAL` absorbs nothing.

### Isolation

12. Absorbed spend produces exactly one `action_outcome` (`action_type = Transact`, `intent_kind = Absorb`, `vendor_id = mal_id`, no product, reason `OK_MAL_ABSORBED`) and no `transaction_intent_event`, fee, settlement demand, posting or transfer event. No `Return` follows it.
13. `MAL` absorption makes no pseudo-random draw: the friction draws of a world are the same with and without absorbed spend.
14. `MAL` has no gate and appears in no command target list.

### Conservation, determinism and observability

15. In every committed tick, the change in (all Pops' own funds + all container balances) equals that tick's income minus the amount absorbed by `MAL`. Money in a transfer that has left one container and not yet reached the other, if the engine has such a state, is counted.
16. Same seed, same config, same command stream gives an identical trajectory, including with two Pops and two instruments.
17. Events and snapshots carry the fields in `52` §Stage 4. Absorbed totals are reported apart from the transact totals of resolved products.
18. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

19. The default config and the fixture load and run unchanged. Shipped configs whose onboarded sum exceeds `pop_count` are corrected.
20. The default world, from a cold start, shows `MAL` absorbing spend in the first tick and its population share falling as the issuer onboards.
21. The full test suite passes, and tests cover criteria 1–18.
22. The TUI shows the `MAL` row of `60` §View A additions, apart from the vendor roster.
23. World Builder `validate`, `normalize` and `analyze` succeed on the default config and fixture.
24. `CLAUDE.md` is updated: the new codes in the error table, `MAL` in the module layout and in the agent execution rules.
25. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Share of wallet and multi-provider onboarding (Stage 5, handoff `81`).
- Any attractiveness, pricing or marketing model for `MAL`.
- `MAL` as a counterparty in fees, settlement or ledgers.
- Refunds of absorbed spend.
- More than one `MAL`, or `MAL` per region or market.
- Renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
