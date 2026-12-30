# Money Storage Handoff

**Status:** Second fix pass implemented and not accepted. The first implementation is on `main` at `7091103`. The delivery review of 2026-12-28 did not accept it. The fix pass is on `main` at `1c46a11`, with the cycle-test note at `e452669`. The delivery review of 2026-12-29 did not accept that pass. The second fix pass is on `main` at `e13af62`, merged as `caecb86`. The delivery review of that pass did not accept it. ADR-0008 decisions 1–11 and 13–104 are accepted or derived. Decision 12 was withdrawn. Decisions 83–94 are implemented in `e13af62`. Decisions 95–104 rule the second review: no payment fails for good in this delivery, the per-holder ledger check, the `Withdraw` fee cover, a clearing that may drive the ledger negative, the snapshot ledger rows, the invoice-party codes, unknown posting triggers, and the validation order. The owner deferred the TUI-suite failures of criterion 12.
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
- Bare-string `settlement_claim_ref` and `fee_claim_ref`.
- Context references in `custodian_role`.
- The receipt fallback that credits a container whose ref contains `settlement`.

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
11. Snapshot Pop entries carry `own_funds`, `cash_in_hand` and `bank_claim`. The TUI Pop block shows those three. Accounts shows custodian cash, issuer customer-funds cash, and one deposit row per `(holder_id, claim_ref)`. A two-stock payment emits one resolution whose `transfer_ids` name the claim transfer, then `pop_cash`. A claim end of a transfer carries `source_holder_id` and `source_claim_ref`, or `destination_holder_id` and `destination_claim_ref`. Backing cash is a separate event marked `backing_of_transfer_id`.
12. The default config, `prototype_v0.yaml`, `prototype_v2_foundations_example.yaml` and the pipeline fixture load. The engine and API tests pass. The owner deferred the TUI-suite failures. Tests cover criteria 1–11 and 16–36. The ADR-0008 error codes, including `E_CUSTODIAN_CASH_SHORT`, `E_CLAIM_SOURCE_INVALID`, `E_CLAIM_REF_INVALID`, `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID`, `E_CUSTODIAN_CASH_MISSING`, `E_POP_CLAIM_OPENING_INVALID`, `E_LOAD_FUNDING_UNTRIGGERED`, `E_LOAD_FUNDING_UNFORWARDED`, `E_CUSTOMER_FUNDS_CASH_MISSING`, `E_CUSTOMER_FUNDS_LEDGER_INVALID`, `E_HOLDER_CONTAINER_INVALID`, `E_CLAIM_CUSTODIAN_INVALID`, `E_CLAIM_OPENING_CURRENCY_INVALID`, `E_DEPOSIT_OPENING_INVALID`, `E_CREDITOR_RECEIPT_MISSING`, `E_INVOICE_PARTY_PRODUCT_MISSING`, `E_INVOICE_PARTY_PRODUCT_INVALID` and `E_FEE_PAYER_MISSING`, are returned exactly as written. A rail that serves both a banked Pop and an unbanked Pop loads and runs. The engine does not require custodian container names that mean settlement or fees. `DisableTx` on the funding rail for a Pop still stops that Pop's banked Load.
13. Run the default config through the tick whose `simulation_date` is `2026-02-01`. After that tick commits, the sum of the Pop's instrument `wallet_share` values is between `0.22` and `0.28`. If it misses, stop and report the observed sum. Do not change income, fee prices, or the load targets.
14. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config. Analyze graphs claim ends, so issuer transfers and payment policies are not dangling nodes. Release notes record the change. The Agency Boundary Audit of ADR-0003 still passes. ADR-0007 tests still pass.
15. With the default config and `daily_income` lowered to `5`, a 120-tick run produces no claim-then-cash payment failure caused by flooring the claim leg. A closed correspondent leaves the rail payment unpaid and retries the issuer credit. The TUI reads `holder_id` and `claim_ref` and does not fall back to a retired snapshot shape.
16. While a correspondent is closed, an accepted `Spend` clearing or single-message `Spend` reduces that Pop's `customer_funds` ledger, and available balance, by the accepted amount in that tick. A later `Spend` or `Withdraw` cannot use that amount. No pending-debit hold is placed for the `Spend`. The correspondent asset transfer waits and runs once when the correspondent reopens. A dual-message authorization hold ends when the clearing is accepted.
17. `DisableTx` on the correspondent, naming the issuer vendor, refuses that issuer's claim movements. `EnableTx` naming that vendor lifts the refusal.
18. On the default world, a payment the Pop's claim covers leaves `pop_cash` unchanged. Criterion 15 covers the other side: when the claim is short, cash pays the rest.
19. Two asset transfers of the shipped world that share a profile, trigger, tick and Pop have different `transfer_id` values. Each backing-cash event names exactly one of them.
20. `settlement_claim_ref` and `fee_claim_ref` are `{custodian_role, claim_ref}`. A context reference in `custodian_role` is `E_PIPELINE_CONTEXT_REF_INVALID`.
21. When one vendor owns two instruments, a fee invoice and a netted settlement invoice are per instrument, and each is paid from that instrument's claim.
22. A banked Pop with `cash_share` `1` and a custodian opening row for that Pop is `E_POP_CLAIM_OPENING_INVALID`. A reopened correspondent that pays a backlog and that day's payment of the same demand id does not emit `settlement_cycle_detected`.
23. An accepted `Withdraw` posts that Pop's `customer_funds` to `settlement_funds` in the acceptance tick and places no hold. A later `Spend` or `Withdraw` cannot use that amount. While `sd_withdraw_issuer_to_rail` is unpaid, the payment is retried, `settlement_funds` keeps the amount, and the acceptance posting stays. When that demand is `paid`, the issuer posts the amount from `settlement_funds` to `withdrawn_funds`. `withdrawn_funds` opens at `0`. A closed correspondent does not reverse the acceptance posting. A fee the `Withdraw` takes from that holder's customer funds leaves that ledger when the fee is taken. A `Withdraw` whose available balance cannot cover the accepted amount plus those fees is rejected with `INSUFFICIENT_BALANCE`, and nothing posts.
32. The issuer `customer_funds` ledger is per holder. A link `opening_balance` opens that ledger row. An accepted purchase posts `customer_funds` to `settlement_funds` even when the correspondent asset transfer waits. An accepted `Withdraw` does the same. Available balance equals that ledger row minus open authorization holds, and is not below zero. A clearing posts even when that drives the ledger row below zero.
24. An instrument with no `balance_container_ref`, on a profile that declares a `{ctx.holder}` container, is `E_HOLDER_CONTAINER_INVALID`. An instrument with no balance container and no holder container in its profile still loads with `W_INSTRUMENT_NO_BALANCE_CONTAINER`.
25. A product that can issue a fee or a settlement demand, and has no claim and no payment policy that names a receipt for that category, is `E_CREDITOR_RECEIPT_MISSING`. The world does not load.
26. Every asset-transfer `transfer_id` carries the per-tick serial, including a transfer that is the only one of its product, trigger, tick and Pop.
27. A fee or a settlement demand that names only a vendor owning more than one product is `E_INVOICE_PARTY_PRODUCT_MISSING`. A vendor with one product may still be named by agent only.
28. Two settlement demands whose creditor and debtor are the same vendor are invoiced separately, even when both have `netting` true.
29. When one vendor owns two instruments, overdue invoices of one instrument do not enter the other instrument's non-payment aggregate. A fixed penalty fires once for that instrument's unpaid episode. Sequence `disable_tx` closes the creditor for that debtor product only.
30. A `deposit_opening_balances[]` row in a world with no `money` section is `E_CLAIM_OPENING_CURRENCY_INVALID`. An authored empty `deposit_opening_balances` on a non-custodian is `E_DEPOSIT_OPENING_INVALID`.
31. When a payment has no creditor receipt and the payer custodian is closed, the missing receipt is reported and the payment is not marked as waiting on that gate.
33. An instrument with a balance container whose profile has no `customer_funds` ledger, whose `customer_funds` path lacks `{ctx.holder}`, or whose profile has no load-credit posting on `sd_load_rail_to_issuer`, is `E_CUSTOMER_FUNDS_LEDGER_INVALID`.
34. Snapshot `ledgers[]` has one entry per ledger row. A per-holder row carries `holder_id`. A product-wide row has `holder_id` null. `net_amount` includes the opening amount. A clearing that drives a `customer_funds` row below zero shows that negative `net_amount`.
35. A fee or a settlement demand that names a product its vendor does not own is `E_INVOICE_PARTY_PRODUCT_INVALID`. A payable fee with no payer is `E_FEE_PAYER_MISSING`. A posting or asset-transfer `trigger_id` that matches no intent, outgoing intent, fee, or settlement demand is `E_FEE_TRIGGER_UNKNOWN`.
36. When more than one money-storage code holds, the loader reports the first code in the order spec 50 states.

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

Implement the delivery-review fixes in `docs/spec/92-money-storage-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Apply decisions 95–104. Do not reverse an accepted `Withdraw`. An unpaid `sd_withdraw_issuer_to_rail` stays unpaid and is retried. Remove `payment_failed_for_good` and the reversal postings. Accept a `Withdraw` only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row; otherwise reject it with `INSUFFICIENT_BALANCE` and post nothing. A clearing posts the cleared amount even when that drives the holder's `customer_funds` ledger below zero. Available balance used for a later `Spend` or `Withdraw` is not below zero. Reject an instrument with a balance container whose profile lacks a per-holder `customer_funds` ledger or the load-credit posting with `E_CUSTOMER_FUNDS_LEDGER_INVALID`. Emit snapshot `ledgers[]` as one entry per ledger row, with `holder_id` and with `net_amount` including the opening amount. Reject a side that names a product its vendor does not own with `E_INVOICE_PARTY_PRODUCT_INVALID`. Reject a payable fee with no payer with `E_FEE_PAYER_MISSING`. Reject a posting or asset-transfer `trigger_id` that matches nothing with `E_FEE_TRIGGER_UNKNOWN`. Report money-storage codes in the order spec 50 states. Keep the `Spend` and `Withdraw` ledger postings of decisions 93 and 94. Reject an instrument with no `balance_container_ref` whose profile declares a `{ctx.holder}` container with `E_HOLDER_CONTAINER_INVALID`. Reject a creditor product that can issue a fee or a settlement demand and has no receipt for that category with `E_CREDITOR_RECEIPT_MISSING`. Put the serial on every asset-transfer id. Reject a vendor side that names only a vendor owning more than one product with `E_INVOICE_PARTY_PRODUCT_MISSING`. Do not net demands whose creditor and debtor are the same vendor. Keep the non-payment aggregate, the penalty, and sequence `disable_tx` per debtor product. Fire a fixed penalty once per unpaid episode when `continue_while_unpaid` is false, and charge that same fixed amount again on each recurrence date when the flag is true. Report the validation codes in the order spec 50 states. Require `money.default_currency` when an opening claim row exists. Reject an authored empty `deposit_opening_balances` on a non-custodian. Report a missing receipt before a closed payer custodian. On a custodian, the counterparty of an issuer claim is the issuer vendor. Write the wire names in spec 52: per-end `source_holder_id` / `source_claim_ref` and `destination_holder_id` / `destination_claim_ref`, `transfer_ids` naming the claim transfer then `pop_cash`, and backing cash as its own event. Put the owning `product_id` and the per-tick serial on every asset-transfer `transfer_id`. Retire context references from `custodian_role`. Author `settlement_claim_ref` and `fee_claim_ref` as `{custodian_role, claim_ref}`, and migrate the shipped configs and fixtures. Invoice and pay fees and netted settlement demands per product. Return the new validation codes exactly as written. Reject a custodian opening row for a banked Pop with `cash_share` `1`. Remove the settlement-name receipt fallback. Keep the cycle rule keyed by demand id and chain.

Do not treat the TUI-suite failures as part of this pass. Leave income, fee prices, and load targets unchanged.

Add tests for criteria 16–36, including the default-world check that a claim-covered payment leaves `pop_cash` unchanged. Run the default config through 2026-02-01 and check the funds-share band. If it misses, stop and report the observed sum.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
