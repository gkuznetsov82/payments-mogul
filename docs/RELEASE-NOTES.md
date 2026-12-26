# Release Notes

Release notes are kept per delivered stage. Every entry carries the **Agency
Boundary Audit** required by `docs/spec/72-adr/0003-agent-owned-intent-generation-and-release-audit.md`;
a stage is not delivered while any audit check fails.

---

## ADR-0005 Stage 1 — Channel-directed spend and scheme-mediated routing

**Handoff:** `docs/spec/77-channel-routing-stage1-handoff.md` (ADR-0005, accepted 2026-12-23).
**Delivered:** 2026-12-25.

### What changed

- The Pop spends at a **channel** (`SinkChannelProduct`) with an instrument it
  holds. The spend travels channel → acquirer → scheme → processor → issuer as
  one synchronous, same-day clearing chain. The pop→issuer transact path is
  retired for every config; there is no schema gate and no fallback.
- `world.pops[].channel_links[]` (channels used, with `spend_share`) joins
  `product_links[]` (instruments held). `Spend` and `Return` are the fixed
  Pop-emitted root ids.
- Every intent carries an **intent context** (root kind, pop, instrument,
  origin, upstream). Profiles may name parties through `ctx.instrument`,
  `ctx.instrument.<role>`, `ctx.upstream` and `ctx.origin`; the scheme and
  processor bill whichever issuer's card was used.
- **Chained routing** with exact `intent_id` matching to any depth. The
  `refund` substring convention is retired.
- **Acceptance ratio** along the synchronous path replaces all-or-nothing
  gating: one accepted quantity is committed on every product of the route and
  returned to the Pop, so Pop outcome and root intent always agree. A closed
  product anywhere on the route fails the spend at the channel in the same tick
  (`SYNC_SUBDEP_FAILED:<reason>`).
- `root_intent_id` is unique per root instance (tick, Pop, instrument, origin,
  root kind).
- New validation set (spec 50): ten hard codes, three warnings, and a static
  route walk with cycle detection.
- Shipped configs and the test fixture were migrated in place
  (`configs/prototype_v3_runtime_example.yaml` stays the server default).

### Known Stage 1 simplifications (replaced by later stages)

- Single clearing message; no authorization (Stage 2).
- Seeded customer funds; no `Load` / `Withdraw`; spend is not limited by
  balances (Stage 3).
- No `MAL` and no share of wallet (Stages 4 and 5).
- A `Spend` whose route does not reach the instrument is still accepted at the
  channel (`W_SPEND_ROUTE_MISSES_INSTRUMENT`); Stage 3 rejects it.

### Agency Boundary Audit (ADR-0003)

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | **Static boundary**: no pipeline module contains intent-generation behavior rules (ratios, synthetic intent creation, behavior branching). | Pass | `engine/pipeline/executor.py` only routes roots it receives from `VendorAgent.handle_transact_from_pop`; it reads no Pop knob (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_executor_has_no_intent_synthesis`). The `refund` substring branch was removed. |
| 2 | **Contract**: Pop contract sections remain the sole authority for intent generation. | Pass | `31-agents.md` §GenericPop (channel-directed) defines `Spend` / `Return` generation; routing config only relabels (ADR-0005 §Reading of ADR-0003). |
| 3 | **Config**: behavior-generation knobs sit under Pop config; pipeline config carries no behavior coefficients. | Pass | `refund_to_purchase_ratio`, `daily_active`, `daily_transact_*`, `channel_links[].spend_share` live on `world.pops[]`. `TransactionIntentConfig` keeps `extra="forbid"` and `E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN` (`tests/test_pipeline.py::test_adr0003_static_boundary_pipeline_models_forbid_behavior_fields`, `::test_v4_pipeline_source_volume_ratio_field_rejected`). |
| 4 | **Test**: tests demonstrate Pop-originated intent generation and pipeline non-generation. | Pass | `tests/test_channel_routing.py::test_pop_never_addresses_an_instrument_for_spend_and_no_links_means_no_spend`, `::test_return_volume_equals_accepted_spend_times_ratio_same_tick_same_channel`, `tests/test_pipeline.py::test_adr0003_pop_emits_only_purchase_when_ratio_zero`. |
| 5 | **Regression**: no new event implies pipeline-authored economic intent creation. | Pass | Every `transaction_intent_event` shares the `root_intent_id` of a Pop-emitted root and carries the Pop's context (`tests/test_channel_routing.py::test_one_spend_produces_five_intent_events_sharing_one_root`, `::test_events_and_snapshots_carry_channel_directed_fields`). |

Full suite at delivery: 319 passed.
