"""YAML config loader with cross-entity validation and warnings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from engine import yamlio
from pydantic import ValidationError

from engine.config.models import (
    CORRESPONDENT_ROLE,
    CTX_HOLDER_PLACEHOLDER,
    CTX_POP_OWN_FUNDS,
    CTX_POP_PLACEHOLDER,
    CUSTODIAN_PRODUCT_CLASS,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    ClaimEndpointConfig,
    FEE_FUNDING_RAIL_LOAD,
    FUNDING_RAIL_ROLE,
    LOAD_FUNDING_INTENT_ID,
    LOAD_PAYER_ROLE,
    ISSUER_ROOT_INTENT_IDS,
    POP_ROOT_INTENT_IDS,
    SD_LOAD_POP_TO_RAIL,
    SD_LOAD_RAIL_TO_ISSUER,
    SD_WITHDRAW_ISSUER_TO_RAIL,
    SD_WITHDRAW_RAIL_TO_POP,
    PipelineProfileConfig,
    PipelineRoleBindings,
    PrototypeConfig,
    ProductConfig,
    VendorAgentConfig,
    has_retired_pop_placeholder,
    is_currency_code,
    is_holder_scoped_pattern,
)
from engine.pipeline.intents import (
    MESSAGE_KIND_AUTHORIZATION,
    MESSAGE_KIND_CLEARING,
    MESSAGE_KIND_FINANCIAL,
    IntentContext,
)
from engine.pipeline.role_resolver import (
    ContextResolutionError,
    RoleResolutionError,
    RoleResolver,
    context_ref_error,
    is_context_ref,
    placeholders_in,
)


@dataclass
class ConfigWarning:
    code: str
    message: str

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class ConfigValidationError(Exception):
    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        self.code = code
        self.message = message
        self.field = field
        super().__init__(f"[{code}] {message}")


def load_config(path: str | Path) -> tuple[PrototypeConfig, list[ConfigWarning]]:
    """Load, parse, and validate a v0 prototype config YAML from a filesystem path.

    Returns (config, warnings) on success.
    Raises ConfigValidationError on any hard error.
    """
    raw = Path(path).read_text(encoding="utf-8")
    return load_config_from_string(raw)


def load_config_from_string(raw: str) -> tuple[PrototypeConfig, list[ConfigWarning]]:
    """Variant of load_config that accepts an in-memory YAML document.

    Used by the World Builder service to validate uploaded YAML payloads
    through the same canonical validation rules as runtime startup, without
    requiring filesystem materialisation. Behaviour is otherwise identical.
    """
    try:
        data = yamlio.load(raw)
    except yaml.YAMLError as exc:
        raise ConfigValidationError("E_YAML_PARSE", str(exc))

    try:
        cfg = PrototypeConfig.model_validate(data)
    except ValidationError as exc:
        # Surface the first meaningful error code from the message text
        first = exc.errors()[0]
        msg = str(first.get("msg", ""))
        # Extract stable code if embedded
        code = _extract_code(msg)
        field = ".".join(str(p) for p in first.get("loc", []))
        raise ConfigValidationError(code, msg, field) from exc

    collected: list[ConfigWarning] = []

    # Cross-entity validations (hard errors)
    sim = cfg.simulation
    if sim.debug_history_default_ticks > sim.debug_history_max_ticks:
        raise ConfigValidationError(
            "E_DEBUG_WINDOW_INVALID",
            f"debug_history_default_ticks ({sim.debug_history_default_ticks}) "
            f"exceeds debug_history_max_ticks ({sim.debug_history_max_ticks})",
            "simulation.debug_history_default_ticks",
        )

    if len(cfg.world.vendor_agents) == 0:
        raise ConfigValidationError("E_WORLD_MISSING_VENDOR", "At least one vendor_agent is required")

    if len(cfg.world.pops) == 0:
        raise ConfigValidationError("E_WORLD_MISSING_POP", "At least one pop is required")

    # Build product reference set for link resolution
    known_products: set[tuple[str, str]] = set()
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            known_products.add((vendor.vendor_id, product.product_id))

    for pop in cfg.world.pops:
        all_links_unknown = all(not link.known for link in pop.product_links)
        if all_links_unknown:
            collected.append(
                ConfigWarning(
                    "W_ALL_LINKS_UNKNOWN",
                    f"Pop '{pop.pop_id}' has no known=true product links; "
                    "no onboard requests will be generated",
                )
            )

        for link in pop.product_links:
            pair = (link.vendor_id, link.product_id)
            if pair not in known_products:
                raise ConfigValidationError(
                    "E_LINK_TARGET_MISSING",
                    f"Pop '{pop.pop_id}' links to unknown product "
                    f"({link.vendor_id}, {link.product_id})",
                    "world.pops[].product_links",
                )
            if link.onboarded_count > pop.pop_count:
                raise ConfigValidationError(
                    "E_ONBOARDED_COUNT_INVALID",
                    f"Pop '{pop.pop_id}' link to ({link.vendor_id}, {link.product_id}): "
                    f"onboarded_count ({link.onboarded_count}) > pop_count ({pop.pop_count})",
                    "world.pops[].product_links[].onboarded_count",
                )
        # Spec 50 §Stage 5: the Stage 4 rule on the sum of onboarded_count is
        # retired with exclusive onboarding; each link is limited on its own.

    # Warnings
    if sim.intake_window_ms < 50:
        collected.append(
            ConfigWarning(
                "W_INTAKE_WINDOW_LOW",
                f"intake_window_ms={sim.intake_window_ms} is very low; "
                "manual command timing may be difficult",
            )
        )
    if sim.tick_wall_clock_base_ms == 0:
        collected.append(
            ConfigWarning(
                "W_NO_PACING",
                "tick_wall_clock_base_ms=0 disables pacing; "
                "ticks will run as fast as possible",
            )
        )

    # v2 foundations cross-entity validation (spec 40 §regions/§fx).
    _validate_v2_foundations(cfg, collected)

    # ADR-0005 channel-directed spend validation set (spec 50).
    _validate_channel_directed(cfg, collected)

    # ADR-0007 non-payment consequences (spec 50), cross-entity part.
    _validate_non_payment(cfg)

    return cfg, collected


def _validate_v2_foundations(cfg: PrototypeConfig, collected: list[ConfigWarning]) -> None:
    """Cross-entity v2 checks for region_id/calendar_id/fx source_refs.

    If v2 sections are absent, skip silently. v2 sections present but
    partially populated must still pass referential integrity checks.
    """
    # 1. calendars: calendar_ids must be unique.
    if cfg.calendars:
        ids: set[str] = set()
        for c in cfg.calendars:
            if c.calendar_id in ids:
                raise ConfigValidationError(
                    "E_CALENDAR_DUPLICATE",
                    f"Duplicate calendar_id '{c.calendar_id}'",
                    "calendars[].calendar_id",
                )
            ids.add(c.calendar_id)

    # 2. regions: region_ids must be unique; calendar_id must reference a defined calendar.
    if cfg.regions:
        rids: set[str] = set()
        cal_ids = {c.calendar_id for c in cfg.calendars}
        for r in cfg.regions:
            if r.region_id in rids:
                raise ConfigValidationError(
                    "E_REGION_DUPLICATE",
                    f"Duplicate region_id '{r.region_id}'",
                    "regions[].region_id",
                )
            rids.add(r.region_id)
            if r.calendar_id not in cal_ids:
                raise ConfigValidationError(
                    "E_CALENDAR_NOT_FOUND",
                    f"Region '{r.region_id}' references unknown calendar '{r.calendar_id}'",
                    "regions[].calendar_id",
                )

    # 3. world entities: region_id (when set) must reference a defined region.
    region_ids = {r.region_id for r in cfg.regions}
    for v in cfg.world.vendor_agents:
        if v.region_id is not None and v.region_id not in region_ids:
            raise ConfigValidationError(
                "E_REGION_NOT_FOUND",
                f"Vendor '{v.vendor_id}' references unknown region '{v.region_id}'",
                "world.vendor_agents[].region_id",
            )
    for p in cfg.world.pops:
        if p.region_id is not None and p.region_id not in region_ids:
            raise ConfigValidationError(
                "E_REGION_NOT_FOUND",
                f"Pop '{p.pop_id}' references unknown region '{p.region_id}'",
                "world.pops[].region_id",
            )

    # 4. fx: source_refs must reference defined frankfurter source_ids.
    if cfg.fx is not None:
        # Frankfurter source_ids must be unique.
        fr_ids: set[str] = set()
        for fs in cfg.fx.frankfurter_sources:
            if fs.source_id in fr_ids:
                raise ConfigValidationError(
                    "E_FX_SOURCE_DUPLICATE",
                    f"Duplicate frankfurter source_id '{fs.source_id}'",
                    "fx.frankfurter_sources[].source_id",
                )
            fr_ids.add(fs.source_id)

        if cfg.fx.source_refs:
            for ref in cfg.fx.source_refs:
                if ref not in fr_ids:
                    raise ConfigValidationError(
                        "E_FX_SOURCE_REF_NOT_FOUND",
                        f"fx.source_refs entry '{ref}' does not match any defined "
                        "frankfurter_sources[].source_id",
                        "fx.source_refs",
                    )

        # Policy <-> source presence consistency.
        policy = cfg.fx.source_policy
        local_enabled = (cfg.fx.sources is not None
                         and cfg.fx.sources.local_file is not None
                         and cfg.fx.sources.local_file.enabled)
        any_frankfurter_enabled = any(s.enabled for s in cfg.fx.frankfurter_sources)
        if policy == "local_only" and not local_enabled:
            raise ConfigValidationError(
                "E_FX_POLICY_SOURCE_MISMATCH",
                "fx.source_policy is 'local_only' but no enabled local_file source is configured",
                "fx.source_policy",
            )
        if policy == "frankfurter_only" and not any_frankfurter_enabled:
            raise ConfigValidationError(
                "E_FX_POLICY_SOURCE_MISMATCH",
                "fx.source_policy is 'frankfurter_only' but no enabled frankfurter_sources entry exists",
                "fx.source_policy",
            )
        if policy == "local_override_then_frankfurter" and not (local_enabled or any_frankfurter_enabled):
            raise ConfigValidationError(
                "E_FX_POLICY_SOURCE_MISMATCH",
                "fx.source_policy is 'local_override_then_frankfurter' but no enabled source exists",
                "fx.source_policy",
            )

    # 5. Authoring currency (when a money-typed Pop field uses money-object form)
    # must match money.default_currency. Spec 40 §money + critical contract
    # decision #1; extended to every money-typed Pop field by spec 50 §Stage 3.
    default_currency = cfg.money.default_currency if cfg.money else None
    for p in cfg.world.pops:
        for field_name, currency in p.money_field_currencies():
            if currency is None:
                continue
            if default_currency is None:
                raise ConfigValidationError(
                    "E_AMOUNT_CURRENCY_WITHOUT_MONEY",
                    f"Pop '{p.pop_id}' authored {field_name} as money-object "
                    "but `money.default_currency` is not set",
                    f"world.pops[].{field_name}.currency",
                )
            if currency != default_currency:
                raise ConfigValidationError(
                    "E_AMOUNT_CURRENCY_MISMATCH",
                    f"Pop '{p.pop_id}' {field_name} currency "
                    f"'{currency}' does not match "
                    f"money.default_currency '{default_currency}'",
                    f"world.pops[].{field_name}.currency",
                )

    # 6. Pipeline contract validation (spec 40 §pipeline, ADR-0002).
    _validate_pipeline_contracts(cfg)


# ---------------------------------------------------------------------------
# Pipeline contracts (spec 40 §pipeline, spec 50)
# ---------------------------------------------------------------------------


def _profile_role_references(profile: PipelineProfileConfig) -> list[tuple[str, str]]:
    """Every role / context reference a profile uses, as (reference, where)."""
    refs: list[tuple[str, str]] = []
    for l in profile.ledger_construction:
        for ph in placeholders_in(l.path_pattern):
            refs.append((ph, f"ledger_construction[{l.ledger_ref}].path_pattern"))
    for c in profile.value_container_construction:
        for ph in placeholders_in(c.path_pattern):
            refs.append((ph, f"value_container_construction[{c.container_ref}].path_pattern"))
    for i in profile.transaction_intents:
        for d in i.destinations:
            refs.append((d.destination_role, f"transaction_intents[{i.intent_id}].destinations[].destination_role"))
    for seq in profile.fee_sequences:
        for fee in seq.fees:
            refs.append((fee.beneficiary_role, f"fees[{fee.fee_id}].beneficiary_role"))
            if fee.beneficiary_product_role:
                refs.append((fee.beneficiary_product_role, f"fees[{fee.fee_id}].beneficiary_product_role"))
            if fee.payer_role:
                refs.append((fee.payer_role, f"fees[{fee.fee_id}].payer_role"))
    for seq in profile.settlement_demand_sequences:
        for demand in seq.settlement_demands:
            refs.append((demand.creditor_role, f"settlement_demands[{demand.settlement_demand_id}].creditor_role"))
            refs.append((demand.debtor_role, f"settlement_demands[{demand.settlement_demand_id}].debtor_role"))
    return refs


def _profile_claim_role_references(profile: PipelineProfileConfig) -> list[tuple[str, str]]:
    """Every `custodian_role` a profile names on a claim end or a ledger map,
    as (reference, where). Kept apart from `_profile_role_references`: a
    `custodian_role` is a bound role and never a context reference
    (`_custodian_role_error`); whether it names a custodian is
    `E_CLAIM_SOURCE_INVALID`, checked per product."""
    refs: list[tuple[str, str]] = []
    for policy in profile.settlement_payment_policies:
        if policy.source_claim is not None:
            refs.append((policy.source_claim.custodian_role,
                         f"settlement_payment_policies[{policy.applies_to_category}]"
                         ".source_claim.custodian_role"))
    for rule in profile.asset_transfer_rules:
        for side in ("source_claim", "destination_claim"):
            end = getattr(rule, side)
            if end is not None:
                refs.append((end.custodian_role,
                             f"asset_transfer_rules[{rule.trigger_id}].{side}.custodian_role"))
    for m in profile.ledger_value_container_map:
        if m.custodian_role is not None:
            refs.append((m.custodian_role,
                         f"ledger_value_container_map[{m.ledger_ref}].custodian_role"))
    return refs


# Spec 40 §Context role references: the one place `load_payer` is allowed.
_LOAD_PAYER_WHERE = f"settlement_demands[{SD_LOAD_POP_TO_RAIL}].debtor_role"


def _narrow_reference_error(ref: str, where: str) -> Optional[str]:
    """Spec 50 §Money storage `E_PIPELINE_CONTEXT_REF_INVALID`, extended: the
    two references with a narrower allowance than the other context
    references. Returns a message when `ref` stands where it is not allowed."""
    if ref == CTX_HOLDER_PLACEHOLDER and not where.endswith(".path_pattern"):
        return (f"'{ref}' is allowed only as a '{{{CTX_HOLDER_PLACEHOLDER}}}' placeholder "
                "of a path_pattern (ADR-0008); it is not a role reference")
    if ref == LOAD_PAYER_ROLE and where != _LOAD_PAYER_WHERE:
        return (f"'{ref}' is allowed only as the debtor_role of settlement demand "
                f"'{SD_LOAD_POP_TO_RAIL}' (ADR-0008); it is not a role name")
    return None


def _custodian_role_error(ref: str) -> Optional[str]:
    """Spec 50 §Money storage `E_PIPELINE_CONTEXT_REF_INVALID`, extended
    (ADR-0008 decision 75): `custodian_role` is a bound role. Returns a
    message when `ref` is a context reference, which never stands there."""
    if is_context_ref(ref) or ref == LOAD_PAYER_ROLE:
        return (f"'{ref}' is a context reference; custodian_role is a role the product "
                "binds (ADR-0008)")
    return None


def _validate_pipeline_contracts(cfg: PrototypeConfig) -> None:
    """Cross-entity validation for the pipeline section + per-product bindings."""
    pipeline = cfg.pipeline
    profile_ids: set[str] = set()
    profiles_by_id: dict[str, PipelineProfileConfig] = {}

    if pipeline is not None:
        # First pass: id uniqueness + index.
        for prof in pipeline.pipeline_profiles:
            if prof.pipeline_profile_id in profile_ids:
                raise ConfigValidationError(
                    "E_PIPELINE_PROFILE_DUPLICATE",
                    f"Duplicate pipeline_profile_id '{prof.pipeline_profile_id}'",
                    "pipeline.pipeline_profiles[].pipeline_profile_id",
                )
            profile_ids.add(prof.pipeline_profile_id)
            profiles_by_id[prof.pipeline_profile_id] = prof

        # Cross-profile pool of all outgoing intent ids: a downstream profile's
        # fee can trigger on an upstream profile's outgoing_intent_id (the
        # routed intent).
        all_outgoing_ids: set[str] = {
            d.outgoing_intent_id
            for prof in pipeline.pipeline_profiles
            for i in prof.transaction_intents
            for d in i.destinations
        }
        all_intent_ids: set[str] = {
            i.intent_id
            for prof in pipeline.pipeline_profiles
            for i in prof.transaction_intents
        }

        # Spec 50 §Stage 5 `E_POP_FUNDS_REF_INVALID`: `ctx.pop.own_funds` is
        # retired and may appear nowhere. Checked first: a profile that still
        # spells it is a Stage 3 profile, whatever else it gets wrong.
        for prof in pipeline.pipeline_profiles:
            for ref, where in _profile_own_funds_mentions(prof):
                raise ConfigValidationError(
                    "E_POP_FUNDS_REF_INVALID",
                    f"Profile '{prof.pipeline_profile_id}' {where}: '{CTX_POP_OWN_FUNDS}' is retired "
                    f"(ADR-0005 Stage 5); the Pop settles as the party '{CTX_POP_PLACEHOLDER}'",
                    f"pipeline.pipeline_profiles[].{where}",
                )

        # Spec 50 §Stage 5: the funding settlement demands a world must
        # declare, checked before any trigger they would dangle from.
        _validate_funding_settlement(cfg, profiles_by_id)

        # Spec 40 §Stage 5: a settlement demand id may be the trigger of a later
        # demand (in any profile) or of an asset-transfer rule.
        all_demand_ids: set[str] = {
            d.settlement_demand_id
            for prof in pipeline.pipeline_profiles
            for seq in prof.settlement_demand_sequences
            for d in seq.settlement_demands
        }

        custodian_profile_ids: set[str] = {
            p.pipeline_profile_id for v in cfg.world.vendor_agents for p in v.products
            if p.is_custodian and p.pipeline_profile_id is not None}

        for prof in pipeline.pipeline_profiles:

            # Spec 50 §E_PIPELINE_CONTEXT_REF_INVALID: every `ctx.` reference
            # must be one of the allowed forms. `ctx.holder` is a placeholder
            # of a path_pattern and of nothing else; `load_payer` is the
            # debtor of `sd_load_pop_to_rail` and nothing else, whatever
            # `entity_roles` binds (spec 40 §Context role references).
            checked = [(ref, where, _narrow_reference_error(ref, where)
                        or (None if ref == CTX_HOLDER_PLACEHOLDER else context_ref_error(ref)))
                       for ref, where in _profile_role_references(prof)]
            # A `custodian_role` is a bound role: no context reference
            # stands there. Whether the role names a custodian is judged per
            # product (`E_CLAIM_SOURCE_INVALID`).
            checked += [(ref, where, _custodian_role_error(ref))
                        for ref, where in _profile_claim_role_references(prof)]
            for ref, where, err in checked:
                if err is not None:
                    raise ConfigValidationError(
                        "E_PIPELINE_CONTEXT_REF_INVALID",
                        f"Profile '{prof.pipeline_profile_id}' {where}: {err}",
                        f"pipeline.pipeline_profiles[].{where}",
                    )

            # Validate intra-profile refs.
            ledger_refs = {l.ledger_ref for l in prof.ledger_construction}
            container_refs = {c.container_ref for c in prof.value_container_construction}

            for r in prof.posting_rules:
                if r.source_ledger_ref not in ledger_refs:
                    raise ConfigValidationError(
                        "E_LEDGER_REF_NOT_FOUND",
                        f"Profile '{prof.pipeline_profile_id}': posting_rules.source_ledger_ref "
                        f"'{r.source_ledger_ref}' not defined",
                        "pipeline.pipeline_profiles[].posting_rules[].source_ledger_ref",
                    )
                if r.destination_ledger_ref not in ledger_refs:
                    raise ConfigValidationError(
                        "E_LEDGER_REF_NOT_FOUND",
                        f"Profile '{prof.pipeline_profile_id}': posting_rules.destination_ledger_ref "
                        f"'{r.destination_ledger_ref}' not defined",
                        "pipeline.pipeline_profiles[].posting_rules[].destination_ledger_ref",
                    )

            # Spec 50 §Money storage `E_BALANCE_CONTAINER_INVALID`: `{ctx.pop}`
            # in a container path is retired; a context-scoped path names
            # `{ctx.holder}`.
            for c in prof.value_container_construction:
                if has_retired_pop_placeholder(c.path_pattern):
                    raise ConfigValidationError(
                        "E_BALANCE_CONTAINER_INVALID",
                        f"Profile '{prof.pipeline_profile_id}' container '{c.container_ref}': "
                        f"'{{{CTX_POP_PLACEHOLDER}}}' in a container path is retired (ADR-0008); "
                        f"a context-scoped path contains '{{{CTX_HOLDER_PLACEHOLDER}}}'",
                        "pipeline.pipeline_profiles[].value_container_construction[].path_pattern",
                    )

            for r in prof.asset_transfer_rules:
                for side, ref in (("source_container_ref", r.source_container_ref),
                                  ("destination_container_ref", r.destination_container_ref)):
                    if ref is not None and ref not in container_refs:
                        raise ConfigValidationError(
                            "E_CONTAINER_REF_NOT_FOUND",
                            f"Profile '{prof.pipeline_profile_id}': asset_transfer_rules.{side} "
                            f"'{ref}' not defined",
                            f"pipeline.pipeline_profiles[].asset_transfer_rules[].{side}",
                        )

            for m in prof.ledger_value_container_map:
                if m.ledger_ref not in ledger_refs:
                    raise ConfigValidationError(
                        "E_LEDGER_REF_NOT_FOUND",
                        f"Profile '{prof.pipeline_profile_id}': ledger_value_container_map.ledger_ref "
                        f"'{m.ledger_ref}' not defined",
                        "pipeline.pipeline_profiles[].ledger_value_container_map[].ledger_ref",
                    )
                if m.container_ref is not None and m.container_ref not in container_refs:
                    raise ConfigValidationError(
                        "E_CONTAINER_REF_NOT_FOUND",
                        f"Profile '{prof.pipeline_profile_id}': ledger_value_container_map.container_ref "
                        f"'{m.container_ref}' not defined",
                        "pipeline.pipeline_profiles[].ledger_value_container_map[].container_ref",
                    )

            # Fee triggers must reference a defined intent (any profile's
            # intent_id or outgoing_intent_id; downstream profiles trigger on
            # routed upstream intents) OR a fee_id earlier in the same sequence.
            for seq in prof.fee_sequences:
                seen_in_seq: set[str] = set()
                for fee in seq.fees:
                    valid_triggers = (
                        all_intent_ids
                        | all_outgoing_ids
                        | seen_in_seq
                    )
                    for tid in fee.trigger_ids:
                        if tid not in valid_triggers:
                            raise ConfigValidationError(
                                "E_FEE_TRIGGER_UNKNOWN",
                                f"Profile '{prof.pipeline_profile_id}' fee '{fee.fee_id}' "
                                f"references unknown trigger '{tid}'",
                                "pipeline.pipeline_profiles[].fee_sequences[].fees[].trigger_ids",
                            )
                    seen_in_seq.add(fee.fee_id)

            # Settlement-demand triggers (spec 40 §settlement_demand_sequences,
            # §Stage 5): may reference any intent/outgoing-intent id or any
            # settlement demand id, of this or another profile.
            for seq in prof.settlement_demand_sequences:
                seen_demand_ids: set[str] = set()
                for demand in seq.settlement_demands:
                    valid_triggers = (
                        all_intent_ids
                        | all_outgoing_ids
                        | all_demand_ids
                        | seen_demand_ids
                    )
                    for tid in demand.trigger_ids:
                        if tid not in valid_triggers:
                            raise ConfigValidationError(
                                "E_SETTLEMENT_DEMAND_TRIGGER_UNKNOWN",
                                f"Profile '{prof.pipeline_profile_id}' settlement demand "
                                f"'{demand.settlement_demand_id}' references unknown "
                                f"trigger '{tid}'",
                                "pipeline.pipeline_profiles[].settlement_demand_sequences[]"
                                ".settlement_demands[].trigger_ids",
                            )
                    seen_demand_ids.add(demand.settlement_demand_id)

            # Settlement payment policy source_container_ref must exist in the
            # same profile's container construction (spec 40 §settlement_payment_policies)
            # and cannot be context-scoped (spec 50 §Stage 3): a payment has no
            # Pop context.
            pop_scoped_refs = {c.container_ref for c in prof.value_container_construction
                               if is_holder_scoped_pattern(c.path_pattern)}
            for policy in prof.settlement_payment_policies:
                if policy.source_container_ref is None:
                    continue  # a claim source: checked per product below
                if policy.source_container_ref not in container_refs:
                    raise ConfigValidationError(
                        "E_CONTAINER_REF_NOT_FOUND",
                        f"Profile '{prof.pipeline_profile_id}': settlement_payment_policies."
                        f"source_container_ref '{policy.source_container_ref}' not defined",
                        "pipeline.pipeline_profiles[].settlement_payment_policies[]"
                        ".source_container_ref",
                    )
                if policy.source_container_ref in pop_scoped_refs:
                    if prof.pipeline_profile_id in custodian_profile_ids:
                        # Spec 50 §Money storage: a custodian pays from its
                        # cash container, which is what its payment policies
                        # are sourced from.
                        raise ConfigValidationError(
                            "E_CUSTODIAN_CASH_MISSING",
                            f"Profile '{prof.pipeline_profile_id}' of a CustodianProduct: "
                            f"settlement_payment_policies[{policy.applies_to_category}]."
                            f"source_container_ref '{policy.source_container_ref}' is context-scoped "
                            f"(its path has '{{{CTX_HOLDER_PLACEHOLDER}}}'); the cash container of a "
                            "custodian is not context-scoped",
                            "pipeline.pipeline_profiles[].settlement_payment_policies[]"
                            ".source_container_ref",
                        )
                    raise ConfigValidationError(
                        "E_CONTEXT_CONTAINER_MISUSE",
                        f"Profile '{prof.pipeline_profile_id}': settlement_payment_policies."
                        f"source_container_ref '{policy.source_container_ref}' is context-scoped "
                        "(one balance per Pop); a settlement payment has no Pop context",
                        "pipeline.pipeline_profiles[].settlement_payment_policies[]"
                        ".source_container_ref",
                    )

    # Per-product binding validation: pipeline_profile_id must reference a defined profile,
    # and every bound role referenced by the profile must be resolvable from the
    # product's pipeline_role_bindings. Context references (`ctx.*`) are not
    # bound; the static route walk validates them (spec 50 §Static route walk).
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            # Spec 50 §Stage 3 `E_BALANCE_CONTAINER_INVALID`: instrument classes only.
            if product.balance_container_ref is not None and not product.is_instrument:
                raise ConfigValidationError(
                    "E_BALANCE_CONTAINER_INVALID",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' is a "
                    f"'{product.product_class}'; balance_container_ref is allowed on "
                    "instrument classes only",
                    "world.vendor_agents[].products[].balance_container_ref",
                )
            if product.pipeline_profile_id is None:
                if product.balance_container_ref is not None:
                    raise ConfigValidationError(
                        "E_BALANCE_CONTAINER_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                        f"balance_container_ref '{product.balance_container_ref}' names a "
                        "container but the product binds no pipeline profile",
                        "world.vendor_agents[].products[].balance_container_ref",
                    )
                # Profile binding is optional; products without it just don't run a pipeline.
                continue
            if pipeline is None or product.pipeline_profile_id not in profile_ids:
                raise ConfigValidationError(
                    "E_PIPELINE_PROFILE_NOT_FOUND",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' "
                    f"references unknown pipeline_profile_id "
                    f"'{product.pipeline_profile_id}'",
                    "world.vendor_agents[].products[].pipeline_profile_id",
                )
            bindings = product.pipeline_role_bindings
            known_roles: set[str] = set()
            if bindings is not None:
                known_roles |= set(bindings.entity_roles.keys())
            profile = profiles_by_id[product.pipeline_profile_id]
            # Spec 40 §Context role references: `load_payer` resolves from the
            # intent like a context reference and is not bound. It stands
            # only as the debtor of `sd_load_pop_to_rail` (checked above).
            placeholders_seen: set[str] = {
                ref for ref, where in _profile_role_references(profile)
                if not is_context_ref(ref)
                and not (ref == LOAD_PAYER_ROLE and where == _LOAD_PAYER_WHERE)
            }
            unresolved = placeholders_seen - known_roles
            if unresolved:
                raise ConfigValidationError(
                    "E_PIPELINE_ROLE_UNRESOLVED",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' "
                    f"profile '{product.pipeline_profile_id}': roles referenced but "
                    f"not bound: {sorted(unresolved)}",
                    "world.vendor_agents[].products[].pipeline_role_bindings.entity_roles",
                )

            # Spec 50 §Stage 3 `E_BALANCE_CONTAINER_INVALID`: the balance
            # container must be a context-scoped container of this profile.
            pop_scoped = {c.container_ref for c in profile.value_container_construction
                          if is_holder_scoped_pattern(c.path_pattern)}
            if product.balance_container_ref is not None:
                if product.balance_container_ref not in {
                        c.container_ref for c in profile.value_container_construction}:
                    raise ConfigValidationError(
                        "E_BALANCE_CONTAINER_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                        f"balance_container_ref '{product.balance_container_ref}' is not a "
                        f"container of profile '{product.pipeline_profile_id}'",
                        "world.vendor_agents[].products[].balance_container_ref",
                    )
                if product.balance_container_ref not in pop_scoped:
                    raise ConfigValidationError(
                        "E_BALANCE_CONTAINER_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                        f"balance_container_ref '{product.balance_container_ref}' is not "
                        "context-scoped (its path_pattern has no {ctx.holder})",
                        "world.vendor_agents[].products[].balance_container_ref",
                    )

            # Spec 40 §Container balance handling: opening balances must
            # reference containers defined in the same profile; non-sink
            # products cannot open negative. Sink classes may (spec 31 §Sink
            # semantics: SinkProduct and every class that extends it). A
            # context-scoped container cannot be seeded here (spec 50 §Stage 3).
            if bindings is not None and bindings.value_container_balances:
                profile_container_refs = {
                    c.container_ref for c in profile.value_container_construction
                }
                is_sink = product.is_sink
                for ob in bindings.value_container_balances:
                    if ob.container_ref not in profile_container_refs:
                        raise ConfigValidationError(
                            "E_CONTAINER_REF_NOT_FOUND",
                            f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                            f"value_container_balances.container_ref "
                            f"'{ob.container_ref}' not defined in profile "
                            f"'{product.pipeline_profile_id}'",
                            "world.vendor_agents[].products[].pipeline_role_bindings"
                            ".value_container_balances[].container_ref",
                        )
                    if ob.container_ref in pop_scoped:
                        raise ConfigValidationError(
                            "E_CONTEXT_CONTAINER_MISUSE",
                            f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                            f"value_container_balances names context-scoped container "
                            f"'{ob.container_ref}'; a Pop's opening balance is authored on "
                            "the Pop's product_links[].opening_balance",
                            "world.vendor_agents[].products[].pipeline_role_bindings"
                            ".value_container_balances[].container_ref",
                        )
                    if not is_sink and ob.opening_amount < 0:
                        raise ConfigValidationError(
                            "E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK",
                            f"Vendor '{vendor.vendor_id}' product '{product.product_id}' "
                            f"is non-sink; opening_amount for container "
                            f"'{ob.container_ref}' must be >= 0 (got {ob.opening_amount})",
                            "world.vendor_agents[].products[].pipeline_role_bindings"
                            ".value_container_balances[].opening_amount",
                        )

    # Spec 50 §Money storage validation set (ADR-0008), then
    # `E_OPENING_CASH_SHORT`, once the opening balances themselves have been
    # validated.
    _validate_money_storage(cfg, profiles_by_id)
    _validate_opening_cash(cfg, profiles_by_id)
    # The parties of fees and settlement demands (ADR-0008 decisions 85, 86),
    # once the claims and policies they are judged against are valid.
    _validate_invoice_parties(cfg, profiles_by_id)


def _profile_own_funds_mentions(profile: PipelineProfileConfig) -> list[tuple[str, str]]:
    """Every place a profile spells `ctx.pop.own_funds` (spec 50 §Stage 5)."""
    out: list[tuple[str, str]] = []
    for ref, where in _profile_role_references(profile):
        if ref == CTX_POP_OWN_FUNDS:
            out.append((ref, where))
    for c in profile.value_container_construction:
        if c.container_ref == CTX_POP_OWN_FUNDS or CTX_POP_OWN_FUNDS in c.path_pattern:
            out.append((c.container_ref, f"value_container_construction[{c.container_ref}]"))
    for l in profile.ledger_construction:
        if CTX_POP_OWN_FUNDS in l.path_pattern:
            out.append((l.ledger_ref, f"ledger_construction[{l.ledger_ref}].path_pattern"))
    for r in profile.asset_transfer_rules:
        if CTX_POP_OWN_FUNDS in (r.source_container_ref, r.destination_container_ref):
            out.append((r.trigger_id, f"asset_transfer_rules[{r.trigger_id}]"))
    for m in profile.ledger_value_container_map:
        if m.container_ref == CTX_POP_OWN_FUNDS:
            out.append((m.container_ref, "ledger_value_container_map[].container_ref"))
    for policy in profile.settlement_payment_policies:
        if policy.source_container_ref == CTX_POP_OWN_FUNDS:
            out.append((policy.source_container_ref, "settlement_payment_policies[].source_container_ref"))
    return out


def _validate_funding_settlement(cfg: PrototypeConfig,
                                 profiles_by_id: dict[str, PipelineProfileConfig]) -> None:
    """Spec 50 §Stage 5: `E_FUNDING_RAIL_UNBOUND`, `E_POP_SETTLEMENT_INVALID`,
    `E_OPENING_CASH_SHORT` for every instrument that holds balances."""
    products_by_id: dict[str, list[tuple[VendorAgentConfig, ProductConfig]]] = {}
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            products_by_id.setdefault(product.product_id, []).append((vendor, product))

    def demand(profile: PipelineProfileConfig, demand_id: str):
        for seq in profile.settlement_demand_sequences:
            for d in seq.settlement_demands:
                if d.settlement_demand_id == demand_id:
                    return d
        return None

    any_banked = any(p.own_funds.custodian_product is not None for p in cfg.world.pops)
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_instrument or product.balance_container_ref is None:
                continue
            if product.pipeline_profile_id not in profiles_by_id:
                continue  # E_PIPELINE_PROFILE_NOT_FOUND is raised by the binding checks
            where = f"Vendor '{vendor.vendor_id}' product '{product.product_id}'"
            rail_pid = product.bound_product_id(FUNDING_RAIL_ROLE)
            if not rail_pid:
                raise ConfigValidationError(
                    "E_FUNDING_RAIL_UNBOUND",
                    f"{where} has balance_container_ref '{product.balance_container_ref}' but "
                    f"binds no '{FUNDING_RAIL_ROLE}' role; a Load is addressed to the rail (Stage 5)",
                    "world.vendor_agents[].products[].pipeline_role_bindings.entity_roles.funding_rail_product",
                )
            issuer_profile = profiles_by_id.get(product.pipeline_profile_id or "")
            rail_entries = products_by_id.get(rail_pid, [])
            rail_profile = None
            if rail_entries:
                rail_profile = profiles_by_id.get(rail_entries[0][1].pipeline_profile_id or "")
            # Spec 40 §Stage 5: the rail declares sd_load_pop_to_rail (debtor
            # ctx.pop) and sd_withdraw_rail_to_pop (creditor ctx.pop); the
            # issuer declares sd_load_rail_to_issuer and sd_withdraw_issuer_to_rail.
            checks = [
                (rail_profile, SD_LOAD_POP_TO_RAIL, "debtor_role", f"funding rail '{rail_pid}'"),
                (rail_profile, SD_WITHDRAW_RAIL_TO_POP, "creditor_role", f"funding rail '{rail_pid}'"),
                (issuer_profile, SD_LOAD_RAIL_TO_ISSUER, None, f"issuer product '{product.product_id}'"),
                (issuer_profile, SD_WITHDRAW_ISSUER_TO_RAIL, None, f"issuer product '{product.product_id}'"),
            ]
            for profile, demand_id, pop_side, owner in checks:
                d = demand(profile, demand_id) if profile is not None else None
                if d is None:
                    raise ConfigValidationError(
                        "E_POP_SETTLEMENT_INVALID",
                        f"{where}: the profile of the {owner} declares no settlement demand "
                        f"'{demand_id}' (spec 40 §Stage 5)",
                        "pipeline.pipeline_profiles[].settlement_demand_sequences[].settlement_demands[]",
                    )
                # Spec 50 §Money storage: the debtor of the Pop's load demand
                # is `load_payer` when any Pop binds a custodian, `ctx.pop`
                # when none does.
                expected = (LOAD_PAYER_ROLE if demand_id == SD_LOAD_POP_TO_RAIL and any_banked
                            else CTX_POP_PLACEHOLDER)
                if pop_side is not None and getattr(d, pop_side) != expected:
                    raise ConfigValidationError(
                        "E_POP_SETTLEMENT_INVALID",
                        f"{where}: settlement demand '{demand_id}' of the {owner} must name "
                        f"'{expected}' as its {pop_side} (got '{getattr(d, pop_side)}')",
                        f"pipeline.pipeline_profiles[].settlement_demand_sequences[].settlement_demands[].{pop_side}",
                    )


def _validate_money_storage(cfg: PrototypeConfig,
                            profiles_by_id: dict[str, PipelineProfileConfig]) -> None:
    """Spec 50 §Money storage validation set (ADR-0008): context-scoped
    containers, custodians and their cash and deposit containers,
    correspondents, claims and their opening rows, a banked Pop's opening
    claim, and the rail triggers of `Load-Funding`."""
    products: dict[tuple[str, str], ProductConfig] = {
        (v.vendor_id, p.product_id): p for v in cfg.world.vendor_agents for p in v.products}
    by_product_id: dict[str, list[tuple[str, ProductConfig]]] = {}
    for (vid, pid), product in products.items():
        by_product_id.setdefault(pid, []).append((vid, product))

    def bound(product: ProductConfig, role: str) -> Optional[tuple[str, ProductConfig]]:
        """The (vendor_id, product) a bound role of `product` names, if it exists."""
        bindings = product.pipeline_role_bindings
        sel = bindings.entity_roles.get(role) if bindings is not None else None
        if sel is None or not sel.product_id:
            return None
        owners = by_product_id.get(sel.product_id, [])
        if sel.agent_id:
            owners = [o for o in owners if o[0] == sel.agent_id]
        return owners[0] if owners else None

    # E_HOLDER_CONTAINER_INVALID: a `{ctx.holder}` container holds one row
    # per depositor. It is the deposit container of a custodian or the
    # balance container of an instrument, and nothing else. How many deposit
    # containers a custodian declares is E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID
    # below. An instrument that names no balance container has no balance
    # container, so a holder container of its profile is an error too
    # (ADR-0008 decision 84); `W_INSTRUMENT_NO_BALANCE_CONTAINER` is left for
    # the instrument whose profile declares no holder container.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            profile = profiles_by_id.get(product.pipeline_profile_id or "")
            if profile is None or product.is_custodian:
                continue
            for container_ref in profile.holder_scoped_refs():
                if product.is_instrument and container_ref == product.balance_container_ref:
                    continue
                raise ConfigValidationError(
                    "E_HOLDER_CONTAINER_INVALID",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' "
                    f"('{product.product_class}'): container '{container_ref}' of profile "
                    f"'{profile.pipeline_profile_id}' is context-scoped (its path has "
                    f"'{{{CTX_HOLDER_PLACEHOLDER}}}') and is neither the deposit container of a "
                    f"{CUSTODIAN_PRODUCT_CLASS} nor the balance container of the instrument"
                    + (" (the instrument names no balance_container_ref)"
                       if product.is_instrument and product.balance_container_ref is None
                       else ""),
                    "pipeline.pipeline_profiles[].value_container_construction[].path_pattern",
                )

    # E_CUSTODIAN_INVALID: a Pop's custodian and every correspondent exist
    # and are CustodianProducts.
    for pop in cfg.world.pops:
        ref = pop.own_funds.custodian_product
        if ref is None:
            continue
        target = products.get((ref.vendor_id, ref.product_id))
        if target is None or not target.is_custodian:
            raise ConfigValidationError(
                "E_CUSTODIAN_INVALID",
                f"Pop '{pop.pop_id}' own_funds.custodian_product ({ref.vendor_id}, "
                f"{ref.product_id}) is not an existing CustodianProduct",
                "world.pops[].own_funds.custodian_product",
            )
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            bindings = product.pipeline_role_bindings
            if bindings is None or CORRESPONDENT_ROLE not in bindings.entity_roles:
                continue
            target = bound(product, CORRESPONDENT_ROLE)
            if target is None or not target[1].is_custodian:
                raise ConfigValidationError(
                    "E_CUSTODIAN_INVALID",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}': "
                    f"'{CORRESPONDENT_ROLE}' does not name an existing CustodianProduct",
                    "world.vendor_agents[].products[].pipeline_role_bindings.entity_roles"
                    ".correspondent_product",
                )

    # E_CORRESPONDENT_UNBOUND: an issuer instrument that holds balances binds
    # a correspondent. Checked before the claims, which are declared at it.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_instrument or product.balance_container_ref is None:
                continue
            if profiles_by_id.get(product.pipeline_profile_id or "") is None:
                continue
            bindings = product.pipeline_role_bindings
            if bindings is None or CORRESPONDENT_ROLE not in bindings.entity_roles:
                raise ConfigValidationError(
                    "E_CORRESPONDENT_UNBOUND",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' has "
                    f"balance_container_ref '{product.balance_container_ref}' and "
                    f"binds no '{CORRESPONDENT_ROLE}' role",
                    "world.vendor_agents[].products[].pipeline_role_bindings.entity_roles"
                    ".correspondent_product",
                )

    # E_PIPELINE_CONTEXT_REF_INVALID, extended (decision 75): `custodian_role`
    # is a bound role, on a product as in a profile. Reported before the
    # claim refs are matched, which a context reference never passes.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            roles = [(claim.custodian_role, "claims[].custodian_role")
                     for claim in product.claims]
            roles += [(getattr(product, key).custodian_role, f"{key}.custodian_role")
                      for key in ("settlement_claim_ref", "fee_claim_ref")
                      if isinstance(getattr(product, key), ClaimEndpointConfig)]
            for role, role_where in roles:
                err = _custodian_role_error(role)
                if err is not None:
                    raise ConfigValidationError(
                        "E_PIPELINE_CONTEXT_REF_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}' "
                        f"{role_where}: {err}",
                        f"world.vendor_agents[].products[].{role_where}",
                    )

    # E_CLAIM_REF_INVALID, the conditions one product or one Pop shows on its
    # own, and E_DEPOSIT_OPENING_INVALID. They are reported here and not on
    # the model, so that E_CORRESPONDENT_UNBOUND above is reported even when
    # one of them also holds (spec 50 §Money storage, validation order).
    # Nothing before this point reads a claim, a claim ref or an opening
    # claim row.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            where = f"Vendor '{vendor.vendor_id}' product '{product.product_id}'"
            field = "world.vendor_agents[].products[]"
            seen: set[tuple[str, str]] = set()
            for claim in product.claims:
                if not claim.claim_ref.strip():
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where}: claims[].claim_ref must not be empty",
                        f"{field}.claims[].claim_ref",
                    )
                key = (claim.custodian_role, claim.claim_ref)
                if key in seen:
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where} declares claim_ref '{claim.claim_ref}' twice at "
                        f"'{claim.custodian_role}'",
                        f"{field}.claims[].claim_ref",
                    )
                seen.add(key)
            # Decision 76: each is an object `{custodian_role, claim_ref}`
            # that matches an entry of `claims[]`. The model turns such an
            # object into a claim end and leaves every other value as
            # authored (a bare string included: that form is retired).
            for key in ("settlement_claim_ref", "fee_claim_ref"):
                value = getattr(product, key)
                if value is None:
                    continue
                if not isinstance(value, ClaimEndpointConfig):
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where} {key} must be an object {{custodian_role, claim_ref}} "
                        f"naming an entry of its claims[], got {value!r}",
                        f"{field}.{key}",
                    )
                if (value.custodian_role, value.claim_ref) not in seen:
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where} {key} (custodian_role '{value.custodian_role}', claim_ref "
                        f"'{value.claim_ref}') matches no entry of its claims[]",
                        f"{field}.{key}",
                    )
            # Decision 91: the key itself is what is not allowed, an empty
            # list included; a product that omits it loads.
            if ("deposit_opening_balances" in product.model_fields_set
                    and not product.is_custodian):
                raise ConfigValidationError(
                    "E_DEPOSIT_OPENING_INVALID",
                    f"{where} is a '{product.product_class}'; deposit_opening_balances is "
                    f"allowed on a {CUSTODIAN_PRODUCT_CLASS} only, an empty list included",
                    f"{field}.deposit_opening_balances",
                )
            opening_keys: set[tuple[str, str]] = set()
            for row in product.deposit_opening_balances:
                key = (row.holder_id, row.claim_ref)
                if key in opening_keys:
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where} deposit_opening_balances[] names ({row.holder_id}, "
                        f"{row.claim_ref}) twice",
                        f"{field}.deposit_opening_balances[]",
                    )
                opening_keys.add(key)
    for pop in cfg.world.pops:
        claim_ref = pop.own_funds.claim_ref
        if not isinstance(claim_ref, str) or not claim_ref.strip():
            raise ConfigValidationError(
                "E_CLAIM_REF_INVALID",
                f"Pop '{pop.pop_id}': own_funds.claim_ref must not be empty",
                "world.pops[].own_funds.claim_ref",
            )

    # Claims, per custodian product: `(holder_id, claim_ref)` is the key of a
    # claim row (spec 40 §Money storage), whatever role names the custodian.
    declared: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            for claim in product.claims:
                target = bound(product, claim.custodian_role)
                if target is None or not target[1].is_custodian:
                    raise ConfigValidationError(
                        "E_CLAIM_CUSTODIAN_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}' claim "
                        f"'{claim.claim_ref}': custodian_role '{claim.custodian_role}' does "
                        f"not resolve to a {CUSTODIAN_PRODUCT_CLASS}",
                        "world.vendor_agents[].products[].claims[].custodian_role",
                    )
                rows = declared.setdefault((target[0], target[1].product_id), set())
                if (product.product_id, claim.claim_ref) in rows:
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"Vendor '{vendor.vendor_id}' product '{product.product_id}' declares "
                        f"claim_ref '{claim.claim_ref}' twice at custodian "
                        f"'{target[1].product_id}'",
                        "world.vendor_agents[].products[].claims[].claim_ref",
                    )
                rows.add((product.product_id, claim.claim_ref))
    for pop in cfg.world.pops:
        ref = pop.own_funds.custodian_product
        if ref is not None:
            declared.setdefault((ref.vendor_id, ref.product_id), set()).add(
                (pop.pop_id, pop.own_funds.claim_ref))

    default_currency = cfg.money.default_currency if cfg.money is not None else None
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_custodian:
                continue
            where = f"Vendor '{vendor.vendor_id}' product '{product.product_id}'"
            profile = profiles_by_id.get(product.pipeline_profile_id or "")
            scoped = profile.holder_scoped_refs() if profile is not None else []
            if len(scoped) != 1:
                raise ConfigValidationError(
                    "E_CUSTODIAN_DEPOSIT_CONTAINER_INVALID",
                    f"{where}: a CustodianProduct profile declares exactly one context-scoped "
                    f"deposit container (path with '{{{CTX_HOLDER_PLACEHOLDER}}}'); found {len(scoped)}",
                    "pipeline.pipeline_profiles[].value_container_construction[]",
                )
            # `E_CUSTODIAN_CASH_MISSING`: the profile declares a cash
            # container, one that is not context-scoped. A payment policy
            # sourced from a context-scoped container is reported with the
            # profile's policies.
            cash_ref = profile.cash_container_ref()
            if cash_ref is None:
                raise ConfigValidationError(
                    "E_CUSTODIAN_CASH_MISSING",
                    f"{where}: profile '{profile.pipeline_profile_id}' declares no cash "
                    f"container (a container whose path has no '{{{CTX_HOLDER_PLACEHOLDER}}}')",
                    "pipeline.pipeline_profiles[].value_container_construction[]",
                )
            forwards = any(
                intent.intent_id == "Load" and any(
                    d.outgoing_intent_id == LOAD_FUNDING_INTENT_ID
                    and d.destination_role == f"ctx.instrument.{FUNDING_RAIL_ROLE}"
                    for d in intent.destinations)
                for intent in profile.transaction_intents)
            if not forwards:
                raise ConfigValidationError(
                    "E_LOAD_FUNDING_UNFORWARDED",
                    f"{where}: profile '{profile.pipeline_profile_id}' does not forward 'Load' "
                    f"as '{LOAD_FUNDING_INTENT_ID}' to 'ctx.instrument.{FUNDING_RAIL_ROLE}'",
                    "pipeline.pipeline_profiles[].transaction_intents[].destinations[]",
                )
            holders = declared.get((vendor.vendor_id, product.product_id), set())
            for row in product.deposit_opening_balances:
                if (row.holder_id, row.claim_ref) not in holders:
                    raise ConfigValidationError(
                        "E_CLAIM_REF_INVALID",
                        f"{where}: deposit_opening_balances[] names ({row.holder_id}, "
                        f"{row.claim_ref}), a claim no holder declares at this custodian",
                        "world.vendor_agents[].products[].deposit_opening_balances[]",
                    )
                # E_CLAIM_OPENING_CURRENCY_INVALID (spec 40 §Money storage):
                # every row carries `currency`, and that currency is
                # `money.default_currency`. A Pop's row is a row like any
                # other. A world with no `money` section has no currency a
                # row could be in (decision 90). Reported before any check of
                # an opening amount (decision 89).
                row_where = (f"{where}: deposit_opening_balances[] row ({row.holder_id}, "
                             f"{row.claim_ref})")
                if default_currency is None:
                    problem = ("is authored in a world with no money section; an opening "
                               "claim row requires money.default_currency")
                elif row.currency is None:
                    problem = "omits currency"
                elif not is_currency_code(row.currency):
                    problem = f"has currency {row.currency!r}, which is not an ISO 4217 alpha-3 code"
                elif row.currency != default_currency:
                    problem = (f"is in '{row.currency}', not money.default_currency "
                               f"'{default_currency}'")
                else:
                    continue
                raise ConfigValidationError(
                    "E_CLAIM_OPENING_CURRENCY_INVALID",
                    f"{row_where} {problem}",
                    "world.vendor_agents[].products[].deposit_opening_balances[].currency",
                )

    # E_POP_CLAIM_OPENING_INVALID: a banked Pop whose `cash_share` is below 1
    # opens with a claim, authored as the custodian's row for `(pop_id,
    # claim_ref)`: the non-cash share of `opening_amount × pop_count`. A
    # banked Pop whose `cash_share` is 1 opens with no claim, and the
    # custodian authors no row for it (decision 80).
    half_unit = 0.5 * 10 ** -cfg.simulation.amount_scale_dp
    for pop in cfg.world.pops:
        ref = pop.own_funds.custodian_product
        if ref is None:
            continue
        cash_share = pop.own_funds.effective_cash_share
        where = (f"Pop '{pop.pop_id}' (cash_share {cash_share:g}) at custodian "
                 f"({ref.vendor_id}, {ref.product_id})")
        field = "world.vendor_agents[].products[].deposit_opening_balances[]"
        custodian = products[(ref.vendor_id, ref.product_id)]
        row = next((r for r in custodian.deposit_opening_balances
                    if (r.holder_id, r.claim_ref) == (pop.pop_id, pop.own_funds.claim_ref)), None)
        if cash_share >= 1.0:
            if row is not None:
                raise ConfigValidationError(
                    "E_POP_CLAIM_OPENING_INVALID",
                    f"{where}: the Pop keeps everything as cash and opens with no claim; the "
                    f"custodian must author no deposit_opening_balances[] row for "
                    f"({pop.pop_id}, {pop.own_funds.claim_ref})",
                    field,
                )
            continue
        if row is None:
            raise ConfigValidationError(
                "E_POP_CLAIM_OPENING_INVALID",
                f"{where}: the custodian has no deposit_opening_balances[] row for "
                f"({pop.pop_id}, {pop.own_funds.claim_ref})",
                field,
            )
        expected = (1.0 - cash_share) * float(pop.own_funds.opening_amount) * pop.pop_count
        # Written so that a NaN amount fails: no comparison with NaN holds.
        if not (abs(float(row.opening_amount) - expected) <= half_unit + 1e-9):
            raise ConfigValidationError(
                "E_POP_CLAIM_OPENING_INVALID",
                f"{where}: the row ({pop.pop_id}, {pop.own_funds.claim_ref}) opens at "
                f"{row.opening_amount}; the non-cash share of opening_amount x pop_count "
                f"is {expected:.{cfg.simulation.amount_scale_dp}f}",
                f"{field}.opening_amount",
            )

    # E_CUSTODIAN_CASH_SHORT: a custodian's opening cash covers the sum of its
    # opening claim rows. Checked once every row has been checked on its own,
    # so that a Pop's row with a bad amount is reported as that row. Written
    # so that a NaN on either side fails: no comparison with NaN holds.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_custodian:
                continue
            cash_ref = profiles_by_id[product.pipeline_profile_id].cash_container_ref()
            bindings = product.pipeline_role_bindings
            opening_cash = sum(
                float(ob.opening_amount)
                for ob in (bindings.value_container_balances if bindings else [])
                if ob.container_ref == cash_ref)
            rows_total = sum(float(r.opening_amount) for r in product.deposit_opening_balances)
            if not (opening_cash + 1e-9 >= rows_total):
                raise ConfigValidationError(
                    "E_CUSTODIAN_CASH_SHORT",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}': opening cash "
                    f"{opening_cash:.2f} is below the sum of deposit_opening_balances[] "
                    f"({rows_total:.2f})",
                    "world.vendor_agents[].products[].pipeline_role_bindings.value_container_balances[]",
                )

    # E_LOAD_FUNDING_UNTRIGGERED: a banked Pop's Load reaches the rail as
    # `Load-Funding`. A rail that can receive it is the funding rail of an
    # instrument a banked Pop links to and that holds balances; its load
    # demand, and its load fee when the profile has one, trigger on that
    # intent. An instrument without a balance container rejects every Load
    # (`NO_BALANCE_CONTAINER`) before it reaches a rail.
    for pop in cfg.world.pops:
        if pop.own_funds.custodian_product is None:
            continue
        for link in pop.product_links:
            instrument = products.get((link.vendor_id, link.product_id))
            if instrument is None or instrument.balance_container_ref is None:
                continue
            rail = bound(instrument, FUNDING_RAIL_ROLE)
            rail_profile = profiles_by_id.get(rail[1].pipeline_profile_id or "") if rail else None
            if rail_profile is None:
                continue
            contracts = [(d.settlement_demand_id, d.trigger_ids, "settlement demand",
                          "settlement_demand_sequences[].settlement_demands[]")
                         for seq in rail_profile.settlement_demand_sequences
                         for d in seq.settlement_demands
                         if d.settlement_demand_id == SD_LOAD_POP_TO_RAIL]
            contracts += [(f.fee_id, f.trigger_ids, "fee", "fee_sequences[].fees[]")
                          for seq in rail_profile.fee_sequences for f in seq.fees
                          if f.fee_id == FEE_FUNDING_RAIL_LOAD]
            for contract_id, trigger_ids, kind, contract_field in contracts:
                if LOAD_FUNDING_INTENT_ID not in trigger_ids:
                    raise ConfigValidationError(
                        "E_LOAD_FUNDING_UNTRIGGERED",
                        f"Vendor '{rail[0]}' product '{rail[1].product_id}' is the funding rail "
                        f"of ({link.vendor_id}, {link.product_id}), which banked Pop "
                        f"'{pop.pop_id}' links to: {kind} '{contract_id}' of profile "
                        f"'{rail_profile.pipeline_profile_id}' does not list "
                        f"'{LOAD_FUNDING_INTENT_ID}' in its trigger_ids",
                        f"pipeline.pipeline_profiles[].{contract_field}.trigger_ids",
                    )

    # Claim ends of policies and asset-transfer rules, per product that binds
    # the profile; issuer instruments that hold balances.
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            profile = profiles_by_id.get(product.pipeline_profile_id or "")
            if profile is None:
                continue
            where = f"Vendor '{vendor.vendor_id}' product '{product.product_id}'"
            ends = [(policy.source_claim,
                     f"settlement_payment_policies[{policy.applies_to_category}].source_claim")
                    for policy in profile.settlement_payment_policies]
            for rule in profile.asset_transfer_rules:
                ends.append((rule.source_claim, f"asset_transfer_rules[{rule.trigger_id}].source_claim"))
                ends.append((rule.destination_claim,
                             f"asset_transfer_rules[{rule.trigger_id}].destination_claim"))
            ends += [(m, f"ledger_value_container_map[{m.ledger_ref}]")
                     for m in profile.ledger_value_container_map if m.claim_ref is not None]
            for end, end_where in ends:
                if end is None:
                    continue
                target = bound(product, end.custodian_role)
                if target is None or not target[1].is_custodian:
                    raise ConfigValidationError(
                        "E_CLAIM_SOURCE_INVALID",
                        f"{where} {end_where}: custodian_role '{end.custodian_role}' does not "
                        "resolve to a CustodianProduct",
                        f"pipeline.pipeline_profiles[].{end_where}",
                    )
                if (product.product_id, end.claim_ref) not in declared.get(
                        (target[0], target[1].product_id), set()):
                    raise ConfigValidationError(
                        "E_CLAIM_SOURCE_INVALID",
                        f"{where} {end_where}: the product declares no claim "
                        f"'{end.claim_ref}' at '{end.custodian_role}'",
                        f"pipeline.pipeline_profiles[].{end_where}",
                    )
            if not product.is_instrument or product.balance_container_ref is None:
                continue
            if profile.container_pattern(CUSTOMER_FUNDS_CASH_CONTAINER_REF) is None:
                raise ConfigValidationError(
                    "E_CUSTOMER_FUNDS_CASH_MISSING",
                    f"{where}: profile '{profile.pipeline_profile_id}' does not declare "
                    f"'{CUSTOMER_FUNDS_CASH_CONTAINER_REF}'",
                    "pipeline.pipeline_profiles[].value_container_construction[]",
                )


def _validate_opening_cash(cfg: PrototypeConfig,
                           profiles_by_id: dict[str, PipelineProfileConfig]) -> None:
    """Spec 50 §Money storage `E_OPENING_CASH_SHORT`: opening balances on
    links are settled customer funds; the issuer must already hold that cash
    in its `customer_funds_cash_container`."""
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_instrument or product.balance_container_ref is None:
                continue
            opening_links = sum(
                float(link.opening_balance)
                for pop in cfg.world.pops
                for link in pop.product_links
                if (link.vendor_id, link.product_id) == (vendor.vendor_id, product.product_id)
            )
            if opening_links <= 0:
                continue
            bindings = product.pipeline_role_bindings
            opening_cash = sum(
                float(ob.opening_amount)
                for ob in (bindings.value_container_balances if bindings else [])
                if ob.container_ref == CUSTOMER_FUNDS_CASH_CONTAINER_REF
            )
            if opening_cash + 1e-9 < opening_links:
                raise ConfigValidationError(
                    "E_OPENING_CASH_SHORT",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}': opening "
                    f"'{CUSTOMER_FUNDS_CASH_CONTAINER_REF}' balance {opening_cash:.2f} is below "
                    f"the sum of opening_balance on links to it ({opening_links:.2f})",
                    "world.vendor_agents[].products[].pipeline_role_bindings.value_container_balances[]",
                )


# ---------------------------------------------------------------------------
# Parties of fees and settlement demands (spec 50 §Money storage, ADR-0008
# decisions 85 and 86)
# ---------------------------------------------------------------------------

# Spec 40 §Intent of payer_role: a fee that authors no `payer_role` is paid by
# the role the product binds under this field's own name, when it binds one.
_IMPLIED_PAYER_ROLE = "payer_role"
_PENALTY_EVENT_TYPE = "penalty"
_FEE_CATEGORY = "fee"
# A side whose party cannot be told outside a walk of the static route walk.
_NOT_TOLD = object()


class _InvoiceParties:
    """The two load-time rules on the vendor sides of a fee or a settlement
    demand, judged for one product that binds the profile and, where a side
    is a context reference, for one walk of the static route walk.

    `E_INVOICE_PARTY_PRODUCT_MISSING` (decision 86): a side that names a
    vendor owning more than one product names the product too. A side names
    its product when its role resolves to one: a `product_id` selector,
    `local` (the product that accrues the item), `ctx.instrument`,
    `ctx.origin`, `ctx.upstream`. The beneficiary of a fee also names it
    through `beneficiary_product_role`. A role that names the vendor only is
    the error. A Pop and `MAL` own no product and are never judged.

    `E_CREDITOR_RECEIPT_MISSING` (decision 85): the creditor product of a
    contract has a receipt for the category of the invoice the contract
    issues. The creditor product and its receipt are found as a payment
    finds them (spec 33 §Money storage): the product the side names when
    the creditor vendor owns it, else that vendor's only product, else no
    product; then its `fee_claim_ref` / `settlement_claim_ref`, else an
    entry of its own profile's `settlement_payment_policies[]` for the
    category, whose claim or container the payment lands in. A creditor
    for which no product is found receives nothing, so it has no receipt.
    A contract that authors a `penalty` step also issues a fee invoice
    (spec 33 §Non-payment consequences), so its creditor needs a `fee`
    receipt."""

    def __init__(self, cfg: PrototypeConfig,
                 profiles_by_id: dict[str, PipelineProfileConfig]) -> None:
        self.profiles = profiles_by_id
        self.products_of: dict[str, dict[str, ProductConfig]] = {
            v.vendor_id: {p.product_id: p for p in v.products}
            for v in cfg.world.vendor_agents}
        self.builtin_parties: set[str] = {p.pop_id for p in cfg.world.pops} | {cfg.world.mal.mal_id}
        self.custodian_product_ids: set[str] = {
            p.product_id for v in cfg.world.vendor_agents for p in v.products if p.is_custodian}

    # ------------------------------------------------------------------ sides

    @staticmethod
    def _resolve(resolver: RoleResolver, ref: str, allow_load_payer: bool = False):
        """The party a role names, or `_NOT_TOLD` when it cannot be told
        here: an unbound role, or a context reference outside a walk (the
        static route walk judges that side)."""
        try:
            return resolver.resolve(ref, allow_load_payer=allow_load_payer)
        except RoleResolutionError:
            return _NOT_TOLD

    def _owner_of(self, product_id: Optional[str]) -> Optional[str]:
        for vendor_id, owned in self.products_of.items():
            if product_id in owned:
                return vendor_id
        return None

    def _vendor_named_alone(self, side) -> Optional[str]:
        """The vendor a side names without a product, when that vendor owns
        more than one product."""
        if side is _NOT_TOLD or side.local or side.product_id or not side.agent_id:
            return None
        return self._if_many_products(side.agent_id)

    def _if_many_products(self, vendor_id: Optional[str]) -> Optional[str]:
        if not vendor_id or vendor_id in self.builtin_parties:
            return None
        return vendor_id if len(self.products_of.get(vendor_id, ())) > 1 else None

    def _vendor_of_side(self, side, own_vendor_id: str) -> Optional[str]:
        """The vendor a resolved side stands for: the agent it names, else
        the owner of the product it names (spec 40 §pipeline_role_bindings),
        else, for `local`, the vendor of the product that binds the role."""
        if side.agent_id:
            return side.agent_id
        if side.product_id:
            return self._owner_of(side.product_id)
        return own_vendor_id if side.local else None

    @staticmethod
    def _product_of_side(side, own_product_id: str) -> Optional[str]:
        """The product a resolved side names (spec 40
        §pipeline_role_bindings): the product of a `product_id` selector or
        of a context reference, and for `local` the product that accrues the
        item. None for a role that names an agent only."""
        if side.product_id:
            return side.product_id
        return own_product_id if side.local else None

    def _party_missing(self, where: str, role_field: str, role: str, vendor_id: str,
                       hint: str, field: str) -> ConfigValidationError:
        return ConfigValidationError(
            "E_INVOICE_PARTY_PRODUCT_MISSING",
            f"{where}: {role_field} '{role}' names vendor '{vendor_id}', which owns "
            f"{len(self.products_of[vendor_id])} products, and does not name the product; {hint}",
            f"pipeline.pipeline_profiles[].{field}",
        )

    # ------------------------------------------------------------------ receipts

    def _is_custodian_role(self, product: ProductConfig, role: str) -> bool:
        bindings = product.pipeline_role_bindings
        sel = bindings.entity_roles.get(role) if bindings is not None else None
        return bool(sel is not None and sel.product_id
                    and sel.product_id in self.custodian_product_ids)

    def has_receipt(self, product: ProductConfig, category: str) -> bool:
        """Whether a payment of `category` to `product` has somewhere to land."""
        claim = product.fee_claim_ref if category == _FEE_CATEGORY else product.settlement_claim_ref
        if isinstance(claim, ClaimEndpointConfig) and self._is_custodian_role(
                product, claim.custodian_role):
            return True
        profile = self.profiles.get(product.pipeline_profile_id or "")
        if profile is None:
            return False
        local = ({c.container_ref for c in profile.value_container_construction}
                 - set(profile.holder_scoped_refs()))
        for policy in profile.settlement_payment_policies:
            if policy.applies_to_category != category:
                continue
            if policy.source_claim is not None:
                if self._is_custodian_role(product, policy.source_claim.custodian_role):
                    return True
                continue
            if policy.source_container_ref in local:
                return True
        return False

    def _creditor_product(self, vendor_id: str,
                          named_product_id: Optional[str]) -> Optional[ProductConfig]:
        """The product of `vendor_id` a payment to that creditor is received
        by (spec 33 §Money storage): the product the invoice names when the
        vendor owns it, else the vendor's one product (decision 86). None
        when the vendor owns no such product and not exactly one: nothing
        receives."""
        owned = self.products_of.get(vendor_id) or {}
        if named_product_id in owned:
            return owned[named_product_id]
        if len(owned) == 1:
            return next(iter(owned.values()))
        return None

    def _check_receipt(self, where: str, contract: str, creditor_id: Optional[str],
                       named_product_id: Optional[str], categories: list[str],
                       field: str) -> None:
        """`creditor_id` and `named_product_id` are the creditor agent and
        product the invoice of `contract` carries. A Pop and `MAL` receive
        on their built-in stocks and are not judged."""
        if not creditor_id or creditor_id in self.builtin_parties:
            return
        product = self._creditor_product(creditor_id, named_product_id)
        if product is None:
            owned = self.products_of.get(creditor_id)
            named = f" product '{named_product_id}'" if named_product_id else ""
            if owned is None:
                why = f"'{creditor_id}' is no vendor, Pop or MAL of this world"
            elif named_product_id:
                why = (f"vendor '{creditor_id}' owns {len(owned)} products and "
                       f"'{named_product_id}' is not one of them")
            else:
                why = f"vendor '{creditor_id}' owns {len(owned)} products and none is named"
            raise ConfigValidationError(
                "E_CREDITOR_RECEIPT_MISSING",
                f"{where}: {contract} names creditor '{creditor_id}'{named}; {why}, "
                f"so no product receives a '{categories[0]}' payment for it",
                f"pipeline.pipeline_profiles[].{field}",
            )
        for category in categories:
            if self.has_receipt(product, category):
                continue
            claim_key = "fee_claim_ref" if category == _FEE_CATEGORY else "settlement_claim_ref"
            raise ConfigValidationError(
                "E_CREDITOR_RECEIPT_MISSING",
                f"{where}: {contract} is issued by vendor '{creditor_id}' product "
                f"'{product.product_id}', which has no receipt for a '{category}' payment: "
                f"no {claim_key}, and no settlement_payment_policies[] entry of its own "
                f"profile for '{category}'",
                f"pipeline.pipeline_profiles[].{field}",
            )

    # ------------------------------------------------------------------ contracts

    def check_fee(self, where: str, vendor_id: str, product: ProductConfig, fee,
                  resolver: RoleResolver) -> None:
        field = "fee_sequences[].fees[]"
        beneficiary = self._resolve(resolver, fee.beneficiary_role)
        product_side = (self._resolve(resolver, fee.beneficiary_product_role)
                        if fee.beneficiary_product_role else None)
        # The side is told here when the role is, and the product role too
        # when the fee authors one.
        told = beneficiary is not _NOT_TOLD and product_side is not _NOT_TOLD
        if told:
            # The beneficiary of a fee is the vendor `beneficiary_role` names,
            # else the vendor of the product that accrues it. Its product is
            # the one `beneficiary_product_role` names, else the one
            # `beneficiary_role` itself names, else the accruing product
            # (spec 40 §Intent of `beneficiary_product_role`).
            beneficiary_vendor = self._vendor_of_side(beneficiary, vendor_id) or vendor_id
            named = ((self._product_of_side(product_side, product.product_id)
                      if product_side is not None else None)
                     or self._product_of_side(beneficiary, product.product_id))
            alone = None if named else self._if_many_products(beneficiary_vendor)
            if alone is not None:
                raise self._party_missing(
                    where, f"fee '{fee.fee_id}' beneficiary_role", fee.beneficiary_role, alone,
                    "author beneficiary_product_role, or bind the role to the product "
                    "that receives", f"{field}.beneficiary_product_role")
        payer_role = fee.payer_role or _IMPLIED_PAYER_ROLE
        alone = self._vendor_named_alone(self._resolve(resolver, payer_role))
        if alone is not None:
            raise self._party_missing(
                where, f"fee '{fee.fee_id}' payer_role", payer_role, alone,
                "bind the role to the product that pays", f"{field}.payer_role")
        if told:
            self._check_receipt(where, f"fee '{fee.fee_id}'", beneficiary_vendor,
                                named or product.product_id, [_FEE_CATEGORY], field)

    def check_demand(self, where: str, vendor_id: str, product: ProductConfig, demand,
                     resolver: RoleResolver) -> None:
        field = "settlement_demand_sequences[].settlement_demands[]"
        contract = f"settlement demand '{demand.settlement_demand_id}'"
        creditor = self._resolve(resolver, demand.creditor_role)
        debtor = self._resolve(resolver, demand.debtor_role,
                               allow_load_payer=demand.settlement_demand_id == SD_LOAD_POP_TO_RAIL)
        for side, role_field, role in ((creditor, "creditor_role", demand.creditor_role),
                                       (debtor, "debtor_role", demand.debtor_role)):
            alone = self._vendor_named_alone(side)
            if alone is not None:
                raise self._party_missing(
                    where, f"{contract} {role_field}", role, alone,
                    "bind the role to the product that settles", f"{field}.{role_field}")
        if creditor is _NOT_TOLD:
            return
        # A contract with a `penalty` step also issues a fee invoice, from
        # the same creditor product (spec 33 §Non-payment consequences).
        categories = [demand.invoice_category]
        if any(step.event_type == _PENALTY_EVENT_TYPE
               for step in demand.non_payment_sequence or []):
            categories.append(_FEE_CATEGORY)
        # The creditor of a demand is the vendor its role names, else the
        # vendor of the product that accrues it; its product is the one the
        # role names.
        self._check_receipt(
            where, contract, self._vendor_of_side(creditor, vendor_id) or vendor_id,
            self._product_of_side(creditor, product.product_id), categories, field)

    def check_contracts(self, where: str, vendor_id: str, product: ProductConfig,
                        fees: list, demands: list, resolver: RoleResolver) -> None:
        for fee in fees:
            self.check_fee(where, vendor_id, product, fee, resolver)
        for demand in demands:
            self.check_demand(where, vendor_id, product, demand, resolver)


def _validate_invoice_parties(cfg: PrototypeConfig,
                              profiles_by_id: dict[str, PipelineProfileConfig]) -> None:
    """Spec 50 §Money storage `E_INVOICE_PARTY_PRODUCT_MISSING` and
    `E_CREDITOR_RECEIPT_MISSING`, for every product that binds a profile and
    every fee and settlement demand of that profile whose sides resolve from
    the product's own bindings. A side that is a context reference names a
    party only for an intent; the static route walk judges it
    (`_RouteWalker._check_rules`)."""
    parties = _InvoiceParties(cfg, profiles_by_id)
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            profile = profiles_by_id.get(product.pipeline_profile_id or "")
            if profile is None:
                continue
            where = (f"Vendor '{vendor.vendor_id}' product '{product.product_id}' profile "
                     f"'{profile.pipeline_profile_id}'")
            parties.check_contracts(
                where, vendor.vendor_id, product,
                [f for seq in profile.fee_sequences for f in seq.fees],
                [d for seq in profile.settlement_demand_sequences for d in seq.settlement_demands],
                RoleResolver(product.pipeline_role_bindings))


# ---------------------------------------------------------------------------
# Channel-directed spend validation set (spec 50, ADR-0005)
# ---------------------------------------------------------------------------


def _validate_channel_directed(cfg: PrototypeConfig, collected: list[ConfigWarning]) -> None:
    """Spec 50 §Channel-directed spend validation set: channel links, context
    references and the static route walk. Required for every config."""
    products: dict[tuple[str, str], tuple[VendorAgentConfig, ProductConfig]] = {
        (v.vendor_id, p.product_id): (v, p)
        for v in cfg.world.vendor_agents
        for p in v.products
    }

    # Channel links: targets exist and are channels.
    for pop in cfg.world.pops:
        for link in pop.channel_links:
            key = (link.vendor_id, link.product_id)
            if key not in products:
                raise ConfigValidationError(
                    "E_CHANNEL_LINK_TARGET_MISSING",
                    f"Pop '{pop.pop_id}' channel_links references unknown product "
                    f"({link.vendor_id}, {link.product_id})",
                    "world.pops[].channel_links",
                )
            if products[key][1].product_class != "SinkChannelProduct":
                raise ConfigValidationError(
                    "E_CHANNEL_LINK_CLASS_INVALID",
                    f"Pop '{pop.pop_id}' channel_links target ({link.vendor_id}, "
                    f"{link.product_id}) is a '{products[key][1].product_class}', "
                    "not a SinkChannelProduct",
                    "world.pops[].channel_links[].product_id",
                )

    walker = _RouteWalker(cfg, products)

    # Spec 50 §Stage 3: instruments, balances and funding behavior.
    profiles = ({p.pipeline_profile_id: p for p in cfg.pipeline.pipeline_profiles}
                if cfg.pipeline is not None else {})
    for vendor in cfg.world.vendor_agents:
        for product in vendor.products:
            if not product.is_instrument:
                continue
            if product.balance_container_ref is None:
                collected.append(ConfigWarning(
                    "W_INSTRUMENT_NO_BALANCE_CONTAINER",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}' has no "
                    "balance_container_ref; Pops can onboard to it but can neither load nor spend",
                ))
                continue
            profile = profiles.get(product.pipeline_profile_id) if product.pipeline_profile_id else None
            # Spec 50 §Stage 5 form: the credit is triggered by the rail's
            # payment to the issuer, not by the Load intent.
            funded = profile is not None and any(
                r.trigger_id == SD_LOAD_RAIL_TO_ISSUER
                and r.destination_container_ref == product.balance_container_ref
                for r in profile.asset_transfer_rules)
            if not funded:
                collected.append(ConfigWarning(
                    "W_BALANCE_NOT_FUNDED",
                    f"Vendor '{vendor.vendor_id}' product '{product.product_id}': no asset-transfer "
                    f"rule triggered by {SD_LOAD_RAIL_TO_ISSUER} credits balance container "
                    f"'{product.balance_container_ref}'",
                ))
    for pop in cfg.world.pops:
        for link in pop.product_links:
            key = (link.vendor_id, link.product_id)
            if key not in products:
                continue  # E_LINK_TARGET_MISSING is raised earlier
            instrument = products[key][1]
            if link.opening_balance > 0 and instrument.balance_container_ref is None:
                raise ConfigValidationError(
                    "E_OPENING_BALANCE_WITHOUT_CONTAINER",
                    f"Pop '{pop.pop_id}' link ({link.vendor_id}, {link.product_id}) has "
                    f"opening_balance {link.opening_balance} but the instrument has no "
                    "balance_container_ref",
                    "world.pops[].product_links[].opening_balance",
                )
            if link.known and link.opening_balance <= 0 and (
                    link.loads_per_month <= 0 or link.load_target_amount <= 0):
                collected.append(ConfigWarning(
                    "W_POP_NEVER_LOADS",
                    f"Pop '{pop.pop_id}' link ({link.vendor_id}, {link.product_id}) has no "
                    "opening_balance and never loads (loads_per_month or load_target_amount is zero); "
                    "the Pop will never spend through it",
                ))
            if link.known:
                # Spec 50 §Stage 3 / §Stage 5 / §Money storage: Onboard and
                # Withdraw are walked from the instrument; Load from the
                # Pop's custodian, or from the instrument's funding rail.
                for root_id in ISSUER_ROOT_INTENT_IDS:
                    start = key
                    if root_id == "Load":
                        custodian = pop.own_funds.custodian_product
                        if custodian is not None:
                            # Spec 50 §Money storage: a banked Pop's Load walk
                            # starts at its custodian.
                            start = (custodian.vendor_id, custodian.product_id)
                            if start not in products:
                                continue
                        else:
                            rail_pid = instrument.bound_product_id(FUNDING_RAIL_ROLE)
                            owners = [k for k in products if k[1] == rail_pid] if rail_pid else []
                            if len(owners) != 1:
                                continue
                            start = owners[0]
                    walker.walk(
                        pop_id=pop.pop_id,
                        channel=start,
                        instrument=key,
                        root_id=root_id,
                    )

    for pop in cfg.world.pops:
        known_channels = [l for l in pop.channel_links if l.known]
        # Spec 50 §Stage 5 `W_NEED_UNSERVED`: a need no known channel serves
        # is absorbed by MAL.
        for need in pop.spending_needs:
            served = any(
                products[(l.vendor_id, l.product_id)][1].serves(*need.key)
                for l in known_channels if (l.vendor_id, l.product_id) in products)
            if not served:
                collected.append(ConfigWarning(
                    "W_NEED_UNSERVED",
                    f"Pop '{pop.pop_id}' spending need ({need.geography}, {need.category}, "
                    f"{need.presence}) matches no channel's served_needs; it is absorbed by MAL",
                ))
        if not known_channels:
            collected.append(ConfigWarning(
                "W_POP_NO_CHANNEL_LINKS",
                f"Pop '{pop.pop_id}' has no channel_links entry with known: true; "
                "it will never spend",
            ))
            continue
        for clink in known_channels:
            channel_vendor, channel = products[(clink.vendor_id, clink.product_id)]
            accepted = set(channel.accepted_instrument_classes or ())
            eligible = [
                il for il in pop.product_links
                if (il.vendor_id, il.product_id) in products
                and products[(il.vendor_id, il.product_id)][1].product_class in accepted
            ]
            if not eligible:
                collected.append(ConfigWarning(
                    "W_CHANNEL_NO_ELIGIBLE_INSTRUMENT",
                    f"Pop '{pop.pop_id}' channel ({clink.vendor_id}, {clink.product_id}) "
                    "accepts none of the Pop's instruments; its spend_share produces no intent",
                ))
                continue
            for il in eligible:
                for root_id in POP_ROOT_INTENT_IDS:
                    # Spec 50 §Stage 2: the walk starts from the channel
                    # messages of the channel's message_pattern, each walked
                    # separately, instead of the root id.
                    for message_id, message_kind in _channel_messages(channel, root_id):
                        reached = walker.walk(
                            pop_id=pop.pop_id,
                            channel=(channel_vendor.vendor_id, channel.product_id),
                            instrument=(il.vendor_id, il.product_id),
                            root_id=root_id,
                            message_id=message_id,
                            message_kind=message_kind,
                        )
                        if reached:
                            continue
                        if root_id == "Spend" and message_kind in (MESSAGE_KIND_FINANCIAL,
                                                                    MESSAGE_KIND_AUTHORIZATION):
                            collected.append(ConfigWarning(
                                "W_SPEND_ROUTE_MISSES_INSTRUMENT",
                                f"Pop '{pop.pop_id}': the {message_id} route from channel "
                                f"({clink.vendor_id}, {clink.product_id}) does not reach "
                                f"instrument ({il.vendor_id}, {il.product_id}); every Spend on "
                                "that route is rejected at run time (INSTRUMENT_NOT_ON_ROUTE)",
                            ))
                        elif message_kind == MESSAGE_KIND_CLEARING:
                            collected.append(ConfigWarning(
                                "W_CLEARING_ROUTE_MISSES_INSTRUMENT",
                                f"Pop '{pop.pop_id}': the {message_id} route from channel "
                                f"({clink.vendor_id}, {clink.product_id}) does not reach "
                                f"instrument ({il.vendor_id}, {il.product_id}); holds would "
                                "never be released and no money would move at the issuer",
                            ))


def _channel_messages(channel: ProductConfig, root_id: str) -> list[tuple[str, str]]:
    """Spec 33 §Channel messages: the `(message id, message kind)` pairs a
    channel produces for a root under its `message_pattern`."""
    if channel.message_pattern == "dual_message":
        return [(f"{root_id}-Authorization", MESSAGE_KIND_AUTHORIZATION),
                (f"{root_id}-Clearing", MESSAGE_KIND_CLEARING)]
    return [(root_id, MESSAGE_KIND_FINANCIAL)]


class _RouteWalker:
    """Spec 50 §Static route walk.

    For a (Pop, channel, instrument, root id) start at the channel with the
    root id as the incoming intent, follow every destination leg (sync and
    async) to any depth, and at each visited product resolve every role and
    context reference that the incoming or outgoing intent ids of this walk
    can trigger. Detects cycles over (product, incoming intent id).
    """

    def __init__(self, cfg: PrototypeConfig,
                 products: dict[tuple[str, str], tuple[VendorAgentConfig, ProductConfig]]) -> None:
        self.cfg = cfg
        self.products = products
        self.profiles: dict[str, PipelineProfileConfig] = (
            {p.pipeline_profile_id: p for p in cfg.pipeline.pipeline_profiles}
            if cfg.pipeline is not None else {}
        )
        # Spec 33 §Chained routing: forwarding needs an executable pipeline.
        self.executable = cfg.pipeline is not None and cfg.pipeline.is_runtime
        self.product_ids_by_id: dict[str, list[str]] = {}
        for (vid, pid) in products:
            self.product_ids_by_id.setdefault(pid, []).append(vid)
        # Spec 50 §Money storage: the sides of a fee or a settlement demand
        # that are context references name their party on a walk.
        self.parties = _InvoiceParties(cfg, self.profiles)

    def _bindings_lookup(self, vendor_id: str, product_id: str) -> Optional[PipelineRoleBindings]:
        entry = self.products.get((vendor_id, product_id))
        return entry[1].pipeline_role_bindings if entry else None

    def walk(self, pop_id: str, channel: tuple[str, str], instrument: tuple[str, str],
             root_id: str, message_id: Optional[str] = None,
             message_kind: Optional[str] = None) -> bool:
        """Return True when the walk reaches the instrument product. The walk
        starts at the channel with `message_id` (spec 50 §Stage 2; the root id
        itself when omitted) as the incoming intent."""
        ctx = IntentContext(
            root_kind=root_id,
            pop_id=pop_id,
            instrument_vendor_id=instrument[0],
            instrument_product_id=instrument[1],
            origin_vendor_id=channel[0],
            origin_product_id=channel[1],
            message_kind=message_kind,
        )
        return self._visit(channel, message_id or root_id, ctx, path=())

    def _visit(self, product_key: tuple[str, str], incoming: str, ctx: IntentContext,
               path: tuple) -> bool:
        vendor_id, product_id = product_key
        node_key = (vendor_id, product_id, incoming)
        if node_key in path:
            cycle = " -> ".join(f"{v}/{p}[{i}]" for v, p, i in path + (node_key,))
            raise ConfigValidationError(
                "E_PIPELINE_ROUTE_CYCLE",
                f"Static route walk for Pop '{ctx.pop_id}' root '{ctx.root_kind}' visits "
                f"({vendor_id}, {product_id}) with incoming intent '{incoming}' twice: {cycle}",
                "pipeline.pipeline_profiles[].transaction_intents[].destinations",
            )
        path = path + (node_key,)
        reached = (product_key == ctx.instrument)
        _vendor, product = self.products[product_key]
        if not self.executable or product.pipeline_profile_id is None:
            return reached
        profile = self.profiles.get(product.pipeline_profile_id)
        if profile is None:
            return reached
        resolver = RoleResolver(product.pipeline_role_bindings, ctx=ctx,
                                bindings_lookup=self._bindings_lookup)
        where_prefix = (f"Vendor '{vendor_id}' product '{product_id}' profile "
                        f"'{profile.pipeline_profile_id}' (root '{ctx.root_kind}', "
                        f"instrument {ctx.instrument_vendor_id}/{ctx.instrument_product_id})")

        intent_cfg = next((i for i in profile.transaction_intents if i.intent_id == incoming), None)
        pool = {incoming}
        next_hops: list[tuple[tuple[str, str], str]] = []
        if intent_cfg is not None:
            for dest in intent_cfg.destinations:
                pool.add(dest.outgoing_intent_id)
                target = self._resolve_destination(resolver, dest.destination_role, where_prefix)
                if target is None:
                    continue  # local sink: nothing forwarded
                next_hops.append((target, dest.outgoing_intent_id))

        # Every rule this walk can trigger at this product must resolve.
        accrued = self._check_rules(vendor_id, product, profile, resolver, pool, where_prefix)
        # Spec 50 §Money storage: so must every rule a settlement demand of
        # this walk triggers when it is paid.
        self._follow_demands(product_key, ctx, accrued, set())

        child_ctx = ctx.with_upstream(vendor_id, product_id)
        for target, outgoing in next_hops:
            if self._visit(target, outgoing, child_ctx, path):
                reached = True
        return reached

    def _resolve_destination(self, resolver: RoleResolver, role: str,
                             where_prefix: str) -> Optional[tuple[str, str]]:
        try:
            resolved = resolver.resolve(role)
        except ContextResolutionError as exc:
            raise ConfigValidationError(
                "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
                f"{where_prefix}: destination_role '{role}' cannot resolve: {exc}",
                "pipeline.pipeline_profiles[].transaction_intents[].destinations[].destination_role",
            )
        except RoleResolutionError as exc:
            raise ConfigValidationError(
                "E_PIPELINE_ROLE_UNRESOLVED",
                f"{where_prefix}: destination_role '{role}' cannot resolve: {exc}",
                "pipeline.pipeline_profiles[].transaction_intents[].destinations[].destination_role",
            )
        if resolved.local:
            return None
        product_id = resolved.product_id
        vendor_id = resolved.agent_id
        if product_id and not vendor_id:
            owners = self.product_ids_by_id.get(product_id, [])
            vendor_id = owners[0] if len(owners) == 1 else None
        if not product_id or not vendor_id or (vendor_id, product_id) not in self.products:
            raise ConfigValidationError(
                "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
                f"{where_prefix}: destination_role '{role}' resolves to "
                f"({vendor_id}, {product_id}), which is not an existing product",
                "pipeline.pipeline_profiles[].transaction_intents[].destinations[].destination_role",
            )
        return (vendor_id, product_id)

    def _followup_products(self, issuer: tuple[str, str],
                           ctx: IntentContext) -> list[tuple[str, str]]:
        """Spec 33 §Stage 5: the products at which the rules a paid demand
        triggers run: the instrument of the chain, its origin, the product
        that issued the demand, and the products the instrument binds."""
        keys: set[tuple[str, str]] = {ctx.instrument, ctx.origin, issuer}
        bindings = self._bindings_lookup(*ctx.instrument)
        for sel in (bindings.entity_roles.values() if bindings is not None else ()):
            if not sel.product_id:
                continue
            owners = [sel.agent_id] if sel.agent_id else self.product_ids_by_id.get(sel.product_id, [])
            if owners:
                keys.add((owners[0], sel.product_id))
        return sorted(k for k in keys if k in self.products)

    def _follow_demands(self, issuer: tuple[str, str], ctx: IntentContext,
                        demand_ids: set[str], seen: set[tuple]) -> None:
        """Spec 50 §Money storage, static route walk: a settlement demand id
        is a known trigger of a later demand, a posting rule and an
        asset-transfer rule, in any profile of the chain. Each such rule runs
        in the context of the chain that accrued the demand, so its
        references are resolved with that context. The walk of `Load` thus
        includes what `sd_load_rail_to_issuer` triggers at the issuer, and
        the walk of `Withdraw` what `sd_withdraw_issuer_to_rail` triggers."""
        for demand_id in sorted(demand_ids):
            for key in self._followup_products(issuer, ctx):
                if (key, demand_id) in seen:
                    continue
                seen.add((key, demand_id))
                vendor_id, product_id = key
                product = self.products[key][1]
                profile = self.profiles.get(product.pipeline_profile_id or "")
                if profile is None:
                    continue
                resolver = RoleResolver(product.pipeline_role_bindings, ctx=ctx,
                                        bindings_lookup=self._bindings_lookup)
                where_prefix = (f"Vendor '{vendor_id}' product '{product_id}' profile "
                                f"'{profile.pipeline_profile_id}' (root '{ctx.root_kind}', "
                                f"instrument {ctx.instrument_vendor_id}/{ctx.instrument_product_id}, "
                                f"on settlement demand '{demand_id}')")
                accrued = self._check_rules(vendor_id, product, profile, resolver,
                                            {demand_id}, where_prefix)
                self._follow_demands(key, ctx, accrued, seen)

    def _check_rules(self, vendor_id: str, product: ProductConfig,
                     profile: PipelineProfileConfig, resolver: RoleResolver,
                     pool: set[str], where_prefix: str) -> set[str]:
        """Resolve every reference of the rules `pool` triggers at this
        product, and judge the parties of the fees and settlement demands
        among them. Returns the ids of the settlement demands triggered."""
        def check_ref(ref: str, where: str, allow_load_payer: bool = False) -> None:
            try:
                resolver.resolve(ref, allow_load_payer=allow_load_payer)
            except ContextResolutionError as exc:
                raise ConfigValidationError(
                    "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
                    f"{where_prefix}: {where} '{ref}' cannot resolve: {exc}",
                    f"pipeline.pipeline_profiles[].{where}",
                )
            except RoleResolutionError as exc:
                raise ConfigValidationError(
                    "E_PIPELINE_ROLE_UNRESOLVED",
                    f"{where_prefix}: {where} '{ref}' cannot resolve: {exc}",
                    f"pipeline.pipeline_profiles[].{where}",
                )

        def check_path(pattern: str, where: str) -> None:
            try:
                resolver.expand_path(pattern)
            except ContextResolutionError as exc:
                raise ConfigValidationError(
                    "E_PIPELINE_CONTEXT_REF_UNRESOLVED",
                    f"{where_prefix}: {where} '{pattern}' cannot resolve: {exc}",
                    f"pipeline.pipeline_profiles[].{where}",
                )
            except RoleResolutionError as exc:
                raise ConfigValidationError(
                    "E_PIPELINE_ROLE_UNRESOLVED",
                    f"{where_prefix}: {where} '{pattern}' cannot resolve: {exc}",
                    f"pipeline.pipeline_profiles[].{where}",
                )

        ledger_paths = {l.ledger_ref: l.path_pattern for l in profile.ledger_construction}
        container_paths = {c.container_ref: c.path_pattern for c in profile.value_container_construction}
        triggered_fee_ids: set[str] = set()
        for seq in profile.fee_sequences:
            for fee in seq.fees:
                if not (set(fee.trigger_ids) & (pool | triggered_fee_ids)):
                    continue
                triggered_fee_ids.add(fee.fee_id)
                check_ref(fee.beneficiary_role, f"fees[{fee.fee_id}].beneficiary_role")
                if fee.beneficiary_product_role:
                    check_ref(fee.beneficiary_product_role, f"fees[{fee.fee_id}].beneficiary_product_role")
                if fee.payer_role:
                    check_ref(fee.payer_role, f"fees[{fee.fee_id}].payer_role")
                self.parties.check_fee(where_prefix, vendor_id, product, fee, resolver)
        triggered_demand_ids: set[str] = set()
        for seq in profile.settlement_demand_sequences:
            for demand in seq.settlement_demands:
                if not (set(demand.trigger_ids) & (pool | triggered_fee_ids | triggered_demand_ids)):
                    continue
                triggered_demand_ids.add(demand.settlement_demand_id)
                check_ref(demand.creditor_role, f"settlement_demands[{demand.settlement_demand_id}].creditor_role")
                check_ref(demand.debtor_role,
                          f"settlement_demands[{demand.settlement_demand_id}].debtor_role",
                          allow_load_payer=demand.settlement_demand_id == SD_LOAD_POP_TO_RAIL)
                self.parties.check_demand(where_prefix, vendor_id, product, demand, resolver)
        triggers = pool | triggered_fee_ids
        for rule in profile.posting_rules:
            if rule.trigger_id not in triggers:
                continue
            for ref in (rule.source_ledger_ref, rule.destination_ledger_ref):
                if ref in ledger_paths:
                    check_path(ledger_paths[ref], f"posting_rules[{rule.trigger_id}] ledger '{ref}'")
        for rule in profile.asset_transfer_rules:
            if rule.trigger_id not in triggers:
                continue
            for ref in (rule.source_container_ref, rule.destination_container_ref):
                if ref in container_paths:
                    check_path(container_paths[ref], f"asset_transfer_rules[{rule.trigger_id}] container '{ref}'")
        return triggered_demand_ids


def _validate_non_payment(cfg: PrototypeConfig) -> None:
    """Spec 40 §Non-payment consequences: a penalty step's
    `fixed_amount.currency` is the world's `money.default_currency` when that
    is set. The step contract itself is validated on the model."""
    if cfg.pipeline is None or cfg.money is None or not cfg.money.default_currency:
        return
    default = cfg.money.default_currency
    for prof in cfg.pipeline.pipeline_profiles:
        contracts = [(f.fee_id, f.non_payment_sequence)
                     for seq in prof.fee_sequences for f in seq.fees]
        contracts += [(d.settlement_demand_id, d.non_payment_sequence)
                      for seq in prof.settlement_demand_sequences
                      for d in seq.settlement_demands]
        for contract_id, sequence in contracts:
            for step in sequence or []:
                if step.fixed_amount is not None and step.fixed_amount.currency != default:
                    raise ConfigValidationError(
                        "E_NON_PAYMENT_PENALTY_INVALID",
                        f"Profile '{prof.pipeline_profile_id}' contract '{contract_id}' penalty "
                        f"'{step.penalty_fee_id}': fixed_amount.currency "
                        f"'{step.fixed_amount.currency}' is not money.default_currency '{default}'",
                        "pipeline.pipeline_profiles[].non_payment_sequence[].fixed_amount.currency",
                    )


def _extract_code(msg: str) -> str:
    """Pull E_XXX code from validator message, or return generic."""
    for token in msg.split():
        if token.startswith("E_"):
            return token.rstrip(":,.")
    return "E_CONFIG_INVALID"
