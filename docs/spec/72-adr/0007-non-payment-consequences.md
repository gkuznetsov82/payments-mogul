# ADR 0007: Non-Payment Consequences

- **Status:** Accepted
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (settlement parties and gates)
- **Acceptance:** Parked by the owner on 2026-12-27, then reopened the same day. The owner accepted decisions 1–7, added decisions 8–10, answered the five open questions as decisions 11–15, accepted derived decisions 16–17, and kept money storage out of this ADR. ADR-0006 closed the same day. Handoff `91` was delivered the same day (`e97a0dc`). The owner then ruled that only overdue invoices count in the unpaid aggregate (decision 18) and accepted the engine implementation. Numbered chapters carry the contract.

## Context

An unpaid fee or settlement demand stays open and is retried. The creditor does not warn the debtor, and does not stop serving the party that is late. The owner asked for tiered consequences: a reminder of the aggregate amount owed, a warning of when service will cease, and a stop of transactions for the late party. A processor may wait longer than a scheme. A scheme may also act when the overdue amount exceeds a threshold.

Money storage is a separate later discussion. It is not part of this ADR.

## Decision

### Owner decisions (2026-12-27)

1. **Non-payment consequences are their own ADR.**
2. **A service stop applies only to the party that is late.** Other counterparties of the same creditor continue.
3. **The creditor authors the sequence** on each fee contract and each settlement-demand contract it issues. Each step has `event_type`, a date policy and offset counted from `payment_due_date`, and `text`. Optional `overdue_amount` makes the step fire only when the unpaid aggregate owed to that creditor on that contract is above the threshold. Allowed `event_type` values are `warning`, `penalty` and `disable_tx`.
4. **`warning` sends one message** with the configured text and the aggregate amount still owed. The same step does not send that message again on later ticks.
5. **`disable_tx` stops the creditor accepting further transactions for that debtor only.** The product-wide `accepting_transact` gate stays the operator's control and is not flipped by this sequence.
6. **Paying the overdue aggregate lifts `disable_tx`** and allows that debtor's transactions again.
7. **The sequence uses the existing date-policy tokens**, including `next_working_day_plus_x`.
8. **The TUI can issue `DisableTx` and `EnableTx` against one counterparty.** Both are executable control commands. They name the creditor product and the counterparty. They change the same per-counterparty gate as sequence `disable_tx`. They do not flip product-wide `accepting_transact`. They follow the existing intake-window timing of other agent commands.
9. **`penalty` is a non-payment consequence.** When the step fires it generates another fee invoice from that creditor to that debtor.
10. **A penalty amount is a percentage of the unpaid amounts, a fixed amount, or the sum of the two.** The creditor authors which of those three forms the step uses.
11. **`disable_tx` stops the service the invoicing creditor delivers to the late debtor.** If the issuer's processor stops for a past-due issuer, everything that routes through that processor for that issuer stops. The same rule applies to any other creditor: the stop covers the service that creditor provides to that debtor.
12. **When a step has both a time criterion and an amount criterion, both must be true** before the step fires.
13. **The operator may lift `disable_tx` with `EnableTx`.** If the sequence fires again, that debtor is disabled again.
14. **Penalty invoices stay distinct.** They do not enter the unpaid aggregate, and they do not start or advance a non-payment sequence.
15. **A penalty step authors whether it continues to fire** while the originating unpaid amount remains due. One authored use is a monthly interest charge for as long as that amount remains due.
16. **After `EnableTx`, a `disable_tx` step fires again on a later tick** when its time and amount conditions still hold. That is how the sequence disables the debtor again. **Accepted by the owner 2026-12-27.**
17. **A continuing penalty uses the existing date-policy tokens for its recurrence**, counted from the previous penalty fire or from `payment_due_date` as the step authors. Recurrence stops when the originating unpaid aggregate is paid. The penalty invoices themselves stay outside that aggregate (decision 14). **Accepted by the owner 2026-12-27.**
18. **Only overdue invoices count in the unpaid aggregate.** An unpaid payable invoice whose `payment_due_date` has not been reached is outside the aggregate. It neither starts an episode nor keeps one open. **Ruled by the owner 2026-12-27.**
19. **When the debtor is a vendor, the unpaid aggregate, the penalty, and sequence `disable_tx` are per debtor product.** A fixed penalty fires once per unpaid episode of that product. Operator `DisableTx` still names a vendor or a Pop. **Ruled by the owner 2026-12-29.**

### Out of scope

- Money storage, container types, correspondents, and Proto-Bank. Those are taken on separately.

## Handoff

`91-non-payment-consequences-handoff.md` was delivered on 2026-12-27 (`e97a0dc`). The owner accepted the engine implementation and ruled decision 18 the same day.

## Open questions

None.

## Consequences

- A late issuer can lose processing or scheme access while other issuers continue.
- The operator sees one warning per step, with the amount owed, before service stops.
- The operator can disable or enable transactions for one counterparty from the TUI.
- A late party can receive a further fee invoice as a penalty, once or on a continuing schedule.
- Counterparty suspension is a new gate. It is not `CloseTransacting`.
- Penalty invoices are payable on their own and do not feed the next non-payment step.
