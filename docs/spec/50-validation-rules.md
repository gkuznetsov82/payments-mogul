# Validation Rules (Pydantic)

**Status:** Draft

## Purpose

Sanity checks: hard errors vs warnings; codes and UI surfacing.

---

## Prototype v0 validation set (required)

These validations are the minimum required to load and run `prototype_vendor_pop_v1` from YAML (**`40-yaml-config.md`**).

### Hard errors (must block run start)

- `scenario.id` must equal `prototype_vendor_pop_v1` for this profile.
- `simulation.agent_method_order` must be exactly `["Onboard", "Transact"]`.
- `simulation.debug_history_default_ticks <= simulation.debug_history_max_ticks`.
- At least one `world.vendor_agents[]` and at least one `world.pops[]` must exist.
- Every `product_links[]` reference must resolve to an existing `(vendor_id, product_id)` pair.
- `pop_count > 0`.
- `pop_count` must be integer-valued.
- `0 <= daily_onboard <= 1`.
- `0 <= daily_active <= 1`.
- `daily_transact_count >= 0`.
- `daily_transact_amount >= 0`.
- `0 <= refund_to_purchase_ratio <= 1`.
- For each link, `0 <= onboarded_count <= pop_count`.
- `onboarded_count` must be integer-valued.
- `intake_window_ms <= tick_wall_clock_base_ms`.
- `simulation.count_rounding_mode` must be recognized (v0: `half_up`).
- `simulation.amount_scale_dp >= 0`.
- `simulation.amount_rounding_mode` must be recognized (v0: `half_up`).
- If friction ranges are provided:
  - `0 <= min <= 1`
  - `0 <= max <= 1`
  - `min <= max`
- Pipeline config must reject behavior-generation coefficients in `pipeline.pipeline_profiles[].transaction_intents[]` (for example `source_volume_ratio`).

### Warnings (allow run start)

- `intake_window_ms` very low (for example `< 50`) may make manual command timing difficult.
- `tick_wall_clock_base_ms == 0` disables pacing and may reduce observability in text UI.
- `known: false` on all links for a pop means no onboarding/transact requests will ever be generated.

### Suggested stable error codes (v0)

- `E_SCENARIO_ID_UNSUPPORTED`
- `E_METHOD_ORDER_INVALID`
- `E_DEBUG_WINDOW_INVALID`
- `E_WORLD_MISSING_VENDOR`
- `E_WORLD_MISSING_POP`
- `E_LINK_TARGET_MISSING`
- `E_POP_COUNT_INVALID`
- `E_RATE_OUT_OF_RANGE`
- `E_TXN_PARAM_INVALID`
- `E_REFUND_RATIO_OUT_OF_RANGE`
- `E_ONBOARDED_COUNT_INVALID`
- `E_INTAKE_WINDOW_EXCEEDS_TICK_BUDGET`
- `E_COUNT_NOT_INTEGER`
- `E_COUNT_ROUNDING_MODE_INVALID`
- `E_AMOUNT_SCALE_INVALID`
- `E_AMOUNT_ROUNDING_MODE_INVALID`
- `E_FRICTION_RANGE_INVALID`
- `E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN`

---

## `v5_runtime` validation set (channel-directed spend)

**Binding:** spec-only until **ADR-0005** is accepted; required from then on for configs that declare `pipeline_schema_version: v5_runtime`. Config surface: **`40-yaml-config.md`** §v5 runtime extension. Behavior: **`33-transaction-pipeline.md`**, **`31-agents.md`**.

All validations of the earlier sets still apply. Codes are stable and must be returned exactly as written.

### Static route walk

Several rules below depend on one load-time procedure.

- For every Pop, every `channel_links[]` entry with `known: true`, every `product_links[]` instrument that the channel accepts, and each Pop-emitted root id (`Spend`, `Return`):
  1. Start at the channel product with the root id as the incoming intent.
  2. Find the `transaction_intents[]` entry whose `intent_id` equals the incoming intent. If there is none, the walk ends at this product.
  3. For each destination leg, resolve `destination_role` with the instrument, origin and upstream of this walk, then continue at the destination product with `outgoing_intent_id` as the incoming intent.
- At every product visited, every role and context reference used by a fee, settlement demand, posting rule or asset-transfer rule that the incoming or outgoing intent ids of this walk can trigger must resolve.
- The walk visits both synchronous and asynchronous legs.

### Hard errors (must block run start)

| Code | Condition |
|---|---|
| `E_PIPELINE_SCHEMA_VERSION_INVALID` | `pipeline.pipeline_schema_version` not in `{v2_foundations, v3_runtime, v5_runtime}` (allowed set extended). |
| `E_INVALID_PRODUCT_CLASS` | `product_class` not in `{GenericProduct, RetailPayment-Card-Prepaid, SinkProduct, SinkChannelProduct}` (allowed set extended), or a value of `accepted_instrument_classes` not in that set. |
| `E_SCHEMA_VERSION_FEATURE_MISMATCH` | A `v5_runtime`-only surface is used under another schema version: `channel_links`, `SinkChannelProduct`, `accepted_instrument_classes`, or any `ctx.` reference. |
| `E_CHANNEL_ACCEPTANCE_INVALID` | `accepted_instrument_classes` missing or empty on a `SinkChannelProduct`, or present on any other class. |
| `E_CHANNEL_LINK_TARGET_MISSING` | `channel_links[]` references an unknown `(vendor_id, product_id)`. |
| `E_CHANNEL_LINK_CLASS_INVALID` | `channel_links[]` target is not a `SinkChannelProduct`. |
| `E_CHANNEL_LINK_DUPLICATE` | The same `(vendor_id, product_id)` appears twice in one Pop's `channel_links[]`. |
| `E_CHANNEL_SHARE_INVALID` | `spend_share` outside `[0, 1]`, or the sum over one Pop's `channel_links[]` is greater than `1`. |
| `E_PIPELINE_ROLE_NAME_RESERVED` | A key of `entity_roles` begins with `ctx.`. |
| `E_PIPELINE_CONTEXT_REF_INVALID` | A reference begins with `ctx.` but is not one of `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`. |
| `E_PIPELINE_CONTEXT_REF_UNRESOLVED` | The static route walk meets a context reference that cannot resolve: `ctx.instrument.<role>` where the instrument product does not bind `<role>`; `ctx.upstream` in a rule triggered at the origin product by the root intent; or a destination that resolves to no existing product. |
| `E_PIPELINE_ROUTE_CYCLE` | The static route walk visits the same `(product, incoming intent id)` twice on one path. |

Existing codes keep their conditions under `v5_runtime`, including `E_PIPELINE_ROLE_UNRESOLVED` for bound roles and the rule that a synchronous leg must be `same_day`.

### Warnings (allow run start)

| Code | Condition |
|---|---|
| `W_POP_NO_CHANNEL_LINKS` | A Pop has no `channel_links[]` entry with `known: true`. It will never spend. |
| `W_CHANNEL_NO_ELIGIBLE_INSTRUMENT` | A known channel link accepts none of the Pop's instruments. Its `spend_share` produces no intent. |
| `W_SPEND_ROUTE_MISSES_INSTRUMENT` | The static route walk for `Spend` does not reach the instrument product. The issuer will never see or fund that spend. |

### Runtime reason codes introduced

These are outcome reason codes, not load-time errors.

- `CHANNEL_INSTRUMENT_NOT_ACCEPTED` - a channel received Pop traffic for an instrument class it does not accept.
- `SYNC_SUBDEP_FAILED:<reason>` - unchanged form; now produced at any depth of the path.

## Contents (to complete)

- Constraint catalog (e.g., interchange vs MDR)
- Error taxonomy and stable codes
- Warning vs block policy
- Cross-field and cross-entity validation
