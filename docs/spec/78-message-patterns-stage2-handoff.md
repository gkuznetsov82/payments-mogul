# Message Patterns Stage 2 Handoff

**Status:** Delivered 2026-12-25 (`3d5f639`). Stage 1 (`77-channel-routing-stage1-handoff.md`) was delivered on 2026-12-25. Rests on **ADR-0005** decisions 16–21, reviewed by the owner on 2026-12-24 (16 changed: refunds follow the channel's pattern).
**Binding level:** Process-binding handoff; behavior is governed by chapters `20`, `30`, `31`, `33`, `40`, `50`, `51`, `52` and `60`.

## Problem

After Stage 1 a spend is one clearing message that both decides the spend and moves the money, on the same day. Real card acceptance is different: the merchant asks for an authorization, the issuer approves and reserves the money, and the merchant clears later. Which pattern applies is decided by the channel, not by the consumer and not by the issuer. Refunds follow the same pattern: at a dual-message channel a refund is authorized, can be declined, and is cleared later.

Stage 2 gives channels a message pattern. A dual-message channel authorizes on the day of the spend or refund and clears after a delay. Capture is the channel's decision. A single-message channel keeps the Stage 1 behavior.

**Stage 2 replaces Stage 1 rules in place** (ADR-0005 decision 8; `CLAUDE.md` "No backward compatibility"). There is no flag that keeps every channel on a single message.

## Scope

- Channel message patterns: `single_message` and `dual_message`, as channel product config.
- Channel messages with reserved ids, and `message_kind` and `root_tick_id` in the intent context.
- Authorization chain, for `Spend` and for `Return`: synchronous, decides the root, moves no money by itself.
- Clearing chain: submitted by the channel in a later tick, from the vendor's `Transact()`.
- Holds at the instrument product; open authorizations at the channel product.
- Authorized counters next to successful counters on every product.
- `root_intent_id` unique per root instance.
- Validation, event and snapshot fields, View A additions.
- Migration of shipped configs, fixtures and tests.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md` (decisions 16–21)
- `33-transaction-pipeline.md` §Stage 2 — message patterns
- `31-agents.md` §Stage 2 contracts — message patterns
- `40-yaml-config.md` §Later stages of ADR-0005: config surface, Stage 2
- `50-validation-rules.md` §Later stages of ADR-0005: validation, Stage 2
- `52-realtime-ui-protocol.md` §Later stages of ADR-0005, Stage 2
- `30-architecture.md` §Tick order for channel-directed spend
- `20-payment-rails.md` §Message pattern by channel
- `60-screen-specs.md` §View A additions by stage of ADR-0005

## Must be retired

- Issuer friction keyed on `root_kind`. It is keyed on `message_kind`.
- A `root_intent_id` that is the same for every instance of a root.
- A channel without a `message_pattern`. The key is required; there is no default pattern.
- A `Return` that travels as one message at a dual-message channel.
- In the default world, money movement and scheme and processor charges on the day of the spend. They move to the clearing.
- Any test that asserts one of the above. Rewrite it, or delete it when the behavior it covered no longer exists.

Do not add a schema value, a config flag, a fallback branch or a shim that keeps any of this reachable.

## Must not change

- `routing_completion_mode: asynchronous` and its resolution. The clearing does not use it.
- Pop `Transact()` demand computation, channel split and `Return` generation.
- Onboarding: Pop to instrument product, outside the pipeline (until Stage 3).
- Acceptance ratio, chained routing, exact matching, context roles and stage order from Stage 1.
- Fee, settlement-demand, invoice, posting and asset-transfer semantics, other than which intent id triggers them.
- Tick lifecycle, agent method order, command and pause semantics.
- Determinism contract: `model.random` stays the sole source of randomness. A clearing makes no draw.
- ADR-0003: the clearing is a derivative of a Pop-emitted root. No profile carries a capture rate or a capture delay.

## Notes on the current engine

Observations from reading `engine/` before Stage 1 was implemented. Stage 1 will have changed some of them. They are orientation, not requirements.

- `PaymentsMogulModel.step()` already calls `Transact()` on vendors before Pops. `VendorAgent.Transact()` does nothing today.
- `root_intent_id` is set to the root profile entry's `intent_id`, so it is the same in every tick.
- `PipelineExecutor._resolve_pending_async` re-checks only the destination's gate when a pending leg falls due.
- `GenericProduct` has `successful_transact_count` and `successful_transact_amount` and no authorized counters.
- `TransactionDetails` carries `intent_id`, `parent_intent_id`, `txn_count`, `amount`, `currency`, `value_date_policy` and `value_date_offset_days`.
- `RetailPaymentCardPrepaid` draws friction with `rng.uniform(min, max)`.

## Acceptance criteria

### Config and validation

1. The default config, with the channel set to `dual_message`, `capture_delay_days: 1`, `capture_rate: 1.0` and the profile entries of `40` §Stage 2, loads with no hard error and none of the warnings of `50` §Stage 2.
2. Each hard-error code in `50` §Stage 2 is returned, exactly as written, by a config that violates only that rule.
3. Each warning code in that set is returned without blocking the run.
4. A `single_message` channel whose profile has `Spend` and `Return` entries produces the Stage 1 quantities: one synchronous chain that decides the spend and moves the money in the same tick.

### Authorization

5. At a `dual_message` channel, with issuer friction fixed at `f`, a `Spend` for `N` transactions and amount `A` in tick `T`:
   - returns `N × (1 − f)` and `A × (1 − f)` to the Pop as successful, in tick `T`,
   - adds that quantity to the authorized counters of the channel, acquirer, scheme, processor and issuer products,
   - changes no successful counter in tick `T`,
   - runs no rule that is triggered by a clearing intent id in tick `T`,
   - raises the issuer product's `held_amount` by `A × (1 − f)`,
   - leaves one open authorization at the channel with `capture_due_tick = T + capture_delay_days`.
6. That `Spend` produces five `transaction_intent_event`s with `message_kind = authorization` and one `root_intent_id`: the root at the channel, then one forwarded intent per hop.
7. With transacting closed on any product of the route, the `Spend` fails at the channel in tick `T`. No authorized counter, hold or open authorization is recorded.
8. A dual-message `Spend` consumes the same number of pseudo-random draws, in the same order, as a Stage 1 `Spend`.

### Clearing

9. In tick `T + capture_delay_days`, before any Pop transacts, the channel submits one clearing chain for the authorization of criterion 5:
   - quantity is the authorized quantity × `capture_rate`,
   - the successful counters of all five products rise by that quantity,
   - rules triggered by clearing intent ids run with that quantity, with accrual dates of the clearing tick,
   - the issuer's `held_amount` falls by the full authorized amount,
   - the open authorization is closed.
10. The clearing produces five `transaction_intent_event`s with `message_kind = clearing`, the `root_intent_id` and `root_tick_id` of the authorization, and the authorized quantity it closes. It produces no `action_outcome`.
11. With `capture_rate: 0.8`, the cleared quantity is 80% of the authorized quantity and the hold is still released in full.
12. With `capture_rate: 0`, the clearing releases the hold and closes the authorization; no successful counter changes and no rule runs.
13. With transacting closed on a product of the route in the clearing tick:
    - nothing is committed on any product,
    - `rejected` events carry the reason,
    - the authorization stays open and is submitted again in each following tick,
    - after the gate reopens it clears exactly once.
14. Two runs that differ only in `capture_rate` and `capture_delay_days` have identical authorization series. A clearing makes no pseudo-random draw.
15. Closing transacting on the channel product itself holds back its clearing submissions until it is reopened.

### Returns and correlation

16. At a `dual_message` channel, a `Return` is generated in the tick of the `Spend`, for authorized `Spend` × `refund_to_purchase_ratio`. In that tick it travels as `Return-Authorization`:
    - five `transaction_intent_event`s with `root_kind = Return` and `message_kind = authorization`,
    - the Pop receives the authorized refund quantity,
    - no hold is opened, no transact counter changes, and no rule triggered by a refund clearing id runs.
17. In tick `T + capture_delay_days` the channel submits `Return-Clearing` for the full authorized refund quantity, whatever the `capture_rate`. Rules triggered by refund clearing ids run then, and the open authorization is closed. A closed gate defers it as in criterion 13.
18. A refund authorization is never reduced by friction. With transacting closed on any product of its route, the instrument included, it is rejected in the tick of the `Return`, the Pop sees the failure, and no clearing follows.
19. At a `single_message` channel a `Return` is one `financial` chain in its own tick, stopped only by gates.
20. Two `Spend`s of the same Pop, instrument and channel in different ticks have different `root_intent_id`s. An authorization and its clearing share one.

### Determinism and observability

21. Same seed, same config, same command stream gives an identical trajectory, including with two Pops, one `single_message` and one `dual_message` channel, and a capture delay above one tick.
22. Open authorizations and holds survive pause, resume and next-day. A config reload with world restart clears them.
23. Events and snapshots carry the fields in `52` §Stage 2.
24. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

25. `configs/prototype_v3_runtime_example.yaml` is changed in place to match criterion 1. In it, the issuer's customer-funds debit and cardholder fee, the scheme's fee and settlement demand, and the processor's fee are triggered by clearing intent ids; the refund-side rules are triggered by refund clearing intent ids.
26. `tests/fixtures/v3_pipeline_full.yaml` is changed in place and covers both patterns.
27. No shipped file, test or engine path depends on retired behavior (see "Must be retired"). The full test suite passes.
28. The TUI renders the migrated world without errors and shows the Stage 2 additions of `60` §View A additions.
29. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture.
30. Tests cover criteria 1–24.
31. `CLAUDE.md` is updated: the new codes in the error table and any change to the module layout.
32. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Authorization expiry, reversals, partial or multiple captures, capture above the authorized amount.
- Refunds based on cleared rather than authorized spend.
- Friction on refund authorizations; holds or pending credits for refunds; a capture rate for refunds.
- Spend limited by balance. Holds are recorded in Stage 2 and start to limit spending in Stage 3.
- `Load`, `Withdraw`, own funds and balances (Stage 3, handoff `79`).
- `MAL` (Stage 4, handoff `80`) and share of wallet (Stage 5, handoff `81`).
- ATM and QR channels in the default world. The classes and patterns support them; the prototype world keeps one merchant channel.
- Working-day rules for clearing.
- Interchange, merchant discount, and settlement between Rest-of-World sinks.
- Renaming `v3_runtime` or introducing any schema gate.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
