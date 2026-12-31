# YAML Configuration

**Status:** Draft
**Binding level:** Mixed (`v0/v1` runtime-binding core, `v2_foundations` spec-only extensions, `v3_runtime` runtime-binding for promoted pipeline scope, v4 semantics on routed completion + settlement lifecycle)

## Purpose

Config file layout, anchors/aliases patterns, mapping to Pydantic models, and **runtime simulation controls** (tick pacing, debug retention caps) that must be validated at load time.

This chapter also defines the **Prototype v2 foundations schema surface** for Money, Calendar, and FX as a **spec-only deliverable**. Runtime software integration for these v2 fields is intentionally deferred.

**Cross-references:** balance defaults **`41-balance-knobs.md`**; architecture **`30-architecture.md`**; pipeline **`33-transaction-pipeline.md`**.

---

## Versioning and promotion policy

- `config_version` remains the top-level compatibility gate for overall config shape.
- Introduce `pipeline_schema_version` under the pipeline section when pipeline config contracts are used.
- Allowed pipeline schema values:
  - `v2_foundations` (spec-only, non-runtime-binding)
  - `v3_runtime` (runtime-binding)
- For prototype v4 scope, routed completion + settlement lifecycle semantics are executed under `v3_runtime` configs until a separate schema-version gate is introduced by ADR.
- Channel-directed spend (**ADR-0005**) executes under `v3_runtime`. No new schema value or compatibility gate is introduced before the first release (**`CLAUDE.md`**, no backward compatibility).
- Promotion of pipeline fields from reserved/spec-only to runtime-binding requires aligned updates in:
  - **`33-transaction-pipeline.md`** (behavior contract),
  - **`30-architecture.md`** (determinism/ordering contract),
  - this chapter (YAML contract and validation expectations).
- Promotion note: transaction pipeline runtime promotion is approved in **ADR-0002** for configs declaring `pipeline_schema_version: v3_runtime`.

---

## Simulation and observability (required keys / sections)

These belong in **base** or **scenario** config (exact shape is implementation-defined but must be **validated**):

- **`tick_wall_clock_base_ms`** (or equivalent) — Total wall-clock **duration budget per tick** at **1x** speed (intake + processing within one budget). Tunable; default TBD after stress testing (**`30-architecture.md`**).
- **`debug_history_max_ticks`** — **Hard cap** on the user-selectable **rolling window** length for **debug** detailed history. Must reject or clamp invalid values (**`33-transaction-pipeline.md`**).
- Optional: **`debug_history_default_ticks`** — Suggested default when enabling debug mode.

Handoff **`83`** (Stage 2 of **ADR-0006**) is delivered. These `debug_history_*` keys are runtime-binding:

- `debug_history_max_ticks` — number of committed ticks of stream events the server retains in its event history store (**`30-architecture.md`** §Event history store). It is also the largest history depth a client may hold.
- `debug_history_default_ticks` — history depth a client uses when the operator sets none (**`60-screen-specs.md`** §TUI history window).

Both are exposed to clients in the snapshot `config` block (**`52-realtime-ui-protocol.md`** §Event history). Their validation is unchanged, and no key or error code is added.

The event history store is embedded and in memory. It has no configured path: retention bounds its size, and it is emptied on world restart (**ADR-0006**, decision 11). A file-backed store would need a config key and a cleanup policy, recorded by ADR.

---

## Prototype v0 config contract (`prototype_vendor_pop_v1`)

This section locks a **minimal YAML contract** for the first runnable vertical slice. It is intentionally small and should be implemented before broader schema generalization.

### Top-level structure (required)

- `config_version` (`string`) - Schema version tag for compatibility checks.
- `scenario` (`object`) - Scenario identity and deterministic seed.
- `simulation` (`object`) - Tick and intake-window runtime controls.
- `world` (`object`) - Minimal agent/product/pop world definition.
- `control_defaults` (`object`) - Initial control-state gates for product actions.

### `scenario` section

- `id` (`string`) - Must be `prototype_vendor_pop_v1` for this slice.
- `seed` (`integer`) - Deterministic run seed.
- `market_id` (`string`) - Logical market label (single market in v0).

### `simulation` section

- `tick_wall_clock_base_ms` (`integer`, `>= 0`)
- `debug_history_max_ticks` (`integer`, `>= 1`)
- `debug_history_default_ticks` (`integer`, `>= 1`, `<= debug_history_max_ticks`)
- `intake_window_ms` (`integer`, `>= 1`) - Duration of command intake before close for a tick.
- `agent_method_order` (`array[string]`) - Must be `["Onboard", "Transact"]` in v0.
- `agent_iteration_policy` (`string`) - `stable_sorted_ids` for deterministic traversal.
- `count_rounding_mode` (`string`) - Rounding mode for discrete counts; v0 default/recommended: `half_up`.
- `amount_scale_dp` (`integer`, `>= 0`) - Decimal places for amount emission/persistence.
- `amount_rounding_mode` (`string`) - Rounding mode for amounts; v0 default/recommended: `half_up`.

### `world.vendor_agents[]` item

- `vendor_id` (`string`)
- `vendor_label` (`string`)
- `operational` (`boolean`)
- `products` (`array[object]`, min length 1)

`products[]` item:

- `product_id` (`string`)
- `product_label` (`string`)
- `product_class` (`string`) - Allowed values: `GenericProduct`, `RetailPayment-Card-Prepaid`, `SinkProduct`, `SinkChannelProduct`, `CustodianProduct`.
- `onboarding_friction` (`object`, optional for non-friction class):
  - `min` (`float`, `0..1`)
  - `max` (`float`, `0..1`, `>= min`)
- `transaction_friction` (`object`, optional for non-friction class):
  - `min` (`float`, `0..1`)
  - `max` (`float`, `0..1`, `>= min`)

### `world.pops[]` item

- `pop_id` (`string`)
- `pop_label` (`string`)
- `pop_count` (`integer`, `> 0`)
- `daily_onboard` (`float`, `0..1`)
- `daily_active` (`float`, `0..1`)
- `daily_transact_count` (`number`, `>= 0`)
- `daily_transact_amount` (`number`, `>= 0`)
- `refund_to_purchase_ratio` (`float`, `0..1`) - Pop behavior knob for `Return` generation, as a share of accepted `Spend` for the same instrument and channel in the same tick.
- `product_links` (`array[object]`, min length 1) - instruments the Pop holds.
- `channel_links` (`array[object]`) - channels the Pop spends at. Shape and rules are in "Channel-directed spend extension" below. A Pop with no channel links never spends.

`product_links[]` item:

- `vendor_id` (`string`)
- `product_id` (`string`)
- `known` (`boolean`)
- `onboarded_count` (`integer`, `>= 0`, `<= pop_count`)

`daily_transact_count` and `daily_transact_amount` may remain non-integer rates/intensities in v0, but all derived **transaction counts** and **population counts** must be rounded to integers using `simulation.count_rounding_mode` before becoming externally visible outputs (events, snapshots, persistence).

`intake_window_ms` must be `<= tick_wall_clock_base_ms` for non-overrun pacing semantics; intake is a subset of total tick time budget, never an additive second budget.

### `control_defaults` section

- `accepting_onboard` (`boolean`)
- `accepting_transact` (`boolean`)

These gates seed initial product control state before runtime control commands (`Open/CloseOnboarding`, `Open/CloseTransacting`) are applied in `tick_user_inputs_processed` (**`30-architecture.md`**, **`51-api-contract.md`**).

### v0 example file

The shipped file is `configs/prototype_v0.yaml`. It has no `pipeline` section, so the channel is the terminal for every `Spend` and `Return` and the config loads with `W_SPEND_ROUTE_MISSES_INSTRUMENT` (**`33-transaction-pipeline.md`** §Chained routing).

```yaml
config_version: "v0"

scenario:
  id: "prototype_vendor_pop_v1"
  seed: 424242
  market_id: "market_local_v0"

simulation:
  tick_wall_clock_base_ms: 10000
  debug_history_max_ticks: 30
  debug_history_default_ticks: 7
  intake_window_ms: 9500
  agent_method_order: ["Onboard", "Transact"]
  agent_iteration_policy: "stable_sorted_ids"
  count_rounding_mode: "half_up"
  amount_scale_dp: 2
  amount_rounding_mode: "half_up"

world:
  vendor_agents:
    - vendor_id: "vendor_alpha"
      vendor_label: "Vendor Alpha"
      operational: true
      products:
        - product_id: "prod_prepaid_alpha"
          product_label: "Alpha Prepaid Card"
          product_class: "RetailPayment-Card-Prepaid"
          onboarding_friction:
            min: 0.05
            max: 0.10
          transaction_friction:
            min: 0.02
            max: 0.08
    - vendor_id: "vendor_merchants_row"
      vendor_label: "Card-Accepting Merchants (RoTW)"
      operational: true
      products:
        - product_id: "prod_card_acceptance"
          product_label: "Card Acceptance"
          product_class: "SinkChannelProduct"
          accepted_instrument_classes: ["RetailPayment-Card-Prepaid"]

  pops:
    - pop_id: "pop_main"
      pop_label: "Main Pop Segment"
      pop_count: 10000
      daily_onboard: 0.03
      daily_active: 0.40
      daily_transact_count: 1.2
      daily_transact_amount: 22.5
      product_links:
        - vendor_id: "vendor_alpha"
          product_id: "prod_prepaid_alpha"
          known: true
          onboarded_count: 0
      channel_links:
        - vendor_id: "vendor_merchants_row"
          product_id: "prod_card_acceptance"
          known: true
          spend_share: 1.0

control_defaults:
  accepting_onboard: true
  accepting_transact: true
```

## Prototype v2 foundations extension (+ v3 pipeline promotion)

This section defines config contracts and YAML examples for v2 foundations and promoted v3 pipeline runtime contracts.

- Deliverables include schema contracts and YAML examples.
- Runtime implementation remains out of scope for v2 foundations fields unless explicitly promoted.
- Transaction pipeline contracts are runtime-binding when `pipeline_schema_version: v3_runtime`.

### Additive top-level structure for v2

The following keys are additive to the current shape:

- `scenario.start_date` (`string`) - either `"today"` or `YYYY-MM-DD`.
- `money` (`object`) - money typing and rounding defaults.
- `currency_catalog` (`object`) - ISO 4217-backed catalog source and overrides.
- `fx` (`object`) - first-class FX sources and selection policy.
- `calendars` (`array[object]`) - named calendar objects.
- `regions` (`array[object]`) - named regions assigned to calendars.
- `pipeline` (`object`) - transaction pipeline profile registry (spec-only in v2).

### `scenario.start_date` semantics

- `"today"` resolves to server-local current date at run start and is then fixed for that run.
- Explicit date accepts past or future `YYYY-MM-DD`.
- After start date is resolved, tick-date mapping is deterministic (`date(T) = start_date + T days`).

### `money` section

- `amount_rounding_mode` (`string`) - default deterministic mode; recommended `half_up`.
- `default_currency` (`string`, ISO 4217 alpha-3) - default for scenarios that omit explicit currency at authoring time.
- `enforce_money_object` (`boolean`) - must be `true` for v2 foundations; amount-bearing domain objects must carry `{amount, currency}`.
- Transitional scalar-amount compatibility is intentionally out of scope until Production v1.

### `currency_catalog` section

- `source_type` (`string`) - `local_file` only in v2.
- `local_file.path` (`string`) - path to a project file containing currency definitions.
- `local_file.format` (`string`) - `yaml` or `json`.
- `allow_local_overrides` (`boolean`) - allows additive/override entries for world changes.

#### Full ISO 4217 ingestion plan (spec-level)

- The full current and historical ISO list is expected to be generated from SIX List One and List Three artifacts.
- Delivery mechanism is an explicit sync script (for example `tools/sync_iso4217.py`) that:
  - downloads/parses authoritative SIX files,
  - normalizes to project schema,
  - writes deterministic output under `configs/reference/`,
  - is run manually or in CI as an explicit update step.

`currency_catalog` entries should include:

- `code` (ISO 4217 alpha-3)
- `numeric_code`
- `name`
- `minor_unit` (0..3 in common practice; historical edge values allowed if source data requires)
- Optional `active_from` / `active_to`

### `fx` section

#### First-class sources

- `local_file` source:
  - `enabled` (`boolean`)
  - `path` (`string`)
  - `format` (`string`, `yaml|json|csv`)
- `frankfurter_sources` (`array[object]`) for multiple configured endpoints:
  - `source_id` (`string`, unique; e.g. `frankfurter_ecb`, `frankfurter_usfrb`)
  - `enabled` (`boolean`)
  - `base_url` (`string`, default `https://api.frankfurter.dev/v2`)
  - `base_country` (`string`, ISO 3166-1 alpha-2)
  - `country_provider_map` (`object`) - explicit map of country code to provider code (central-bank/source selection)
  - `default_provider` (`string`, optional fallback when map lookup misses)

#### Selection policy

- `source_policy` (`string`) one of:
  - `local_only`
  - `frankfurter_only`
  - `local_override_then_frankfurter`
- `source_refs` (`array[string]`, optional) - constrained list of `frankfurter_sources[].source_id` eligible for this scenario/context.
- Missing `country_provider_map` entry behavior must be explicit:
  - either validation error, or
  - use configured `default_provider`
- No implicit silent fallback is allowed.

#### Normalized FX record shape

- `date` (`YYYY-MM-DD`, UTC day)
- `base_currency` (ISO 4217 alpha-3)
- `quote_currency` (ISO 4217 alpha-3)
- `rate` (decimal)
- `provider_id` (string)
- `retrieved_at` (UTC timestamp)

### `calendars` section

Each calendar object:

- `calendar_id` (`string`, unique)
- `weekend_profile` (`string`) - `sat_sun` (default) or `fri_sat` (initial allowed set for v2)
- `non_working_overrides` (`array[date]`, optional) - additive specific dates
- `holiday_sources` (`array[object]`) - first-class source list:
  - `local_file`:
    - `enabled` (`boolean`)
    - `path` (`string`)
  - `nager_date`:
    - `enabled` (`boolean`)
    - `base_url` (`string`, default `https://date.nager.at/api/v3`)
    - `country_code` (`string`, ISO 3166-1 alpha-2, optional query parameter only for Nager lookup)
    - `types` (`array[string]`, optional filter such as `Public`, `Bank`)
- `holiday_source_policy` (`string`) one of:
  - `local_only`
  - `nager_only`
  - `local_override_then_nager`

### `regions` section

Each region object:

- `region_id` (`string`, unique)
- `calendar_id` (`string`) - required reference to `calendars[].calendar_id`
- Optional `label` (`string`)

`regions` do not define working days directly; working-day rules are owned by the assigned calendar object.

### `world` region assignment (v2 extension)

World entities can be mapped to regions to select the calendar context used by default:

- `world.vendor_agents[].region_id` (`string`, required in region-aware scenarios)
- `world.pops[].region_id` (`string`, optional; if omitted, scenario default region applies)

These fields reference `regions[].region_id`.

### Agent calendar inheritance (config contract)

- Agents spawned in a region inherit the region's assigned calendar by default.
- An agent may override inherited calendar assignment via explicit config reference.

### `pipeline` section (v2 foundations + v3 runtime)

This section formalizes transaction-pipeline config contracts. Binding depends on `pipeline_schema_version`.

- `pipeline_schema_version` (`string`) - `v2_foundations` or `v3_runtime`.
- `pipeline_profiles` (`array[object]`) - reusable per-product pipeline definitions:
  - `pipeline_profile_id` (`string`, unique)
  - `transaction_intents` (`array[object]`) - incoming intent contract definitions:
  - `intent_id` (`string`, unique)
  - `transaction_intents[]` is a routing/execution contract, not a behavior-generation contract.
  - prohibited behavior-generation fields under `transaction_intents[]` include:
    - `source_volume_ratio`
    - or any equivalent ratio/coefficient intended to synthesize new economic intent families from prior outcomes
  - `destinations` (`array[object]`)
    - `destination_role` (`string`) - symbolic role resolved at product instance level (or `local`)
    - `outgoing_intent_id` (`string`)
    - `value_date_policy` (`string`) - one of:
      - `same_day`
      - `next_day_plus_x`
      - `next_working_day_plus_x`
      - `next_month_day_plus_x`
    - `value_date_offset_days` (`integer`, `>= 0`) - required when `value_date_policy` contains `plus_x`
    - `amount_basis` (`string`) - reference token (for example `transaction_intent_amount`)
    - `currency_mode` (`string`) - `inherit`, `fixed_currency`, or `fx_convert`
    - `routing_completion_mode` (`string`) - `synchronous` or `asynchronous`; default `synchronous`
  - `ledger_construction` (`array[object]`) - posting ledger construction contracts:
  - `ledger_ref` (`string`, unique) - symbolic reference used by posting rules
  - `path_pattern` (`string`) - ledger path template that may include role placeholders, e.g. `{product_role}` / `{counterparty_role}`
  - optional `normal_side` (`string`) - `debit` or `credit`
  - `posting_rules` (`array[object]`) - dual-entry posting generation contracts:
  - `trigger_id` (`string`) - transaction intent ID, fee ID, or settlement demand ID. A settlement demand ID runs the posting when that demand is `paid`. A `trigger_id` that matches none of those is `E_FEE_TRIGGER_UNKNOWN`.
  - `source_ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `destination_ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `amount_basis` (`string`)
  - `value_date_policy` (`string`) - same allowed set as above
  - `value_date_offset_days` (`integer`, `>= 0`) - required when `value_date_policy` contains `plus_x`
  - `value_container_construction` (`array[object]`) - value-container construction contracts:
  - `container_ref` (`string`, unique) - symbolic reference used by asset-transfer rules
  - `path_pattern` (`string`) - container path template that may include role placeholders
  - `asset_transfer_rules` (`array[object]`) - value-container movement contracts:
  - `trigger_id` (`string`) - transaction intent ID, fee ID, or settlement demand ID. A settlement demand ID runs the transfer when that demand is `paid`. A `trigger_id` that matches none of those is `E_FEE_TRIGGER_UNKNOWN`.
  - `source_container_ref` (`string`, optional) - reference to `value_container_construction[].container_ref`. Required unless `source_claim` is authored.
  - `destination_container_ref` (`string`, optional) - reference to `value_container_construction[].container_ref`. Required unless `destination_claim` is authored.
  - `source_claim` (`object`, optional) - ADR-0008 claim endpoint: `custodian_role`, `claim_ref`. The holder is the product that owns the rule.
  - `destination_claim` (`object`, optional) - same shape as `source_claim`.
  - `amount_basis` (`string`)
  - `value_date_policy` (`string`) - same allowed set as above
  - `value_date_offset_days` (`integer`, `>= 0`) - required when `value_date_policy` contains `plus_x`
  - `fee_sequences` (`array[object]`) - ordered fee execution:
  - `sequence_id` (`string`)
  - `fees` (`array[object]`)
    - `fee_id` (`string`)
    - `trigger_ids` (`array[string]`) - transaction intent IDs and/or prior fee IDs
    - `beneficiary_role` (`string`) - role of fee beneficiary agent (creditor side)
    - `payer_role` (`string`) - role of the fee payer. A payable fee names its payer here, or the product that binds the profile binds the role `payer_role`. A payable fee with neither is `E_FEE_PAYER_MISSING`. A non-payable statement may omit it.
    - optional `beneficiary_product_role` (`string`) - role of beneficiary product. A vendor side that owns more than one product must name the product through this field or through another role that resolves to the product.
    - `invoice_issue_date_policy` (`string`) - invoice/advisement issue-date policy token
    - `invoice_issue_date_offset_days` (`integer`, `>= 0`) - required when issue-date policy contains `plus_x`
    - `payment_due_date_policy` (`string`) - payment due-date policy token
    - `payment_due_date_offset_days` (`integer`, `>= 0`) - required when due-date policy contains `plus_x`
    - `settlement_value_date_policy` (`string`) - same allowed set as `value_date_policy`
    - `settlement_value_date_offset_days` (`integer`, `>= 0`) - required when settlement policy contains `plus_x`
    - `settlement_trigger_event` (`string`) - `invoice_transaction_event` for deferred fee collection
    - optional `filter` (`object`) - future transaction-detail selectors
    - one or more amount drivers:
      - `count_cost`
      - `amount_percentage`
      - `formula_ref`
    - directionality rule:
      - fee can resolve either direction between counterparties; resolved creditor/debtor must be emitted in accrual/realtime outputs
      - negative net formulations are allowed only when explicitly supported by fee formula contract and must still resolve to explicit creditor/debtor roles
    - optional `non_payment_sequence` (`array[object]`) - ADR-0007 steps for this fee contract. Omitted means no non-payment consequences. Each step:
      - `event_type` (`warning` | `penalty` | `disable_tx`)
      - `date_policy` and `date_offset_days` - same tokens and `plus_x` rule as `value_date_policy`, counted from `payment_due_date`
      - `text` (`string`, non-empty)
      - optional `overdue_amount` (`amount`, `> 0`) - the step also requires the unpaid aggregate to be above this amount. The aggregate counts only unpaid payable invoices whose `payment_due_date` has been reached (spec `33`)
      - penalty steps also carry `penalty_fee_id` (`string`), at least one of `amount_percentage` (`> 0`) and `fixed_amount` (`{amount, currency}`), optional `continue_while_unpaid` (boolean, default `false`), and when that flag is true: `recurrence_date_policy`, `recurrence_date_offset_days`, and `recurrence_anchor` (`previous_fire` | `payment_due_date`)
  - `settlement_demand_sequences` (`array[object]`) - ordered settlement-demand accrual execution:
  - `sequence_id` (`string`)
  - `settlement_demands` (`array[object]`)
    - `settlement_demand_id` (`string`)
    - `trigger_ids` (`array[string]`) - transaction intent IDs and/or prior settlement-demand IDs. Any other id, a fee ID included, is `E_FEE_TRIGGER_UNKNOWN`.
    - `creditor_role` (`string`)
    - `debtor_role` (`string`) - a bound role, a context reference, `ctx.pop`, or `load_payer`
    - `invoice_category` (`string`) - must be `settlement_demand`
    - `invoice_issue_date_policy` (`string`) - issue-date policy token
    - `invoice_issue_date_offset_days` (`integer`, `>= 0`) - required when issue-date policy contains `plus_x`
    - `payment_due_date_policy` (`string`) - due-date policy token
    - `payment_due_date_offset_days` (`integer`, `>= 0`) - required when due-date policy contains `plus_x`
    - `netting` (`boolean`, optional, default `true`) - when `true`, the demand joins the signed aggregation of other demands that also have `netting` true and share the grouping tuple. When `false`, the demand is invoiced and paid for its own amount and is not netted with any other demand.
    - one or more amount drivers:
      - `amount_percentage`
      - `formula_ref`
    - settlement policy/date primitives:
      - must use the same policy token family and `plus_x` offset rules used by intents/fees/postings/transfers
    - optional `non_payment_sequence` - same step contract as on a fee
  - `settlement_payment_policies` (`array[object]`) - payer-side payment execution controls:
    - `applies_to_category` (`string`) - `fee` or `settlement_demand`
    - `source_container_ref` (`string`, optional) - payer-side payment source container. Required unless `source_claim` is authored.
    - `source_claim` (`object`, optional) - ADR-0008 claim source: `custodian_role`, `claim_ref`. Required unless `source_container_ref` is authored. The two keys are mutually exclusive.
    - optional `auto_pay_enabled` (`boolean`)
    - optional `hold_default` (`boolean`)
    - optional `grace_ticks` (`integer`, `>= 0`)
    - optional `non_payable_statement` (`boolean`) - when true, advisement is informational only and excluded from payment action queues
  - `ledger_value_container_map` (`array[object]`) - reconciliation mapping:
  - `ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `container_ref` (`string`) - reference to `value_container_construction[].container_ref`
  - `custodian_role` (`string`, optional) - ADR-0008. When present, the map also authors `claim_ref`, and the mapped row is the owning product's claim at that custodian.
  - `claim_ref` (`string`, optional) - required when `custodian_role` is present. The owning product's reference for that claim.
  - `mapping_mode` (`string`) - `one_to_one` or `aggregate`

#### Intent of `beneficiary_product_role`

- `beneficiary_role` identifies **which agent** receives the fee economics.
- `beneficiary_product_role` identifies **which product of that beneficiary agent** owns the fee contract and downstream settlement behavior.
- Use `beneficiary_product_role` when:
  - beneficiary agent has multiple products, or
  - product-specific fee contracts differ within the same beneficiary agent.
- It may be omitted when the beneficiary vendor owns one product, or when `beneficiary_role` itself resolves to the product. When that vendor owns more than one product, a fee or a settlement demand whose vendor side names only the agent is `E_INVOICE_PARTY_PRODUCT_MISSING`. The same rule applies to the payer, the creditor, and the debtor. A side that names a product its vendor does not own is `E_INVOICE_PARTY_PRODUCT_INVALID`. A payable fee with no payer is `E_FEE_PAYER_MISSING`.
- Neither product rule judges a side whose agent is an unknown id, a Pop or `MAL`, even when that side also names a product. An unknown agent as creditor is `E_CREDITOR_RECEIPT_MISSING`; as payer or debtor it loads. A Pop or `MAL` side loads.

#### Intent of `payer_role` for fee directionality

- A payable fee names its payer. The name is `payer_role`, or the binding of the role `payer_role` when the field is omitted. A payable fee with neither is `E_FEE_PAYER_MISSING`. This is judged for each product that binds the profile. A profile that no product binds is not judged.
- A non-payable statement may omit `payer_role`.
- `payer_role` is explicit for bilateral fee contracts where direction can flip by scenario context (for example interchange reimbursement).
- Runtime outputs emit the resolved creditor and debtor identities.

#### Product-level role resolution (required for pipeline role references)

Role resolution is owned by the product instance so the same pipeline profile can be reused across multiple product instances.

- `world.vendor_agents[].products[]` binds pipeline execution with:
  - `pipeline_profile_id` (`string`) - required reference to `pipeline.pipeline_profiles[].pipeline_profile_id`
  - `pipeline_role_bindings` (`object`) defines concrete role mapping:
  - `entity_roles` (`object`)
    - key = role name (for example `upstream_processor`, `issuing_product`)
    - value = selector object, one of:
      - `{ agent_id: "<id>" }`
      - `{ product_id: "<id>" }`
      - `{ local: true }`
  - optional `default_product_role` (`string`) - role to use when a path pattern requires product role and no explicit override is provided
  - optional `value_container_balances` (`array[object]`) - opening balances for owned container refs:
    - `container_ref` (`string`) - must reference `value_container_construction[].container_ref` for the product profile
    - `opening_amount` (`number`, `>= 0` for non-sink products)
    - `currency` (`string`, ISO 4217 alpha-3)
  - optional `deposit_opening_balances` (`array[object]`) - ADR-0008, `CustodianProduct` only. Authored on the product, beside `pipeline_role_bindings`. Each row: `holder_id`, `claim_ref`, `opening_amount`, `currency`.

All role placeholders in pipeline path patterns and routing destinations must be resolvable from this mapping.

#### Agency boundary for config authoring (required)

- Per **ADR-0003**, behavior-generation knobs belong under Pop authoring surfaces (`world.pops[]`), not under pipeline contracts.
- Pipeline profiles define how already-generated intents are validated/routed/executed; they must not define behavior-generation formulas.
- Refund behavior generation is Pop-owned and configured via `world.pops[].refund_to_purchase_ratio`.

#### Inter-product `Transact()` handoff contract

When a transaction intent routes from Product A to Product B:

- Product B receives `Transact()` with:
  - `client_id` = upstream originating `vendor_id`,
  - remaining parameters carrying routed transaction details (at minimum `intent_id`, amount/currency context, and value-date policy/offset).
- Product B then executes its own attached `pipeline_profile_id` from that handoff context.

#### Routing completion mode (required semantics)

- `destinations[].routing_completion_mode` controls whether root routing waits on a destination leg:
  - `synchronous`:
    - leg is root-blocking for success determination,
    - leg must resolve within current tick execution boundary,
    - future value-date legs are invalid and fail config loading.
  - `asynchronous`:
    - root intent does not wait across ticks,
    - leg is tracked as pending and resolves on/after value date,
    - downstream destination stages execute only after successful async resolution.
- Authoring default is `synchronous`; explicit declaration is strongly recommended for every destination in v4-targeted configs.

#### Lifecycle date semantics (required)

- Invoice-capable artifacts must carry explicit and separate date fields:
  - `accrual_date`,
  - `invoice_issue_date`,
  - `payment_due_date`.
- Aggregation keys for emitted advisements/invoices must use `invoice_issue_date` (not `payment_due_date`).
- A fee invoice and a netted settlement-demand invoice are per product. The grouping tuple includes the creditor product and the payer product when that side is a vendor product. Accruals of two instruments of one vendor do not share an invoice. Payment of that invoice uses the product named on it.
- When the creditor and the debtor of a settlement demand are the same vendor, the demand is not netted. It is invoiced and paid for its own amount, even when `netting` is true.
- Overdue and late-payment semantics must use `payment_due_date`.
- Fee contracts and settlement-demand contracts both must provide explicit issue/due date policy configuration.

#### Value-date offset rules (required)

- If `value_date_policy` or `settlement_value_date_policy` contains `plus_x`, corresponding offset field is mandatory:
  - `value_date_offset_days`
  - `settlement_value_date_offset_days`
- For `same_day`, offset should be omitted or set to `0`.
- For this iteration's sink-fee contracts (scheme and processor), settlement policy is `next_month_day_plus_x` with offset `5`.
- For sink-fee settlement in this iteration, `settlement_trigger_event` must be `invoice_transaction_event` and collection uses direct payment after invoice issuance.

#### Payment action binding and validation expectations

- Operator actions (`pay_now`, `hold`, `release_hold`) must target underlying `invoice_id` / `settlement_demand_id`.
- Message records are informational and must not be treated as action targets.
- Runtime must resolve both action target forms deterministically:
  - `invoice_id` target resolves directly to payable/advisement entity record,
  - `settlement_demand_id` target resolves via the currently open invoice/advisement mapped to that demand grouping.
- Missing payer-side container mapping for payable invoice/demand must keep item in unpaid queue and emit operator-visible warning/critical message.
- A product that can issue a fee or a settlement demand must have a receipt for that category: a claim for the category, or a payment policy that names a receipt for the category. A product with no such receipt is `E_CREDITOR_RECEIPT_MISSING`, and the world does not load. The engine does not credit a container because its ref contains `settlement`.
- At run time, a missing receipt is reported before a closed payer custodian. The payment is not marked as waiting on that gate.
- Non-payable statements (`non_payable_statement=true`) must not enter payable queues and must not expose payment actions.

#### Container balance handling (required)

- All transfer execution paths (pipeline asset transfers and settlement payment transfers) must read/write source and destination container balances.
- Balance updates are applied on resolved value date, end of day balances are stored persistently
- Non-sink products:
  - source container balance must remain `>= 0`,
  - insufficient funds causes transfer attempt failure (all-or-nothing, no partial debit/credit).
- Sink products:
  - negative balances are allowed by scenario rules.
- Deterministic autopay ordering for shared source container contention:
  1. earliest `payment_due_date`,
  2. earliest `invoice_issue_date`,
  3. lexical entity ID.
- Config authoring note for prototype fixtures:
  - if internal customer-funds containers are used as transfer sources, fixture must seed realistic opening balances or explicitly model external funding path; otherwise repeated debits should fail by insufficient-funds rule.

#### Refund/purchase netting direction rule (required default)

- Opposing-direction settlement-demand accruals (for example purchase settlement vs refund settlement) should net naturally by aggregation of signed directional accruals in the same grouping tuple, when each of those demands has `netting` true, and when the creditor and the debtor are not the same vendor.
- A demand with `netting` false is invoiced and paid for its own amount. The engine does not decide this from the demand id. The shipped funding demands and the built-in `sd_mal_absorb` set `netting` false.
- This default netting-by-direction path does not require special `formula_ref` semantics.
- `formula_ref` remains available for later advanced use-cases and is out of scope for this phase's semantic expansion.

#### Pipeline binding by schema version

| `pipeline_schema_version` | Binding | Expected use |
|---|---|---|
| `v2_foundations` | Spec-only | Authoring, review, and fixture documentation |
| `v3_runtime` | Runtime-binding | Executable behavior |

#### V3 final-touch scope note (prepaid config only)

- For v3 final-touch updates, prepaid-card pipeline config alignment is limited to schema clarity and fixture parity with `configs/prototype_v3_runtime_example.yaml`.
- No new pipeline execution semantics are introduced in this pass.
- V4 runtime semantics are additive on top of this contract: routing completion mode and full invoice/settlement lifecycle behavior are now implementation-targeted.

### v3 runtime schema example (illustrative)

The canonical Stage 1 example is "Channel-directed spend extension" → "Stage 1 example" below. It is the shape of `configs/prototype_v3_runtime_example.yaml`: the Pop spends at a channel, the channel routes to the acquirer, and the acquirer routes through the scheme and the processor to the issuer. Fee, demand, posting and transfer fields keep the meanings defined in this chapter. Party references that vary by instrument use `ctx.instrument`.

### Illustrative v4 extension snippet (issuer fee + scheme settlement demand)

This snippet is additive to the Stage 1 example and demonstrates:
- the issuer accrues a 2% cardholder fee on `Purchase-Clearing-Issuer`,
- the cardholder statement is emitted as a non-payable informational advisement,
- fee proceeds are posted and transferred into the settlement-payment source container,
- the scheme issues a settlement demand whose debtor is `ctx.instrument`.

```yaml
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "prepaid_card_pipeline"
      fee_sequences:
        - sequence_id: "issuer_fee_sequence"
          fees:
            - fee_id: "fee_issuer_cardholder_2pct"
              trigger_ids: ["Purchase-Clearing-Issuer"]
              beneficiary_role: "self_agent"
              payer_role: "cardholder_counterparty"
              beneficiary_product_role: "product_role"
              # Cardholder monthly statement-style disclosure; no cardholder payment action.
              non_payable_statement: true
              settlement_value_date_policy: "same_day"
              settlement_value_date_offset_days: 0
              amount_percentage: 0.02
      posting_rules:
        - trigger_id: "fee_issuer_cardholder_2pct"
          source_ledger_ref: "customer_funds"
          destination_ledger_ref: "settlement_funds"
          amount_basis: "fee_amount"
          value_date_policy: "same_day"
          value_date_offset_days: 0
      asset_transfer_rules:
        - trigger_id: "fee_issuer_cardholder_2pct"
          source_container_ref: "customer_funds_container"
          destination_container_ref: "settlement_funds_container"
          amount_basis: "fee_amount"
          value_date_policy: "same_day"
          value_date_offset_days: 0
      settlement_payment_policies:
        - applies_to_category: "fee"
          source_container_ref: "settlement_funds_container"
          auto_pay_enabled: true
          hold_default: false
        - applies_to_category: "settlement_demand"
          source_container_ref: "settlement_funds_container"
          auto_pay_enabled: true
          hold_default: false
    - pipeline_profile_id: "scheme_access_pipeline"
      settlement_demand_sequences:
        - sequence_id: "scheme_settlement_sequence"
          settlement_demands:
            - settlement_demand_id: "sd_scheme_purchase_clearing"
              trigger_ids: ["Purchase-Clearing-Scheme"]
              creditor_role: "self_product"
              debtor_role: "ctx.instrument"
              invoice_category: "settlement_demand"
              invoice_issue_date_policy: "next_working_day"
              invoice_issue_date_offset_days: 0
              payment_due_date_policy: "same_day"
              payment_due_date_offset_days: 0
              formula_ref: "net_settlement_purchase_minus_refund"
```

### Channel-directed spend extension (ADR-0005)

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23; Stage 1 delivered 2026-12-25). This extension is part of the one config contract. It is not gated by a schema version.

Behavior is defined in **`33-transaction-pipeline.md`** (routing) and **`31-agents.md`** (agents and product classes). This section defines the config surface only.

#### Authoring rules

- Existing pipeline fields keep their meaning, except as listed here.
- A Pop spends only through `channel_links[]`. A config without them loads, but its Pops never spend (warning).
- `transaction_intents[].intent_id` is matched exactly against the incoming intent id at every product, including for Pop-emitted roots.
- Payers and debtors that vary by instrument are named with context references instead of a fixed bound role.

#### `world.pops[]` additions

- `product_links[]` - unchanged shape. These are the **instruments** the Pop holds.
- `channel_links` (`array[object]`) - the channels the Pop spends at:
  - `vendor_id` (`string`)
  - `product_id` (`string`) - must reference a channel product (`SinkChannelProduct`)
  - `known` (`boolean`)
  - `spend_share` (`float`, `0..1`) - share of the Pop's spend demand that occurs at this channel
- The sum of `spend_share` over a Pop's `channel_links[]` must be `<= 1`.
- `daily_active`, `daily_transact_count` and `daily_transact_amount` define spend demand per instrument link.
- `refund_to_purchase_ratio` defines `Return` volume as a share of accepted `Spend`, per instrument and channel pair.

#### `world.vendor_agents[].products[]` additions

- `product_class` additionally allows `SinkChannelProduct`.
- `accepted_instrument_classes` (`array[string]`, min length 1) - required for `SinkChannelProduct`, not allowed for other classes. Each value must be an allowed `product_class`.
- `transaction_friction` - optional for `SinkChannelProduct`.

#### Context role references

A role reference may be a context reference instead of a key of `entity_roles`:

- `ctx.instrument`
- `ctx.instrument.<role>` - `<role>` is a key of the **instrument product's** `entity_roles`
- `ctx.upstream`
- `ctx.origin`
- `ctx.pop` - Stage 5. Allowed as settlement `creditor_role` or `debtor_role`. Resolves to the Pop of the intent or of the demand.
- `load_payer` - ADR-0008. Allowed only as `sd_load_pop_to_rail.debtor_role`. Resolves to `ctx.origin` when that origin is a `CustodianProduct`, and to `ctx.pop` otherwise.
- `ctx.holder` - ADR-0008. Allowed only as a `{...}` placeholder of `path_pattern`.

Allowed in: `destinations[].destination_role`, fee `beneficiary_role` / `beneficiary_product_role` / `payer_role`, settlement-demand `creditor_role` / `debtor_role`, and `{...}` placeholders of `path_pattern`. `load_payer` and `ctx.holder` keep the narrower allowances above. `custodian_role` on `claims[]`, `source_claim`, `destination_claim`, `settlement_claim_ref`, `fee_claim_ref` and a ledger map is a bound role. A context reference in those positions is `E_PIPELINE_CONTEXT_REF_INVALID`.

- Keys of `entity_roles` must not begin with `ctx.`.
- Context references are not declared in `pipeline_role_bindings`; they resolve from the intent.
- Counterparties fixed by contract are still bound as ordinary roles.

#### Pop-emitted root intent ids

A channel profile routes Pop traffic by declaring `transaction_intents[]` entries with these ids:

- `Spend`
- `Return`

Later stages add channel message ids (Stage 2) and issuer-directed root ids (Stage 3); see "Later stages of ADR-0005: config surface" below.

All other intent ids in a config are chosen by the author and connect profiles through `outgoing_intent_id`.

#### Stage 1 example (illustrative)

This is the shape of `configs/prototype_v3_runtime_example.yaml` after Stage 1. Top-level sections not shown (`scenario`, `simulation`, `money`, `control_defaults`) are as in that file. Fee, demand, posting and transfer fields not shown keep the values in that file; the example shows routing and party references.

```yaml
pipeline:
  pipeline_schema_version: "v3_runtime"
  pipeline_profiles:

    # Merchant channel (Rest-of-World). Receives Spend / Return from Pops.
    - pipeline_profile_id: "card_acceptance_pipeline"
      transaction_intents:
        - intent_id: "Spend"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Purchase-Presentment"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
        - intent_id: "Return"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Refund-Presentment"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"

    # Acquirer (Rest-of-World). Routes to the scheme of the instrument.
    - pipeline_profile_id: "acquiring_pipeline"
      transaction_intents:
        - intent_id: "Purchase-Presentment"
          destinations:
            - destination_role: "ctx.instrument.scheme_access_product"
              outgoing_intent_id: "Purchase-Clearing-Scheme"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
        - intent_id: "Refund-Presentment"
          destinations:
            - destination_role: "ctx.instrument.scheme_access_product"
              outgoing_intent_id: "Refund-Clearing-Scheme"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"

    # Scheme. Routes to the processor of the instrument's issuer; bills the issuer.
    - pipeline_profile_id: "scheme_access_pipeline"
      transaction_intents:
        - intent_id: "Purchase-Clearing-Scheme"
          destinations:
            - destination_role: "ctx.instrument.processor_services_product"
              outgoing_intent_id: "Purchase-Clearing-Processor"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
        - intent_id: "Refund-Clearing-Scheme"
          destinations:
            - destination_role: "ctx.instrument.processor_services_product"
              outgoing_intent_id: "Refund-Clearing-Processor"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
      ledger_construction:
        - ledger_ref: "scheme_fee_receivable"
          path_pattern: "[Receivables][{self_product}][From-{ctx.instrument}]"
      fee_sequences:
        - sequence_id: "scheme_fee_sequence"
          fees:
            - fee_id: "fee_scheme_access"
              trigger_ids: ["Purchase-Clearing-Scheme"]
              beneficiary_role: "self_agent"
              beneficiary_product_role: "self_product"
              payer_role: "ctx.instrument"
              # drivers and date policies as in the file today
            - fee_id: "fee_scheme_access_refund"
              trigger_ids: ["Refund-Clearing-Scheme"]
              beneficiary_role: "self_agent"
              beneficiary_product_role: "self_product"
              payer_role: "ctx.instrument"
      settlement_demand_sequences:
        - sequence_id: "scheme_settlement_demand_sequence"
          settlement_demands:
            - settlement_demand_id: "sd_scheme_purchase_clearing"
              trigger_ids: ["Purchase-Clearing-Scheme"]
              creditor_role: "self_agent"
              debtor_role: "ctx.instrument"
              # category, date policies and amount_percentage as in the file today
            - settlement_demand_id: "sd_scheme_refund_clearing"
              trigger_ids: ["Refund-Clearing-Scheme"]
              creditor_role: "ctx.instrument"
              debtor_role: "self_agent"

    # Processor. In the path: hands the intent to the issuer; bills the issuer.
    - pipeline_profile_id: "processor_services_pipeline"
      transaction_intents:
        - intent_id: "Purchase-Clearing-Processor"
          destinations:
            - destination_role: "ctx.instrument"
              outgoing_intent_id: "Purchase-Clearing-Issuer"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
        - intent_id: "Refund-Clearing-Processor"
          destinations:
            - destination_role: "ctx.instrument"
              outgoing_intent_id: "Refund-Clearing-Issuer"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
              routing_completion_mode: "synchronous"
      ledger_construction:
        - ledger_ref: "processor_fee_receivable"
          path_pattern: "[Receivables][{self_product}][From-{ctx.instrument}]"
      fee_sequences:
        - sequence_id: "processor_fee_sequence"
          fees:
            - fee_id: "fee_processor_services"
              trigger_ids: ["Purchase-Clearing-Processor", "Refund-Clearing-Processor"]
              beneficiary_role: "self_agent"
              beneficiary_product_role: "self_product"
              payer_role: "ctx.instrument"

    # Issuer. Terminal for both clearing intents: no transaction_intents entries.
    - pipeline_profile_id: "prepaid_card_pipeline"
      transaction_intents: []
      posting_rules:
        - trigger_id: "Purchase-Clearing-Issuer"
          source_ledger_ref: "customer_funds"
          destination_ledger_ref: "settlement_funds"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Refund-Clearing-Issuer"
          source_ledger_ref: "settlement_funds"
          destination_ledger_ref: "customer_funds"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
      asset_transfer_rules:
        - trigger_id: "Purchase-Clearing-Issuer"
          source_container_ref: "customer_funds_container"
          destination_container_ref: "settlement_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Refund-Clearing-Issuer"
          source_container_ref: "settlement_funds_container"
          destination_container_ref: "customer_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
      fee_sequences:
        - sequence_id: "issuer_cardholder_fee_sequence"
          fees:
            - fee_id: "fee_issuer_cardholder_2pct"
              trigger_ids: ["Purchase-Clearing-Issuer"]
              # remaining fields as in the file today

world:
  vendor_agents:
    - vendor_id: "vendor_alpha"
      vendor_label: "Vendor Alpha"
      operational: true
      products:
        - product_id: "prod_prepaid_alpha"
          product_label: "Alpha Prepaid Card"
          product_class: "RetailPayment-Card-Prepaid"
          onboarding_friction: { min: 0.1, max: 0.25 }
          transaction_friction: { min: 0.05, max: 0.15 }
          pipeline_profile_id: "prepaid_card_pipeline"
          pipeline_role_bindings:
            entity_roles:
              product_role: { product_id: "prod_prepaid_alpha" }
              self_agent: { agent_id: "vendor_alpha" }
              # Read by other profiles through ctx.instrument.<role>:
              scheme_access_product: { product_id: "prod_scheme_access" }
              processor_services_product: { product_id: "prod_processor_services" }
              cardholder_counterparty: { agent_id: "vendor_alpha" }
            default_product_role: "product_role"
            # Stage 1 keeps the seeded balances; Stage 3 replaces them with Load.
            value_container_balances:
              - container_ref: "settlement_funds_container"
                opening_amount: 10000000.00
                currency: "USD"
              - container_ref: "customer_funds_container"
                opening_amount: 100000000.00
                currency: "USD"

    - vendor_id: "vendor_merchants_row"
      vendor_label: "Card-Accepting Merchants (RoTW)"
      operational: true
      products:
        - product_id: "prod_card_acceptance"
          product_label: "Card Acceptance"
          product_class: "SinkChannelProduct"
          accepted_instrument_classes: ["RetailPayment-Card-Prepaid"]
          pipeline_profile_id: "card_acceptance_pipeline"
          pipeline_role_bindings:
            entity_roles:
              self_agent: { agent_id: "vendor_merchants_row" }
              self_product: { product_id: "prod_card_acceptance" }
              acquirer_product: { product_id: "prod_acquiring" }
            default_product_role: "self_product"

    - vendor_id: "vendor_acquirer_row"
      vendor_label: "Acquirers (RoTW)"
      operational: true
      products:
        - product_id: "prod_acquiring"
          product_label: "Merchant Acquiring"
          product_class: "SinkProduct"
          pipeline_profile_id: "acquiring_pipeline"
          pipeline_role_bindings:
            entity_roles:
              self_agent: { agent_id: "vendor_acquirer_row" }
              self_product: { product_id: "prod_acquiring" }
            default_product_role: "self_product"

    - vendor_id: "vendor_scheme"
      vendor_label: "Global Payment Scheme (Sink)"
      operational: true
      products:
        - product_id: "prod_scheme_access"
          product_label: "Scheme-Access Product"
          product_class: "SinkProduct"
          pipeline_profile_id: "scheme_access_pipeline"
          pipeline_role_bindings:
            entity_roles:
              self_agent: { agent_id: "vendor_scheme" }
              self_product: { product_id: "prod_scheme_access" }
              # payer_role binding removed: the payer is ctx.instrument
            default_product_role: "self_product"

    - vendor_id: "vendor_processor"
      vendor_label: "Payment Processor (Sink)"
      operational: true
      products:
        - product_id: "prod_processor_services"
          product_label: "Processor-Services Product"
          product_class: "SinkProduct"
          pipeline_profile_id: "processor_services_pipeline"
          pipeline_role_bindings:
            entity_roles:
              self_agent: { agent_id: "vendor_processor" }
              self_product: { product_id: "prod_processor_services" }
            default_product_role: "self_product"

  pops:
    - pop_id: "pop_main"
      pop_label: "Main Pop Segment"
      pop_count: 10000
      daily_onboard: 0.05
      daily_active: 0.40
      daily_transact_count: 1.2
      daily_transact_amount:
        amount: 22.5
        currency: "USD"
      refund_to_purchase_ratio: 0.01
      product_links:            # instruments held
        - vendor_id: "vendor_alpha"
          product_id: "prod_prepaid_alpha"
          known: true
          onboarded_count: 0
      channel_links:            # channels used
        - vendor_id: "vendor_merchants_row"
          product_id: "prod_card_acceptance"
          known: true
          spend_share: 1.0
```

What the example deliberately leaves out:

- Fees, settlement demands and balances on the merchant and acquirer profiles. Money movement between Rest-of-World sinks is not modeled in Stage 1.
- Interchange and merchant discount (**`21-fee-economics.md`**, not yet specified).
- Authorization as a separate message (Stage 2) and funding intents (Stage 3). Their config surface follows below.

### Later stages of ADR-0005: config surface

- Stages 2 and 3 were delivered on 2026-12-25 and are part of the one config contract. Stage 4 was delivered on 2026-12-26 and is part of the contract. Stage 5 is **specified, not yet delivered**. It becomes part of the contract when handoff **`81`** is delivered.
- Each stage changes the shipped configs in place. No stage adds a schema version or a switch.
- Behavior: **`33-transaction-pipeline.md`**, **`31-agents.md`**. Validation: **`50-validation-rules.md`**.

#### Stage 2 — message patterns

`world.vendor_agents[].products[]`, for `SinkChannelProduct` only:

- `message_pattern` (`string`, required) - `single_message` or `dual_message`.
- `capture_delay_days` (`integer`, `>= 1`) - required for `dual_message`; not allowed for `single_message`.
- `capture_rate` (`float`, `0..1`, default `1.0`) - allowed for `dual_message` only. Applies to `Spend`; refunds are cleared in full.

Reserved channel message ids (**`33-transaction-pipeline.md`** §Channel messages):

- `Spend-Authorization`
- `Spend-Clearing`
- `Return-Authorization`
- `Return-Clearing`

Rules for an author:

- A channel profile is matched against message ids. A `dual_message` channel needs `transaction_intents[]` entries for `Spend-Authorization`, `Spend-Clearing`, `Return-Authorization` and `Return-Clearing`. A `single_message` channel needs `Spend` and `Return`.
- One profile may carry all six entries and be shared by channels of both patterns.
- Message patterns and capture parameters are never authored in `pipeline.pipeline_profiles[]`.
- An `outgoing_intent_id` must not equal a reserved message id or a Pop-emitted root id.
- Rules that should run when money moves are triggered by clearing intent ids. Rules that should run at approval are triggered by authorization intent ids. This holds for purchases and for refunds.

Illustrative fragment (card merchant, dual message):

```yaml
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "card_acceptance_pipeline"
      transaction_intents:
        - intent_id: "Spend-Authorization"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Purchase-Authorization-Acquirer"
              routing_completion_mode: "synchronous"
              # date, amount and currency fields as for any synchronous leg
        - intent_id: "Spend-Clearing"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Purchase-Presentment"
              routing_completion_mode: "synchronous"
        - intent_id: "Return-Authorization"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Refund-Authorization-Acquirer"
              routing_completion_mode: "synchronous"
        - intent_id: "Return-Clearing"
          destinations:
            - destination_role: "acquirer_product"
              outgoing_intent_id: "Refund-Presentment"
              routing_completion_mode: "synchronous"

    # Acquirer, scheme and processor each gain two entries that forward the
    # authorizations, next to their existing clearing entries:
    #   Purchase-Authorization-Acquirer  -> ctx.instrument.scheme_access_product
    #   Purchase-Authorization-Scheme    -> ctx.instrument.processor_services_product
    #   Purchase-Authorization-Processor -> ctx.instrument
    #   Refund-Authorization-Acquirer    -> ctx.instrument.scheme_access_product
    #   Refund-Authorization-Scheme      -> ctx.instrument.processor_services_product
    #   Refund-Authorization-Processor   -> ctx.instrument
    # The issuer receives Purchase-Authorization-Issuer and
    # Refund-Authorization-Issuer and is terminal for both.

world:
  vendor_agents:
    - vendor_id: "vendor_merchants_row"
      products:
        - product_id: "prod_card_acceptance"
          product_class: "SinkChannelProduct"
          accepted_instrument_classes: ["RetailPayment-Card-Prepaid"]
          message_pattern: "dual_message"
          capture_delay_days: 1
          capture_rate: 1.0
          pipeline_profile_id: "card_acceptance_pipeline"
```

#### Stage 3 — issuer-directed intents and balances

`world.pops[]` additions:

- `own_funds` (`object`, required):
  - `opening_amount` (`number` or money object, `>= 0`) - per unit of `pop_count`.
  - `daily_income` (`number` or money object, `>= 0`) - per unit of `pop_count`, per tick.
- `product_links[]` additions:
  - `load_target_amount` (`number` or money object, `>= 0`, default `0`) - per onboarded unit.
  - `loads_per_month` (`number`, `>= 0`, default `0`) - loads per active unit per 30 ticks. `daily_load` is retired.
  - `withdraws_per_month` (`number`, `>= 0`, default `0`) - withdrawals per active unit per 30 ticks. `daily_withdraw` is retired.
  - `opening_balance` (`number` or money object, `>= 0`, default `0`) - total for the link.

Money-typed Pop fields follow the rule of `daily_transact_amount`: a scalar is in `money.default_currency`; a money object must name that currency.

`world.vendor_agents[].products[]` additions:

- `balance_container_ref` (`string`, optional) - for instrument classes only. Must name a context-scoped container of the product's profile.

There is no key for leaving an instrument. A Pop leaves quietly through `loads_per_month` and `withdraws_per_month`. Offboarding by the issuer is not specified yet (**ADR-0005**, open question 8).

`pipeline.pipeline_profiles[]` changes:

- `value_container_construction[].path_pattern` may contain the placeholder `{ctx.pop}`. Such a container is **context-scoped**: one balance per Pop.
- A context-scoped container:
  - cannot appear in `value_container_balances`,
  - cannot be the `source_container_ref` of a `settlement_payment_policies[]` entry,
  - can be used only by rules whose triggers carry a Pop context, which is every rule triggered along a Pop-emitted root.
- `asset_transfer_rules[].source_container_ref` and `destination_container_ref` additionally accept the reserved reference `ctx.pop.own_funds`. A rule that names it must be `same_day`. A rule cannot name it on both sides.
- Pop-emitted root ids now also include `Onboard`, `Load` and `Withdraw`. An instrument profile declares `transaction_intents[]` entries for those it forwards; rules may be triggered by any of the three whether or not it is forwarded.

Removed from the shipped configs:

- The opening balance of the issuer's customer-funds container. Customer funds now come only from `Load` and from `opening_balance` on Pop links.
- The issuer's settlement-funds opening balance stays: it is the issuer's own money.
- Each issuer's `own_funds_container` opens at `15000.00`. Fees are paid from that container. The settlement container does not pay fees.

Illustrative fragment:

```yaml
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "prepaid_card_pipeline"
      transaction_intents:
        - intent_id: "Load"
          destinations:
            - destination_role: "funding_rail_product"
              outgoing_intent_id: "Load-Funding"
              routing_completion_mode: "synchronous"
        - intent_id: "Withdraw"
          destinations:
            - destination_role: "funding_rail_product"
              outgoing_intent_id: "Withdraw-Payout"
              routing_completion_mode: "synchronous"
        - intent_id: "Onboard"
          destinations:
            - destination_role: "processor_services_product"
              outgoing_intent_id: "Card-Issue"
              routing_completion_mode: "synchronous"
      value_container_construction:
        - container_ref: "customer_funds_container"
          path_pattern: "[Customer-Funds][{self_product}][{ctx.pop}]"
        - container_ref: "settlement_funds_container"
          path_pattern: "[Settlement-Funds][{self_product}]"
      asset_transfer_rules:
        - trigger_id: "Load"
          source_container_ref: "ctx.pop.own_funds"
          destination_container_ref: "customer_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Withdraw"
          source_container_ref: "customer_funds_container"
          destination_container_ref: "ctx.pop.own_funds"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Purchase-Clearing-Issuer"
          source_container_ref: "customer_funds_container"
          destination_container_ref: "settlement_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Refund-Clearing-Issuer"
          source_container_ref: "settlement_funds_container"
          destination_container_ref: "customer_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"

world:
  vendor_agents:
    - vendor_id: "vendor_alpha"
      products:
        - product_id: "prod_prepaid_alpha"
          product_class: "RetailPayment-Card-Prepaid"
          balance_container_ref: "customer_funds_container"
          pipeline_role_bindings:
            entity_roles:
              funding_rail_product: { product_id: "prod_bank_transfer" }
              # other roles as in Stage 1
            value_container_balances:
              - container_ref: "settlement_funds_container"
                opening_amount: 10000000.00
                currency: "USD"

    - vendor_id: "vendor_funding_row"
      vendor_label: "Bank Transfer Rail (RoTW)"
      operational: true
      products:
        - product_id: "prod_bank_transfer"
          product_label: "Bank Transfer"
          product_class: "SinkProduct"
          pipeline_profile_id: "funding_rail_pipeline"   # may bill ctx.instrument per Load-Funding

  pops:
    - pop_id: "pop_main"
      pop_count: 10000
      own_funds:
        opening_amount: 200.00
        daily_income: 30.00
      product_links:
        - vendor_id: "vendor_alpha"
          product_id: "prod_prepaid_alpha"
          known: true
          onboarded_count: 0
          load_target_amount: 100.00
          loads_per_month: 2
          withdraws_per_month: 0
          opening_balance: 0.0
```

All amounts in this fragment are placeholders. Calibration notes are in **`41-balance-knobs.md`**.

#### Stage 4 — `MAL`

- `world.mal` (`object`, optional):
  - `mal_id` (`string`, default `"MAL"`) - must differ from every `vendor_id`.
  - `mal_label` (`string`, default `"Market At Large"`).
- `MAL` (Market At Large) exists in every world, with the defaults when the section is absent.
- `MAL` has no products, no pipeline profile and no control defaults. It is never a target of `product_links[]` or `channel_links[]`.
- `product_links[].onboarded_count`: the sum over one Pop's links must not exceed `pop_count`. The rest of the Pop starts on `MAL`.
- No new Pop parameter. `MAL` absorbs spend at the Pop's own `daily_active`, `daily_transact_count` and `daily_transact_amount`.

#### Stage 5 — share of wallet

- The Stage 4 rule on the sum of `onboarded_count` is removed. Each link's `onboarded_count` is again limited by `pop_count` on its own.
- `world.pops[].spending_needs[]` - required. Each entry:
  - `geography` (`domestic` | `overseas`)
  - `category` (`string`)
  - `presence` (`in_person` | `e_com`)
  - `share` (`float`, `0..1`)
  - `avg_ticket` (`amount`, `> 0`)
- Shares over one Pop's needs must sum to `1`.
- `daily_transact_amount` is the Pop's total spend amount per active person per tick. `daily_transact_count` is not used in Stage 5.
- `product_links[].daily_attrition` (`float`, `0..1`, default `0`) - share of active mass that becomes dormant each tick.
- `world.vendor_agents[].products[]`, for `SinkChannelProduct` only:
  - `served_needs[]` - `geography`, `category`, `presence`
  - `coding_table` - map of category to `{ mcc, threeds_rate }`, and a required `default` entry. `mcc` is four digits. `threeds_rate` is in `[0, 1]`.
- `load_target_amount` and `loads_per_month` decide how much of the Pop's funds each instrument can win.
- Each Pop has one built-in own-funds container and a built-in payment policy sourced from it. The world does not author a Pop profile. `ctx.pop.own_funds` is retired.
- An instrument with a `balance_container_ref` binds `funding_rail_product` in its `entity_roles`.
- The funding-rail profile declares a settlement container, a payment policy sourced from it, `sd_load_pop_to_rail`, and `sd_withdraw_rail_to_pop`. `Load` is addressed to the rail. The issuer no longer forwards `Load`.
- The issuer profile declares `sd_load_rail_to_issuer`, triggered by `sd_load_pop_to_rail`, and `sd_withdraw_issuer_to_rail`. Asset-transfer rules and posting rules may use those demand ids as triggers. The customer-funds credit runs when `sd_load_rail_to_issuer` is `paid`. The customer-funds debit runs when `sd_withdraw_issuer_to_rail` is `paid`. The `settlement_funds` to `withdrawn_funds` posting also runs when `sd_withdraw_issuer_to_rail` is `paid`.
- The issuer still forwards `Withdraw` to the rail. The rail may bill the issuer on that leg.
- `MAL` has one built-in sink container. The world does not author it.
- The stand-in rail's load and withdrawal demands, and `sd_mal_absorb`, use `same_day` dates and `netting` false.
- A settlement demand id may appear in `trigger_ids` of a later settlement demand, in the `trigger_id` of an asset-transfer rule, and in the `trigger_id` of a posting rule. The later item runs when that demand is `paid`.
- Opening `opening_balance` on a link is already settled customer funds. The issuer's opening settlement-container balance must be at least the sum of those opening balances on its instruments.

### Non-payment consequences (ADR-0007)

- `non_payment_sequence` is optional on each fee and each settlement demand. The shipped default config and the pipeline fixture omit it.
- The unpaid aggregate of a contract counts only unpaid payable invoices whose `payment_due_date` has been reached (spec `33`, ADR-0007 decision 18).
- A penalty step's `fixed_amount.currency` must be the world's `money.default_currency` when that is set.
- `penalty_fee_id` must not collide with a `fee_id` or `settlement_demand_id` in the same profile.

### Money storage (ADR-0008)

This section replaces the Stage 3 path placeholder `{ctx.pop}`, the Stage 3 and Stage 5 issuer vault payment sources, the Stage 5 rule that `Load` is addressed only to the rail, and the Stage 5 settlement-container opening-cash check. `E_CONTEXT_CONTAINER_MISUSE` still forbids a local context-scoped container as `source_container_ref` or in `value_container_balances`.

- `product_class` `CustodianProduct` is allowed. The custodian profile declares:
  - a cash container that holds the backing cash,
  - exactly one context-scoped deposit container whose path contains `{ctx.holder}`,
  - payment policies sourced from that cash.
- The custodian names its own containers. Those names are unique within the custodian profile. The engine does not require purpose names such as `settlement_deposit_container` or `fee_deposit_container`. A `CustodianProduct` declares exactly one context-scoped deposit container. The shipped example uses cash container `custodian_cash_container` and deposit container `deposit_container`.
- `value_container_construction[].path_pattern` may contain `{ctx.holder}`. `{ctx.pop}` in a path pattern is retired.
- A claim row is keyed by custodian product, `holder_id` and `claim_ref`. `claim_ref` is the holder's reference. Two holders may reuse the same `claim_ref`. One holder may not.
- `world.pops[].own_funds` additions:
  - `custodian_product` (`object`, optional) - `vendor_id` and `product_id` of a `CustodianProduct`.
  - `cash_share` (`float`, `0..1`) - required when `custodian_product` is set. Default `1` when it is omitted.
  - `claim_ref` (`string`, default `own_funds`) - the Pop's reference for its claim at the custodian.
- An issuer instrument product binds `correspondent_product` in `entity_roles`.
- The issuer profile declares `customer_funds_container` with `{ctx.holder}` and local cash container `customer_funds_cash_container`. It does not declare the correspondent's deposit containers.
- The issuer `customer_funds` ledger path contains `{ctx.holder}`. An accepted purchase posts that holder's `customer_funds` to `settlement_funds` in the tick the money-moving message is accepted. An accepted refund posts the reverse. The load credit posts to that ledger when `sd_load_rail_to_issuer` is paid. A link `opening_balance` opens the ledger row. Available balance reads that ledger row, and is not below zero. A clearing posts even when that drives the ledger row below zero. An instrument with a balance container whose profile misses that ledger, that path, or that load-credit posting is `E_CUSTOMER_FUNDS_LEDGER_INVALID`.
- A `Withdraw` is accepted only when available balance covers the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row. Otherwise it is rejected with `INSUFFICIENT_BALANCE`, and nothing posts. The instrument does not reduce the amount to leave room for the fee. The Pop sizes its request to leave that room (**`31-agents.md`** §Withdraw pass). No config key controls this.
- An accepted `Withdraw` posts that holder's `customer_funds` to `settlement_funds` in the acceptance tick and places no hold. The issuer profile declares `withdrawn_funds`, product-wide, opening at `0`. When `sd_withdraw_issuer_to_rail` is `paid`, the profile posts that amount from `settlement_funds` to `withdrawn_funds`. An unpaid payment to the rail is retried. This delivery does not reverse an accepted `Withdraw`. The shipped issuer profile authors these two posting rules.
- `world.vendor_agents[].products[]` additions for an issuer instrument:
  - `claims[]` - each entry `claim_ref` and `custodian_role`. `claim_ref` is unique for that product at that custodian.
  - `settlement_claim_ref` and `fee_claim_ref` - each is an object `{custodian_role, claim_ref}` that matches an entry of `claims[]`.
- The holder of an issuer claim is the issuer instrument `product_id`.
- A payment policy that pays a claim authors `source_claim` (`object`: `custodian_role`, `claim_ref`) and omits `source_container_ref`. `custodian_role` resolves to a `CustodianProduct`. The claim paid is the paying holder's row for that `claim_ref`.
- An asset-transfer rule may name `source_claim` or `destination_claim` with the same shape. The holder is the product that owns the rule.
- Claim opening rows are authored on the custodian product as `deposit_opening_balances[]`, beside `pipeline_role_bindings`: `holder_id`, `claim_ref`, `opening_amount`, `currency`. The loader reads claim openings only from that product-level array. A claim opening authored only under `value_container_balances` or `pipeline_role_bindings` is not read. Correspondent cash opening is authored on the custodian cash container in `value_container_balances` and must be at least the sum of those rows.
- A `CustodianProduct` profile declares a cash container.
- When a Pop binds a custodian and `cash_share` is below `1`, the custodian authors an opening row for `(pop_id, claim_ref)` whose `opening_amount` equals `(1 - cash_share) × own_funds.opening_amount × pop_count`.
- When a Pop binds a custodian and `cash_share` is `1`, the custodian authors no opening row for that Pop's `(pop_id, claim_ref)`. Such a row is `E_POP_CLAIM_OPENING_INVALID`.
- Every `deposit_opening_balances[]` row carries `currency`, and that currency equals `money.default_currency`. A world that authors any such row and has no `money` section is `E_CLAIM_OPENING_CURRENCY_INVALID`.
- A rail profile that can receive `Load-Funding` lists `Load-Funding` in the `trigger_ids` of `sd_load_pop_to_rail` and of `fee_funding_rail_load` when that fee is present.
- Issuer vault openings for settlement and fees are retired in the shipped world. Shipped settlement claim opening stays `10000000.00`. Shipped fee claim opening stays `15000.00`. Issuer `customer_funds_cash_container` opens at the sum of `opening_balance` on links to that instrument.
- `world.vendor_agents[].products[].deposit_opening_balances[]` is allowed only on a `CustodianProduct`. An authored key on any other product, including an empty list, is `E_DEPOSIT_OPENING_INVALID`. An omitted key loads.
- The shipped default world includes vendor `vendor_proto_bank` and product `prod_proto_bank_deposits`. The engine does not require those ids. A world may replace them.
- Shipped Pop `cash_share` is `0.20`. Opening amount and daily income stay `200` and `30` per pop unit. Shipped Pop `claim_ref` is `own_funds`. A Pop claim opening is `(1 - cash_share) × own_funds.opening_amount × pop_count`, authored as a row with that Pop's `holder_id` and `claim_ref`.
- A banked `Load` is addressed to the Pop's custodian. The custodian profile forwards `Load-Funding` to `ctx.instrument.funding_rail_product`. The rail profile accepts `Load` and `Load-Funding`. `Load-Funding` is not a reserved outgoing id.
- `sd_load_pop_to_rail.debtor_role` is `load_payer` when any Pop binds a custodian, and `ctx.pop` when none does. Runtime resolves `load_payer` to `ctx.origin` when that origin is a `CustodianProduct`, and to `ctx.pop` otherwise.
- `E_OPENING_CASH_SHORT` compares the issuer's `customer_funds_cash_container` opening amount to the sum of `opening_balance` on links to that instrument.
- The issuer settlement ledger maps to the correspondent settlement claim. The map authors the same `custodian_role` and `claim_ref` as `settlement_claim_ref`.

Illustrative fragment:

```yaml
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "custodian_deposit_pipeline"
      transaction_intents:
        - intent_id: "Load"
          destinations:
            - destination_role: "ctx.instrument.funding_rail_product"
              outgoing_intent_id: "Load-Funding"
              routing_completion_mode: "synchronous"
      value_container_construction:
        - container_ref: "custodian_cash_container"
          path_pattern: "[Container][{product_role}][Cash]"
        - container_ref: "deposit_container"
          path_pattern: "[Container][{product_role}][Deposit][{ctx.holder}]"
      settlement_payment_policies:
        - applies_to_category: "fee"
          source_container_ref: "custodian_cash_container"
        - applies_to_category: "settlement_demand"
          source_container_ref: "custodian_cash_container"

    - pipeline_profile_id: "prepaid_card_pipeline"
      value_container_construction:
        - container_ref: "customer_funds_container"
          path_pattern: "[Container][{product_role}][Customer][{ctx.holder}]"
        - container_ref: "customer_funds_cash_container"
          path_pattern: "[Container][{product_role}][Customer-Cash]"
      asset_transfer_rules:
        - trigger_id: "sd_load_rail_to_issuer"
          source_claim:
            custodian_role: "correspondent_product"
            claim_ref: "settlement"
          destination_container_ref: "customer_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
        - trigger_id: "Purchase-Clearing-Issuer"
          source_container_ref: "customer_funds_container"
          destination_claim:
            custodian_role: "correspondent_product"
            claim_ref: "settlement"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "same_day"
      settlement_payment_policies:
        - applies_to_category: "fee"
          source_claim:
            custodian_role: "correspondent_product"
            claim_ref: "fees"
        - applies_to_category: "settlement_demand"
          source_claim:
            custodian_role: "correspondent_product"
            claim_ref: "settlement"

world:
  vendor_agents:
    - vendor_id: "vendor_proto_bank"
      products:
        - product_id: "prod_proto_bank_deposits"
          product_class: "CustodianProduct"
          pipeline_profile_id: "custodian_deposit_pipeline"
          pipeline_role_bindings:
            value_container_balances:
              - container_ref: "custodian_cash_container"
                opening_amount: 0.00
                currency: "USD"
          deposit_opening_balances:
            - holder_id: "prod_prepaid_alpha"
              claim_ref: "settlement"
              opening_amount: 10000000.00
              currency: "USD"
            - holder_id: "prod_prepaid_alpha"
              claim_ref: "fees"
              opening_amount: 15000.00
              currency: "USD"

    - vendor_id: "vendor_alpha"
      products:
        - product_id: "prod_prepaid_alpha"
          claims:
            - claim_ref: "settlement"
              custodian_role: "correspondent_product"
            - claim_ref: "fees"
              custodian_role: "correspondent_product"
          settlement_claim_ref:
            custodian_role: "correspondent_product"
            claim_ref: "settlement"
          fee_claim_ref:
            custodian_role: "correspondent_product"
            claim_ref: "fees"
```

The cash opening `0.00` in this fragment is a placeholder. The authored cash must be at least the sum of `deposit_opening_balances[]`.

### Spec-level acceptance checklist for this phase

- YAML schema defines Money, Currency Catalog, FX, Calendar, and Region contracts without requiring runtime implementation in this phase.
- Pipeline contracts are defined as reusable `pipeline_profiles` and attached per product via `pipeline_profile_id`.
- FX supports both first-class sources (`local_file`, `frankfurter_sources[]`) and explicit selection policy.
- Multiple Frankfurter source instances are supported via `source_id` and `source_refs`.
- Frankfurter selection is configurable via `base_country` and explicit `country_provider_map`.
- Calendar supports both first-class holiday sources (`local_file`, `nager_date`) and explicit selection policy.
- Region references calendar object; working-day rules remain in calendar object.
- World entities may map to regions via `region_id`, enabling region-specific calendar context.
- `settlement_trigger_event` remains part of schema contracts and is runtime-targeted with invoice/settlement lifecycle processing in v4 scope.
- `routing_completion_mode` on destinations defines root-blocking (`synchronous`) vs deferred (`asynchronous`) fan-out behavior.
- Settlement-demand sequences are separate from fee sequences and may reverse creditor/debtor direction by net flow.
- Lifecycle date fields are explicit (`accrual_date`, `invoice_issue_date`, `payment_due_date`) and must not be conflated.
- Pipeline `transaction_intents[]` is transport/routing-only and must not include behavior-generation coefficients (for example `source_volume_ratio`).
- Pop behavior knobs include `world.pops[].refund_to_purchase_ratio` for refund-intent generation policy.
- Example YAML files exist for currency catalog, local FX rates, and local calendar holiday overlays.

### Deferred beyond v0

- Multi-market and ROW topologies in config.
- Rich institution catalogs beyond the single-vendor slice.
- Deep override layering and anchor/alias conventions.
- Full command-auth configuration for Person/PiC authority.
- Rail-level settlement netting/dispute workflows beyond direct-payment lifecycle.

---

## Contents (to complete)

- Directory structure (e.g., scenarios/, agents/, rails/)
- Anchor/alias conventions for portfolios
- Override order (scenario vs base)
- Validation errors: path reporting for authors
