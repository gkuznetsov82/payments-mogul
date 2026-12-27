# Share of Wallet Stage 5 Handoff

**Status:** Stage 4 (`80-market-at-large-stage4-handoff.md`) was delivered on 2026-12-26. Not ready for implementation: the funding-rail exception in ADR-0005 decisions 23 and 28 is under owner review, and Stage 5 reads own funds and instrument balances. Decisions 32, 33 and 36 were stated by the owner on 2026-12-26. Decisions 34 and 35 were accepted the same day.
**Binding level:** Process-binding handoff; behavior is governed by chapters `11`, `20`, `30`, `31`, `32`, `33`, `40`, `41`, `50`, `52` and `60`.

## Problem

Stage 4 treats a unit of population as belonging to one provider, and a Pop's spend is one undifferentiated amount. Real consumers hold several instruments, buy different things, and pay with whichever instrument they have funded.

The owner's rules:

- Pops can onboard with many providers. Loaded funds decide which instrument pays (ADR-0005 decisions 7 and 31).
- Spending needs decide what people pay for. They do not depend on the instrument. If funds stand 30/70 across two instruments, each need is pro-rated 30/70 and keeps its category mix (owner, 2026-12-26).
- A need that no channel serves is absorbed by `MAL` (owner, 2026-12-26).
- The 2026-12-25 ideation note is in scope for Stage 5: spending needs, merchant coding, and the Active and Dormant stocks. Offboarded is not introduced. Denied onboarding returns to the mass that has not applied (owner, 2026-12-26).

Stage 5 removes exclusive onboarding, replaces the single spend amount with spending needs, and has the merchant code each spend.

## Scope

- Removal of exclusive onboarding and of `MAL` mass.
- Removal of the Stage 4 load limit and `MAL` limit.
- `spending_needs[]` on the Pop; retirement of `daily_transact_count`.
- Funds split applied inside each need.
- Channel `served_needs[]` and `coding_table`; `mcc` and `threeds_rate` on the intent from the channel onward.
- Unmatched needs absorbed by `MAL`.
- Per link: `active_count`, `dormant_count`, and `daily_attrition`.
- Denied `Onboard` mass returns to those who have not onboarded on that link and may apply again.
- Snapshot and event fields; View A additions.
- A second resolved issuer in the default world, and a need that `MAL` absorbs.
- Migration of shipped configs, fixtures and tests.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 7 and 31–36)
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
- Any test that asserts one of the above.

Do not keep exclusive onboarding behind a switch.

## Must not change

- `MAL` as an agent outside the pipeline.
- Message patterns, holds and clearing.
- `Load` and `Withdraw` mechanics of Stage 3, other than that dormant mass does not use them. Loads stay limited by own funds.
- Onboarding denial. Rejected mass stays eligible to apply again.
- Tick lifecycle, agent method order, determinism contract. Stage 5 adds no pseudo-random draw. `threeds_rate` is a carried field, not a draw.
- Fee amounts. MCC and 3DS are carried and are not yet fee drivers.

## Acceptance criteria

### Onboarding and stocks

1. A config in which each link's `onboarded_count` is at most `pop_count`, and their sum exceeds `pop_count`, loads. `E_ONBOARDED_TOTAL_INVALID` is no longer returned by anything.
2. Onboard requests are limited per link only. A Pop can be fully onboarded to two instruments at once.
3. The tick's loads together are limited by own funds, not by a resolved share.
4. With `daily_attrition` fixed, active mass falls and dormant mass rises by the same amount each tick. `onboarded_count` does not change. Dormant mass emits no `Load`, `Spend` or `Withdraw` on that link.
5. Rejected `Onboard` mass does not become offboarded. It remains outside `onboarded_count` and a later tick may request it again. No `offboarded_count` is stored or emitted.

### Needs and allocation

6. Need shares that do not sum to `1` fail with `E_SPENDING_NEEDS_INVALID`.
7. For each need, requested amount is `pop_count × daily_active × daily_transact_amount × share`, and requested count is that amount divided by `avg_ticket`.
8. With available balances in the ratio 30/70 on two instruments, and own funds zero, each need is split 30/70. The category, presence and geography of the need are the same on both instruments.
9. `MAL` receives each matched need times `F / W`.
10. A need that matches no channel is absorbed by `MAL` in full and produces no `transaction_intent_event`.
11. An instrument with available balance zero, or with `active_count` zero, receives no `Spend`.
12. With `W` of zero, no `Spend` is emitted and `MAL` absorbs nothing.
13. Raising one instrument's `load_target_amount`, all else equal, raises its share of the Pop's spend in the following ticks and lowers the shares of the other instrument and of `MAL`.
14. `Return` follows accepted `Spend` of the same need, as before.

### Coding

15. A `Spend` whose category is in the channel's coding table carries that entry's `mcc` and `threeds_rate` on every hop from the channel to the issuer. A category absent from the table carries the `default` entry.
16. The Pop's root outcome does not depend on MCC or 3DS. No fee amount changes because of them.

### Conservation, determinism and observability

17. In every committed tick, the change in (all Pops' own funds + all container balances) equals that tick's income minus the amount absorbed by `MAL`.
18. Same seed, same config, same command stream gives an identical trajectory, including with two Pops, two instruments and several needs.
19. Snapshots and events carry the Stage 5 fields in `52`. `mal_count` is absent. Wallet shares sum to `1` when `wallet_funds_total` is above zero.
20. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

21. `configs/prototype_v3_runtime_example.yaml` is changed in place: a second resolved issuer, spending needs on the Pop, `served_needs` and `coding_table` on each channel, and at least one need that no channel serves.
22. `tests/fixtures/v3_pipeline_full.yaml` is changed in place.
23. In the default world, both instruments and `MAL` receive spend in the same tick. Each need keeps its mix, and the instrument split follows funds.
24. Each hard-error code in `50` §Stage 5 is returned, exactly as written, by a config that violates only that rule. `W_NEED_UNSERVED` is returned without blocking the run.
25. No shipped file, test or engine path depends on retired behavior. The full test suite passes, and tests cover criteria 1–20.
26. The TUI shows the Stage 5 additions of `60` §View A additions.
27. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture.
28. `CLAUDE.md` is updated: `E_ONBOARDED_TOTAL_INVALID` removed, the new codes added, module layout as changed.
29. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Pricing fees from MCC or 3DS. Interchange and scheme-fee schedules stay in `21-fee-economics.md`.
- A simulated 3DS challenge, tokenization, or acquirer miscoding.
- Resurrection of dormant customers, and sub-status of dormant mass.
- Offboarding, including issuer shedding of customers already on the books (ADR-0005 open question 8). Denied onboarding is not offboarding.
- An attractiveness parameter for `MAL`.
- A second scheme or a second processor.
- Player control of the second issuer.
- New scenario ids, and renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
