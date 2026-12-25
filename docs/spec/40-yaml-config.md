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
- Channel-directed spend (**ADR-0005**) also executes under `v3_runtime` and replaces the earlier pop→issuer contract in place. No new schema value or compatibility gate is introduced before the first release (**`CLAUDE.md`**, no backward compatibility).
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

Until handoff **`83`** (Stage 2 of **ADR-0006**) is delivered, these `debug_history_*` keys are **validated/reserved**. From that delivery they are runtime-binding:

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
- `product_class` (`string`) - For v0, allow `GenericProduct` or `RetailPayment-Card-Prepaid`.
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
- `refund_to_purchase_ratio` (`float`, `0..1`) - Pop behavior knob for refund-intent generation as a share of purchase volume.
- `product_links` (`array[object]`, min length 1)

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

**Superseded (ADR-0005).** This minimal example has no channel, so its Pop would never spend. Shipped configs are migrated in Stage 1 (**`77-channel-routing-stage1-handoff.md`**).

```yaml
config_version: "v0"

scenario:
  id: "prototype_vendor_pop_v1"
  seed: 424242
  market_id: "market_local_v0"

simulation:
  tick_wall_clock_base_ms: 1000
  debug_history_max_ticks: 30
  debug_history_default_ticks: 7
  intake_window_ms: 500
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

  pops:
    - pop_id: "pop_main"
      pop_label: "Main Pop Segment"
      pop_count: 10000
      daily_onboard: 0.03
      daily_active: 0.40
      daily_transact_count: 1.2
      daily_transact_amount: 22.5
      refund_to_purchase_ratio: 0.01
      product_links:
        - vendor_id: "vendor_alpha"
          product_id: "prod_prepaid_alpha"
          known: true
          onboarded_count: 0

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
  - `trigger_id` (`string`) - transaction intent ID or fee ID
  - `source_ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `destination_ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `amount_basis` (`string`)
  - `value_date_policy` (`string`) - same allowed set as above
  - `value_date_offset_days` (`integer`, `>= 0`) - required when `value_date_policy` contains `plus_x`
  - `value_container_construction` (`array[object]`) - value-container construction contracts:
  - `container_ref` (`string`, unique) - symbolic reference used by asset-transfer rules
  - `path_pattern` (`string`) - container path template that may include role placeholders
  - `asset_transfer_rules` (`array[object]`) - value-container movement contracts:
  - `trigger_id` (`string`) - transaction intent ID or fee ID
  - `source_container_ref` (`string`) - reference to `value_container_construction[].container_ref`
  - `destination_container_ref` (`string`) - reference to `value_container_construction[].container_ref`
  - `amount_basis` (`string`)
  - `value_date_policy` (`string`) - same allowed set as above
  - `value_date_offset_days` (`integer`, `>= 0`) - required when `value_date_policy` contains `plus_x`
  - `fee_sequences` (`array[object]`) - ordered fee execution:
  - `sequence_id` (`string`)
  - `fees` (`array[object]`)
    - `fee_id` (`string`)
    - `trigger_ids` (`array[string]`) - transaction intent IDs and/or prior fee IDs
    - `beneficiary_role` (`string`) - role of fee beneficiary agent (creditor side)
    - optional `payer_role` (`string`) - role of fee payer agent (debtor side) when direction must be explicit
    - optional `beneficiary_product_role` (`string`) - role of beneficiary product when beneficiary has more than one product and target product must be unambiguous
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
  - `settlement_demand_sequences` (`array[object]`) - ordered settlement-demand accrual execution:
  - `sequence_id` (`string`)
  - `settlement_demands` (`array[object]`)
    - `settlement_demand_id` (`string`)
    - `trigger_ids` (`array[string]`) - transaction intent IDs and/or prior settlement-demand IDs
    - `creditor_role` (`string`)
    - `debtor_role` (`string`)
    - `invoice_category` (`string`) - must be `settlement_demand`
    - `invoice_issue_date_policy` (`string`) - issue-date policy token
    - `invoice_issue_date_offset_days` (`integer`, `>= 0`) - required when issue-date policy contains `plus_x`
    - `payment_due_date_policy` (`string`) - due-date policy token
    - `payment_due_date_offset_days` (`integer`, `>= 0`) - required when due-date policy contains `plus_x`
    - one or more amount drivers:
      - `amount_percentage`
      - `formula_ref`
    - settlement policy/date primitives:
      - must use the same policy token family and `plus_x` offset rules used by intents/fees/postings/transfers
  - `settlement_payment_policies` (`array[object]`) - payer-side payment execution controls:
    - `applies_to_category` (`string`) - `fee` or `settlement_demand`
    - `source_container_ref` (`string`) - payer-side payment source container
    - optional `auto_pay_enabled` (`boolean`)
    - optional `hold_default` (`boolean`)
    - optional `grace_ticks` (`integer`, `>= 0`)
    - optional `non_payable_statement` (`boolean`) - when true, advisement is informational only and excluded from payment action queues
  - `ledger_value_container_map` (`array[object]`) - reconciliation mapping:
  - `ledger_ref` (`string`) - reference to `ledger_construction[].ledger_ref`
  - `container_ref` (`string`) - reference to `value_container_construction[].container_ref`
  - `mapping_mode` (`string`) - `one_to_one` or `aggregate`

#### Intent of `beneficiary_product_role`

- `beneficiary_role` identifies **which agent** receives the fee economics.
- `beneficiary_product_role` identifies **which product of that beneficiary agent** owns the fee contract and downstream settlement behavior.
- Use `beneficiary_product_role` when:
  - beneficiary agent has multiple products, or
  - product-specific fee contracts differ within the same beneficiary agent.
- It may be omitted only when beneficiary product is unambiguous from role bindings.

#### Intent of `payer_role` for fee directionality

- `payer_role` is optional for simple one-direction fee contracts where debtor is implied.
- `payer_role` should be explicit for bilateral fee contracts where direction can flip by scenario context (for example interchange reimbursement).
- Runtime outputs must still emit resolved creditor/debtor identities even when `payer_role` is implicit.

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

- Opposing-direction settlement-demand accruals (for example purchase settlement vs refund settlement) should net naturally by aggregation of signed directional accruals in the same grouping tuple.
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

**Superseded topology (ADR-0005).** This example still shows the retired path: the Pop linked only to the issuer product, the issuer routing to scheme and processor, and sinks binding a fixed `payer_role`. It remains a valid reference for the shape of fees, demands, postings, transfers and payment policies. For routing, pop links and party references, use "Channel-directed spend extension" → "Stage 1 example".

```yaml
config_version: "v0"

scenario:
  id: "prototype_vendor_pop_v1"
  seed: 424242
  market_id: "market_local_v0"
  start_date: "today" # or "2026-01-01"

money:
  amount_rounding_mode: "half_up"
  default_currency: "USD"
  enforce_money_object: true

currency_catalog:
  source_type: "local_file"
  local_file:
    path: "configs/reference/currency_catalog_iso4217_sample.yaml"
    format: "yaml"
  allow_local_overrides: true

fx:
  source_policy: "local_override_then_frankfurter"
  sources:
    local_file:
      enabled: true
      path: "configs/reference/fx_rates_local_example.yaml"
      format: "yaml"
  frankfurter_sources:
    - source_id: "frankfurter_ecb"
      enabled: true
      base_url: "https://api.frankfurter.dev/v2"
      base_country: "DE"
      country_provider_map:
        DE: "ECB"
      default_provider: "ECB"
    - source_id: "frankfurter_usfrb"
      enabled: true
      base_url: "https://api.frankfurter.dev/v2"
      base_country: "US"
      country_provider_map:
        US: "FED"
      default_provider: "FED"
  source_refs: ["frankfurter_ecb", "frankfurter_usfrb"]

calendars:
  - calendar_id: "cal_global_default"
    weekend_profile: "sat_sun"
    non_working_overrides:
      - "2026-12-31"
    holiday_source_policy: "local_override_then_nager"
    holiday_sources:
      local_file:
        enabled: true
        path: "configs/reference/calendar_local_example.yaml"
      nager_date:
        enabled: true
        base_url: "https://date.nager.at/api/v3"
        country_code: "US"
        types: ["Public", "Bank"]

regions:
  - region_id: "region_main"
    calendar_id: "cal_global_default"
    label: "Main Region"

pipeline:
  pipeline_schema_version: "v3_runtime"
  pipeline_profiles:
    - pipeline_profile_id: "prepaid_card_pipeline"
      transaction_intents:
        - intent_id: "Transact-Purchase-Clearing"
          destinations:
            - destination_role: "scheme_access_product"
              outgoing_intent_id: "Transact-Purchase-Clearing-Scheme"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
            - destination_role: "processor_services_product"
              outgoing_intent_id: "Transact-Purchase-Clearing-Processor"
              value_date_policy: "same_day"
              value_date_offset_days: 0
              amount_basis: "transaction_intent_amount"
              currency_mode: "inherit"
      ledger_construction:
        - ledger_ref: "customer_funds"
          path_pattern: "[Managed-Funds][{product_role}][Customer-Funds]"
        - ledger_ref: "settlement_funds"
          path_pattern: "[Managed-Funds][{product_role}][Settlement-Funds]"
      posting_rules:
        - trigger_id: "Transact-Purchase-Clearing"
          source_ledger_ref: "customer_funds"
          destination_ledger_ref: "settlement_funds"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "next_working_day_plus_x"
          value_date_offset_days: 0
      value_container_construction:
        - container_ref: "customer_funds_container"
          path_pattern: "[Managed-Funds][Customer-Funds][{product_role}]"
        - container_ref: "settlement_funds_container"
          path_pattern: "[Managed-Funds][Settlement-Funds][{product_role}]"
      asset_transfer_rules:
        - trigger_id: "Transact-Purchase-Clearing"
          source_container_ref: "customer_funds_container"
          destination_container_ref: "settlement_funds_container"
          amount_basis: "transaction_intent_amount"
          value_date_policy: "next_working_day_plus_x"
          value_date_offset_days: 0
      fee_sequences: []
      ledger_value_container_map:
        - ledger_ref: "settlement_funds"
          container_ref: "settlement_funds_container"
          mapping_mode: "aggregate"
    - pipeline_profile_id: "scheme_access_pipeline"
      transaction_intents: []
      ledger_construction:
        - ledger_ref: "scheme_fee_receivable"
          path_pattern: "[Managed-Funds][{product_role}][Settlement-Funds][{payer_role}]"
      posting_rules:
        - trigger_id: "fee_scheme_access"
          source_ledger_ref: "scheme_fee_receivable"
          destination_ledger_ref: "scheme_fee_receivable"
          amount_basis: "fee_amount"
          value_date_policy: "next_month_day_plus_x"
          value_date_offset_days: 5
      value_container_construction: []
      asset_transfer_rules: []
      fee_sequences:
        - sequence_id: "scheme_fee_sequence"
          fees:
            - fee_id: "fee_scheme_access"
              trigger_ids: ["Transact-Purchase-Clearing-Upstream"]
              beneficiary_role: "self_agent"
              beneficiary_product_role: "self_product"
              settlement_value_date_policy: "next_month_day_plus_x"
              settlement_value_date_offset_days: 5
              settlement_trigger_event: "invoice_transaction_event"
              count_cost:
                amount: 0.01
                currency: "USD"
              amount_percentage: 0.0015
      ledger_value_container_map: []
    - pipeline_profile_id: "processor_services_pipeline"
      transaction_intents: []
      ledger_construction:
        - ledger_ref: "processor_fee_receivable"
          path_pattern: "[Managed-Funds][{product_role}][Settlement-Funds][{payer_role}]"
      posting_rules:
        - trigger_id: "fee_processor_services"
          source_ledger_ref: "processor_fee_receivable"
          destination_ledger_ref: "processor_fee_receivable"
          amount_basis: "fee_amount"
          value_date_policy: "next_month_day_plus_x"
          value_date_offset_days: 5
      value_container_construction: []
      asset_transfer_rules: []
      fee_sequences:
        - sequence_id: "processor_fee_sequence"
          fees:
            - fee_id: "fee_processor_services"
              trigger_ids: ["Transact-Purchase-Clearing-Upstream"]
              beneficiary_role: "self_agent"
              beneficiary_product_role: "self_product"
              settlement_value_date_policy: "next_month_day_plus_x"
              settlement_value_date_offset_days: 5
              settlement_trigger_event: "invoice_transaction_event"
              count_cost:
                amount: 0.03
                currency: "USD"
      ledger_value_container_map: []

world:
  vendor_agents:
    - vendor_id: "vendor_alpha"
      region_id: "region_main"
      vendor_label: "Vendor Alpha"
      operational: true
      products:
        - product_id: "prod_prepaid_alpha"
          product_label: "Alpha Prepaid Card"
          product_class: "RetailPayment-Card-Prepaid"
          pipeline_profile_id: "prepaid_card_pipeline"
          pipeline_role_bindings:
            entity_roles:
              product_role: { product_id: "prod_prepaid_alpha" }
              scheme_access_product: { product_id: "prod_scheme_access" }
              processor_services_product: { product_id: "prod_processor_services" }
            default_product_role: "product_role"
    - vendor_id: "vendor_scheme"
      region_id: "region_main"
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
              payer_role: { agent_id: "vendor_alpha" }
            default_product_role: "self_product"
    - vendor_id: "vendor_processor"
      region_id: "region_main"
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
              payer_role: { agent_id: "vendor_alpha" }
            default_product_role: "self_product"
  pops:
    - pop_id: "pop_main"
      region_id: "region_main"
      pop_label: "Main Pop Segment"
      pop_count: 10000
      daily_onboard: 0.03
      daily_active: 0.40
      daily_transact_count: 1.2
      daily_transact_amount:
        amount: 22.5
        currency: "USD"
      refund_to_purchase_ratio: 0.01
      product_links:
        - vendor_id: "vendor_alpha"
          product_id: "prod_prepaid_alpha"
          known: true
          onboarded_count: 0
```

### Illustrative v4 extension snippet (Vendor Alpha issuer fee + Scheme-issued settlement demand)

**Superseded trigger ids and payer (ADR-0005).** The trigger ids and `payer_role` below belong to the retired path; the Stage 1 example shows their replacements.

This snippet is additive to the v3 example and demonstrates:
- Vendor Alpha accrues a 2% issuer fee on `Transact-Purchase-Clearing` (from cardholder flow),
- cardholder statement is emitted as non-payable/netted informational advisement,
- fee proceeds are posted/transferred into the same settlement-payment source container used for outgoing obligations,
- Scheme Access pipeline issues settlement demand where Vendor Alpha is debtor and Scheme is creditor.

```yaml
pipeline:
  pipeline_profiles:
    - pipeline_profile_id: "prepaid_card_pipeline"
      fee_sequences:
        - sequence_id: "issuer_fee_sequence"
          fees:
            - fee_id: "fee_issuer_cardholder_2pct"
              trigger_ids: ["Transact-Purchase-Clearing"]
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
              trigger_ids: ["Transact-Purchase-Clearing-Scheme"]
              creditor_role: "self_product"
              debtor_role: "payer_role"
              invoice_category: "settlement_demand"
              invoice_issue_date_policy: "next_working_day"
              invoice_issue_date_offset_days: 0
              payment_due_date_policy: "same_day"
              payment_due_date_offset_days: 0
              formula_ref: "net_settlement_purchase_minus_refund"
```

### Channel-directed spend extension (ADR-0005)

**Binding:** runtime-binding (**ADR-0005**, Accepted 2026-12-23). This extension is part of the one config contract. It is not gated by a schema version, and it supersedes the older examples in this chapter wherever they show a Pop transacting with the issuer product.

Behavior is defined in **`33-transaction-pipeline.md`** (routing) and **`31-agents.md`** (agents and product classes). This section defines the config surface only.

#### What changes for an author

- Existing pipeline fields keep their meaning, except as listed here.
- A Pop spends only through `channel_links[]`. A config without them loads, but its Pops never spend (warning).
- `transaction_intents[].intent_id` is matched exactly against the incoming intent id at every product, including for Pop-emitted roots. The `refund` substring convention is retired.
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

Allowed in: `destinations[].destination_role`, fee `beneficiary_role` / `beneficiary_product_role` / `payer_role`, settlement-demand `creditor_role` / `debtor_role`, and `{...}` placeholders of `path_pattern`.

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

This is the target content of `configs/prototype_v3_runtime_example.yaml` after Stage 1. Top-level sections not shown (`scenario`, `simulation`, `money`, `control_defaults`) are as in that file today. Fee, demand, posting and transfer fields not shown keep today's values; only routing and party references change.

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

- Stages 2–5 are **specified, not yet delivered**. Each becomes part of the one config contract when its handoff is delivered: **`78`** (Stage 2), **`79`** (Stage 3), **`80`** (Stage 4), **`81`** (Stage 5).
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
  - `daily_load` (`float`, `0..1`, default `0`).
  - `daily_withdraw` (`float`, `0..1`, default `0`).
  - `opening_balance` (`number` or money object, `>= 0`, default `0`) - total for the link.

Money-typed Pop fields follow the rule of `daily_transact_amount`: a scalar is in `money.default_currency`; a money object must name that currency.

`world.vendor_agents[].products[]` additions:

- `balance_container_ref` (`string`, optional) - for instrument classes only. Must name a context-scoped container of the product's profile.

There is no key for leaving an instrument. A Pop leaves quietly through `daily_load` and `daily_withdraw`. Offboarding by the issuer is not specified yet (**ADR-0005**, open question 8).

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
          daily_load: 0.25
          daily_withdraw: 0.0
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

- No new config key.
- The Stage 4 rule on the sum of `onboarded_count` is removed. Each link's `onboarded_count` is again limited by `pop_count` on its own.
- Meaning changes, not shape:
  - `daily_active`, `daily_transact_count` and `daily_transact_amount` define the Pop's **total** spend demand, not demand per instrument link.
  - `load_target_amount` and `daily_load` decide how much of that demand each instrument can win.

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
