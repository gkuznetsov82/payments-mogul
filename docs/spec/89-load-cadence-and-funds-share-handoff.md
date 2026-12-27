# Load Cadence and Funds Share Handoff

**Status:** Delivered 2026-12-27 (`52a9612`). ADR-0005 is closed. The starting targets Alpha `130` and Beta `78` measured a funds share of `0.1565` on `2026-02-01`. The owner confirmed Alpha `200` and Beta `120` at two loads a month. The shipped world measured `0.2411`.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0005 decision 47 and chapters `31`, `32`, `40`, `41`, `50` and `52`.

## Problem

`Load` and `Withdraw` run every tick. `daily_load` of `0.25` means a quarter of the active mass loads every day. People fund and redeem an instrument a few times a month. The default world also leaves the cards with a small share of wallet funds.

## Scope

- Replace `daily_load` and `daily_withdraw` with `loads_per_month` and `withdraws_per_month`.
- Each tick, the active mass loads or withdraws the share `min(1, times / 30)`. The loading share closes that share of the gap to the target.
- Default world: `loads_per_month` `2` on both instrument links, `withdraws_per_month` `0`.
- Calibrate `load_target_amount` so that on the first day of the second simulation month, after that tick commits, instrument available balances are about 25% of `wallet_funds_total`. Starting values: Alpha `130`, Beta `78`. Spend share follows the funds share. Income stays `30`.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` decision 47
- `31-agents.md` §Stage 3 contracts — the Load pass and the Withdraw pass
- `32-variables-stocks-flows.md` — flow equations
- `40-yaml-config.md` §Stage 3 and §Stage 5
- `41-balance-knobs.md`
- `50-validation-rules.md` — `E_FUNDING_CADENCE_INVALID`, `E_RATE_OUT_OF_RANGE`, `W_POP_NEVER_LOADS`

## Must not change

- The share-of-wallet formula.
- Settlement of `Load` and `Withdraw`.
- `daily_income` and the issuer opening own funds delivered in handoff `88`.
- Fee prices.

## Acceptance criteria

1. A config that still authors `daily_load` or `daily_withdraw` is rejected. `E_FUNDING_CADENCE_INVALID` is returned, exactly as written, when either monthly cadence is negative.
2. With `loads_per_month` `2`, a link with active mass requests a `Load` count of `active_count × 2 / 30`, and an amount of that same share of the gap to the target.
3. With `loads_per_month` `0`, the link emits no `Load`. With `withdraws_per_month` `0`, it emits no `Withdraw`.
4. Dormant mass does not load or withdraw. The load target is still sized by `onboarded_count`.
5. Run the default config from its start date `2026-01-01` through the tick whose `simulation_date` is `2026-02-01`. After that tick commits, the funds share is the sum of `wallet_share` on the Pop's instrument links. That sum is between `0.22` and `0.28`. `wallet_share` is the allocation share `B_i / W` of that tick. The snapshot `available_balance` is the balance after spend and settlement and is not the numerator. If the starting targets miss the band, stop and report the observed sum. Do not change income, fee prices, or the targets to hit it.
6. The default config and the pipeline fixture use the new keys. The full test suite passes. Tests cover criteria 1–5.
7. Release notes record the change. The Agency Boundary Audit of ADR-0003 still passes.

## Out of scope

- Holding the 25% funds share after month 2. Income above spend demand still grows own funds.
- Provider attractiveness.
- ADR-0006 and ADR-0007.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/89-load-cadence-and-funds-share-handoff.md` after handoff `88` is delivered. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Replace `daily_load` and `daily_withdraw` with `loads_per_month` and `withdraws_per_month`. Each tick the active mass loads or withdraws `min(1, times / 30)`. The loading share closes that share of the gap to the target. Ship `loads_per_month` `2` and `withdraws_per_month` `0` on the default instrument links, with load targets Alpha `130` and Beta `78`.

Run the default config through the tick whose simulation date is 2026-02-01. After that tick commits, add the Pop's instrument `wallet_share` values. The sum must be between 0.22 and 0.28. Do not use the snapshot `available_balance` for this check. If the starting targets miss the band, stop and report the observed sum. Do not change income, fee prices, or the targets.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
