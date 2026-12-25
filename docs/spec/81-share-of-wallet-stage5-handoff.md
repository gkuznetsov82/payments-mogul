# Share of Wallet Stage 5 Handoff

**Status:** Ready for implementation once Stage 4 (`80-market-at-large-stage4-handoff.md`) is delivered. Rests on **ADR-0005** decision 31, which the owner confirmed on 2026-12-24.
**Binding level:** Process-binding handoff; behavior is governed by chapters `11`, `20`, `30`, `31`, `32`, `40`, `41`, `50`, `52` and `60`.

## Problem

Stage 4 treats a unit of population as belonging to one provider: `MAL` (Market At Large) or one resolved instrument. Real consumers hold several instruments at once and use each for part of their spending.

The owner's rule (ADR-0005 decision 7): pops can onboard with many providers, and it is `Load` that determines where spend follows. A pop spends through an instrument what it has loaded onto it. `MAL` takes its share of wallet on the same terms as every other provider.

Stage 5 removes exclusive onboarding and allocates each Pop's spend across its instruments and `MAL` in proportion to funds.

## Scope

- Removal of exclusive onboarding and of `MAL` mass.
- Removal of the Stage 4 load limit and `MAL` limit.
- One spend demand per Pop, allocated by funds across instruments and `MAL`.
- Snapshot fields for share of wallet; View A additions.
- A second resolved issuer in the default world.
- Migration of shipped configs, fixtures and tests.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 7 and 31)
- `31-agents.md` §Stage 5 contracts — share of wallet
- `32-variables-stocks-flows.md` §Onboarding and share of wallet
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
- Any test that asserts one of the above.

Do not keep exclusive onboarding behind a switch.

## Must not change

- `MAL` as an agent outside the pipeline; how absorbed spend is reported.
- The pipeline, message patterns, balance check, holds and clearing.
- `Load`, `Withdraw`, `Offboard` and `Onboard` mechanics of Stage 3. Loads are limited by own funds.
- Channel split by `spend_share`, and `Return` generation.
- Tick lifecycle, agent method order, determinism contract.

## Notes on the current engine

Orientation only. By the time this stage starts, Stages 1–4 will have rewritten most of the code involved.

- Before Stage 1, `GenericPop.Transact()` computes activity per link as `onboarded_count × daily_active`. Stage 5 moves that computation to the Pop level, on `pop_count`.
- The allocation must read available balances **after** the Load pass of the same call. The issuer is the authority for them.

## Acceptance criteria

### Onboarding

1. A config in which each link's `onboarded_count` is at most `pop_count`, and their sum exceeds `pop_count`, loads. `E_ONBOARDED_TOTAL_INVALID` is no longer returned by anything.
2. Onboard requests are limited per link only. A Pop can be fully onboarded to two instruments at once.
3. The tick's loads together are limited by own funds, not by a resolved share.

### Allocation

4. With available balances `B_1`, `B_2` and own funds `F` after the Load pass, `W = B_1 + B_2 + F`, and demand amount `D = pop_count × daily_active × daily_transact_amount` not above `W`:
   - the `Spend` amount requested through instrument `i`, summed over its channels at full `spend_share`, is `D × B_i / W`,
   - `MAL` absorbs `D × F / W`,
   - counts are allocated in the same proportions.
5. With `D` above `W`: each issuer approves no more than the available balance at its instrument, and `MAL` absorbs exactly `F`.
6. An instrument with no available balance receives no `Spend`, whatever its `onboarded_count`.
7. With `W` of zero, no `Spend` is emitted and `MAL` absorbs nothing.
8. Raising one instrument's `load_target_amount`, all else equal, raises its share of the Pop's spend in the following ticks and lowers the shares of the other instrument and of `MAL`.
9. Each instrument's allocation is split over channels by `spend_share` as before, and `Return` follows accepted `Spend` as before.
   - A Pop that stops loading one instrument and withdraws from it sends that spend to its other instrument and to `MAL` in the following ticks, with `onboarded_count` unchanged.

### Conservation, determinism and observability

10. In every committed tick, the change in (all Pops' own funds + all container balances) equals that tick's income minus the amount absorbed by `MAL`, counted as in Stage 4.
11. Same seed, same config, same command stream gives an identical trajectory, including with two Pops and two instruments.
12. Pop snapshot entries carry `wallet_funds_total`, `mal_wallet_share` and per-link `wallet_share` as in `52` §Stage 5, and no `mal_count`. The shares sum to `1` when `wallet_funds_total` is above zero.
13. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

14. `configs/prototype_v3_runtime_example.yaml` is changed in place: a second resolved issuer with its own prepaid instrument, appointing the same scheme, processor and funding rail; the Pop links both instruments.
15. `tests/fixtures/v3_pipeline_full.yaml` is changed in place.
16. In the default world, both instruments and `MAL` receive spend in the same tick, in proportion to funds.
17. No shipped file, test or engine path depends on retired behavior (see "Must be retired"). The full test suite passes, and tests cover criteria 1–13.
18. The TUI shows the Stage 5 additions of `60` §View A additions.
19. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture.
20. `CLAUDE.md` is updated: `E_ONBOARDED_TOTAL_INVALID` removed from the error table; module layout as changed.
21. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- A model of why a Pop prefers one provider: pricing, rewards, marketing, perceived cost. Share of wallet is driven only by the authored load parameters.
- An attractiveness parameter for `MAL`. Unloaded own funds are `MAL`'s share of wallet (ADR-0005 decision 31, confirmed by the owner).
- A second scheme or a second processor; acceptance by scheme brand.
- Interchange, merchant discount, and settlement between Rest-of-World sinks.
- Player control of the second issuer. It runs on its config.
- New scenario ids, and renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
