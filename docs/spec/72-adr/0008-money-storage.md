# ADR 0008: Money Storage

- **Status:** Accepted
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (Pop as settlement party; instrument balance as a context-scoped container; `MAL` as terminal sink)
- **Acceptance:** Opened by the owner on 2026-12-27 from `unstructured-notes/Money-storage-ideation-2026-12-26.md`. The owner asked for a separate ADR, and asked that the existing "money held elsewhere" layer be made universal rather than a Pop-only special case. The owner reviewed the proposed decisions the same day: decisions 5–11 and 13–17 accepted with the revisions recorded below; decision 12 withdrawn as a staged exception; open questions 1–7 answered as decisions 18–24. ADR-0007 handoff `91` was delivered the same day. The owner then asked for the numbered specs and a handoff so Claude can implement ADR-0008. Decisions 25–36 were derived by the architect to make the accepted decisions expressible. Handoff `92` is ready. Numbered chapters carry the contract. Decisions 37–57 answer the implementation stop and the claim-naming ruling of 2026-12-27.

## Context

Money in the running world still sits in the agent that "has" it.

- A Pop's own funds are a built-in container, `pop_own_funds`. The Pop is holder and custodian. Income credits that container from outside the model. `Load` and `MAL` absorption pay from it. The world does not author a Pop profile.
- An issuer keeps settlement cash and fee cash in its own containers (`settlement_funds_container`, `own_funds_container`). A payment policy names one of those containers as the source. The issuer is treated as holding the cash in its own vault.
- Path sinks and the stand-in funding rail likewise hold settlement cash in their own containers.

One layer already does the opposite, and it is the right shape:

- An instrument balance is money the Pop has loaded into the provider. The issuer holds it, split per Pop, in a context-scoped container named by `balance_container_ref`. The Pop observes available balance and does not keep a second stock. `Spend` draws on that claim. The cash that backs it currently sits in the issuer's settlement container after the rail has paid.

That layer is hardcoded to Pops and to instruments. `{ctx.pop}` is the only depositor key. Pop own funds are a built-in exception. Issuers, rails and other institutions have no claim on money kept at a correspondent. A `Load` still leaves a Pop vault and arrives in an issuer vault, with the rail as a same-day settlement hop.

The ideation note asks for the missing physics, under just-enough modeling:

- Electronic money (deposit, trust, e-money, stored value) is kept at an underlying institution. The holder can instruct that institution and read the balance. The holder does not have the cash in hand.
- Intermediaries matter because they add friction, schedules, fees and credit risk. Unlimited correspondent nesting is not modeled unless a scenario needs that nesting visible.
- Pop own funds should sit as bank balances, at modeled banks or at one Proto-Bank that holds balances and can act as correspondent for funding rails. A `Load` is then directed at that bank, which transfers to the provider.
- Cash-in-hand is allowed. Pop own funds can start as cash. Cash can be deposited. Storing cash is free for now.
- Digital assets and equities are later.

ADR-0007 already parked this topic: money storage, container types, correspondents and Proto-Bank are taken on separately.

## Decision

### Owner direction (2026-12-27)

1. **Money storage is its own ADR.**
2. **The existing claim is the seed.** A Pop already knows it has money at the provider: loaded funds sit at the issuer; the Pop reads the balance and does not hold that cash.
3. **That layer is made universal.** Any agent may know it has money held elsewhere. The model is not a Pop-only or instrument-only special case.
4. **Pop own funds stop being a hardcoded Pop-only vault.** They become one use of the general storage model.

### Accepted decisions (owner review 2026-12-27)

5. **Two custody kinds in the first delivery: cash-in-hand and e-money claim.** Cash-in-hand is self-custodied. An e-money claim is a fiat balance kept at a named custodian. Digital assets and equities stay out of this ADR's first delivery.
6. **A claim is what the holder reads. The cash sits at the custodian.** The holder keeps no second cash copy of a claim. This is the instrument-balance rule, applied to every depositor.
7. **A custodian holds deposit rows for its holders.** Context-scoped containers generalize from `{ctx.pop}` to rows of any party kind. The instrument balance remains one such row: holder the Pop, custodian the issuer. Decision 54 sets the row key.
8. **A payment from a claim is an instruction to the custodian.** The custodian moves the cash. The claim falls when that movement succeeds. Money between agents still moves by settlement demand and payment policy. The payment policy of a claim names the custodian, not a vault the payer does not hold.
9. **Cash-in-hand is a container the holder keeps.** It can be deposited to a custodian and withdrawn back. Storing cash is free in the first delivery. A Pop may start with cash, with a claim, or with both, as the world authors.
10. **Proto-Bank is a default vendor, not a built-in singleton.** The shipped world includes it by a naming convention the spec will name. The engine does not special-case its id. A world may replace it, rename it, or author further banks. It holds deposit rows as an ordinary custodian product, with the same gates, calendar and fees as any other vendor. It can act as correspondent for a funding rail. `MAL` stays the only built-in party of its kind: it is outside the pipeline. A bank is inside it.
11. **Nesting stops at one hop unless the world authors a further hop.** A fintech that keeps client money at a sponsor, which keeps it at a correspondent, is authored only when the scenario needs that depth visible.
12. **Withdrawn.** The earlier draft kept same-day custody for a first stage and deferred custodian hours, downtime and fees. That staged a special case. A custodian is a vendor. The gates, calendars and fee contracts that already apply to vendors apply to it. No custodian-only timing rule is added.
13. **Income still enters from outside the model**, into the Pop's designated own-funds stocks, whatever custody those stocks have.
14. **Share of wallet reads the same stocks as today, through the general model.** `B_i` stays the available instrument claim. `F` stays the Pop's unreserved own funds, read from cash-in-hand and from unreserved claims the Pop can pay from. `MAL` absorption still pays from those own funds.
15. **A `Load` still funds an instrument.** When the Pop's own funds are a bank claim, the Pop instructs the bank and the bank pays the rail. When the Pop pays from cash-in-hand, that cash is the source. The rail still settles with the issuer. The issuer still credits the Pop's instrument row only when the rail has paid.
16. **Issuer settlement cash and fee cash move to a correspondent in the first delivery.** The shipped world has to demonstrate the model on institutional money, not only on Pop funds. The issuer holds claims. The correspondent holds the cash. Payment policies pay from those claims.
17. **Numbered chapters stay unchanged until a handoff is ready.** Configs, fixtures and the engine stay on the current contracts until that handoff. The handoff is now `92`.

### Owner answers to the open questions (2026-12-27)

18. **The first shipped world splits Pop own funds 80/20: 80% as a claim at the default bank, 20% as cash-in-hand.** The opening amount uses that split. Daily income uses the same split unless a later calibration says otherwise.
19. **Issuer settlement cash and fee cash move to the correspondent** (decision 16). Leaving them as vault cash would leave nothing institutional to demonstrate.
20. **Proto-Bank is a default vendor with a naming convention** (decision 10). A singleton like `MAL` has no advantage here: `MAL` is special because it is outside the pipeline; a bank is not.
21. **The Pop instructs the bank, and the bank pays the rail.**
22. **A Pop may pay `MAL` and a `Load` from cash-in-hand and from a bank claim in the same tick.** `F` is the sum of unreserved cash and unreserved claims the Pop can pay from.
23. **A custodian uses the same agent gates, calendars and fees as any other vendor.** There is no separate stage for those. Insolvency of a custodian is the same open topic as insolvency of any institution; this ADR does not invent a bank-only failure mode.
24. **The instrument balance is a claim the Pop holds on the issuer.** The issuer is custodian of customer funds.

### Derived decisions (architect, for the first delivery)

25. **A custodian product is class `CustodianProduct`.** Decision 54 replaces the one-row-per-holder key with one deposit row per `(holder_id, claim_ref)`. The shipped default bank uses vendor id `vendor_proto_bank` and product id `prod_proto_bank_deposits`. Those ids are a naming convention of the shipped world. The engine does not switch on them.
26. **A context-scoped container path uses `{ctx.holder}`.** `{ctx.pop}` stays a context role for routing. In a container path, `{ctx.pop}` is retired and migrated to `{ctx.holder}`. An instrument balance is the Pop's row, so its holder is the Pop.
27. **A Pop's cash-in-hand is a built-in container `pop_cash`.** The built-in vault `pop_own_funds` is retired. A Pop with a custodian also holds a claim: its row at that custodian. Snapshot `own_funds` is cash plus those claims.
28. **A Pop binds its bank with `own_funds.custodian_product`.** `own_funds.cash_share` is the share of opening amount and of daily income that lands as cash. The rest lands as a claim when a custodian is bound. The shipped world uses `cash_share` `0.20`.
29. **Payments from own funds draw the unreserved claim first, then unreserved cash.** An unpaid demand of which the Pop is debtor still reserves that amount.
30. **When a Pop has a custodian, `Load` is addressed to that custodian.** The bank pays the rail from the Pop's deposit row. When the Pop has no custodian, `Load` is addressed to the funding rail and is paid from cash. A mixed payment uses the claim first, then cash.
31. **A `Withdraw` that succeeds credits the Pop's bank claim when a custodian is bound, and cash otherwise.**
32. **An issuer binds `correspondent_product`.** Its settlement claim and fee claim are rows at that correspondent. The cash sits at the correspondent. Issuer payment policies pay from those claims. Path sinks and the stand-in rail keep cash vaults in this delivery.
33. **Conservation counts cash, not claims twice.** The identity is the change in cash-in-hand containers, custodian cash, path-sink vaults, the rail vault, and the `MAL` sink, equal to that tick's income. A claim is a view of cash at the custodian.
34. **Calendar runtime stays deferred.** A custodian uses the same live gates as any other vendor: `operational`, `accepting_transact`, and `COUNTERPARTY_TX_DISABLED`. No new calendar gate is added.
35. **This delivery adds no deposit cadence.** Cash and claims both receive their income share. Cash leaves through `Load` and `MAL`. A later delivery may add explicit deposit and cash-redemption intents.
36. **The funds-share band stays the check.** Load targets stay Alpha `200` and Beta `120`. If the 80/20 split moves the `2026-02-01` funds share outside `0.22`–`0.28`, the implementer stops and reports the observed sum. Targets are not retuned in this handoff.

### Clarifications after the first implementation stop (2026-12-27)

37. **Deposit containers are declared on the custodian profile.** The issuer does not redeclare them. An issuer payment policy pays a claim with `source_claim`, not with a context-scoped `source_container_ref`. Decision 55 sets the claim endpoint to `{custodian_role, claim_ref}`. `E_CONTEXT_CONTAINER_MISUSE` stays in force for a local context-scoped container.
38. **Amended by decision 54.** Settlement and fee claims are two claims of the same holder. The holder of an issuer claim is the issuer instrument `product_id`. The holder of a Pop claim is the `pop_id`.
39. **Claim opening rows are authored on the custodian.** Decision 57 sets their keys to `holder_id` and `claim_ref`. Correspondent cash opening is authored on the custodian cash container and must be at least the sum of those rows.
40. **Amended by decision 45.** The first clarification compared the settlement-claim opening to the sum of `opening_balance`. Customer-funds cash stays at the issuer, so that comparison is the wrong left-hand side.
41. **The rail demand debtor is the reserved token `load_payer`.** It resolves to `ctx.origin` when the Load origin is a `CustodianProduct`, and to `ctx.pop` otherwise. One rail may serve banked and unbanked Pops.
42. **A banked custodian forwards `Load-Funding` to the instrument's funding rail.** The rail accepts `Load` and `Load-Funding`. `fee_funding_rail_load` and `sd_load_pop_to_rail` trigger on both ids.
43. **A mixed Load payment pays the claim first.** The bank pays `min(unreserved claim, accepted amount)` from the Pop deposit. The Pop pays the remainder from `pop_cash` in the same demand. If claim plus cash cannot cover the demand, the payment fails and neither stock falls.
44. **Customer-funds cash stays at the issuer**, because the issuer is custodian of those claims. A load credit moves cash from the correspondent to the issuer and lowers the settlement claim. A spend moves cash from the issuer to the correspondent and raises the settlement claim.

### Further clarifications after the same stop (2026-12-27)

45. **Issuer customer-funds cash is a local container `customer_funds_cash_container`.** Its opening amount is authored on the issuer product and must be at least the sum of `opening_balance` on links to that instrument. `E_OPENING_CASH_SHORT` compares that cash opening to that sum. The settlement claim does not back opening customer funds.
46. **An asset-transfer rule may name a claim endpoint** with `source_claim` or `destination_claim`. Decision 55 sets that endpoint to `{custodian_role, claim_ref}`. The holder of that claim is the product that owns the rule. A payment policy still uses `source_claim` and omits `source_container_ref`.
47. **Issuer load credit, withdraw debit, spend, refund and the cardholder-fee sweep use those claim endpoints** against the issuer's `settlement_claim_ref`. The fee sweep destination is the issuer's `fee_claim_ref`. The engine moves the backing cash with the claim.
48. **A settlement payment whose creditor is an issuer instrument with `correspondent_product` credits that instrument's settlement claim** and the correspondent cash. The rail does not pay into an issuer vault.
49. **An unpaid banked `Load` demand reserves the Pop's own funds** for the unpaid amount, even though `load_payer` resolves to the custodian.
50. **`load_payer` is an allowed `debtor_role` token.** `Load-Funding` is not a reserved outgoing id.
51. **The `Load` static walk starts at the custodian when the Pop binds one, and at the rail otherwise.** `Onboard` and `Withdraw` still start at the instrument.
52. **Money storage sections replace the Stage 3 and Stage 5 sentences they contradict**, including `{ctx.pop}` paths, issuer vault payment sources, `Load` addressed only to the rail, and settlement-container opening cash.

### Claim naming (owner, 2026-12-27)

53. **The custodian names its own containers.** Those names need only be unique within the custodian profile. The custodian does not declare which claim is settlement and which is fees. The engine does not require purpose names such as `settlement_deposit_container`.
54. **A claim row is keyed by custodian, holder and `claim_ref`.** `claim_ref` is the holder's reference for that claim. The unique key is `holder_id` plus `claim_ref` at that custodian. Two holders may reuse the same `claim_ref`. One holder may not.
55. **An issuer instrument declares its claims** as `claims[]` (`claim_ref`, `custodian_role`) and names `settlement_claim_ref` and `fee_claim_ref` from that list. A claim endpoint names `custodian_role` and `claim_ref`.
56. **A Pop's `claim_ref` is `own_funds.claim_ref`**, default `own_funds`. The Pop authors no profile.
57. **Opening claim rows on the custodian carry `holder_id`, `claim_ref`, `opening_amount` and `currency`.**

### Rulings after the first implementation review (2026-12-28)

58. **A claim-then-cash payment uses internal float amounts.** The claim leg is `min(unreserved claim, amount due)`. The cash leg is the remainder. The two legs sum to the amount due. Flooring the claim leg so that a missing emission unit is asked of cash is a defect.
59. **On a funding rail, the counterparty of `Load-Funding` is the Pop of the intent**, the same as `Load`. `DisableTx` on the rail for that Pop stops the banked Load.
60. **A creditor credit names the creditor product of the demand.** When one vendor owns two instruments, each instrument's `settlement_claim_ref` is credited on its own.
61. **Reservation of an unpaid banked Load is keyed by the Pop of the demand**, including when the custodian and the rail share a vendor.
62. **`E_CORRESPONDENT_UNBOUND` is reported even when claim refs are also invalid.** `claim_ref` uniqueness is per custodian and holder. `load_payer` is allowed only as `sd_load_pop_to_rail.debtor_role`. `ctx.holder` is allowed only in a `path_pattern`. An opening row keeps its `currency`.
63. **Every claim movement needs the custodian able to act**, including an asset-transfer claim end and a creditor credit. If the custodian cannot act, the movement fails, stocks stay, and the existing retry rule applies. A rail payment to an issuer is not `paid` when the correspondent cannot credit the settlement claim.
64. **A banked Pop opens with the custodian row for `(pop_id, claim_ref)`.** When `cash_share` is below `1`, that row is required and its `opening_amount` equals `(1 - cash_share) × own_funds.opening_amount × pop_count`.
65. **For `sd_load_pop_to_rail`, the non-payment debtor is the Pop of the demand**, even when `load_payer` resolved to the custodian. The aggregate, `disable_tx` and penalty are per Pop. The Pop pays that penalty from own funds: unreserved claim first, then unreserved cash. The creditor product receives it in the cash container that product already uses for fee receipts.
66. **A payment that settles the overdue aggregate of a `disable_tx` is accepted even when that gate is closed**, so paying can lift the gate. Other services of that product stay refused for that counterparty.
67. **`F` counts a claim only when the custodian can pay from it.** When the custodian is closed, Pop cash remains payable for `MAL` and other own-funds payments. A banked `Load` still fails entirely when the bank is closed.
68. **Amended by decision 73.** Snapshot claim identity is `holder_id` and `claim_ref`. Every `value_transfer_event` carries `transfer_id`. A claim end carries the per-end holder and claim fields of decision 73. A two-stock payment emits one `settlement_resolution_event` and one transfer event per stock. The singular resolution `transfer_id` is retired. A custodian refusal uses the existing gate or payment-failure messages.
69. **A `CustodianProduct` profile declares a cash container.** A rail that can receive `Load-Funding` triggers `sd_load_pop_to_rail` and `fee_funding_rail_load` on `Load-Funding`.
70. **`deposit_opening_balances[]` is authored on the custodian product**, beside `pipeline_role_bindings`. A claim opening authored only under `value_container_balances` or `pipeline_role_bindings` is not read.

### Rulings after the delivery review (2026-12-28)

71. **An accepted `Spend` or `Withdraw` reduces available balance until its customer-funds debit executes or is terminally rejected.** The hold is the instruction waiting to be executed. A custodian that cannot act is not a terminal rejection. This delivery has no cancel instruction.
72. **On a custodian, the counterparty of an issuer claim instruction is the issuer vendor.** `DisableTx` and `EnableTx` name that vendor. The claim row stays keyed by the instrument `product_id`.
73. **Wire names follow the two ends of a transfer.** Snapshot claim identity stays `holder_id` and `claim_ref`. A claim end of a transfer carries `source_holder_id` and `source_claim_ref`, or `destination_holder_id` and `destination_claim_ref`. `transfer_ids` lists the stock transfers, claim transfer first, then `pop_cash`. Backing cash is its own event, marked `backing_of_transfer_id`. This amends decision 68.
74. **An asset-transfer `transfer_id` includes the owning `product_id` and a per-tick serial.** The serial starts at `1` and counts the transfers of that product, trigger, tick and Pop in emission order. It is present on every asset-transfer id.
75. **`custodian_role` is a bound role.** Context references are retired from `claims[]`, claim ends, `settlement_claim_ref`, `fee_claim_ref` and ledger maps.
76. **`settlement_claim_ref` and `fee_claim_ref` are `{custodian_role, claim_ref}`.** Each matches an entry of `claims[]`.
77. **Fee invoices and netted settlement-demand invoices are per product.** Payment uses the product named on the invoice. Two instruments of one vendor do not share an invoice.
78. **Named validation codes cover the remaining money-storage shapes.** `E_HOLDER_CONTAINER_INVALID`, `E_CLAIM_CUSTODIAN_INVALID`, `E_CLAIM_OPENING_CURRENCY_INVALID` and `E_DEPOSIT_OPENING_INVALID`. A context reference in `custodian_role` is `E_PIPELINE_CONTEXT_REF_INVALID`.
79. **A settlement cycle is the same demand id paid again in one pass for the same chain.** The chain is root kind, Pop, instrument, tick and need. A backlog and that day's own payment of the same demand id are different chains.
80. **A banked Pop with `cash_share` `1` has no custodian opening row.** Such a row is `E_POP_CLAIM_OPENING_INVALID`.
81. **The settlement-name receipt fallback is retired.** A creditor product with no claim and no payment policy for the category leaves the payment unpaid and emits `missing_container_mapping`.
82. **The customer-funds debit is the instruction's own amount leaving the Pop's balance row.** It is an asset-transfer rule that draws that row for an intent of the chain, or for a settlement demand that follows from one. A hold is placed only when the instrument's profile authors such a debit. An instruction with nothing outstanding at the end of the settlement pass ends its hold. An unpaid or operator-held settlement-demand invoice of the chain keeps the hold. A fee invoice does not. The fee part of this reading is replaced by decision 83.
83. **The hold includes every fee that instruction will take from the same balance row.** The hold is the accepted amount plus those fees. A fee debit ends its own part of the hold when that fee has left the row. The hold of a debit ends when that debit has left the row, or when that debit is terminally rejected. A debit whose value date is still ahead has not left the row, so the hold stays.
84. **An instrument with no `balance_container_ref`, on a profile that declares a `{ctx.holder}` container, is `E_HOLDER_CONTAINER_INVALID`.** `W_INSTRUMENT_NO_BALANCE_CONTAINER` remains for an instrument whose profile declares no holder container.
85. **A creditor product that can issue a fee or a settlement demand, and has no receipt for that category, is `E_CREDITOR_RECEIPT_MISSING`.** The world does not load. An overdue unpaid invoice counts in the non-payment aggregate.
86. **Every vendor side of a fee or a settlement demand names a product when that vendor owns more than one product.** A role that names only the vendor is `E_INVOICE_PARTY_PRODUCT_MISSING`. A vendor with one product may still be named by agent only, and that product is the party.
87. **Demands whose creditor and debtor are the same vendor are not netted.** Each such demand is invoiced and paid for its own amount, even when `netting` is true.
88. **When the debtor is a vendor, the non-payment aggregate, the penalty, and sequence `disable_tx` are per debtor product.** A fixed penalty fires once per unpaid episode of that product. Three overdue invoices of one episode draw one fixed charge. Operator `DisableTx` still names a vendor or a Pop.
89. **Money-storage validation reports one code, in this order when more than one holds:** `E_CUSTODIAN_INVALID` for a `correspondent_product` of another class; `E_CORRESPONDENT_UNBOUND` before `E_CLAIM_REF_INVALID`; `E_CLAIM_OPENING_CURRENCY_INVALID` before a wrong opening amount.
90. **An opening claim row requires `money.default_currency`.** A world with a `deposit_opening_balances[]` row and no `money` section is `E_CLAIM_OPENING_CURRENCY_INVALID`.
91. **An authored `deposit_opening_balances` key on a product that is not a custodian is `E_DEPOSIT_OPENING_INVALID`, including an empty list.** An omitted key loads.
92. **A missing receipt is reported before a closed payer custodian.** The payment is not marked as waiting on that gate.
93. **A `Spend` reduces the cardholder's available balance on the issuer ledger, in the tick the money-moving message is accepted.** The posting moves `customer_funds` to `settlement_funds` for that holder. The correspondent asset transfer may wait. Available balance does not wait for it. A dual-message authorization still holds the authorized amount until the clearing is accepted. An accepted clearing, and an accepted single-message `Spend`, place no pending-debit hold.
94. **An accepted `Withdraw` moves that holder's funds to `settlement_funds` on the issuer ledger, in the acceptance tick.** The issuer profile posts the accepted amount from that holder's `customer_funds` to `settlement_funds`. The holder is the Pop of the `Withdraw`. The `Withdraw` places no hold. Available balance falls with that ledger. When `sd_withdraw_issuer_to_rail` is `paid`, the issuer posts that amount from `settlement_funds` to `withdrawn_funds`. `withdrawn_funds` is a product-wide issuer ledger and opens at `0`. A fee this `Withdraw` takes from that holder's customer funds leaves that ledger when the fee is taken. The customer-funds asset transfer still runs when the rail is paid, and may wait. An unpaid `sd_withdraw_issuer_to_rail` stays unpaid and is retried. This delivery does not reverse an accepted `Withdraw`. This replaces the `Withdraw` half of decisions 71 and 83. Decision 95 retires the earlier sentence that reversed the posting when payment failed for good.

### Rulings after the second delivery review (2026-12-29)

95. **This delivery has no payment that fails for good.** An accepted `Withdraw` is not reversed. An unpaid due payable is retried on the next tick. A closed correspondent, a short settlement claim, a missing receipt, and an operator hold stay in that retry. A later delivery may end a payment and take another action. That later rule is not part of handoff `92`. A settlement demand or an invoice is requested by another party, and the debtor cannot reduce it. A payment need that starts with the paying agent is different: a later rule may let that agent pay what it can. Neither rule is specified here.
96. **An instrument with a balance container keeps `customer_funds` per holder.** The profile declares that ledger, its path contains `{ctx.holder}`, and a posting triggered by `sd_load_rail_to_issuer` credits it from `settlement_funds`. A world that misses any of those is `E_CUSTOMER_FUNDS_LEDGER_INVALID`.
97. **A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row.** Otherwise the `Withdraw` is rejected with `INSUFFICIENT_BALANCE`, and nothing posts. The instrument does not reduce the amount to leave room for the fee. The Pop can load more, or request a smaller amount. Decision 105 has the Pop request the smaller amount. This rejection happens before acceptance. It is not a reversal of an accepted `Withdraw`.
98. **A clearing posts the cleared amount even when that posting drives the holder's `customer_funds` ledger below zero.** The clearing is not refused for that shortfall. Available balance used for a later `Spend` or `Withdraw` is not below zero.
99. **Snapshot `ledgers[]` has one entry per ledger row.** A per-holder ledger carries `holder_id`. A product-wide ledger has `holder_id` null. `net_amount` is the opening amount of that row plus postings into it minus postings out of it.
100. **A vendor side names its product when any role on that side resolves to the product.** `beneficiary_product_role` is one such role. Spec 40 no longer requires that field when another role already names the product.
101. **A fee or a settlement demand that names a product its vendor does not own is `E_INVOICE_PARTY_PRODUCT_INVALID`.** A payable fee with no payer is `E_FEE_PAYER_MISSING`. A vendor with one product may still be named by agent only.
102. **A posting or asset-transfer `trigger_id` that matches no intent, outgoing intent, fee, or settlement demand is `E_FEE_TRIGGER_UNKNOWN`.**
103. **Money-storage validation reports one code, in the order spec 50 states.** That order is the order the loader already uses, with three placements: `E_HOLDER_CONTAINER_INVALID` before `E_CUSTODIAN_INVALID`; an opening claim row reports `E_CLAIM_OPENING_CURRENCY_INVALID` before a negative opening amount; `deposit_opening_balances: null` on a non-custodian stays `E_CONFIG_INVALID`. This replaces the shorter order of decision 89.
104. **The readings of the second delivery review stand**, with `Withdraw` following decision 95. The ledger moves by the posted amount, rounded to `amount_scale_dp`. Same-vendor demands are invoiced per accrued demand. A penalty step with `continue_while_unpaid` false fires once per unpaid episode. A step with that flag true fires again on each recurrence date while the originating aggregate remains unpaid. Recurrence is that later firing. A recurring fixed penalty is a recurrence whose step authors `fixed_amount`: each later fire charges that same fixed amount again. "Once per unpaid episode" means the first charge is one invoice for the episode, not one invoice for each overdue bill. `disabled_counterparties` still lists the counterparty id, and `non_payment_warning` also carries `debtor_product_id`. Sequence `disable_tx` closes the creditor for the debtor product named on the invoice. A routed intent is checked with its instrument. A role that resolves to a product names that product. A creditor is judged on every fee and demand of its bound profile, including a non-payable statement, and a demand with a penalty step also needs a fee receipt. The reading that a failed-for-good `Withdraw` returns its postings does not stand: decision 95 retires that reversal from this delivery.

### Rulings after the third delivery review (2026-12-30)

105. **The Pop sizes its `Withdraw` request so that the amount and its fees fit in available balance.** The request is `available balance × withdrawing share`, floored to `amount_scale_dp`, as before. When that amount plus the fees its acceptance would take from the same `customer_funds` row exceeds available balance, the Pop requests the largest smaller amount, in whole units of `amount_scale_dp`, for which amount plus fees fit. The count stays `active_count × withdrawing share`. When no positive amount fits, the Pop emits no `Withdraw`. The Pop learns the fees from a read-only quote of the issuer's vendor, which counts and prices the same fees as the acceptance check of decision 97. The Pop chooses the amount (ADR-0003). The instrument still accepts or rejects a request whole. No config key is added.
106. **The readings of the third delivery review stand.** The `Withdraw` own ratio at the instrument is `1` or `0`; the partial ratio is retired. `claim_ref` uniqueness is per custodian and holder, so `E_CLAIM_REF_INVALID` applies when one holder declares the same `claim_ref` twice at one custodian. A product-wide ledger opens at `0`; no config field authors another opening amount for it. A product-wide ledger whose path has a context placeholder is one snapshot row, with the first path posted and the totals of every expanded path. A ledger row is listed once a link `opening_balance` opened it or a posting moved it. A settlement demand triggered by a fee is `E_FEE_TRIGGER_UNKNOWN`. A side whose agent is an unknown id, a Pop or `MAL`, and that also names a product, is judged by neither `E_INVOICE_PARTY_PRODUCT_MISSING` nor `E_INVOICE_PARTY_PRODUCT_INVALID`. `E_FEE_PAYER_MISSING` is judged for each product that binds the profile, so a profile no product binds loads.

### Rulings after the owner answers of 2027-01-01

107. **A clearing whose balance-container row cannot cover the cleared amount leaves the current transfer rule in place.** The posting still drives the `customer_funds` ledger, including below zero. The balance-container row and `customer_funds_cash_container` stay non-negative. The transfer fails whole and is not retried. The ledger and the container may then disagree. A later delivery may let an agent rebalance its `customer_funds_container` from its own funds so that settlement obligations can still be met. That rebalance is not part of handoff `92`, and this decision does not name the profile, the field, the holder, the opening amount, the payment source, or the runtime resolution of that movement.
108. **A `Withdraw`-rooted intent that arrives at the instrument again is judged by the `Withdraw` balance rule again.** The shipped `Withdraw` route is the instrument forwarding `Withdraw-Payout` to the funding rail. It needs no confirmation back to the instrument. A world that authors that return keeps the ordinary rule. A later arrival after the amount has left the ledger may be rejected with `INSUFFICIENT_BALANCE`. This delivery adds no exception and no load-time refusal for that route.

### Out of scope

- Non-payment consequences (ADR-0007).
- Actual funding rails in place of the stand-in sink (`unstructured-notes/Funding-Rails-2026-12-24.md`).
- Digital assets, self-custody of digital assets, and equities.
- Interest, overdraft, and a spread of balances within a Pop segment.
- Unlimited correspondent nesting, central-bank accounts, and nostro/vostro books.
- A bank-only insolvency or bail-in mechanic.

## Open questions

None. Questions 8 and 9 of the third delivery review are closed by decisions 107 and 108.

## Consequences

- The engine gets one storage rule: cash the holder keeps, or a claim on a custodian. Pop own funds and instrument balances stop being two unrelated special cases.
- A world can bank the Pops, leave them on cash, or mix both, without a Pop-only container in the executor.
- The shipped world banks 80% of Pop own funds and moves issuer settlement and fee cash to the correspondent, so the claim is visible on both consumer and institutional money.
- Proto-Bank is an ordinary vendor in the shipped world. Replacing it with a modeled bank is a config change.
- A closed, non-operational or out-of-calendar custodian fails a payment the same way any other vendor fails a routed instruction.
- Tradeoff: the first delivery rewrites Pop own funds, issuer payment sources and conservation. Trajectories of the default world change.
- Tradeoff: every payment from a claim now depends on the custodian being able to act that tick.

## Follow-ups

| # | Follow-up | Owner | Status |
|---|---|---|---|
| 1 | Owner review of proposed decisions 5–17 and open questions 1–7 | Project owner | Closed 2026-12-27: decisions accepted with decision 12 withdrawn; questions answered as 18–24 |
| 2 | Numbered-spec update and first-delivery handoff | Architect | Closed 2026-12-27: chapters updated; handoff `92-money-storage-handoff.md` ready |
| 3 | Implementation against handoff `92` | Claude | Stopped 2026-12-27: clarification requested. Decisions 37–52 answer it. Handoff `92` remains the implementation contract. |
| 4 | Claim naming | Project owner | Closed 2026-12-27: custodian names its containers; claim key is holder plus the holder's `claim_ref` (decisions 53–57). |
| 5 | First implementation review | Architect | Closed 2026-12-28: defects stay defects; silent points ruled as decisions 58–70. Remaining holes closed the same day: opening-claim amount, Pop penalty payment, wire `transfer_ids`, World Builder claim ends. |
| 6 | Delivery review | Architect | Open 2026-12-28: handoff `92` is not accepted. Owner ruled decisions 71–81, then 83–108. Decisions 95–104 are implemented in `2d9ea58`. Decisions 107 and 108 close open questions 8 and 9. Decision 105 is not yet implemented. Decision 95 retires payment failure for good from this delivery. The TUI-suite failures of criterion 12 stay deferred. |
