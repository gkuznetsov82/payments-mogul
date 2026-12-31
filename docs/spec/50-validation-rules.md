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

## Channel-directed spend validation set (ADR-0005)

**Binding:** required for every config (**ADR-0005**, Accepted 2026-12-23). Not gated by schema version. Config surface: **`40-yaml-config.md`** §Channel-directed spend extension. Behavior: **`33-transaction-pipeline.md`**, **`31-agents.md`**.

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
| `E_INVALID_PRODUCT_CLASS` | `product_class` not in `{GenericProduct, RetailPayment-Card-Prepaid, SinkProduct, SinkChannelProduct}` (allowed set extended), or a value of `accepted_instrument_classes` not in that set. |
| `E_CHANNEL_ACCEPTANCE_INVALID` | `accepted_instrument_classes` missing or empty on a `SinkChannelProduct`, or present on any other class. |
| `E_CHANNEL_LINK_TARGET_MISSING` | `channel_links[]` references an unknown `(vendor_id, product_id)`. |
| `E_CHANNEL_LINK_CLASS_INVALID` | `channel_links[]` target is not a `SinkChannelProduct`. |
| `E_CHANNEL_LINK_DUPLICATE` | The same `(vendor_id, product_id)` appears twice in one Pop's `channel_links[]`. |
| `E_CHANNEL_SHARE_INVALID` | `spend_share` outside `[0, 1]`, or the sum over one Pop's `channel_links[]` is greater than `1`. |
| `E_PIPELINE_ROLE_NAME_RESERVED` | A key of `entity_roles` begins with `ctx.`. |
| `E_PIPELINE_CONTEXT_REF_INVALID` | A reference begins with `ctx.` but is not one of `ctx.instrument`, `ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`, `ctx.pop`, or `ctx.holder`. `ctx.holder` is allowed only in a `path_pattern`. |
| `E_PIPELINE_CONTEXT_REF_UNRESOLVED` | The static route walk meets a context reference that cannot resolve: `ctx.instrument.<role>` where the instrument product does not bind `<role>`; `ctx.upstream` in a rule triggered at the origin product by the root intent; or a destination that resolves to no existing product. |
| `E_PIPELINE_ROUTE_CYCLE` | The static route walk visits the same `(product, incoming intent id)` twice on one path. |

Existing codes keep their conditions, including `E_PIPELINE_SCHEMA_VERSION_INVALID` (allowed set unchanged), `E_PIPELINE_ROLE_UNRESOLVED` for bound roles, and the rule that a synchronous leg must be `same_day`.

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

## Later stages of ADR-0005: validation

- Stages 2 and 3 were delivered on 2026-12-25 and their codes are required. Stage 4 was delivered on 2026-12-26 and its codes are required. Stage 5 is **specified, not yet delivered**. Its codes become required when handoff **`81`** is delivered.
- Codes are stable and must be returned exactly as written.
- A code listed as "extended" keeps its earlier conditions and gains the one stated.

### Stage 2 — message patterns

Static route walk, changed:

- For each root (`Spend`, `Return`), the walk starts from the channel messages of the channel's `message_pattern` instead of the root id: the root id itself for `single_message`; `<root>-Authorization` and `<root>-Clearing`, each walked separately, for `dual_message`.

Hard errors:

| Code | Condition |
|---|---|
| `E_CHANNEL_MESSAGE_PATTERN_INVALID` | `message_pattern` missing on a `SinkChannelProduct`, not one of `single_message` / `dual_message`, or present on any other class. |
| `E_CHANNEL_CAPTURE_PARAM_INVALID` | `dual_message` without `capture_delay_days`; `capture_delay_days` not an integer `>= 1`; `capture_rate` outside `[0, 1]`; or either key present on a `single_message` channel or on another class. |
| `E_PIPELINE_INTENT_ID_RESERVED` | An `outgoing_intent_id` equals a reserved channel message id (`Spend-Authorization`, `Spend-Clearing`, `Return-Authorization`, `Return-Clearing`) or a Pop-emitted root id (`Spend`, `Return`). |

Warnings:

| Code | Condition |
|---|---|
| `W_SPEND_ROUTE_MISSES_INSTRUMENT` | Extended: evaluated on the `Spend-Authorization` walk for a `dual_message` channel. |
| `W_CLEARING_ROUTE_MISSES_INSTRUMENT` | The `Spend-Clearing` or `Return-Clearing` walk of a `dual_message` channel does not reach the instrument product. Holds would never be released, and no money would move at the issuer. |

Runtime reason codes: none new. A clearing that cannot complete reports the gate reason of the product that stopped it.

### Stage 3 — issuer-directed intents and balances

Static route walk, extended:

- For every Pop and every `product_links[]` entry with `known: true`, each of `Onboard`, `Load` and `Withdraw` is walked, starting at the instrument product.
- The reference checks of the walk apply to these walks as well.

Hard errors:

| Code | Condition |
|---|---|
| `E_POP_OWN_FUNDS_INVALID` | `own_funds` missing on a Pop, or `opening_amount` or `daily_income` negative. |
| `E_POP_LINK_AMOUNT_INVALID` | `load_target_amount` or `opening_balance` negative. |
| `E_RATE_OUT_OF_RANGE` | `daily_onboard` or `daily_active` outside `[0, 1]`. `daily_load` and `daily_withdraw` are retired and are not accepted. |
| `E_FUNDING_CADENCE_INVALID` | `loads_per_month` or `withdraws_per_month` is negative. |
| `E_AMOUNT_CURRENCY_WITHOUT_MONEY` | Extended: any money-typed Pop field authored as a money object while `money.default_currency` is not set. |
| `E_AMOUNT_CURRENCY_MISMATCH` | Extended: the currency of any money-typed Pop field differs from `money.default_currency`. |
| `E_BALANCE_CONTAINER_INVALID` | `balance_container_ref` on a product that is not an instrument class; or naming a container not defined in the product's profile; or naming a container that is not context-scoped. |
| `E_CONTEXT_CONTAINER_MISUSE` | A context-scoped container appears in `value_container_balances`, or as `source_container_ref` of a `settlement_payment_policies[]` entry. |
| `E_POP_FUNDS_REF_INVALID` | `ctx.pop.own_funds` on both sides of one asset-transfer rule; in a rule that is not `same_day`; or anywhere other than an asset-transfer rule's container references. |
| `E_OPENING_BALANCE_WITHOUT_CONTAINER` | `opening_balance > 0` on a link whose instrument has no `balance_container_ref`. |
| `E_PIPELINE_INTENT_ID_RESERVED` | Extended: an `outgoing_intent_id` equals `Onboard`, `Load` or `Withdraw`. |

`E_CONTAINER_REF_NOT_FOUND` keeps its condition; `ctx.pop.own_funds` is exempt from it.

Warnings:

| Code | Condition |
|---|---|
| `W_INSTRUMENT_NO_BALANCE_CONTAINER` | An instrument product has no `balance_container_ref`, and its profile declares no `{ctx.holder}` container. Pops can onboard to it but can neither load nor spend. When that profile declares a `{ctx.holder}` container, the world is `E_HOLDER_CONTAINER_INVALID`. |
| `W_BALANCE_NOT_FUNDED` | Stage 3 and Stage 4: an instrument has a balance container, but no asset-transfer rule triggered by `Load` credits it. Stage 5 replaces this: the warning is returned when no asset-transfer rule triggered by `sd_load_rail_to_issuer` credits the balance container. |
| `W_POP_NEVER_LOADS` | A known instrument link has `opening_balance` of zero and either `load_target_amount` of zero, or `loads_per_month` of zero. The Pop will never spend through it. |
| `W_SPEND_ROUTE_MISSES_INSTRUMENT` | Meaning strengthened: every `Spend` on that route is rejected at run time (`INSTRUMENT_NOT_ON_ROUTE`). |

Runtime reason codes introduced:

- `INSUFFICIENT_BALANCE` - the Pop's available balance at the instrument is zero for a spend, or a `Withdraw` whose available balance cannot cover the amount that would be accepted plus every fee that acceptance will take from the same `customer_funds` row.
- `INSTRUMENT_NOT_ON_ROUTE` - an `authorization` or `financial` message whose synchronous route does not include the instrument.
- `NO_BALANCE_CONTAINER` - a `Load` to an instrument that has no balance container. From Stage 5 the `Load` is addressed to the rail; the rejection still applies when the named instrument has no balance container.

### Stage 4 — `MAL`

Hard errors:

| Code | Condition |
|---|---|
| `E_MAL_ID_INVALID` | `world.mal.mal_id` is empty or equals a `vendor_id`. |
| `E_ONBOARDED_TOTAL_INVALID` | The sum of `onboarded_count` over one Pop's `product_links[]` is greater than `pop_count`. |

- A `product_links[]` or `channel_links[]` entry that names `mal_id` as its `vendor_id` fails with the existing target-missing codes.
- A control command addressed to `mal_id` is rejected like a command for an unknown vendor.

Runtime reason codes introduced:

- `OK_MAL_ABSORBED` - outcome reason of spend absorbed by `MAL`.

### Stage 5 — share of wallet

- `E_ONBOARDED_TOTAL_INVALID` is retired with exclusive onboarding. The per-link rule `0 <= onboarded_count <= pop_count` remains.

| Code | Condition |
|---|---|
| `E_SPENDING_NEEDS_INVALID` | `spending_needs` missing or empty; a share outside `[0, 1]`; shares that do not sum to `1`; `avg_ticket` not above zero; or `geography` / `presence` outside the allowed set. |
| `E_CHANNEL_NEEDS_INVALID` | `served_needs` or `coding_table` missing on a `SinkChannelProduct`, present on any other class, or a coding entry whose `mcc` is not four digits or whose `threeds_rate` is outside `[0, 1]`. `coding_table` must contain `default`. |
| `E_ATTRITION_OUT_OF_RANGE` | `daily_attrition` outside `[0, 1]`. |
| `E_POP_FUNDS_REF_INVALID` | Extended: `ctx.pop.own_funds` appears anywhere. The Stage 3 exemption is retired. |
| `E_POP_SETTLEMENT_INVALID` | A funding settlement demand required by Stage 5 is missing, or does not name `ctx.pop` as creditor or debtor where Stage 5 requires it. ADR-0008 replaces the debtor of `sd_load_pop_to_rail` as stated in the Money storage validation set. |
| `E_FUNDING_RAIL_UNBOUND` | An instrument has a `balance_container_ref` and does not bind `funding_rail_product`. |
| `E_OPENING_CASH_SHORT` | An issuer's opening settlement-container balance is below the sum of `opening_balance` on links to its instruments. ADR-0008 replaces this condition as stated in the Money storage validation set. |
| `E_NETTING_INVALID` | `settlement_demands[].netting` is present and is not a boolean. |

| Code | Condition |
|---|---|
| `W_NEED_UNSERVED` | A Pop spending need matches no channel's `served_needs`. That need is absorbed by `MAL`. |
| `W_BALANCE_NOT_FUNDED` | Stage 5 form: an instrument has a balance container, but no asset-transfer rule triggered by `sd_load_rail_to_issuer` credits it. |

## Non-payment consequences validation set (ADR-0007)

Hard errors, binding since handoff `91` was delivered on 2026-12-27:

| Code | Condition |
|---|---|
| `E_NON_PAYMENT_EVENT_TYPE_INVALID` | A sequence step's `event_type` is missing or not one of `warning`, `penalty`, `disable_tx`. |
| `E_NON_PAYMENT_STEP_INVALID` | A step is missing `text`, `date_policy` is outside the allowed set, a `plus_x` policy has no offset, or `overdue_amount` is present and not above zero. |
| `E_NON_PAYMENT_PENALTY_INVALID` | A `penalty` step has neither `amount_percentage` nor `fixed_amount`; `amount_percentage` is not above zero; `fixed_amount.amount` is negative; `continue_while_unpaid` is true and a recurrence field is missing; a recurrence field is present while `continue_while_unpaid` is false; `recurrence_anchor` is not `previous_fire` or `payment_due_date`; or a non-penalty step carries a penalty field. |
| `E_NON_PAYMENT_PENALTY_ID_INVALID` | `penalty_fee_id` is missing on a penalty step, or collides with a `fee_id` or `settlement_demand_id` in the same profile. |

Runtime reason code:

- `COUNTERPARTY_TX_DISABLED` - the creditor product has closed its gate for that counterparty.

## Money storage validation set (ADR-0008)

Hard errors, binding when handoff `92` is delivered:

| Code | Condition |
|---|---|
| `E_INVALID_PRODUCT_CLASS` | Extended: `CustodianProduct` is an allowed class. |
| `E_CUSTODIAN_INVALID` | `own_funds.custodian_product` or `correspondent_product` names a missing product, or a product that is not `CustodianProduct`. |
| `E_CASH_SHARE_INVALID` | `cash_share` missing when a custodian is bound; outside `[0, 1]`; or not `1` when no custodian is bound and the field is present with another value. |
| `E_BALANCE_CONTAINER_INVALID` | Extended: a context-scoped path must contain `{ctx.holder}`. `{ctx.pop}` in a path is rejected. |
| `E_HOLDER_CONTAINER_INVALID` | A `{ctx.holder}` container is neither the custodian's deposit container nor an instrument balance container. Also when an instrument has no `balance_container_ref` and its bound profile declares a `{ctx.holder}` container. |
| `E_CREDITOR_RECEIPT_MISSING` | A product that can issue a fee or a settlement demand has no receipt for that category: no claim for the category, and no payment policy that names a receipt for the category. |
| `E_CORRESPONDENT_UNBOUND` | An issuer instrument has a balance container and does not bind `correspondent_product`. |
| `E_OPENING_CASH_SHORT` | Replaces the Stage 5 condition: an issuer's `customer_funds_cash_container` opening amount is below the sum of `opening_balance` on links to that instrument. |
| `E_CUSTODIAN_CASH_SHORT` | A custodian's opening cash is below the sum of its `deposit_opening_balances[]`. |
| `E_CLAIM_SOURCE_INVALID` | A payment policy or asset-transfer side authors both a claim endpoint and a container ref, or authors neither; `source_claim` or `destination_claim` names a bound role that is not a `CustodianProduct`; or names a `claim_ref` the paying or owning holder does not declare. |
| `E_CLAIM_REF_INVALID` | A holder declares a duplicate `claim_ref` at one custodian; an issuer `settlement_claim_ref` or `fee_claim_ref` does not match an entry of its `claims[]`; a Pop `claim_ref` is empty; or a `deposit_opening_balances[]` row names a `(holder_id, claim_ref)` that no holder declares at that custodian. |
| `E_CLAIM_CUSTODIAN_INVALID` | `claims[].custodian_role` does not resolve to a `CustodianProduct`. |
| `E_CLAIM_OPENING_CURRENCY_INVALID` | A `deposit_opening_balances[]` row omits `currency`, its currency differs from `money.default_currency`, or the world authors such a row and has no `money` section. |
| `E_DEPOSIT_OPENING_INVALID` | `deposit_opening_balances` is authored on a product that is not a `CustodianProduct`, including an empty list, or nested under `pipeline_role_bindings`. |
| `E_INVOICE_PARTY_PRODUCT_MISSING` | A fee or a settlement demand names a vendor that owns more than one product, and that side does not name the product. A side whose agent is an unknown id, a Pop or `MAL` is not judged. |
| `E_POP_SETTLEMENT_INVALID` | Extended: `sd_load_pop_to_rail.debtor_role` is not `load_payer` when any Pop binds a custodian, and not `ctx.pop` when no Pop binds a custodian. |
| `E_LOAD_FUNDING_UNFORWARDED` | A `CustodianProduct` profile does not forward `Load` as `Load-Funding` to the instrument's funding rail. |
| `E_CUSTOMER_FUNDS_CASH_MISSING` | An issuer instrument has a balance container and its profile does not declare `customer_funds_cash_container`. |
| `E_CUSTOMER_FUNDS_LEDGER_INVALID` | An instrument has a balance container and its profile has no `customer_funds` ledger, that ledger path does not contain `{ctx.holder}`, or the profile has no posting triggered by `sd_load_rail_to_issuer` from `settlement_funds` to `customer_funds`. |
| `E_INVOICE_PARTY_PRODUCT_INVALID` | A fee or a settlement demand names a product that the named vendor does not own. A side whose agent is an unknown id, a Pop or `MAL` is not judged, even when it also names a product: an unknown agent as creditor is `E_CREDITOR_RECEIPT_MISSING` and as payer or debtor loads; a Pop or `MAL` side loads. |
| `E_FEE_PAYER_MISSING` | A payable fee has no `payer_role` and the product that binds the profile has no binding of that name. Judged for each product that binds the profile; a profile no product binds loads. |
| `E_FEE_TRIGGER_UNKNOWN` | Extended: a posting or asset-transfer `trigger_id` matches no transaction intent, outgoing intent, fee, or settlement demand. Also when an entry of a settlement demand's `trigger_ids` matches no transaction intent, outgoing intent, or settlement demand; a fee id there is rejected. |
| `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID` | A `CustodianProduct` profile does not declare exactly one context-scoped deposit container. |
| `E_CUSTODIAN_CASH_MISSING` | A `CustodianProduct` profile does not declare a cash container, or that container is context-scoped. |
| `E_POP_CLAIM_OPENING_INVALID` | A Pop binds a custodian and `cash_share` is below `1`, and the custodian has no product-level `deposit_opening_balances[]` row for `(pop_id, claim_ref)`, or that row's `opening_amount` is not `(1 - cash_share) × own_funds.opening_amount × pop_count`. Also when `cash_share` is `1` and the custodian authors a row for that Pop's `(pop_id, claim_ref)`. |
| `E_LOAD_FUNDING_UNTRIGGERED` | A rail that can receive `Load-Funding` does not list `Load-Funding` in the `trigger_ids` of `sd_load_pop_to_rail`, or of `fee_funding_rail_load` when that fee is present. |
| `E_PIPELINE_CONTEXT_REF_INVALID` | Extended: `load_payer` outside `sd_load_pop_to_rail.debtor_role`, `ctx.holder` outside a `path_pattern`, or a context reference in `custodian_role`. |

Validation order: one code is reported. `deposit_opening_balances: null` on a non-custodian is `E_CONFIG_INVALID`, before the checks below. A `deposit_opening_balances` key nested under `pipeline_role_bindings` is `E_DEPOSIT_OPENING_INVALID`, also before the checks below. Profile checks that already run before money storage keep that place, including `E_FEE_TRIGGER_UNKNOWN` for a fee trigger, a settlement-demand trigger, a posting `trigger_id`, or an asset-transfer `trigger_id`. The money-storage checks then run in this order, and the first code that holds is the one reported: `E_HOLDER_CONTAINER_INVALID`; `E_CUSTODIAN_INVALID`; `E_CORRESPONDENT_UNBOUND`; `E_PIPELINE_CONTEXT_REF_INVALID` for a context reference in `custodian_role`; `E_CLAIM_REF_INVALID` for a product's own claim refs, and `E_DEPOSIT_OPENING_INVALID` when a non-custodian authors the key; `E_CLAIM_CUSTODIAN_INVALID`; `E_CLAIM_REF_INVALID` when one holder declares the same `claim_ref` twice at one custodian; `E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID`; `E_CUSTODIAN_CASH_MISSING`; `E_LOAD_FUNDING_UNFORWARDED`; `E_CLAIM_REF_INVALID` when an opening row names a claim no holder declares; `E_CLAIM_OPENING_CURRENCY_INVALID`; a negative opening claim amount, which stays `E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK`; `E_POP_CLAIM_OPENING_INVALID`; `E_CUSTODIAN_CASH_SHORT`; `E_LOAD_FUNDING_UNTRIGGERED`; `E_CLAIM_SOURCE_INVALID`; `E_CUSTOMER_FUNDS_CASH_MISSING`; `E_CUSTOMER_FUNDS_LEDGER_INVALID`; `E_OPENING_CASH_SHORT`; `E_INVOICE_PARTY_PRODUCT_MISSING`; `E_INVOICE_PARTY_PRODUCT_INVALID`; `E_FEE_PAYER_MISSING`; `E_CREDITOR_RECEIPT_MISSING`. `E_CORRESPONDENT_UNBOUND` is reported even when `E_CLAIM_REF_INVALID` also holds. An opening claim row reports `E_CLAIM_OPENING_CURRENCY_INVALID` before the negative-amount code. `claim_ref` uniqueness is per custodian and holder.

Static route walk, replaced for `Load`:

- When the Pop binds `own_funds.custodian_product`, the `Load` walk starts at that custodian with incoming intent `Load`.
- When the Pop binds no custodian, the `Load` walk starts at the instrument's `funding_rail_product` with incoming intent `Load`.
- `Onboard` and `Withdraw` still start at the instrument.
- `Load-Funding` is not a reserved outgoing id.
- A posting rule may name a settlement demand id as its `trigger_id`. That id is a known trigger. The static walk of `Load` includes the posting triggered by `sd_load_rail_to_issuer`. The static walk of `Withdraw` includes the posting triggered by `sd_withdraw_issuer_to_rail`. The ledger refs of those postings must resolve, including `withdrawn_funds` on the issuer profile.

---

## Contents (to complete)

- Constraint catalog (e.g., interchange vs MDR)
- Error taxonomy and stable codes
- Warning vs block policy
- Cross-field and cross-entity validation
