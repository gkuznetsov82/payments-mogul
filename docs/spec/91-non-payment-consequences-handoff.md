# Non-Payment Consequences Handoff

**Status:** Delivered 2026-12-27 (`e97a0dc`). The architect review accepted the delivery after the owner ruled that only overdue invoices count in the unpaid aggregate (ADR-0007 decision 18) and accepted the engine implementation. ADR-0006 is closed. ADR-0007 decisions 1–17 were accepted by the owner on 2026-12-27.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0007 and chapters `31`, `33`, `40`, `50`, `51`, `52` and `60`.

## Problem

An unpaid fee or settlement demand stays open and is retried. The creditor does not warn the debtor, does not charge a penalty, and does not stop serving the party that is late. The operator also cannot disable or enable transactions for one counterparty.

## Scope

- Optional `non_payment_sequence` on each fee contract and each settlement-demand contract.
- Steps `warning`, `penalty` and `disable_tx`, with date policy from `payment_due_date`, optional `overdue_amount`, and authored `text`.
- When both time and amount criteria are present, both must hold.
- Evaluation after the post-step settlement pass.
- Unpaid aggregate per creditor product, contract and debtor, excluding penalty invoices. Only overdue invoices count (ADR-0007 decision 18).
- `warning` emits one `non_payment_warning` message per unpaid episode.
- `penalty` issues a distinct fee invoice: percentage of the unpaid aggregate, fixed amount, or the sum of the two. `continue_while_unpaid` may repeat it while the originating aggregate remains due.
- `disable_tx` closes a per-counterparty gate. It stops the service that creditor delivers to that debtor. Other counterparties continue. `accepting_transact` is unchanged.
- `DisableTx` and `EnableTx` as TUI and API commands against one counterparty.
- Paying the originating aggregate lifts sequence `disable_tx`. `EnableTx` also lifts it. On a later tick the sequence closes the gate again if its conditions still hold.
- Snapshot field `disabled_counterparties`. Reason `COUNTERPARTY_TX_DISABLED`.
- Validation codes in `50`.
- Tests. Release notes. World Builder validate, normalize and analyze accept the new fields.
- Shipped default config and pipeline fixture omit every sequence, so their trajectories stay as they are.

Read first:

- `72-adr/0007-non-payment-consequences.md`
- `31-agents.md` §Non-payment consequences
- `33-transaction-pipeline.md` §Non-payment consequences
- `40-yaml-config.md` fee and settlement-demand `non_payment_sequence`, and §Non-payment consequences
- `50-validation-rules.md` §Non-payment consequences validation set
- `51-api-contract.md` §Example prototype commands
- `52-realtime-ui-protocol.md` §Non-payment consequences
- `60-screen-specs.md` §World / Controls and §View E

## Must not change

- Retry and message rules delivered in handoff `88`.
- Load cadence, funds share, share of wallet, and fee prices.
- ADR-0006 history bounds, history endpoint, and TUI history browse.
- ADR-0008 money storage. Pop own funds, issuer containers and payment sources stay as they are.
- `MAL` remains unaddressable.
- Product-wide `CloseTransacting` / `OpenTransacting`.

## Acceptance criteria

1. A fee or settlement-demand contract with no `non_payment_sequence` never warns, penalizes or disables for non-payment.
2. A `warning` step whose date has been reached, and whose `overdue_amount` is absent or exceeded, emits one `non_payment_warning` with the authored text and the unpaid aggregate. The same step emits no second message on later ticks while that aggregate remains unpaid.
3. When a step authors both a date and `overdue_amount`, the step does not fire if only one of those criteria holds.
4. A `penalty` step issues one fee invoice for the authored percentage of the unpaid aggregate, the fixed amount, or the sum of the two. That invoice does not enter the originating unpaid aggregate and does not start or advance a non-payment sequence.
5. A penalty step with `continue_while_unpaid` true issues a further penalty invoice on its recurrence date while the originating aggregate remains unpaid, and stops after that aggregate is paid. A step with the flag false or omitted issues one penalty invoice per unpaid episode.
6. A `disable_tx` step closes the creditor product's gate for that debtor only. Another debtor of the same creditor continues. `accepting_transact` stays as the operator left it.
7. If a processor disables a past-due issuer, `Spend`, `Return`, their clearing, and `Onboard` that route through that processor for that issuer are refused with `COUNTERPARTY_TX_DISABLED`. A refused clearing stays open and is retried on a later tick.
8. Paying the originating unpaid aggregate lifts sequence `disable_tx`. `EnableTx` also lifts it. If the step's conditions still hold on a later tick, the sequence disables that debtor again.
9. `DisableTx` and `EnableTx` from the TUI and from `POST /command` name `vendor_id`, `product_id` and `counterparty_id`, follow intake-window timing, and do not change `accepting_transact`. A command that names `mal_id` is rejected.
10. `state_snapshot` product entries carry `disabled_counterparties`. The default config and the pipeline fixture still load, author no sequence, and keep their current trajectories. The full test suite passes. Tests cover criteria 1–9. The four `E_NON_PAYMENT_*` codes are returned exactly as written.
11. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and on a fixture that authors a sequence. Release notes record the change. The Agency Boundary Audit of ADR-0003 still passes.

## Out of scope

- ADR-0008 money storage, container types, correspondents, and Proto-Bank.
- Authoring a sequence on the shipped default world.
- Changing fee prices, load cadence, or the funds-share calibration.
- ADR-0006 open questions 1–5.
- Insolvency, offboarding, and actual funding rails.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/91-non-payment-consequences-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

Add optional `non_payment_sequence` on fee and settlement-demand contracts. After the post-step settlement pass, fire `warning`, `penalty` and `disable_tx` from the authored steps. A warning sends one message per unpaid episode. A penalty issues a distinct fee invoice and may recur when `continue_while_unpaid` is true. `disable_tx` stops that creditor's service to that debtor only.

Add `DisableTx` and `EnableTx` for one counterparty in the API and the TUI. Do not change `accepting_transact`. Do not author a sequence on the shipped default config or the pipeline fixture. Do not change money storage, history, load cadence, or fee prices.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
