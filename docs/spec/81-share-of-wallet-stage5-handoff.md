# Share of Wallet Stage 5 Handoff

**Status:** Ready for implementation. Stage 4 (`80-market-at-large-stage4-handoff.md`) was delivered on 2026-12-26. Decisions 32–44 are owner-reviewed. Decision 44 was accepted on 2026-12-26: both legs of a `same_day` funding chain settle in the same tick, after `Spend`.
**Binding level:** Process-binding handoff; behavior is governed by chapters `11`, `20`, `30`, `31`, `32`, `33`, `40`, `41`, `50`, `52` and `60`.

## Problem

Stage 4 treats a unit of population as belonging to one provider, and a Pop's spend is one undifferentiated amount. Real consumers hold several instruments, buy different things, and pay with whichever instrument they have funded.

The owner's rules:

- Pops can onboard with many providers. Loaded funds decide which instrument pays (ADR-0005 decisions 7 and 31).
- Spending needs decide what people pay for. They do not depend on the instrument. If funds stand 30/70 across two instruments, each need is pro-rated 30/70 and keeps its category mix (owner, 2026-12-26).
- A need that no channel serves is absorbed by `MAL` (owner, 2026-12-26).
- The 2026-12-25 ideation note is in scope for Stage 5: spending needs, merchant coding, and the Active and Dormant stocks. Offboarded is not introduced. Denied onboarding returns to the mass that has not applied (owner, 2026-12-26).
- The Pop is a settlement party, like any other agent. A `Load` is the Pop settling with the funding rail, then the rail settling with the issuer. A `Withdraw` is addressed to the issuer, who pays the rail and settles with it (owner, 2026-12-26).
- Settlement follows the rail's own dates. If the cash has not arrived when `Spend` runs, the balance is unchanged (owner, 2026-12-26).

Stage 5 removes exclusive onboarding, replaces the single spend amount with spending needs, has the merchant code each spend, and replaces the Pop-to-issuer asset transfer with settlement.

## Scope

- Removal of exclusive onboarding and of `MAL` mass.
- Removal of the Stage 4 load limit and `MAL` limit.
- `spending_needs[]` on the Pop; retirement of `daily_transact_count`.
- Funds split applied inside each need.
- Channel `served_needs[]` and `coding_table`; `mcc` and `threeds_rate` on the intent from the channel onward.
- Unmatched needs absorbed by `MAL`.
- Per link: `active_count`, `dormant_count`, and `daily_attrition`.
- Denied `Onboard` mass returns to those who have not onboarded on that link and may apply again.
- Pop own funds as a container. `ctx.pop.own_funds` retired. `ctx.pop` as a settlement role.
- `Load` settlement: Pop to rail, then rail to issuer. Issuer credits the customer-funds row when the rail's payment is `paid`.
- `Withdraw`: Pop to issuer; issuer fee and settlement to the rail; rail settlement to the Pop.
- `MAL` absorption as a settlement demand from the Pop to `MAL`.
- Snapshot and event fields; View A additions.
- A second resolved issuer in the default world, and a need that `MAL` absorbs.
- Migration of shipped configs, fixtures and tests.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 7 and 31–44)
- `31-agents.md` §Stage 5 contracts — share of wallet
- `32-variables-stocks-flows.md` §Onboarding and share of wallet
- `33-transaction-pipeline.md` §Stage 5 — share of wallet
- `11-scenarios.md` §World shape by stage of ADR-0005
- `40-yaml-config.md` §Later stages of ADR-0005: config surface, Stage 5
- `50-validation-rules.md` §Later stages of ADR-0005: validation, Stage 5
- `52-realtime-ui-protocol.md` §Later stages of ADR-0005, Stage 5
- `41-balance-knobs.md` §Consumer funds and message-pattern knobs
- `60-screen-specs.md` §View A additions by stage of ADR-0005

## Must be retired

- Exclusive onboarding: the limit of onboard requests by `MAL` mass, and `E_ONBOARDED_TOTAL_INVALID`.
- `MAL` mass and the snapshot field `mal_count`.
- The per-capita load limit and `MAL` limit of Stage 4.
- Spend demand computed per instrument link from `onboarded_count`.
- One undifferentiated spend amount and count from `daily_transact_count` and `daily_transact_amount` alone.
- `ctx.pop.own_funds`, and every asset-transfer rule that names it.
- The rule that an accepted `Load` credits the instrument balance in the same `Transact()`.
- `MAL` absorption that reduces own funds with no settlement demand.
- Any test that asserts one of the above.

Do not keep exclusive onboarding, or the Pop-to-issuer asset transfer, behind a switch.

## Must not change

- `MAL` stays off every spend route. Settlement with `MAL` is a sink receipt, not a route.
- Message patterns, holds and clearing.
- Onboarding denial. Rejected mass stays eligible to apply again.
- Tick lifecycle, agent method order, determinism contract. Stage 5 adds no pseudo-random draw. `threeds_rate` is a carried field, not a draw.
- Settlement dates. The post-step pass still runs after `Spend`. Decision 44 lets that pass repeat so a `same_day` chain finishes in the same tick. It does not pay a `Load` before `Spend`.
- Fee amounts other than the rail's existing load fee and the withdraw fee this stage adds. MCC and 3DS are carried and are not yet fee drivers.
- Pop funding behavior stays on the Pop. The Pop profile holds the own-funds container and the payment source only.

## Acceptance criteria

### Onboarding and stocks

1. A config in which each link's `onboarded_count` is at most `pop_count`, and their sum exceeds `pop_count`, loads. `E_ONBOARDED_TOTAL_INVALID` is no longer returned by anything.
2. Onboard requests are limited per link only. A Pop can be fully onboarded to two instruments at once.
3. The tick's loads together are limited by own funds not already reserved by unpaid demands of which the Pop is debtor.
4. With `daily_attrition` fixed, active mass falls and dormant mass rises by the same amount each tick. `onboarded_count` does not change. Dormant mass emits no `Load`, `Spend` or `Withdraw` on that link.
5. Rejected `Onboard` mass does not become offboarded. It remains outside `onboarded_count` and a later tick may request it again. No `offboarded_count` is stored or emitted.

### Needs and allocation

6. Need shares that do not sum to `1` fail with `E_SPENDING_NEEDS_INVALID`.
7. For each need, requested amount is `pop_count × daily_active × daily_transact_amount × share`, and requested count is that amount divided by `avg_ticket`.
8. With available balances in the ratio 30/70 on two instruments, and own funds zero, each need is split 30/70. The category, presence and geography of the need are the same on both instruments.
9. `MAL` receives each matched need times `F / W`. `F` is own funds minus unpaid demands of which the Pop is debtor.
10. A need that matches no channel is absorbed by `MAL` in full and produces no `transaction_intent_event`.
11. An instrument with available balance zero, or with `active_count` zero, receives no `Spend`.
12. With `W` of zero, no `Spend` is emitted and `MAL` absorbs nothing.
13. Raising one instrument's `load_target_amount`, all else equal, raises that instrument's balance in the following ticks and lowers `MAL`'s share of wallet. Each instrument's share stays `B_i / W`. The other instrument's share is not required to fall.
14. `Return` follows accepted `Spend` of the same need, as before.

### Coding

15. A `Spend` whose category is in the channel's coding table carries that entry's `mcc` and `threeds_rate` on every hop from the channel to the issuer. A category absent from the table carries the `default` entry.
16. The Pop's root outcome does not depend on MCC or 3DS. No fee amount changes because of them.

### Settlement

17. An accepted `Load` accrues `sd_load_pop_to_rail` (creditor rail, debtor Pop). `sd_load_rail_to_issuer` accrues only when the first demand is `paid`. The instrument balance rises only when the second demand is `paid`, by an asset transfer inside the issuer from its settlement container to that Pop's customer-funds row.
18. A `Load` whose rail payment is still unpaid when `Spend` runs does not increase the balance that `Spend` reads. No rule pays that demand before the normal settlement pass.
19. With the stand-in rail on `same_day` dates, both `Load` demands are paid in the post-step pass of tick `T`. The pass repeats until no due payable demand remains. The load is spendable from tick `T+1`.
20. `Withdraw` is addressed to the issuer. The issuer accrues the rail fee and `sd_withdraw_issuer_to_rail`. `sd_withdraw_rail_to_pop` accrues when the issuer-to-rail demand is `paid`. Both demands are paid in the same post-step pass. The customer-funds row falls when the issuer pays the rail. Own funds rise when the rail pays the Pop.
21. `MAL` absorption accrues `sd_mal_absorb` (creditor `MAL`, debtor Pop). Own funds fall when that demand is paid. `MAL` emits no spend-route event.
22. No shipped profile names `ctx.pop.own_funds`. A config that names it fails with `E_POP_FUNDS_REF_INVALID`.
23. Income and the opening own-funds amount credit the Pop's own-funds container. They are not settlement demands.

### Conservation, determinism and observability

24. In every committed tick, the change in all container balances, including Pop own-funds containers and the `MAL` container, equals that tick's income.
25. Same seed, same config, same command stream gives an identical trajectory, including with two Pops, two instruments and several needs.
26. Snapshots and events carry the Stage 5 fields in `52`. `mal_count` is absent. Wallet shares sum to `1` when `wallet_funds_total` is above zero.
27. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

28. `configs/prototype_v3_runtime_example.yaml` is changed in place: a second resolved issuer, spending needs on the Pop, `served_needs` and `coding_table` on each channel, at least one need that no channel serves, and the Stage 5 settlement demands.
29. `tests/fixtures/v3_pipeline_full.yaml` is changed in place.
30. In the default world, both instruments and `MAL` receive spend in the same tick. Each need keeps its mix, and the instrument split follows funds.
31. Each hard-error code in `50` §Stage 5 is returned, exactly as written, by a config that violates only that rule. `W_NEED_UNSERVED` and the Stage 5 form of `W_BALANCE_NOT_FUNDED` are returned without blocking the run.
32. No shipped file, test or engine path depends on retired behavior. The full test suite passes, and tests cover criteria 1–27.
33. The TUI shows the Stage 5 additions of `60` §View A additions.
34. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture.
35. `CLAUDE.md` is updated: `E_ONBOARDED_TOTAL_INVALID` and `ctx.pop.own_funds` removed, the new codes added, module layout as changed.
36. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Pricing fees from MCC or 3DS. Interchange and scheme-fee schedules stay in `21-fee-economics.md`.
- A simulated 3DS challenge, tokenization, or acquirer miscoding.
- Resurrection of dormant customers, and sub-status of dormant mass.
- Offboarding, including issuer shedding of customers already on the books (ADR-0005 open question 8). Denied onboarding is not offboarding.
- An attractiveness parameter for `MAL`.
- A second scheme or a second processor.
- Player control of the second issuer.
- Actual funding rails, and a rail whose dates are later than `same_day`. The stand-in rail stays. Its dates are the normal settlement dates, not a special same-tick credit.
- An issuer policy that credits a balance before the rail has paid.
- New scenario ids, and renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement ADR-0005 Stage 5 against this handoff. Read `CLAUDE.md` and the chapters listed under Read first before changing code. Stage 4 is delivered. Decisions 32–44 are accepted.

Deliver every acceptance criterion in this handoff. Migrate the shipped configs, fixtures and tests in place. Retire exclusive onboarding, `ctx.pop.own_funds`, and same-`Transact()` load crediting. Do not keep them behind a switch.

A `Load` is addressed to the instrument's funding rail. The Pop pays the rail, then the rail pays the issuer, both in the post-step pass of the same tick. `Spend` has already run, so that load is spendable from the next tick. A `Withdraw` is addressed to the issuer. The issuer pays the rail, then the rail pays the Pop, in that same pass. `MAL` absorption is a settlement demand. Do not credit a customer balance before the rail has paid.

Commit the work to `main` and push `origin/main`. Do not start ADR-0006. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
