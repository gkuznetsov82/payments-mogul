# Channel Routing Stage 1 Handoff

**Status:** Draft — blocked. Not ready for implementation until **ADR-0005** is Accepted.
**Binding level:** Process-binding handoff; behavior is governed by chapters `20`, `30`, `31`, `33`, `40`, `50` and `52`.

## Problem

The running world sends consumer spend from the Pop to the issuer, and the issuer pushes it outward to the scheme and processor. There is no acceptance side. **ADR-0005** reverses the direction: the Pop spends at a channel, and the spend reaches the issuer through acquirer, scheme and processor.

Stage 1 delivers that topology with a single clearing message. Authorization (Stage 2) and funding intents with balances (Stage 3) are separate handoffs.

## Scope

Everything gated by `pipeline_schema_version: v5_runtime`:

- Pop channel links and channel-directed `Spend` / `Return`.
- Intent context on every intent.
- Exact incoming-intent matching and chained routing to any depth.
- Acceptance ratio along the synchronous path, with one accepted quantity for the path and for the Pop.
- Context-resolved role references.
- Product class `SinkChannelProduct`; upstream friction on `RetailPayment-Card-Prepaid`.
- Load-time validation, including the static route walk.
- Event and snapshot fields.
- A `v5_runtime` example config and test fixture.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md`
- `33-transaction-pipeline.md` §Channel-directed spend and chained routing (`v5_runtime`)
- `31-agents.md` §Channel-directed spend contracts (`v5_runtime`)
- `40-yaml-config.md` §v5 runtime extension
- `50-validation-rules.md` §`v5_runtime` validation set
- `52-realtime-ui-protocol.md` §Channel-directed spend fields (`v5_runtime`)
- `30-architecture.md` §Tick order under `v5_runtime`
- `20-payment-rails.md` §Consumer card rail

## Must not change

- Behavior of any config that declares `v3_runtime` or `v2_foundations`, or that has no `pipeline` section. Existing fixtures and tests pass unmodified.
- Tick lifecycle, agent method order, command semantics, pause semantics.
- Determinism contract: `model.random` stays the sole source of randomness.
- ADR-0003: no pipeline module originates a `Spend` or a `Return`, and no pipeline profile carries a behavior coefficient.

## Notes on the current engine

Observations from reading `engine/`, offered as orientation. They are not requirements.

- `PipelineExecutor._commit_sync_leg` runs the destination's stages but does not forward the destination's own `transaction_intents[]`. Only the first hop is committed.
- `PipelineExecutor._plan_sync_leg` recurses into every `transaction_intents[]` entry of the destination, not only the one matching the incoming intent.
- `PipelineExecutor._process_outcome` pairs a Pop outcome with a profile entry by the substring `refund` in `intent_id`.
- `SinkProduct.transact_product` rejects all Pop traffic.
- `GenericProduct.transact_product_from_upstream` applies no friction.
- The Pop's outcome is recorded during `Transact()`, before routing runs after the step. A root intent can be rejected by a synchronous leg while the Pop outcome and product counters record success.
- `RoleResolver` resolves only keys of `entity_roles`; its placeholder pattern does not admit dotted names.
- Sink balance rules are keyed on `product_class == "SinkProduct"` in the loader and the executor.

## Acceptance criteria

### Config and validation

1. A config equal to the `40` §v5 Stage 1 example, completed with the unchanged fields of `configs/prototype_v3_runtime_example.yaml`, loads with no hard error.
2. Each hard-error code in `50` §`v5_runtime` validation set is returned, exactly as written, by a config that violates only that rule.
3. Each warning code in that set is returned without blocking the run.
4. Every `v5_runtime`-only surface used under `v3_runtime` returns `E_SCHEMA_VERSION_FEATURE_MISMATCH`.

### Routing

5. One accepted `Spend` produces exactly five `transaction_intent_event`s sharing one `root_intent_id`: the root at the channel, then one forwarded intent each to acquirer, scheme, processor and issuer, all `executed`.
6. `Return` produces the equivalent five events over the refund intent ids.
7. Under `v5_runtime`, an `intent_id` that merely contains `refund` gets no special treatment; only exact matches route.
8. A route deeper than the Stage 1 example (a test fixture with one extra sink hop) is forwarded and committed end to end.

### Acceptance ratio

9. With issuer friction fixed at `f` (`min == max`), a `Spend` for `N` transactions and amount `A`:
   - returns `N × (1 − f)` and `A × (1 − f)` to the Pop as successful,
   - commits that same quantity on the channel, acquirer, scheme, processor and issuer products,
   - reports that same quantity on all five intent events.
10. The Pop's `action_outcome` and the root `transaction_intent_event` agree in count, amount and status in every tick.
11. Closing transacting on the **processor** product makes the `Spend` fail at the channel in the same tick:
    - Pop outcome is `failure`,
    - reason is `SYNC_SUBDEP_FAILED:` followed by the processor's reason,
    - no product counter changes and no fee, demand, posting or transfer is emitted anywhere on the route.
12. The same holds, each in turn, for the acquirer, the scheme and the issuer; closing the channel itself fails the root with the channel's own reason.
13. `Return` is never reduced by issuer friction and is stopped only by gates.

### Context roles and stages

14. Scheme fee, scheme settlement demand and processor fee name the issuer as payer or debtor through `ctx.instrument`, with both agent and product identity on the emitted events. Neither sink binds a payer role.
15. With a second issuer product in a test fixture (same scheme, same processor, its own Pop), each issuer is billed only for its own volume, and receivable ledgers are separate per issuer.
16. The issuer's customer-funds debit and its cardholder fee are triggered by the intent that arrives from the processor.
17. Stages of a product run after the stages of the products it routed to.

### Pop behavior

18. A Pop with `spend_share` `0.6` and `0.4` on two accepting channels sends 60% and 40% of its spend demand to them.
19. A Pop whose second channel does not accept its instrument sends nothing to that channel and does not redistribute the share.
20. `Return` volume equals accepted `Spend` × `refund_to_purchase_ratio` for the same instrument and channel in the same tick.
21. Under `v5_runtime` the Pop makes no transact call on an instrument product.

### Determinism and observability

22. Same seed, same config, same command stream gives an identical trajectory, including with two Pops, two instruments and two channels.
23. Events and snapshots carry the fields in `52` §Channel-directed spend fields.
24. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

25. `configs/prototype_v5_stage1_example.yaml` exists and matches criterion 1.
26. The server loads that file by default, and the existing TUI views render the `v5_runtime` world without errors. New UI affordances are out of scope.
27. `configs/prototype_v3_runtime_example.yaml` and `tests/fixtures/v3_pipeline_full.yaml` are unchanged and still pass their tests.
28. Tests cover criteria 1–24.
29. `CLAUDE.md` is updated: the new codes in the error table, the extended allowed sets, and the module layout if it changed.
30. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Authorization and clearing as separate messages (Stage 2).
- `Load`, `Withdraw`, `Offboard`, pop own funds and instrument balances, lifecycle intents in the pipeline, removal of seeded balances (Stage 3).
- `MAL`, the terminal sink (not staged yet).
- Interchange, merchant discount, and settlement between Rest-of-World sinks.
- Acceptance by scheme brand.
- World Builder graph support for channel links and context roles. It must still load `v5_runtime` configs through the shared validators.
- New scenario ids.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
