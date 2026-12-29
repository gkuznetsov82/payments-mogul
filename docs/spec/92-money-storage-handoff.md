# Money Storage Handoff

**Status:** Ready for implementation. ADR-0007 handoff `91` was delivered on 2026-12-27 (`e97a0dc`). ADR-0008 decisions 1–11 and 13–70 are accepted or derived for this delivery. Decision 12 was withdrawn. Decisions 37–57 answer the clarification stop and the claim-naming ruling of 2026-12-27. Decisions 58–70 answer the first implementation review of 2026-12-28.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0008 and chapters `11`, `20`, `31`, `32`, `33`, `40`, `41`, `50`, `52`, `60` and `74`.

## Problem

Money still sits in the agent that "has" it. Pop own funds are a built-in vault. Issuers keep settlement and fee cash in their own containers. The one correct layer — a Pop's loaded funds held at the issuer — is hardcoded to Pops and instruments.

ADR-0008 makes that layer universal: cash the holder keeps, or a claim on a custodian.

## Scope

- Cash-in-hand and e-money claims.
- `CustodianProduct` and `{ctx.holder}` deposit rows.
- Retirement of built-in `pop_own_funds`. Pop cash is `pop_cash`. Snapshot `own_funds` is cash plus claims.
- Pop `custodian_product` and `cash_share`. Shipped split 80% bank claim, 20% cash, on opening amount and income.
- Payments from own funds draw the claim first, then cash.
- Banked `Load` addressed to the custodian; the bank pays the rail.
- `Withdraw` credits the bank claim when a custodian is bound.
- Issuer settlement and fee cash move to the correspondent. Issuer payment policies and asset-transfer rules instruct that correspondent with `source_claim` / `destination_claim`.
- Issuer customer-funds cash stays in `customer_funds_cash_container`.
- Default bank vendor in the shipped world, by naming convention only.
- Conservation over cash stocks.
- Snapshot, TUI, validation, World Builder, tests, release notes.
- Migration of shipped configs and fixtures.

Read first:

- `72-adr/0008-money-storage.md`
- `31-agents.md` §Money storage
- `32-variables-stocks-flows.md` §Money storage
- `33-transaction-pipeline.md` §Money storage
- `40-yaml-config.md` §Money storage
- `50-validation-rules.md` §Money storage validation set
- `52-realtime-ui-protocol.md` §Money storage
- `60-screen-specs.md` §View A additions
- `74-world-builder-config-designer.md` §Builder service API contract
- `41-balance-knobs.md`

## Must be retired

- Built-in Pop container `pop_own_funds` and the built-in Pop payment policy sourced from it.
- `{ctx.pop}` in a container path pattern.
- Issuer vault balances as the source of fee and settlement payments in the shipped world.
- `Load` addressed to the funding rail when the Pop has a custodian.
- Any test that asserts one of the above.

Do not keep the Pop vault or issuer vault payments behind a switch.

## Must not change

- ADR-0007 non-payment sequences, `DisableTx` / `EnableTx`, and overdue-aggregate rules, except the two rulings of decisions 65 and 66: the non-payment debtor of `sd_load_pop_to_rail` is the Pop, and a payment that settles a `disable_tx` aggregate is accepted while that gate is closed.
- The TUI, except showing new snapshot fields in views it already has (ADR-0009 decision 2). Do not add TUI sections, filters or workflows.
- Retry and message rules of handoff `88`.
- Load cadence, load targets Alpha `200` and Beta `120`, and fee prices.
- Share-of-wallet formula, except that `F` reads cash plus unreserved claims.
- `MAL` stays off every spend route.
- Tick lifecycle, agent method order, determinism. No new pseudo-random draw.
- Calendar runtime remains deferred.
- Path sinks and the stand-in rail keep cash vaults.

## Acceptance criteria

1. A Pop with no custodian holds only `pop_cash`. `own_funds` equals that cash. `Load` is addressed to the funding rail and paid from cash.
2. A Pop with a custodian and `cash_share` `0.20` opens with 20% cash and 80% bank claim. The opening claim is the custodian row for `(pop_id, claim_ref)`, amount `(1 - cash_share) × own_funds.opening_amount × pop_count`. Daily income splits the same way. `own_funds` is the sum.
3. Payments from own funds draw the unreserved claim first, then unreserved cash. The claim leg is `min(unreserved claim, amount due)` in internal float precision, and the cash leg is the remainder. An unpaid debtor demand still reserves own funds.
4. A banked `Load` is addressed to the custodian. The custodian forwards `Load-Funding` to the rail. `load_payer` resolves to the custodian. The bank pays the claim first; `pop_cash` pays any remainder of the same demand. An unpaid banked `Load` demand reserves the Pop's own funds. The rail pays the issuer by crediting the settlement claim. The instrument balance rises only when the rail has paid. A closed or non-operational bank fails the payment and leaves the claim unchanged.
5. A successful `Withdraw` credits the bank claim when a custodian is bound.
6. `MAL` absorption is paid from own funds by the same draw order.
7. The custodian names its own containers. A claim row is keyed by holder and the holder's `claim_ref`. Issuer fee and settlement payments use `source_claim` `{custodian_role, claim_ref}` and instruct the correspondent. Issuer load, spend, refund, withdraw and fee-sweep transfers name claim ends the same way. Opening claim rows are authored on the custodian as `(holder_id, claim_ref)`. The holder of an issuer claim is the instrument `product_id`. Customer-funds cash stays in `customer_funds_cash_container`. `E_OPENING_CASH_SHORT` compares that cash opening to the sum of `opening_balance` on links to that instrument.
8. An instrument balance is the Pop's `{ctx.holder}` row at the issuer. `{ctx.pop}` in a path pattern is rejected with `E_BALANCE_CONTAINER_INVALID`.
9. Conservation: after each tick, the change in cash-in-hand, custodian cash, issuer customer-funds cash, path-sink and rail vaults, and the `MAL` sink equals that tick's income. Claims are not counted twice.
10. The engine does not special-case `vendor_proto_bank` or `prod_proto_bank_deposits`. A world that renames the default bank still loads and runs.
11. Snapshot Pop entries carry `own_funds`, `cash_in_hand` and `bank_claim`. The TUI Pop block shows those three. Accounts shows custodian cash, issuer customer-funds cash, and one deposit row per `(holder_id, claim_ref)`. A two-stock payment emits one resolution whose `transfer_ids` match the cash-leg transfer events.
12. The default config, `prototype_v0.yaml`, `prototype_v2_foundations_example.yaml` and the pipeline fixture load. The full test suite passes. Tests cover criteria 1–11. The ADR-0008 error codes, including `E_CUSTODIAN_CASH_SHORT`, `E_CLAIM_SOURCE_INVALID`, `E_CLAIM_REF_INVALID`, `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID`, `E_CUSTODIAN_CASH_MISSING`, `E_POP_CLAIM_OPENING_INVALID`, `E_LOAD_FUNDING_UNTRIGGERED`, `E_LOAD_FUNDING_UNFORWARDED` and `E_CUSTOMER_FUNDS_CASH_MISSING`, are returned exactly as written. A rail that serves both a banked Pop and an unbanked Pop loads and runs. The engine does not require custodian container names that mean settlement or fees. `DisableTx` on the funding rail for a Pop still stops that Pop's banked Load.
13. Run the default config through the tick whose `simulation_date` is `2026-02-01`. After that tick commits, the sum of the Pop's instrument `wallet_share` values is between `0.22` and `0.28`. If it misses, stop and report the observed sum. Do not change income, fee prices, or the load targets.
14. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config. Analyze graphs claim ends, so issuer transfers and payment policies are not dangling nodes. Release notes record the change. The Agency Boundary Audit of ADR-0003 still passes. ADR-0007 tests still pass.
15. With the default config and `daily_income` lowered to `5`, a 120-tick run produces no claim-then-cash payment failure caused by flooring the claim leg. A closed correspondent leaves the rail payment unpaid and retries the issuer credit. The TUI reads `holder_id` and `claim_ref` and does not fall back to a retired snapshot shape.

## Out of scope

- Digital assets and equities.
- Actual funding rails, value-dated funding, interest, overdraft.
- Deposit and cash-redemption cadences.
- Calendar runtime gating.
- Custodian insolvency.
- Nested correspondents beyond one authored hop.
- Authoring a non-payment sequence on the shipped default world.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/92-money-storage-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Replace the Pop own-funds vault with cash-in-hand plus a claim at a custodian. Add `CustodianProduct`. Declare deposit containers and opening claim rows on the custodian product, in `deposit_opening_balances[]` beside `pipeline_role_bindings`. The custodian names its own containers. A claim is keyed by holder and the holder's `claim_ref`. A banked Pop opens with that custodian row; the opening amount is `(1 - cash_share) × own_funds.opening_amount × pop_count`. Issuer policies and asset-transfer rules pay and receive claims with `source_claim` and `destination_claim`. Banked Loads are instructed to the bank, which forwards `Load-Funding` and pays the rail. `load_payer` resolves the debtor. The rail counterparty of `Load-Funding` is the Pop. The non-payment debtor of `sd_load_pop_to_rail` is the Pop; that Pop pays a penalty from own funds, claim first, then cash. Move issuer settlement and fee cash to the correspondent. Keep customer-funds cash in `customer_funds_cash_container` at the issuer. Ship the default bank by naming convention only. Draw claims first, then cash, using internal float amounts so the two legs sum to the amount due. A two-stock payment emits one resolution whose `transfer_ids` match the cash-leg transfer events. Keep ADR-0007, load targets, and fee prices unchanged, except decisions 65 and 66. Apply decisions 58–70.

Fix the defects from the first implementation review: one-cent claim-then-cash failures, rail `DisableTx` for a banked Pop, issuer credit to the wrong product, skipped Load reservation when bank and rail share a vendor, the validation misses, event identity, World Builder claim ends, and the TUI `pop_id` fallback.

Run the default config through 2026-02-01 and check the funds-share band. If it misses, stop and report the observed sum.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
