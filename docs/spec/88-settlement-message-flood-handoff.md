# Settlement Message Flood Handoff

**Status:** Delivered 2026-12-27 (`b1aeb51`). Owner ruling 2026-12-27 on review note `87`. First of the two handoffs that closed ADR-0005.
**Binding level:** Process-binding handoff; behavior is governed by ADR-0005 decision 48 and chapters `33`, `40` and `52`.

## Problem

A payable that cannot be paid is retried in every round of the post-step pass, and each failed attempt emits a critical message. The default world's issuers also open with no fee money, so those invoices start failing once the first monthly fees fall due.

## Scope

- A payable that failed in the post-step pass is attempted again in a later round of that pass only when its source container balance is higher than at the failure.
- `insufficient_funds`, `missing_container_mapping` and `autopay_skipped_hold` are emitted when the condition first holds for the invoice, and again only when the reason or the residual changes, or the item leaves that condition.
- Every payment attempt still emits its `settlement_resolution_event`.
- Each issuer's `own_funds_container` in the default config and the pipeline fixture opens at `15000.00`.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` decision 48
- `33-transaction-pipeline.md` §Stage 5 — Settlement of funding and of `MAL`
- `52-realtime-ui-protocol.md` §Message and action acknowledgement contract
- `40-yaml-config.md` §Stage 3 — issuer-directed intents and balances

## Must not change

- The repeating pass, the payment order, and decision 44.
- Share of wallet, load cadence, and fee prices.
- The TUI. The Messages bound is ADR-0006 Stage 1, handoff `82`.
- `debug_history_max_ticks`. Open obligations stay a snapshot concern of handoff `83`.

## Acceptance criteria

1. A fee invoice that fails for insufficient funds in the first round of a tick is not attempted again in a later round of that tick, and produces one `insufficient_funds` message for that tick.
2. The same invoice, still unpaid and still short by the same residual, produces no new `insufficient_funds` message on the next tick. Its failed attempts still appear as `settlement_resolution_event`s.
3. If the residual or the failure reason changes, one new message is emitted.
4. A payable that failed in an earlier round is attempted again in a later round of the same pass when its source container was credited in between, and can be paid in that pass.
5. A `same_day` load still settles both legs in the tick that accepted it.
6. Each issuer in `configs/prototype_v3_runtime_example.yaml` opens `own_funds_container` at `15000.00`. Fees are still paid from that container.
7. The full test suite passes. Tests cover criteria 1–6.
8. Release notes record the change. The Agency Boundary Audit of ADR-0003 still passes.

## Out of scope

- Load cadence and the funds-share calibration (handoff `89`).
- Bounding the TUI message list (handoff `82`).
- ADR-0006 and ADR-0007.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.

## Prompt for Claude

Implement `docs/spec/88-settlement-message-flood-handoff.md`. Read `CLAUDE.md` and the chapters listed under Read first before changing code.

A payable that failed in the post-step pass is attempted again in a later round of that pass only when its source container balance is higher than at the failure. Emit `insufficient_funds`, `missing_container_mapping` and `autopay_skipped_hold` when the condition first holds for the invoice, and again only when the reason or the residual changes, or the item leaves that condition. Keep a `settlement_resolution_event` on every attempt.

Open each issuer's `own_funds_container` at `15000.00` in the default config and the pipeline fixture. Do not change load cadence, fee prices, or the TUI.

Commit the work to `main` and push `origin/main`. If a criterion needs behavior these specs do not describe, stop and name the chapter and section.
