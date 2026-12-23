# Channel Routing Stage 1 Handoff

**Status:** Ready for implementation. **ADR-0005** was accepted on 2026-12-23.
**Binding level:** Process-binding handoff; behavior is governed by chapters `20`, `30`, `31`, `33`, `40`, `50` and `52`.

## Problem

The running world sends consumer spend from the Pop to the issuer, and the issuer pushes it outward to the scheme and processor. There is no acceptance side. **ADR-0005** reverses the direction: the Pop spends at a channel, and the spend reaches the issuer through acquirer, scheme and processor.

Stage 1 delivers that topology with a single clearing message. Authorization (Stage 2, handoff `78`), funding intents with balances (Stage 3, `79`), `MAL` — Market At Large (Stage 4, `80`) and share of wallet (Stage 5, `81`) are separate handoffs, delivered in that order after this one.

**The old path is retired, not preserved** (ADR-0005 decision 8; `CLAUDE.md` "No backward compatibility"). There is no schema gate, no flag and no second code path. A Pop no longer transacts with an instrument product under any config.

## Scope

For every config, with no gate:

- Pop channel links and channel-directed `Spend` / `Return`.
- Intent context on every intent.
- Exact incoming-intent matching and chained routing to any depth.
- Acceptance ratio along the synchronous path, with one accepted quantity for the path and for the Pop.
- Context-resolved role references.
- Product class `SinkChannelProduct`; upstream friction on `RetailPayment-Card-Prepaid`.
- Load-time validation, including the static route walk.
- Event and snapshot fields.
- Removal of the retired path from the engine.
- Migration of shipped configs, fixtures and tests to the new model.

Read first:

- `72-adr/0005-channel-directed-spend-and-scheme-mediated-routing.md`
- `33-transaction-pipeline.md` §Channel-directed spend and chained routing (ADR-0005)
- `31-agents.md` §Channel-directed spend contracts (ADR-0005)
- `40-yaml-config.md` §Channel-directed spend extension
- `50-validation-rules.md` §Channel-directed spend validation set
- `52-realtime-ui-protocol.md` §Channel-directed spend fields (ADR-0005)
- `30-architecture.md` §Tick order for channel-directed spend
- `20-payment-rails.md` §Consumer card rail

## Must be retired

- A Pop's transact call on an instrument product. `HandleTransactFromPop` on an instrument product for spend has no caller and no supported behavior.
- Root intents originating at the issuer product, and the issuer as the start of routing toward scheme and processor.
- Matching of purchase and refund contracts by the substring `refund`.
- All-or-nothing gating of synchronous legs.
- Any test that asserts one of the above. Rewrite it against the new model, or delete it when the behavior it covered no longer exists.

Do not add a schema value, a config flag, a fallback branch or a shim that keeps any of this reachable.

## Must not change

- Allowed values of `pipeline_schema_version` (`v2_foundations`, `v3_runtime`). No new value is added.
- `scenario.id` (`prototype_vendor_pop_v1`).
- Onboarding: Pop to instrument product, outside the pipeline, as today.
- Fee, settlement-demand, invoice, posting, asset-transfer and value-date semantics, other than who triggers them and how payers and debtors are named.
- Tick lifecycle, agent method order, command semantics, pause semantics.
- Determinism contract: `model.random` stays the sole source of randomness.
- ADR-0003: no pipeline module originates a `Spend` or a `Return`, and no pipeline profile carries a behavior coefficient.

## Notes on the current engine

Observations from reading `engine/`, offered as orientation. They are not requirements.

- `PipelineExecutor._commit_sync_leg` runs the destination's stages but does not forward the destination's own `transaction_intents[]`. Only the first hop is committed.
- `PipelineExecutor._plan_sync_leg` recurses into every `transaction_intents[]` entry of the destination, not only the one matching the incoming intent.
- `PipelineExecutor._process_outcome` pairs a Pop outcome with a profile entry by the substring `refund` in `intent_id`.
- `SinkProduct.transact_product` rejects all Pop traffic.
- `engine/pipeline/executor.py`, `engine/pipeline/invoices.py`, `engine/agents/pop.py` and `engine/config/models.py` each contain logic keyed on the word `refund`.
- `GenericProduct.transact_product_from_upstream` applies no friction.
- The Pop's outcome is recorded during `Transact()`, before routing runs after the step. A root intent can be rejected by a synchronous leg while the Pop outcome and product counters record success.
- `RoleResolver` resolves only keys of `entity_roles`; its placeholder pattern does not admit dotted names.
- Sink balance rules are keyed on `product_class == "SinkProduct"` in the loader and the executor.
- Files that load shipped configs: `engine/api/server.py` (default `configs/prototype_v3_runtime_example.yaml`), `tests/test_config.py`, `tests/test_engine.py`, `tests/test_v2_foundations.py` and `tests/test_world_builder.py` (`configs/prototype_v0.yaml`, `configs/prototype_v2_foundations_example.yaml`, the two `configs/invalid_*.yaml`), `tests/test_pipeline.py` and `tests/test_world_builder.py` (`tests/fixtures/v3_pipeline_full.yaml`).

## Acceptance criteria

### Config and validation

1. A config equal to the `40` §Stage 1 example, completed with the fields that section says are kept from today's `configs/prototype_v3_runtime_example.yaml`, loads with no hard error and none of the warnings of `50` §Channel-directed spend validation set.
2. Each hard-error code in `50` §Channel-directed spend validation set is returned, exactly as written, by a config that violates only that rule.
3. Each warning code in that set is returned without blocking the run.
4. A config with no `pipeline` section, one channel and one channel link loads with `W_SPEND_ROUTE_MISSES_INSTRUMENT`. Its `Spend` is accepted and recorded at the channel, and the instrument product records no transaction.

### Routing

5. One accepted `Spend` produces exactly five `transaction_intent_event`s sharing one `root_intent_id`: the root at the channel, then one forwarded intent each to acquirer, scheme, processor and issuer, all `executed`.
6. `Return` produces the equivalent five events over the refund intent ids.
7. An `intent_id` that merely contains `refund` gets no special treatment; only exact matches route.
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
21. The Pop makes no transact call on an instrument product, under any config. A Pop without channel links generates no `Spend` and no `Return`.

### Determinism and observability

22. Same seed, same config, same command stream gives an identical trajectory, including with two Pops, two instruments and two channels.
23. Events and snapshots carry the fields in `52` §Channel-directed spend fields.
24. Counts are integers and amounts are at `amount_scale_dp` on every new field.

### Delivery

25. `configs/prototype_v3_runtime_example.yaml` is rewritten in place to match criterion 1. It stays the server default. No parallel example file is added.
26. `tests/fixtures/v3_pipeline_full.yaml` is rewritten in place to the new topology.
27. Every other YAML file under `configs/` (outside `configs/reference/`) and `tests/fixtures/` is migrated to the new model when a remaining test needs it, and deleted otherwise. Files kept as invalid samples fail only for the reason they are named after.
28. No shipped file, test or engine path depends on retired behavior (see "Must be retired"). The full test suite passes.
29. The existing TUI views render the migrated world without errors. New UI affordances are out of scope.
30. World Builder `validate`, `normalize` and `analyze` succeed on the migrated default config and fixture. Context references and channel links are not reported as unresolved references.
31. Tests cover criteria 1–24.
32. `CLAUDE.md` is updated: the new codes in the error table, the extended `E_INVALID_PRODUCT_CLASS` set, and the module layout including the config list.
33. Release notes include the Agency Boundary Audit entry required by ADR-0003.

## Out of scope

- Authorization and clearing as separate messages (Stage 2).
- `Load`, `Withdraw`, `Offboard`, pop own funds and instrument balances, lifecycle intents in the pipeline, removal of seeded balances (Stage 3).
- `MAL`, the terminal sink (Stage 4), and multi-provider share of wallet (Stage 5).
- Interchange, merchant discount, and settlement between Rest-of-World sinks.
- Acceptance by scheme brand.
- World Builder graph edges and drill-down for channel links and context roles, beyond criterion 30.
- Rewriting older spec narrative that still describes the retired path. It is marked superseded; the architect rewrites it (ADR-0005 follow-up 7).
- Renaming `v3_runtime` or introducing any schema gate. Held back until the first release.
- New scenario ids.

## Escalation

If the specs conflict, or a criterion cannot be met without a behavior the specs do not describe, stop and return a clarification request that names the chapter and section. Do not resolve it in code.
