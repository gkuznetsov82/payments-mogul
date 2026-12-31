"""Condition text of every validation code, for `explain_diagnostic`.

EXPLANATION TEXT ONLY. The loader (`engine.config.loader` and the Pydantic
models of `engine.config.models`) stays the only validator: nothing in the
editor, the MCP server or the assistant decides from this table whether a
world is valid, and no code path branches on these strings.

Source: `docs/spec/50-validation-rules.md`, and the table "Config validation:
stable error codes" of `CLAUDE.md`, which mirrors it. Where the two word one
code differently, the text below joins them. A code the loader raises that
neither document lists is worded from the loader's own message and marked
"(loader)". When spec 50 changes a condition, change the text here; this file
never leads.

`tests/test_wb_pricing_summary.py` checks that every `E_*` / `W_*` code that
appears in the loader, in the config models and in the World Builder service
is a key of `CONDITIONS`.
"""

from __future__ import annotations

from typing import Optional

CONDITIONS: dict[str, str] = {
    # ------------------------------------------------ World Builder service
    "E_YAML_PARSE": (
        "The text is not valid YAML. Reported by the World Builder (and by the loader) "
        "before any schema check."),
    "E_YAML_EMPTY": "The YAML text is empty: there is no document to validate.",
    "E_YAML_TOPLEVEL_NOT_MAPPING": (
        "The top level of the YAML document is not a mapping of sections."),
    "E_CONFIG_INVALID": (
        "A schema error that carries no stable code of its own: a required field is "
        "missing, a value has the wrong type, or a key is not allowed there. The message "
        "and path name the field. Also `deposit_opening_balances: null` on a product that "
        "is not a `CustodianProduct`."),
    "E_ROLE_TARGET_AGENT_MISSING": (
        "World Builder analysis: a role selector of `pipeline_role_bindings.entity_roles` "
        "names an `agent_id` that is no vendor of the document."),
    "E_ROLE_TARGET_PRODUCT_MISSING": (
        "World Builder analysis: a role selector names a `product_id` that no vendor owns, "
        "or that the named `agent_id` does not own."),
    "E_ROLE_TARGET_PRODUCT_AMBIGUOUS": (
        "World Builder analysis: a role selector names a `product_id` that more than one "
        "vendor defines; add `agent_id` to the selector."),

    # --------------------------------------------------- prototype v0 set
    "E_SCENARIO_ID_UNSUPPORTED": "`scenario.id` is not `prototype_vendor_pop_v1`.",
    "E_METHOD_ORDER_INVALID": (
        "`simulation.agent_method_order` is not exactly `[\"Onboard\", \"Transact\"]`."),
    "E_DEBUG_WINDOW_INVALID": (
        "`simulation.debug_history_default_ticks` is greater than "
        "`simulation.debug_history_max_ticks`."),
    "E_WORLD_MISSING_VENDOR": "The world has no `world.vendor_agents[]` entry.",
    "E_WORLD_MISSING_POP": "The world has no `world.pops[]` entry.",
    "E_LINK_TARGET_MISSING": (
        "A `product_links[]` entry references an unknown `(vendor_id, product_id)` pair. "
        "A link that names `mal_id` as its vendor fails with this code too."),
    "E_POP_COUNT_INVALID": "`pop_count` is not above zero.",
    "E_RATE_OUT_OF_RANGE": (
        "`daily_onboard` or `daily_active` is outside `[0, 1]`; or a `product_links[]` "
        "entry still authors the retired `daily_load` / `daily_withdraw`."),
    "E_TXN_PARAM_INVALID": (
        "`daily_transact_amount` is negative (`daily_transact_count` is retired)."),
    "E_REFUND_RATIO_OUT_OF_RANGE": "`refund_to_purchase_ratio` is outside `[0, 1]`.",
    "E_ONBOARDED_COUNT_INVALID": (
        "`onboarded_count` on a link is negative or greater than the Pop's `pop_count`."),
    "E_FRICTION_RANGE_INVALID": (
        "A friction range has `min > max`, or `min` or `max` outside `[0, 1]`."),
    "E_INTAKE_WINDOW_INVALID": "`simulation.intake_window_ms` is below `1`.",
    "E_TICK_WALL_CLOCK_INVALID": "`simulation.tick_wall_clock_base_ms` is negative.",
    "E_INTAKE_EXCEEDS_TICK": (
        "`intake_window_ms` is greater than `tick_wall_clock_base_ms` (when the tick total "
        "is above zero)."),
    "E_ROUNDING_MODE_INVALID": (
        "`count_rounding_mode` or `amount_rounding_mode` is not in the allowed set."),
    "E_AMOUNT_SCALE_INVALID": "`simulation.amount_scale_dp` is negative.",
    "E_START_DATE_INVALID": "`scenario.start_date` is not `\"today\"` or `YYYY-MM-DD`.",
    "E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN": (
        "A `pipeline.pipeline_profiles[].transaction_intents[]` entry carries a "
        "behavior-generation coefficient (for example `source_volume_ratio`)."),
    # Names spec 50 suggested for v0 that the loader does not return.
    "E_INTAKE_WINDOW_EXCEEDS_TICK_BUDGET": (
        "Spec 50 suggested name for `intake_window_ms > tick_wall_clock_base_ms`. The "
        "loader returns `E_INTAKE_EXCEEDS_TICK`."),
    "E_COUNT_NOT_INTEGER": (
        "Spec 50 suggested name for a fractional `pop_count` or `onboarded_count`. The "
        "loader types both as integers and returns `E_POP_COUNT_INVALID`, "
        "`E_ONBOARDED_COUNT_INVALID` or `E_CONFIG_INVALID`."),
    "E_COUNT_ROUNDING_MODE_INVALID": (
        "Spec 50 suggested name for an unknown `simulation.count_rounding_mode`. The "
        "loader returns `E_ROUNDING_MODE_INVALID`."),
    "E_AMOUNT_ROUNDING_MODE_INVALID": (
        "Spec 50 suggested name for an unknown `simulation.amount_rounding_mode`. The "
        "loader returns `E_ROUNDING_MODE_INVALID`."),

    # ----------------------------------------- v2 foundations: money, fx, calendars
    "E_DEFAULT_CURRENCY_INVALID": "`money.default_currency` is not ISO 4217 alpha-3.",
    "E_CURRENCY_CATALOG_FORMAT_INVALID": (
        "`currency_catalog.local_file.format` is not `yaml` / `json`."),
    "E_FX_LOCAL_FORMAT_INVALID": (
        "`fx.sources.local_file.format` is not `yaml` / `json` / `csv`."),
    "E_FX_POLICY_INVALID": "`fx.source_policy` is not in the allowed set.",
    "E_FX_SOURCE_DUPLICATE": "Two `fx.frankfurter_sources[]` entries share a `source_id`.",
    "E_FX_SOURCE_REF_NOT_FOUND": (
        "An `fx.source_refs` entry has no matching `frankfurter_sources[].source_id`."),
    "E_FX_POLICY_SOURCE_MISMATCH": (
        "`fx.source_policy` selects sources that are not enabled or configured."),
    "E_FRANKFURTER_PROVIDER_UNRESOLVED": (
        "A Frankfurter source has neither `country_provider_map` nor `default_provider`."),
    "E_COUNTRY_CODE_INVALID": (
        "ISO 3166-1 alpha-2 expected (`base_country` / `nager_date.country_code`)."),
    "E_WEEKEND_PROFILE_INVALID": (
        "`calendars[].weekend_profile` is not in `{sat_sun, fri_sat}`."),
    "E_HOLIDAY_POLICY_INVALID": (
        "`calendars[].holiday_source_policy` is not in the allowed set."),
    "E_NON_WORKING_DATE_INVALID": (
        "A value in `non_working_overrides` is not a valid `YYYY-MM-DD` date."),
    "E_CALENDAR_DUPLICATE": "Two `calendars[]` entries share a `calendar_id`.",
    "E_CALENDAR_NOT_FOUND": "`regions[].calendar_id` references an unknown calendar.",
    "E_REGION_DUPLICATE": "Two `regions[]` entries share a `region_id`.",
    "E_REGION_NOT_FOUND": (
        "`world.vendor_agents[].region_id` or `world.pops[].region_id` references an "
        "unknown region."),
    "E_AMOUNT_CURRENCY_WITHOUT_MONEY": (
        "A money-typed Pop field (`daily_transact_amount`, `own_funds.*`, "
        "`product_links[].load_target_amount` / `opening_balance`) is authored as a money "
        "object while `money.default_currency` is not set."),
    "E_AMOUNT_CURRENCY_MISMATCH": (
        "The currency of a money-typed Pop field differs from `money.default_currency`."),

    # ----------------------------------------------------- pipeline contracts
    "E_INVALID_PRODUCT_CLASS": (
        "`product_class` is not in `{GenericProduct, RetailPayment-Card-Prepaid, "
        "SinkProduct, SinkChannelProduct, CustodianProduct}`, or a value of "
        "`accepted_instrument_classes` is not in that set."),
    "E_PIPELINE_SCHEMA_VERSION_INVALID": (
        "`pipeline.pipeline_schema_version` is not in `{v2_foundations, v3_runtime}`."),
    "E_PIPELINE_PROFILE_DUPLICATE": (
        "Two `pipeline.pipeline_profiles[]` entries share a `pipeline_profile_id`."),
    "E_PIPELINE_PROFILE_NOT_FOUND": (
        "A product's `pipeline_profile_id` references an unknown profile."),
    "E_PIPELINE_ROLE_UNRESOLVED": (
        "A profile path or destination references a role that is not bound in the "
        "product's `pipeline_role_bindings`."),
    "E_PIPELINE_ROLE_SELECTOR_INVALID": (
        "A role selector does not carry exactly one of `{agent_id, product_id, local}` "
        "(`agent_id` with `product_id` is the one allowed pair)."),
    "E_VALUE_DATE_POLICY_INVALID": "A `value_date_policy` (or date policy) is not in the spec set.",
    "E_VALUE_DATE_OFFSET_REQUIRED": (
        "A policy contains `plus_x` and no `value_date_offset_days` / "
        "`settlement_value_date_offset_days` (or the offset of that date field) is set."),
    "E_SYNC_LEG_VALUE_DATE_INVALID": (
        "(loader) A destination with `routing_completion_mode: synchronous` uses a "
        "`value_date_policy` other than `same_day`. Spec 50: a synchronous leg must be "
        "`same_day`."),
    "E_ROUTING_COMPLETION_MODE_INVALID": (
        "(loader) A destination's `routing_completion_mode` is not `synchronous` / "
        "`asynchronous`."),
    "E_LEDGER_REF_NOT_FOUND": "A posting rule or a ledger map references an undefined `ledger_ref`.",
    "E_CONTAINER_REF_NOT_FOUND": (
        "An asset-transfer rule, a ledger map, a payment policy or an opening row "
        "references an undefined `container_ref`."),
    "E_FEE_TRIGGER_UNKNOWN": (
        "A fee or settlement demand `trigger_ids` entry, or a posting or asset-transfer "
        "`trigger_id`, matches no transaction intent or outgoing intent of any profile, no "
        "fee it may follow, and no settlement demand. The ids a Pop or a channel emits "
        "(`Onboard`, `Load`, `Withdraw`, `Spend`, `Return` and the channel message ids) are "
        "always known."),
    "E_FEE_DRIVER_MISSING": (
        "A fee declares none of `count_cost`, `amount_percentage`, `formula_ref`."),
    "E_SETTLEMENT_DEMAND_DRIVER_MISSING": (
        "(loader) A settlement demand declares none of `count_cost`, `amount_percentage`, "
        "`formula_ref`."),
    "E_FEE_CURRENCY_INVALID": "A fee `count_cost.currency` is not ISO 4217 alpha-3.",
    "E_INVOICE_CATEGORY_INVALID": (
        "(loader) A settlement demand's `invoice_category` is not `settlement_demand`, or a "
        "payment policy's `applies_to_category` is not `fee` / `settlement_demand`."),
    "E_GRACE_TICKS_INVALID": (
        "(loader) `settlement_payment_policies[].grace_ticks` is negative."),
    "E_LEDGER_NORMAL_SIDE_INVALID": "A ledger `normal_side` is not `debit` / `credit`.",
    "E_MAPPING_MODE_INVALID": (
        "`ledger_value_container_map.mapping_mode` is not `one_to_one` / `aggregate`."),
    "E_CURRENCY_MODE_INVALID": (
        "A destination `currency_mode` is not `inherit` / `fixed_currency` / `fx_convert`."),
    "E_OPENING_BALANCE_CURRENCY_INVALID": (
        "(loader) `value_container_balances[].currency` is not ISO 4217 alpha-3."),
    "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK": (
        "(loader) `value_container_balances[].opening_amount` is negative on a product "
        "that is not a sink class, or a `deposit_opening_balances[].opening_amount` is "
        "negative."),

    # ------------------------------------------ channel-directed spend (ADR-0005)
    "E_CHANNEL_ACCEPTANCE_INVALID": (
        "`accepted_instrument_classes` is missing or empty on a `SinkChannelProduct`, or "
        "present on any other class."),
    "E_CHANNEL_LINK_TARGET_MISSING": (
        "A `channel_links[]` entry references an unknown `(vendor_id, product_id)`. A link "
        "that names `mal_id` as its vendor fails with this code too."),
    "E_CHANNEL_LINK_CLASS_INVALID": "A `channel_links[]` target is not a `SinkChannelProduct`.",
    "E_CHANNEL_LINK_DUPLICATE": (
        "The same `(vendor_id, product_id)` appears twice in one Pop's `channel_links[]`."),
    "E_CHANNEL_SHARE_INVALID": (
        "`spend_share` is outside `[0, 1]`, or the sum over one Pop's `channel_links[]` is "
        "greater than `1`."),
    "E_PIPELINE_ROLE_NAME_RESERVED": "A key of `entity_roles` begins with `ctx.`.",
    "E_PIPELINE_CONTEXT_REF_INVALID": (
        "A reference begins with `ctx.` but is not one of `ctx.instrument`, "
        "`ctx.instrument.<role>`, `ctx.upstream`, `ctx.origin`, `ctx.pop`, or `ctx.holder`. "
        "`ctx.holder` is allowed only in a `path_pattern`. Also `load_payer` outside "
        "`sd_load_pop_to_rail.debtor_role`, or a context reference in `custodian_role`."),
    "E_PIPELINE_CONTEXT_REF_UNRESOLVED": (
        "The static route walk meets a context reference that cannot resolve: "
        "`ctx.instrument.<role>` where the instrument product does not bind `<role>`; "
        "`ctx.upstream` in a rule triggered at the origin product by the root intent; or a "
        "destination that resolves to no existing product."),
    "E_PIPELINE_ROUTE_CYCLE": (
        "The static route walk visits the same `(product, incoming intent id)` twice on "
        "one path."),
    "E_CHANNEL_MESSAGE_PATTERN_INVALID": (
        "`message_pattern` is missing on a `SinkChannelProduct`, is not one of "
        "`single_message` / `dual_message`, or is present on any other class."),
    "E_CHANNEL_CAPTURE_PARAM_INVALID": (
        "`dual_message` without `capture_delay_days`; `capture_delay_days` not an integer "
        "`>= 1`; `capture_rate` outside `[0, 1]`; or either key present on a "
        "`single_message` channel or on another class."),
    "E_PIPELINE_INTENT_ID_RESERVED": (
        "An `outgoing_intent_id` equals a reserved channel message id "
        "(`Spend-Authorization`, `Spend-Clearing`, `Return-Authorization`, "
        "`Return-Clearing`) or a Pop-emitted root id (`Spend`, `Return`, `Onboard`, `Load`, "
        "`Withdraw`)."),
    "E_POP_OWN_FUNDS_INVALID": (
        "`own_funds` is missing on a Pop, or `opening_amount` or `daily_income` is negative."),
    "E_POP_LINK_AMOUNT_INVALID": (
        "`product_links[].load_target_amount` or `opening_balance` is negative."),
    "E_FUNDING_CADENCE_INVALID": (
        "`product_links[].loads_per_month` or `withdraws_per_month` is negative."),
    "E_BALANCE_CONTAINER_INVALID": (
        "`balance_container_ref` on a product that is not an instrument class; or naming a "
        "container not defined in the product's profile; or naming a container whose path "
        "has no `{ctx.holder}` (`{ctx.pop}` in a path is rejected)."),
    "E_CONTEXT_CONTAINER_MISUSE": (
        "A context-scoped container appears in `value_container_balances`, or as "
        "`source_container_ref` of a `settlement_payment_policies[]` entry."),
    "E_POP_FUNDS_REF_INVALID": (
        "`ctx.pop.own_funds` appears anywhere in a profile. It is retired: the Pop settles "
        "as the party `ctx.pop`."),
    "E_OPENING_BALANCE_WITHOUT_CONTAINER": (
        "`product_links[].opening_balance > 0` on a link whose instrument has no "
        "`balance_container_ref`."),
    "E_MAL_ID_INVALID": "`world.mal.mal_id` is empty or equals a `vendor_id`.",
    "E_ONBOARDED_TOTAL_INVALID": (
        "Retired in Stage 5 with exclusive onboarding: links may together exceed "
        "`pop_count`. The per-link rule `0 <= onboarded_count <= pop_count` remains "
        "(`E_ONBOARDED_COUNT_INVALID`)."),
    "E_SPENDING_NEEDS_INVALID": (
        "`spending_needs` is missing or empty; a share is outside `[0, 1]`; shares do not "
        "sum to `1`; `avg_ticket` is not above zero; or `geography` / `presence` is outside "
        "the allowed set (`domestic` / `overseas`, `in_person` / `e_com`)."),
    "E_CHANNEL_NEEDS_INVALID": (
        "`served_needs` or `coding_table` is missing on a `SinkChannelProduct`, present on "
        "any other class, or a coding entry has an `mcc` that is not four digits or a "
        "`threeds_rate` outside `[0, 1]`. `coding_table` must contain `default`."),
    "E_ATTRITION_OUT_OF_RANGE": "`product_links[].daily_attrition` is outside `[0, 1]`.",
    "E_POP_SETTLEMENT_INVALID": (
        "An instrument with a balance container whose rail profile lacks "
        "`sd_load_pop_to_rail` or `sd_withdraw_rail_to_pop` (creditor `ctx.pop`), or whose "
        "own profile lacks `sd_load_rail_to_issuer` or `sd_withdraw_issuer_to_rail`. "
        "`sd_load_pop_to_rail.debtor_role` is `load_payer` when any Pop binds a custodian, "
        "and `ctx.pop` when none does."),
    "E_FUNDING_RAIL_UNBOUND": (
        "An instrument has a `balance_container_ref` and does not bind "
        "`funding_rail_product`."),
    "E_OPENING_CASH_SHORT": (
        "An issuer's `customer_funds_cash_container` opening amount is below the sum of "
        "`opening_balance` on links to that instrument."),
    "E_NETTING_INVALID": "`settlement_demands[].netting` is present and is not a boolean.",

    # ------------------------------------ non-payment consequences (ADR-0007)
    "E_NON_PAYMENT_EVENT_TYPE_INVALID": (
        "A sequence step's `event_type` is missing or not one of `warning`, `penalty`, "
        "`disable_tx`."),
    "E_NON_PAYMENT_STEP_INVALID": (
        "A step is missing `text`, `date_policy` is outside the allowed set, a `plus_x` "
        "policy has no offset, or `overdue_amount` is present and not above zero."),
    "E_NON_PAYMENT_PENALTY_INVALID": (
        "A `penalty` step has neither `amount_percentage` nor `fixed_amount`; "
        "`amount_percentage` is not above zero; `fixed_amount.amount` is negative; "
        "`continue_while_unpaid` is true and a recurrence field is missing; a recurrence "
        "field is present while `continue_while_unpaid` is false; `recurrence_anchor` is "
        "not `previous_fire` or `payment_due_date`; or a non-penalty step carries a penalty "
        "field."),
    "E_NON_PAYMENT_PENALTY_ID_INVALID": (
        "`penalty_fee_id` is missing on a penalty step, or collides with a `fee_id` or "
        "`settlement_demand_id` in the same profile."),

    # ------------------------------------------------ money storage (ADR-0008)
    "E_CUSTODIAN_INVALID": (
        "`own_funds.custodian_product` or `correspondent_product` names a missing product, "
        "or a product that is not `CustodianProduct`."),
    "E_CASH_SHARE_INVALID": (
        "`cash_share` is missing when a custodian is bound; outside `[0, 1]`; or not `1` "
        "when no custodian is bound and the field is present with another value."),
    "E_HOLDER_CONTAINER_INVALID": (
        "A `{ctx.holder}` container is neither the custodian's deposit container nor an "
        "instrument balance container. Also when an instrument has no "
        "`balance_container_ref` and its bound profile declares a `{ctx.holder}` container."),
    "E_CREDITOR_RECEIPT_MISSING": (
        "A product that can issue a fee or a settlement demand has no receipt for that "
        "category: no claim for the category, and no payment policy that names a receipt "
        "for the category."),
    "E_CORRESPONDENT_UNBOUND": (
        "An issuer instrument has a balance container and does not bind "
        "`correspondent_product`."),
    "E_CUSTODIAN_CASH_SHORT": (
        "A custodian's opening cash is below the sum of its `deposit_opening_balances[]`."),
    "E_CLAIM_SOURCE_INVALID": (
        "A payment policy or asset-transfer side authors both a claim endpoint and a "
        "container ref, or authors neither; `source_claim` or `destination_claim` names a "
        "bound role that is not a `CustodianProduct`; or names a `claim_ref` the paying or "
        "owning holder does not declare."),
    "E_CLAIM_REF_INVALID": (
        "A holder declares a duplicate `claim_ref` at one custodian; an issuer "
        "`settlement_claim_ref` or `fee_claim_ref` does not match an entry of its "
        "`claims[]`; a Pop `claim_ref` is empty; or a `deposit_opening_balances[]` row "
        "names a `(holder_id, claim_ref)` that no holder declares at that custodian."),
    "E_CLAIM_CUSTODIAN_INVALID": (
        "`claims[].custodian_role` does not resolve to a `CustodianProduct`."),
    "E_CLAIM_OPENING_CURRENCY_INVALID": (
        "A `deposit_opening_balances[]` row omits `currency`, its currency differs from "
        "`money.default_currency`, or the world authors such a row and has no `money` "
        "section."),
    "E_DEPOSIT_OPENING_INVALID": (
        "`deposit_opening_balances` is authored on a product that is not a "
        "`CustodianProduct`, including an empty list, or nested under "
        "`pipeline_role_bindings`."),
    "E_INVOICE_PARTY_PRODUCT_MISSING": (
        "A fee or a settlement demand names a vendor that owns more than one product, and "
        "that side does not name the product."),
    "E_INVOICE_PARTY_PRODUCT_INVALID": (
        "A fee or a settlement demand names a product that the named vendor does not own."),
    "E_FEE_PAYER_MISSING": (
        "A payable fee has no `payer_role` and no binding of that name."),
    "E_LOAD_FUNDING_UNFORWARDED": (
        "A `CustodianProduct` profile does not forward `Load` as `Load-Funding` to the "
        "instrument's funding rail."),
    "E_CUSTOMER_FUNDS_CASH_MISSING": (
        "An issuer instrument has a balance container and its profile does not declare "
        "`customer_funds_cash_container`."),
    "E_CUSTOMER_FUNDS_LEDGER_INVALID": (
        "An instrument has a balance container and its profile has no `customer_funds` "
        "ledger, that ledger path does not contain `{ctx.holder}`, or the profile has no "
        "posting triggered by `sd_load_rail_to_issuer` from `settlement_funds` to "
        "`customer_funds`."),
    "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID": (
        "A `CustodianProduct` profile does not declare exactly one context-scoped deposit "
        "container."),
    "E_CUSTODIAN_CASH_MISSING": (
        "A `CustodianProduct` profile does not declare a cash container, or that container "
        "is context-scoped."),
    "E_POP_CLAIM_OPENING_INVALID": (
        "A Pop binds a custodian and `cash_share` is below `1`, and the custodian has no "
        "product-level `deposit_opening_balances[]` row for `(pop_id, claim_ref)`, or that "
        "row's `opening_amount` is not `(1 - cash_share) x own_funds.opening_amount x "
        "pop_count`. Also when `cash_share` is `1` and the custodian authors a row for that "
        "Pop's `(pop_id, claim_ref)`."),
    "E_LOAD_FUNDING_UNTRIGGERED": (
        "A rail that can receive `Load-Funding` does not list `Load-Funding` in the "
        "`trigger_ids` of `sd_load_pop_to_rail`, or of `fee_funding_rail_load` when that "
        "fee is present."),

    # --------------------------------------------------------------- warnings
    "W_ALL_LINKS_UNKNOWN": (
        "`known: false` on all product links of a Pop (or no link at all): no onboard "
        "request will ever be generated."),
    "W_INTAKE_WINDOW_LOW": (
        "`intake_window_ms` is very low (below `50`); manual command timing may be "
        "difficult."),
    "W_NO_PACING": (
        "`tick_wall_clock_base_ms == 0` disables pacing; ticks run back to back and may "
        "reduce observability in a text UI."),
    "W_POP_NO_CHANNEL_LINKS": (
        "A Pop has no `channel_links[]` entry with `known: true`. It will never spend."),
    "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT": (
        "A known channel link accepts none of the Pop's instruments. Its `spend_share` "
        "produces no intent."),
    "W_SPEND_ROUTE_MISSES_INSTRUMENT": (
        "The static route walk for `Spend` (the `Spend-Authorization` walk of a "
        "`dual_message` channel) does not reach the instrument product. Every `Spend` on "
        "that route is rejected at run time with `INSTRUMENT_NOT_ON_ROUTE`."),
    "W_CLEARING_ROUTE_MISSES_INSTRUMENT": (
        "The `Spend-Clearing` or `Return-Clearing` walk of a `dual_message` channel does "
        "not reach the instrument product. Holds would never be released, and no money "
        "would move at the issuer."),
    "W_INSTRUMENT_NO_BALANCE_CONTAINER": (
        "An instrument product has no `balance_container_ref`, and its profile declares no "
        "`{ctx.holder}` container. Pops can onboard to it but can neither load nor spend."),
    "W_BALANCE_NOT_FUNDED": (
        "An instrument has a balance container, but no asset-transfer rule triggered by "
        "`sd_load_rail_to_issuer` credits it."),
    "W_POP_NEVER_LOADS": (
        "A known instrument link has `opening_balance` of zero and either "
        "`load_target_amount` of zero, or `loads_per_month` of zero. The Pop will never "
        "spend through it."),
    "W_NEED_UNSERVED": (
        "A Pop spending need matches no channel's `served_needs`. That need is absorbed by "
        "`MAL`."),
}


def condition(code: str) -> Optional[str]:
    """The condition text of a code, or None when the table does not have it."""
    return CONDITIONS.get(code)


def severity(code: str) -> str:
    """`warning` for a `W_*` code, `error` otherwise (spec 50: `E_*` blocks run
    start, `W_*` does not)."""
    return "warning" if str(code).startswith("W_") else "error"
