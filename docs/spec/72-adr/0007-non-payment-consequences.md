# ADR 0007: Non-Payment Consequences

- **Status:** Proposed
- **Date:** 2026-12-27
- **Builds on:** ADR-0005 (settlement parties and gates)
- **Acceptance:** Parked by the owner on 2026-12-27, then reopened the same day. The owner accepted decisions 1–7, added decisions 8–10, and kept money storage out of this ADR. No handoff is ready. Numbered chapters stay unchanged until that handoff.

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

### Out of scope

- Money storage, container types, correspondents, and Proto-Bank. Those are taken on separately.

## Open questions

1. Which roots stop under `disable_tx`: `Spend` and its clearing only, or also `Load`, `Withdraw` and `Onboard` when the late party is the issuer.
2. Whether a scheme threshold and a time step can both be present, and whether either one alone is enough to disable.
3. Whether operator `EnableTx` lifts a sequence `disable_tx` while the overdue aggregate is still unpaid, and whether the sequence then applies `disable_tx` again.
4. Whether a penalty invoice itself enters the non-payment sequence of the same contract.
5. Whether a penalty step fires once per unpaid episode, or again on later ticks while the amount remains unpaid.

## Consequences

- A late issuer can lose processing or scheme access while other issuers continue.
- The operator sees one warning per step, with the amount owed, before service stops.
- The operator can disable or enable transactions for one counterparty from the TUI.
- A late party can receive a further fee invoice as a penalty.
- Counterparty suspension is a new gate. It is not `CloseTransacting`.
