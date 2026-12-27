# ADR 0007: Non-Payment Consequences

- **Status:** Parked
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (settlement parties and gates)
- **Acceptance:** Parked by the owner on 2026-12-27, to be discussed separately. It is not part of closing ADR-0005. No handoff is ready.

## Context

An unpaid fee or settlement demand stays open and is retried. The creditor does not warn the debtor, and does not stop serving the party that is late. The owner asked for tiered consequences: a reminder of the aggregate amount owed, a warning of when service will cease, and a stop of transactions for the late party. A processor may wait longer than a scheme. A scheme may also act when the overdue amount exceeds a threshold.

This ADR is parked. It is not part of closing ADR-0005.

## Decision

### Draft for the later discussion

The owner has not closed decisions on this ADR.

1. **Non-payment consequences are their own ADR.**
2. **A service stop applies only to the party that is late.** Other counterparties of the same creditor continue.

### Architect-derived decisions (await owner review)

3. **The creditor authors the sequence** on each fee contract and each settlement-demand contract it issues. Each step has `event_type`, a date policy and offset counted from `payment_due_date`, and `text`. Optional `overdue_amount` makes the step fire only when the unpaid aggregate owed to that creditor on that contract is above the threshold.
4. **`warning` sends one message** with the configured text and the aggregate amount still owed. The same step does not send that message again on later ticks.
5. **`disable_tx` stops the creditor accepting further transactions for that debtor only.** The product-wide `accepting_transact` gate stays the operator's control and is not flipped by this sequence.
6. **Paying the overdue aggregate lifts `disable_tx`** and allows that debtor's transactions again.
7. **The sequence uses the existing date-policy tokens**, including `next_working_day_plus_x`.

## Open questions

1. Which roots stop under `disable_tx`: `Spend` and its clearing only, or also `Load`, `Withdraw` and `Onboard` when the late party is the issuer.
2. Whether a scheme threshold and a time step can both be present, and whether either one alone is enough to disable.

## Consequences

- A late issuer can lose processing or scheme access while other issuers continue.
- The operator sees one warning per step, with the amount owed, before service stops.
- Counterparty suspension is a new gate. It is not `CloseTransacting`.
