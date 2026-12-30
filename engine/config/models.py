"""Pydantic config models for prototype_vendor_pop_v1 (v0) plus v2 foundations
(Money / Currency Catalog / FX / Calendar / Region) per spec 40.

v2 sections are all optional at the top level so existing v0 configs continue
to load unchanged.
"""

from __future__ import annotations

import re
from datetime import date as _date_t
from typing import Any, ClassVar, Literal, Optional
from pydantic import BaseModel, ValidationError, field_validator, model_validator


# Rounding modes allowed by simulation.count_rounding_mode / amount_rounding_mode (spec 40).
# v0 default is "half_up"; other Python-native modes accepted for forward-compat.
_ROUNDING_MODES = ("half_up", "half_even", "down", "up", "floor", "ceiling")


class FrictionRange(BaseModel):
    min: float
    max: float

    @model_validator(mode="after")
    def check_range(self) -> FrictionRange:
        if not (0 <= self.min <= 1):
            raise ValueError("E_FRICTION_RANGE_INVALID: min must be in [0, 1]")
        if not (0 <= self.max <= 1):
            raise ValueError("E_FRICTION_RANGE_INVALID: max must be in [0, 1]")
        if self.min > self.max:
            raise ValueError("E_FRICTION_RANGE_INVALID: min must be <= max")
        return self


_ALLOWED_PRODUCT_CLASSES = (
    "GenericProduct",
    "RetailPayment-Card-Prepaid",
    "SinkProduct",
    # ADR-0005 decision 15 / spec 31 §SinkChannelProduct: Pop-facing
    # Rest-of-World acceptance channel (extends SinkProduct).
    "SinkChannelProduct",
    # ADR-0008 decision 25 / spec 31 §CustodianProduct: holds deposit rows for
    # its holders and the cash that backs them.
    "CustodianProduct",
)
CUSTODIAN_PRODUCT_CLASS = "CustodianProduct"

# Spec 31 §Sink semantics: sink balance rules (negative balances allowed,
# payments always succeed) apply to SinkProduct and every class that extends it.
SINK_PRODUCT_CLASSES = ("SinkProduct", "SinkChannelProduct")

# Spec 31 §Root intents: the fixed ids a Pop emits to a channel.
POP_ROOT_INTENT_IDS = ("Spend", "Return")
# Spec 33 §Stage 3 §Issuer-directed roots: the fixed ids a Pop emits to an
# instrument product.
ISSUER_ROOT_INTENT_IDS = ("Onboard", "Load", "Withdraw")
ALL_POP_ROOT_INTENT_IDS = POP_ROOT_INTENT_IDS + ISSUER_ROOT_INTENT_IDS
# Spec 31 §Product classes: instrument classes (Pops onboard to and pay with
# them; a channel lists them in accepted_instrument_classes). Sink classes are
# path parties and never instruments.
INSTRUMENT_PRODUCT_CLASSES = ("GenericProduct", "RetailPayment-Card-Prepaid")
# Spec 33 §Money storage (ADR-0008 decision 26): `{ctx.holder}` in a container
# path makes it context-scoped (one row per depositor). `{ctx.pop}` in a path
# is retired and rejected (`E_BALANCE_CONTAINER_INVALID`). `ctx.pop` stays a
# settlement role, the Pop of the intent or demand (ADR-0005 decision 37). The
# Stage 3 asset-transfer endpoint `ctx.pop.own_funds` is retired; its spelling
# is kept only so the loader can reject it with `E_POP_FUNDS_REF_INVALID`.
CTX_POP_PLACEHOLDER = "ctx.pop"
CTX_HOLDER_PLACEHOLDER = "ctx.holder"
CTX_POP_OWN_FUNDS = "ctx.pop.own_funds"
# Built-in container refs (spec 31 §Money storage): every Pop has one
# cash-in-hand container; `MAL` has one sink container. The world authors
# neither. The Pop vault `pop_own_funds` is retired (ADR-0008 decision 27).
POP_CASH_CONTAINER_REF = "pop_cash"
MAL_SINK_CONTAINER_REF = "mal_sink_container"
# Spec 40 §Money storage: contract tokens of ADR-0008.
#   `load_payer`  debtor_role of `sd_load_pop_to_rail` (decision 41)
#   `Load-Funding` the intent a custodian forwards to the rail (decision 42)
#   `customer_funds_cash_container` the issuer's local customer-funds cash (45)
#   `correspondent_product` the role an issuer binds its correspondent with (32)
#   `fee_funding_rail_load` the rail's fee on a load, which a rail that can
#                  receive `Load-Funding` triggers on it when present (69)
LOAD_PAYER_ROLE = "load_payer"
LOAD_FUNDING_INTENT_ID = "Load-Funding"
FEE_FUNDING_RAIL_LOAD = "fee_funding_rail_load"
CUSTOMER_FUNDS_CASH_CONTAINER_REF = "customer_funds_cash_container"
CORRESPONDENT_ROLE = "correspondent_product"
DEFAULT_POP_CLAIM_REF = "own_funds"
# Spec 40 §Money storage (ADR-0008 decision 96): the ledger the load credit
# of an instrument is posted from. The per-holder ledger it is posted to is
# `CUSTOMER_FUNDS_LEDGER_REF` (`engine/pipeline/postings.py`).
SETTLEMENT_FUNDS_LEDGER_REF = "settlement_funds"
# Spec 31 §Stage 5 §Spending needs: the closed value sets of a need.
NEED_GEOGRAPHIES = ("domestic", "overseas")
NEED_PRESENCES = ("in_person", "e_com")
# Spec 33 §Stage 5: the built-in settlement demand of `MAL` absorption.
SD_MAL_ABSORB = "sd_mal_absorb"
# Spec 40 §Stage 5: the funding settlement demands a Stage 5 world must declare.
SD_LOAD_POP_TO_RAIL = "sd_load_pop_to_rail"
SD_LOAD_RAIL_TO_ISSUER = "sd_load_rail_to_issuer"
SD_WITHDRAW_ISSUER_TO_RAIL = "sd_withdraw_issuer_to_rail"
SD_WITHDRAW_RAIL_TO_POP = "sd_withdraw_rail_to_pop"
FUNDING_RAIL_ROLE = "funding_rail_product"
# Spec 31 §Stage 4 §MarketAtLarge: defaults for the built-in `MAL` (Market At
# Large) terminal sink when `world.mal` is absent.
MAL_DEFAULT_ID = "MAL"
MAL_DEFAULT_LABEL = "Market At Large"

# Spec 33 §Channel messages (ADR-0005 Stage 2): the channel turns a root into
# channel messages with fixed, reserved ids. `single_message` uses the root id
# itself; `dual_message` uses `<root>-Authorization` then `<root>-Clearing`.
CHANNEL_MESSAGE_PATTERNS = ("single_message", "dual_message")
CHANNEL_MESSAGE_IDS = (
    "Spend-Authorization", "Spend-Clearing",
    "Return-Authorization", "Return-Clearing",
)
# Spec 50 §Stage 2 / §Stage 3 `E_PIPELINE_INTENT_ID_RESERVED`: no
# outgoing_intent_id may equal a channel message id or a Pop-emitted root id.
RESERVED_INTENT_IDS = CHANNEL_MESSAGE_IDS + ALL_POP_ROOT_INTENT_IDS


def is_holder_scoped_pattern(path_pattern: str) -> bool:
    """Spec 33 §Money storage: a container whose path contains `{ctx.holder}`
    is context-scoped: it holds one row per depositor."""
    return "{" + CTX_HOLDER_PLACEHOLDER + "}" in path_pattern


def has_retired_pop_placeholder(path_pattern: str) -> bool:
    """`{ctx.pop}` in a container path is retired (ADR-0008 decision 26)."""
    return "{" + CTX_POP_PLACEHOLDER + "}" in path_pattern


def _coerce_money_field(data: dict, key: str, currency_key: str) -> dict:
    """Accept a scalar or a money object `{amount, currency}` for a Pop money
    field (spec 40 §Stage 3: the rule of `daily_transact_amount`). The scalar
    is kept for arithmetic; the authored currency is captured for the
    loader's cross-check against `money.default_currency`."""
    amt = data.get(key)
    if isinstance(amt, dict) and "amount" in amt:
        data = dict(data)
        data[key] = float(amt["amount"])
        if "currency" in amt:
            data[currency_key] = amt["currency"]
    return data

# Spec 40 §Context role references: prefix reserved for intent-context refs.
CONTEXT_REF_PREFIX = "ctx."


def is_sink_class(product_class: str) -> bool:
    return product_class in SINK_PRODUCT_CLASSES


class PipelineRoleSelector(BaseModel):
    """Resolves a symbolic role to a concrete agent_id, product_id, or local sink.

    Allowed combinations (spec 40 §pipeline_role_bindings):
    - `{ agent_id: X }`          — role resolves to an agent.
    - `{ product_id: Y }`        — role resolves to a product (agent derivable
                                    via model lookup).
    - `{ agent_id: X, product_id: Y }` — role resolves to a specific product
                                    owned by a specific agent; enables
                                    emission of both identities on directional
                                    events like fee_accrual / settlement_demand.
    - `{ local: true }`          — local sink; mutually exclusive with the others.
    """
    agent_id: Optional[str] = None
    product_id: Optional[str] = None
    local: Optional[bool] = None

    @model_validator(mode="after")
    def must_have_one_target(self) -> "PipelineRoleSelector":
        has_agent = bool(self.agent_id)
        has_product = bool(self.product_id)
        has_local = bool(self.local)
        if not (has_agent or has_product or has_local):
            raise ValueError(
                "E_PIPELINE_ROLE_SELECTOR_INVALID: selector must set at least one of "
                "{agent_id, product_id, local}"
            )
        # `local` is mutually exclusive with agent_id / product_id.
        if has_local and (has_agent or has_product):
            raise ValueError(
                "E_PIPELINE_ROLE_SELECTOR_INVALID: 'local: true' must not be combined "
                "with agent_id or product_id"
            )
        return self


class PipelineRoleBindings(BaseModel):
    """Per-product-instance binding from symbolic role names to concrete refs."""
    entity_roles: dict[str, PipelineRoleSelector] = {}
    default_product_role: Optional[str] = None
    # Spec 40 §Product-level role resolution (v4): opening balances for owned
    # container refs. Non-sink products must have opening_amount >= 0 (enforced
    # in the loader against product_class). Declared here because the bindings
    # object is product-instance-scoped.
    value_container_balances: list["ValueContainerOpeningBalanceConfig"] = []

    @model_validator(mode="before")
    @classmethod
    def known_keys_only(cls, data):
        """A key the bindings object does not define is rejected, never
        dropped: an opening balance or a role authored under a wrong key
        would otherwise load as absent."""
        if isinstance(data, dict):
            # Spec 50 §Money storage `E_DEPOSIT_OPENING_INVALID` (ADR-0008
            # decisions 70, 78): opening claim rows are authored on the
            # custodian product, beside the bindings, never under them.
            if "deposit_opening_balances" in data:
                raise ValueError(
                    "E_DEPOSIT_OPENING_INVALID: deposit_opening_balances[] is nested under "
                    "pipeline_role_bindings; it is authored on the CustodianProduct, beside "
                    "pipeline_role_bindings"
                )
            unknown = sorted(str(k) for k in data if k not in cls.model_fields)
            if unknown:
                raise ValueError(
                    f"pipeline_role_bindings does not define {unknown}; "
                    f"its keys are {sorted(cls.model_fields)}"
                )
        return data

    @field_validator("entity_roles")
    @classmethod
    def role_names_not_reserved(cls, v: dict) -> dict:
        """Spec 50 §E_PIPELINE_ROLE_NAME_RESERVED: `ctx.` names resolve from
        the intent context (spec 33 §Context-resolved role references) and
        cannot be bound."""
        for name in v:
            if name.startswith(CONTEXT_REF_PREFIX):
                raise ValueError(
                    f"E_PIPELINE_ROLE_NAME_RESERVED: entity_roles key '{name}' begins "
                    f"with '{CONTEXT_REF_PREFIX}'; context references are not bound"
                )
        return v


_MCC_RE = re.compile(r"^\d{4}$")


class ServedNeedConfig(BaseModel):
    """Spec 40 §Stage 5 `served_needs[]`: one need a channel serves."""
    geography: str
    category: str
    presence: str

    @field_validator("geography")
    @classmethod
    def known_geography(cls, v: str) -> str:
        if v not in NEED_GEOGRAPHIES:
            raise ValueError(
                f"E_CHANNEL_NEEDS_INVALID: served_needs[].geography must be one of "
                f"{NEED_GEOGRAPHIES}, got '{v}'"
            )
        return v

    @field_validator("presence")
    @classmethod
    def known_presence(cls, v: str) -> str:
        if v not in NEED_PRESENCES:
            raise ValueError(
                f"E_CHANNEL_NEEDS_INVALID: served_needs[].presence must be one of "
                f"{NEED_PRESENCES}, got '{v}'"
            )
        return v

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.geography, self.category, self.presence)


class CodingEntryConfig(BaseModel):
    """Spec 40 §Stage 5 `coding_table` entry: the merchant category code and
    the 3DS rate a channel writes on a spend of that category (ADR-0005
    decision 34). Carried fields; not yet fee drivers."""
    mcc: str
    threeds_rate: float

    @model_validator(mode="before")
    @classmethod
    def mcc_as_text(cls, data):
        if isinstance(data, dict) and "mcc" in data and not isinstance(data["mcc"], bool):
            data = dict(data)
            data["mcc"] = str(data["mcc"])
        return data

    @field_validator("mcc")
    @classmethod
    def four_digits(cls, v: str) -> str:
        if not _MCC_RE.match(v):
            raise ValueError(
                f"E_CHANNEL_NEEDS_INVALID: coding_table mcc must be four digits, got '{v}'"
            )
        return v

    @field_validator("threeds_rate")
    @classmethod
    def rate_in_unit_interval(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError(
                f"E_CHANNEL_NEEDS_INVALID: coding_table threeds_rate must be in [0, 1], got {v}"
            )
        return v


class ClaimEndpointConfig(BaseModel):
    """Spec 40 §Money storage (ADR-0008 decision 55): a claim end of a payment
    policy or an asset-transfer rule. `custodian_role` is a role the owning
    product binds to a `CustodianProduct`; the claim is the owning product's
    row for `claim_ref` there."""
    custodian_role: str
    claim_ref: str


class ProductClaimConfig(BaseModel):
    """Spec 40 §Money storage `claims[]`: a claim a product holds at a custodian.
    An empty `claim_ref` is `E_CLAIM_REF_INVALID`, reported by the loader
    (`_validate_money_storage`) so that it follows `E_CORRESPONDENT_UNBOUND`
    (spec 50 §Money storage, validation order)."""
    claim_ref: str
    custodian_role: str


class DepositOpeningBalanceConfig(BaseModel):
    """Spec 40 §Money storage `deposit_opening_balances[]` (ADR-0008 decision
    57): the opening amount of one claim row at a custodian. `currency` is
    a field of every row and equals `money.default_currency`; it is not
    typed here: a row that omits it, or carries anything else, is
    `E_CLAIM_OPENING_CURRENCY_INVALID`, which the loader reports
    (`_validate_money_storage`) with the other checks on the rows (spec 50
    §Money storage). A loaded config always carries an ISO 4217 code.
    A negative `opening_amount` is `E_OPENING_BALANCE_NEGATIVE_FOR_NON_SINK`,
    also reported by the loader, after the currency of the row (ADR-0008
    decision 103): a loaded config never carries a negative amount."""
    holder_id: str
    claim_ref: str
    opening_amount: float
    currency: Any = None


class ProductConfig(BaseModel):
    product_id: str
    product_label: str
    product_class: str
    onboarding_friction: Optional[FrictionRange] = None
    transaction_friction: Optional[FrictionRange] = None
    # v3_runtime: per-product pipeline binding (spec 40 §pipeline, ADR-0002).
    pipeline_profile_id: Optional[str] = None
    pipeline_role_bindings: Optional[PipelineRoleBindings] = None
    # ADR-0005 / spec 40 §Channel-directed spend extension: instrument classes
    # a SinkChannelProduct accepts. Required there, forbidden elsewhere.
    accepted_instrument_classes: Optional[list[str]] = None
    # ADR-0005 Stage 2 / spec 40 §Stage 2 — message patterns. Channel product
    # config only: how a Spend / Return becomes network messages, and the
    # capture parameters of a dual-message channel. Never authored in
    # pipeline profiles (decision 17).
    message_pattern: Optional[str] = None
    capture_delay_days: Optional[int] = None
    capture_rate: Optional[float] = None
    # ADR-0005 Stage 3 / spec 40 §Stage 3: the context-scoped container of the
    # product's profile that holds Pop balances. Instrument classes only;
    # cross-checked in the loader (E_BALANCE_CONTAINER_INVALID).
    balance_container_ref: Optional[str] = None
    # ADR-0005 Stage 5 / spec 40 §Stage 5: the needs a channel serves and the
    # table it codes spend with. Channel product config only; required there.
    served_needs: Optional[list[ServedNeedConfig]] = None
    coding_table: Optional[dict[str, CodingEntryConfig]] = None
    # ADR-0008 / spec 40 §Money storage. `claims[]`: the claims this product
    # holds at custodians, named by its own `claim_ref`. `settlement_claim_ref`
    # / `fee_claim_ref` name the claims that receive settlement and fee
    # payments. `deposit_opening_balances[]`: opening claim rows, on a
    # `CustodianProduct` only. `settlement_claim_ref` / `fee_claim_ref` are
    # objects `{custodian_role, claim_ref}` (decision 76) and load as
    # `ClaimEndpointConfig`. They are not typed here: every
    # `E_CLAIM_REF_INVALID` condition on these fields (a claim declared
    # twice, a settlement or fee claim ref that is not such an object or
    # matches no entry of `claims[]`, opening rows authored twice) and
    # `E_DEPOSIT_OPENING_INVALID` (the `deposit_opening_balances` key authored
    # on another class, an empty list included: decision 91, read from
    # `model_fields_set`, so the default below is not an authored key) is
    # checked by the loader, after `E_CORRESPONDENT_UNBOUND` (spec 50 §Money
    # storage, validation order). A loaded config carries `None` or the object.
    claims: list[ProductClaimConfig] = []
    settlement_claim_ref: Any = None
    fee_claim_ref: Any = None
    deposit_opening_balances: list[DepositOpeningBalanceConfig] = []

    @field_validator("settlement_claim_ref", "fee_claim_ref", mode="before")
    @classmethod
    def claim_ref_object(cls, v):
        """An authored `{custodian_role, claim_ref}` becomes the claim end it
        names. Any other value is kept as authored for the loader to report."""
        if isinstance(v, dict):
            try:
                return ClaimEndpointConfig.model_validate(v, strict=True)
            except ValidationError:
                return v
        return v

    @property
    def is_custodian(self) -> bool:
        return self.product_class == CUSTODIAN_PRODUCT_CLASS

    @field_validator("product_class")
    @classmethod
    def known_product_class(cls, v: str) -> str:
        if v not in _ALLOWED_PRODUCT_CLASSES:
            raise ValueError(
                f"E_INVALID_PRODUCT_CLASS: product_class must be one of "
                f"{_ALLOWED_PRODUCT_CLASSES}, got '{v}'"
            )
        return v

    @model_validator(mode="before")
    @classmethod
    def capture_param_types(cls, data):
        """Spec 50 §Stage 2 `E_CHANNEL_CAPTURE_PARAM_INVALID`: `capture_delay_days`
        must be an integer `>= 1`, `capture_rate` a number in `[0, 1]`. Checked
        before coercion so a fractional delay reports the stable code rather
        than a generic type error."""
        if not isinstance(data, dict):
            return data
        pid = data.get("product_id", "?")
        delay = data.get("capture_delay_days")
        if delay is not None:
            if isinstance(delay, bool) or not isinstance(delay, int) or delay < 1:
                raise ValueError(
                    f"E_CHANNEL_CAPTURE_PARAM_INVALID: product '{pid}' capture_delay_days "
                    f"must be an integer >= 1, got {delay!r}"
                )
        rate = data.get("capture_rate")
        if rate is not None:
            if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not (0.0 <= float(rate) <= 1.0):
                raise ValueError(
                    f"E_CHANNEL_CAPTURE_PARAM_INVALID: product '{pid}' capture_rate "
                    f"must be a number in [0, 1], got {rate!r}"
                )
        return data

    @model_validator(mode="after")
    def channel_acceptance_consistent(self) -> "ProductConfig":
        """Spec 50 §E_CHANNEL_ACCEPTANCE_INVALID + extended E_INVALID_PRODUCT_CLASS,
        and spec 50 §Stage 2 §E_CHANNEL_MESSAGE_PATTERN_INVALID /
        §E_CHANNEL_CAPTURE_PARAM_INVALID."""
        if self.product_class == "SinkChannelProduct":
            if not self.accepted_instrument_classes:
                raise ValueError(
                    f"E_CHANNEL_ACCEPTANCE_INVALID: product '{self.product_id}' is a "
                    "SinkChannelProduct and must declare a non-empty "
                    "accepted_instrument_classes"
                )
            for c in self.accepted_instrument_classes:
                if c not in _ALLOWED_PRODUCT_CLASSES:
                    raise ValueError(
                        f"E_INVALID_PRODUCT_CLASS: accepted_instrument_classes value "
                        f"'{c}' on product '{self.product_id}' is not one of "
                        f"{_ALLOWED_PRODUCT_CLASSES}"
                    )
            if self.message_pattern is None:
                raise ValueError(
                    f"E_CHANNEL_MESSAGE_PATTERN_INVALID: product '{self.product_id}' is a "
                    f"SinkChannelProduct and must declare message_pattern "
                    f"(one of {CHANNEL_MESSAGE_PATTERNS}); there is no default pattern"
                )
            if self.message_pattern not in CHANNEL_MESSAGE_PATTERNS:
                raise ValueError(
                    f"E_CHANNEL_MESSAGE_PATTERN_INVALID: product '{self.product_id}' "
                    f"message_pattern must be one of {CHANNEL_MESSAGE_PATTERNS}, "
                    f"got '{self.message_pattern}'"
                )
            # Spec 50 §Stage 5 `E_CHANNEL_NEEDS_INVALID`: a channel declares
            # the needs it serves and a coding table with a `default` entry.
            if self.served_needs is None:
                raise ValueError(
                    f"E_CHANNEL_NEEDS_INVALID: product '{self.product_id}' is a "
                    "SinkChannelProduct and must declare served_needs (a list; empty "
                    "means it serves no need)"
                )
            if not self.coding_table:
                raise ValueError(
                    f"E_CHANNEL_NEEDS_INVALID: product '{self.product_id}' is a "
                    "SinkChannelProduct and must declare a coding_table with a 'default' entry"
                )
            if "default" not in self.coding_table:
                raise ValueError(
                    f"E_CHANNEL_NEEDS_INVALID: product '{self.product_id}' coding_table "
                    "has no 'default' entry"
                )
            if self.message_pattern == "dual_message":
                if self.capture_delay_days is None:
                    raise ValueError(
                        f"E_CHANNEL_CAPTURE_PARAM_INVALID: product '{self.product_id}' is "
                        "dual_message and must declare capture_delay_days (integer >= 1)"
                    )
            else:
                for key in ("capture_delay_days", "capture_rate"):
                    if getattr(self, key) is not None:
                        raise ValueError(
                            f"E_CHANNEL_CAPTURE_PARAM_INVALID: {key} is only allowed on a "
                            f"dual_message channel (product '{self.product_id}' is "
                            f"'{self.message_pattern}')"
                        )
        else:
            if self.accepted_instrument_classes is not None:
                raise ValueError(
                    f"E_CHANNEL_ACCEPTANCE_INVALID: accepted_instrument_classes is only "
                    f"allowed on SinkChannelProduct (product '{self.product_id}' is "
                    f"'{self.product_class}')"
                )
            if self.message_pattern is not None:
                raise ValueError(
                    f"E_CHANNEL_MESSAGE_PATTERN_INVALID: message_pattern is only allowed "
                    f"on SinkChannelProduct (product '{self.product_id}' is "
                    f"'{self.product_class}')"
                )
            for key in ("served_needs", "coding_table"):
                if getattr(self, key) is not None:
                    raise ValueError(
                        f"E_CHANNEL_NEEDS_INVALID: {key} is only allowed on a "
                        f"SinkChannelProduct (product '{self.product_id}' is "
                        f"'{self.product_class}')"
                    )
            for key in ("capture_delay_days", "capture_rate"):
                if getattr(self, key) is not None:
                    raise ValueError(
                        f"E_CHANNEL_CAPTURE_PARAM_INVALID: {key} is only allowed on a "
                        f"dual_message SinkChannelProduct (product '{self.product_id}' "
                        f"is '{self.product_class}')"
                    )
        return self

    @property
    def effective_capture_rate(self) -> float:
        """Spec 40 §Stage 2: `capture_rate` defaults to `1.0` for `dual_message`."""
        return 1.0 if self.capture_rate is None else float(self.capture_rate)

    def serves(self, geography: str, category: str, presence: str) -> bool:
        """Spec 31 §Stage 5 §SinkChannelProduct: whether the channel serves a need."""
        return any(n.key == (geography, category, presence) for n in (self.served_needs or ()))

    def coding_for(self, category: str) -> Optional[CodingEntryConfig]:
        """The coding entry of a category, or the `default` entry (spec 31 §Stage 5)."""
        if not self.coding_table:
            return None
        return self.coding_table.get(category) or self.coding_table.get("default")

    def bound_product_id(self, role: str) -> Optional[str]:
        """The product id a bound role of this product resolves to, if any."""
        if self.pipeline_role_bindings is None:
            return None
        sel = self.pipeline_role_bindings.entity_roles.get(role)
        return sel.product_id if sel is not None else None

    @property
    def is_instrument(self) -> bool:
        return self.product_class in INSTRUMENT_PRODUCT_CLASSES

    @property
    def is_sink(self) -> bool:
        return is_sink_class(self.product_class)


class VendorAgentConfig(BaseModel):
    vendor_id: str
    vendor_label: str
    operational: bool
    products: list[ProductConfig]
    # v2 foundations: optional region binding for calendar resolution (spec 40 §world).
    region_id: Optional[str] = None

    @field_validator("products")
    @classmethod
    def at_least_one_product(cls, v: list) -> list:
        if len(v) < 1:
            raise ValueError("E_WORLD_MISSING_VENDOR: vendor must have at least one product")
        return v


class ProductLinkConfig(BaseModel):
    """An instrument the Pop holds (spec 40 §world.pops[].product_links[] +
    §Stage 3 additions: funding behavior per instrument link)."""
    vendor_id: str
    product_id: str
    known: bool
    # onboarded_count is a whole-person count per spec 40 (integer).
    onboarded_count: int
    # Spec 40 §Stage 3 (ADR-0005 decisions 26 and 47): target balance per
    # onboarded unit, how many times per 30 ticks the active mass loads and
    # withdraws (the daily share is `min(1, times / 30)`), and the Pop's
    # opening balance at the instrument. `daily_load` / `daily_withdraw` are
    # retired (handoff 89) and rejected.
    load_target_amount: float = 0.0
    loads_per_month: float = 0.0
    withdraws_per_month: float = 0.0
    opening_balance: float = 0.0
    # Spec 40 §Stage 5 (ADR-0005 decision 35): share of active mass that
    # becomes dormant each tick.
    daily_attrition: float = 0.0
    load_target_amount_currency: Optional[str] = None
    opening_balance_currency: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def coerce_money_fields(cls, data):
        if isinstance(data, dict):
            for retired in ("daily_load", "daily_withdraw"):
                if retired in data:
                    raise ValueError(
                        f"E_RATE_OUT_OF_RANGE: product_links[].{retired} is retired (ADR-0005 "
                        f"decision 47); author loads_per_month / withdraws_per_month instead"
                    )
            data = _coerce_money_field(data, "load_target_amount", "load_target_amount_currency")
            data = _coerce_money_field(data, "opening_balance", "opening_balance_currency")
        return data

    @property
    def loading_share(self) -> float:
        """Spec 31 §Stage 3 Load pass: the share of the active mass that loads
        on a tick, `min(1, loads_per_month / 30)`."""
        return min(1.0, float(self.loads_per_month) / 30.0)

    @property
    def withdrawing_share(self) -> float:
        return min(1.0, float(self.withdraws_per_month) / 30.0)

    @field_validator("onboarded_count")
    @classmethod
    def non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("E_ONBOARDED_COUNT_INVALID: onboarded_count must be >= 0")
        return v

    @field_validator("load_target_amount", "opening_balance")
    @classmethod
    def link_amounts_non_negative(cls, v: float, info) -> float:
        if v < 0:
            raise ValueError(
                f"E_POP_LINK_AMOUNT_INVALID: product_links[].{info.field_name} must be >= 0, got {v}"
            )
        return v

    @field_validator("loads_per_month", "withdraws_per_month")
    @classmethod
    def cadence_non_negative(cls, v: float, info) -> float:
        """Spec 50 `E_FUNDING_CADENCE_INVALID`: a monthly cadence is never negative."""
        if v < 0:
            raise ValueError(
                f"E_FUNDING_CADENCE_INVALID: product_links[].{info.field_name} must be >= 0, got {v}"
            )
        return v

    @field_validator("daily_attrition")
    @classmethod
    def attrition_in_unit_interval(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError(
                f"E_ATTRITION_OUT_OF_RANGE: product_links[].daily_attrition must be in [0, 1], got {v}"
            )
        return v


class OwnFundsConfig(BaseModel):
    """Spec 40 §Stage 3 `world.pops[].own_funds`: the Pop's own money per unit
    of `pop_count` at world start, and the exogenous income per unit per tick
    (spec 32 §Consumer funds: two stocks, not one)."""
    opening_amount: float
    daily_income: float
    opening_amount_currency: Optional[str] = None
    daily_income_currency: Optional[str] = None
    # ADR-0008 / spec 40 §Money storage: the custodian that holds the Pop's
    # claim (omitted: cash only), the share of opening amount and of income
    # that lands as cash, and the Pop's reference for its claim. `claim_ref`
    # is not typed here: a value that is not a non-empty string (null
    # included) is `E_CLAIM_REF_INVALID`, which the loader reports after
    # `E_CORRESPONDENT_UNBOUND` (spec 50 §Money storage, validation order).
    # A loaded config always carries a non-empty string.
    custodian_product: Optional["CustodianRefConfig"] = None
    cash_share: Optional[float] = None
    claim_ref: Any = DEFAULT_POP_CLAIM_REF

    @model_validator(mode="before")
    @classmethod
    def coerce_money_fields(cls, data):
        if isinstance(data, dict):
            share = data.get("cash_share")
            if share is not None and (isinstance(share, bool) or not isinstance(share, (int, float))
                                      or not (0.0 <= float(share) <= 1.0)):
                raise ValueError(
                    f"E_CASH_SHARE_INVALID: own_funds.cash_share must be a number in [0, 1], "
                    f"got {share!r}"
                )
            if data.get("custodian_product") is not None and share is None:
                raise ValueError(
                    "E_CASH_SHARE_INVALID: own_funds.cash_share is required when "
                    "own_funds.custodian_product is set"
                )
            if data.get("custodian_product") is None and share is not None and float(share) != 1.0:
                raise ValueError(
                    f"E_CASH_SHARE_INVALID: own_funds.cash_share must be 1 when no custodian is "
                    f"bound, got {share!r}"
                )
            for key in ("opening_amount", "daily_income"):
                if key not in data:
                    raise ValueError(
                        f"E_POP_OWN_FUNDS_INVALID: own_funds.{key} is required"
                    )
            data = _coerce_money_field(data, "opening_amount", "opening_amount_currency")
            data = _coerce_money_field(data, "daily_income", "daily_income_currency")
        return data

    @field_validator("opening_amount", "daily_income")
    @classmethod
    def non_negative(cls, v: float, info) -> float:
        if v < 0:
            raise ValueError(
                f"E_POP_OWN_FUNDS_INVALID: own_funds.{info.field_name} must be >= 0, got {v}"
            )
        return v


    @property
    def effective_cash_share(self) -> float:
        """`1` for an unbanked Pop (spec 40 §Money storage)."""
        if self.custodian_product is None or self.cash_share is None:
            return 1.0
        return float(self.cash_share)


class CustodianRefConfig(BaseModel):
    """Spec 40 §Money storage `own_funds.custodian_product`."""
    vendor_id: str
    product_id: str


OwnFundsConfig.model_rebuild()


class ChannelLinkConfig(BaseModel):
    """Spec 40 §world.pops[] additions (ADR-0005 decision 10): a channel the
    Pop spends at, with the share of its spend demand that occurs there."""
    vendor_id: str
    product_id: str
    known: bool
    spend_share: float

    @field_validator("spend_share")
    @classmethod
    def share_in_unit_interval(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError(
                f"E_CHANNEL_SHARE_INVALID: spend_share must be in [0, 1], got {v}"
            )
        return v


class SpendingNeedConfig(BaseModel):
    """Spec 40 §Stage 5 `world.pops[].spending_needs[]` (ADR-0005 decision
    32): one thing people pay for. Needs decide what is bought; loaded funds
    decide which instrument pays. `avg_ticket` is a money-typed field."""
    geography: str
    category: str
    presence: str
    share: float
    avg_ticket: float
    avg_ticket_currency: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def coerce_money_fields(cls, data):
        if isinstance(data, dict):
            for key in ("geography", "category", "presence", "share", "avg_ticket"):
                if key not in data:
                    raise ValueError(f"E_SPENDING_NEEDS_INVALID: spending_needs[].{key} is required")
            data = _coerce_money_field(data, "avg_ticket", "avg_ticket_currency")
        return data

    @field_validator("geography")
    @classmethod
    def known_geography(cls, v: str) -> str:
        if v not in NEED_GEOGRAPHIES:
            raise ValueError(
                f"E_SPENDING_NEEDS_INVALID: geography must be one of {NEED_GEOGRAPHIES}, got '{v}'"
            )
        return v

    @field_validator("presence")
    @classmethod
    def known_presence(cls, v: str) -> str:
        if v not in NEED_PRESENCES:
            raise ValueError(
                f"E_SPENDING_NEEDS_INVALID: presence must be one of {NEED_PRESENCES}, got '{v}'"
            )
        return v

    @field_validator("category")
    @classmethod
    def category_not_empty(cls, v: str) -> str:
        if not v or not str(v).strip():
            raise ValueError("E_SPENDING_NEEDS_INVALID: category must not be empty")
        return v

    @field_validator("share")
    @classmethod
    def share_in_unit_interval(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError(f"E_SPENDING_NEEDS_INVALID: share must be in [0, 1], got {v}")
        return v

    @field_validator("avg_ticket")
    @classmethod
    def ticket_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError(f"E_SPENDING_NEEDS_INVALID: avg_ticket must be > 0, got {v}")
        return v

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.geography, self.category, self.presence)


class PopConfig(BaseModel):
    pop_id: str
    pop_label: str
    # pop_count is a whole-person count per spec 40 (integer).
    pop_count: int
    daily_onboard: float
    daily_active: float
    # Spec 40 §Stage 5: the Pop's spend amount per active person per tick.
    # `daily_transact_count` is retired; a need's count is its amount divided
    # by `avg_ticket`.
    daily_transact_amount: float
    # Spec 40 §Stage 5: required. Shares sum to 1.
    spending_needs: list[SpendingNeedConfig]
    # Spec 31 §Pop config + spec 40 §pops + ADR-0003: Pop behavior knob for
    # `Return` generation as a share of accepted `Spend` volume. 0 disables
    # returns. Validated 0..1.
    refund_to_purchase_ratio: float = 0.0
    # Spec 40 §Stage 3: required. A Pop without own_funds is a config error,
    # not a Pop with unlimited money (handoff 79 §Must be retired).
    own_funds: OwnFundsConfig
    # Instruments held (spec 40: `product_links[]` keeps its shape).
    product_links: list[ProductLinkConfig]
    # Channels used (ADR-0005 decision 10). A Pop without known channel links
    # never spends (W_POP_NO_CHANNEL_LINKS).
    channel_links: list[ChannelLinkConfig] = []
    # v2 foundations: optional region binding (spec 40 §world); fallback to scenario default.
    region_id: Optional[str] = None
    # If authoring used a money-object form for daily_transact_amount in v2 YAML,
    # carry the currency through for cross-validation against money.default_currency.
    daily_transact_amount_currency: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def coerce_daily_transact_amount(cls, data):
        """Accept either scalar `daily_transact_amount: 22.5` or money-object
        form `daily_transact_amount: {amount: 22.5, currency: USD}` per spec 40
        v2 §critical contract decision #1 (authoring symmetry with output).

        Internal type stays float for agent rate arithmetic; the currency tag
        is captured separately and cross-validated by the loader against
        money.default_currency."""
        if isinstance(data, dict):
            if "own_funds" not in data or data.get("own_funds") is None:
                raise ValueError(
                    f"E_POP_OWN_FUNDS_INVALID: Pop '{data.get('pop_id', '?')}' must declare "
                    "own_funds (opening_amount, daily_income)"
                )
            if not data.get("spending_needs"):
                raise ValueError(
                    f"E_SPENDING_NEEDS_INVALID: Pop '{data.get('pop_id', '?')}' must declare "
                    "a non-empty spending_needs list"
                )
            data = _coerce_money_field(data, "daily_transact_amount", "daily_transact_amount_currency")
        return data

    def money_field_currencies(self) -> list[tuple[str, Optional[str]]]:
        """Every money-typed Pop field with the currency it was authored in
        (None for a scalar), for the loader's cross-check (spec 50 §Stage 3)."""
        out: list[tuple[str, Optional[str]]] = [
            ("daily_transact_amount", self.daily_transact_amount_currency),
            ("own_funds.opening_amount", self.own_funds.opening_amount_currency),
            ("own_funds.daily_income", self.own_funds.daily_income_currency),
        ]
        for link in self.product_links:
            prefix = f"product_links[{link.vendor_id}/{link.product_id}]"
            out.append((f"{prefix}.load_target_amount", link.load_target_amount_currency))
            out.append((f"{prefix}.opening_balance", link.opening_balance_currency))
        for i, need in enumerate(self.spending_needs):
            out.append((f"spending_needs[{i}].avg_ticket", need.avg_ticket_currency))
        return out

    @field_validator("pop_count")
    @classmethod
    def positive_pop_count(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("E_POP_COUNT_INVALID: pop_count must be > 0")
        return v

    @field_validator("daily_onboard", "daily_active")
    @classmethod
    def rate_0_to_1(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError("E_RATE_OUT_OF_RANGE: rate must be in [0, 1]")
        return v

    @field_validator("daily_transact_amount")
    @classmethod
    def non_negative_txn(cls, v: float) -> float:
        if v < 0:
            raise ValueError("E_TXN_PARAM_INVALID: transact params must be >= 0")
        return v

    @field_validator("spending_needs")
    @classmethod
    def need_shares_sum_to_one(cls, v: list) -> list:
        """Spec 50 §Stage 5 `E_SPENDING_NEEDS_INVALID`: shares sum to 1."""
        total = sum(float(n.share) for n in v)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                f"E_SPENDING_NEEDS_INVALID: spending_needs shares sum to {total:.6f}, must be 1"
            )
        return v

    @field_validator("refund_to_purchase_ratio")
    @classmethod
    def refund_ratio_unit_interval(cls, v: float) -> float:
        """Spec 50 §Hard errors + ADR-0003 §3: refund_to_purchase_ratio is a
        share-of-purchase Pop behavior knob and must be in [0, 1]."""
        if not (0 <= v <= 1):
            raise ValueError(
                f"E_REFUND_RATIO_OUT_OF_RANGE: refund_to_purchase_ratio must be in [0, 1], got {v}"
            )
        return v

    @model_validator(mode="after")
    def channel_links_consistent(self) -> "PopConfig":
        """Spec 50 §E_CHANNEL_LINK_DUPLICATE / §E_CHANNEL_SHARE_INVALID (sum)."""
        seen: set[tuple[str, str]] = set()
        total = 0.0
        for link in self.channel_links:
            key = (link.vendor_id, link.product_id)
            if key in seen:
                raise ValueError(
                    f"E_CHANNEL_LINK_DUPLICATE: Pop '{self.pop_id}' lists channel "
                    f"({link.vendor_id}, {link.product_id}) more than once"
                )
            seen.add(key)
            total += float(link.spend_share)
        if total > 1.0 + 1e-9:
            raise ValueError(
                f"E_CHANNEL_SHARE_INVALID: Pop '{self.pop_id}' channel_links spend_share "
                f"sum {total:.6f} exceeds 1"
            )
        return self


class MalConfig(BaseModel):
    """Spec 40 §Stage 4 §`world.mal` (ADR-0005 decisions 6 and 29): naming of
    the built-in `MAL` (Market At Large) terminal sink. `MAL` exists in every
    world; this section only renames it. It has no products, no profile and
    no control defaults."""
    mal_id: str = MAL_DEFAULT_ID
    mal_label: str = MAL_DEFAULT_LABEL

    @field_validator("mal_id")
    @classmethod
    def mal_id_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("E_MAL_ID_INVALID: world.mal.mal_id must not be empty")
        return v


class WorldConfig(BaseModel):
    vendor_agents: list[VendorAgentConfig]
    pops: list[PopConfig]
    # Spec 40 §Stage 4: optional naming of `MAL`; defaults when absent.
    mal: MalConfig = MalConfig()

    @model_validator(mode="after")
    def mal_id_distinct_from_vendors(self) -> "WorldConfig":
        """Spec 50 §Stage 4 §E_MAL_ID_INVALID: `mal_id` must differ from every
        `vendor_id`, so that no link or command can address `MAL` as a vendor."""
        if any(v.vendor_id == self.mal.mal_id for v in self.vendor_agents):
            raise ValueError(
                f"E_MAL_ID_INVALID: world.mal.mal_id '{self.mal.mal_id}' equals a vendor_id"
            )
        return self


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ScenarioConfig(BaseModel):
    id: str
    seed: int
    market_id: str
    # v2 foundations: optional start_date — "today" or YYYY-MM-DD (spec 40 §scenario).
    start_date: Optional[str] = None

    @field_validator("id")
    @classmethod
    def must_be_prototype(cls, v: str) -> str:
        if v != "prototype_vendor_pop_v1":
            raise ValueError(
                f"E_SCENARIO_ID_UNSUPPORTED: expected 'prototype_vendor_pop_v1', got '{v}'"
            )
        return v

    @field_validator("start_date")
    @classmethod
    def valid_start_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if v == "today":
            return v
        if not _ISO_DATE.match(v):
            raise ValueError(
                f"E_START_DATE_INVALID: start_date must be 'today' or YYYY-MM-DD, got '{v}'"
            )
        try:
            _date_t.fromisoformat(v)
        except ValueError as exc:
            raise ValueError(f"E_START_DATE_INVALID: {exc}")
        return v


class SimulationConfig(BaseModel):
    tick_wall_clock_base_ms: int
    debug_history_max_ticks: int
    debug_history_default_ticks: int
    intake_window_ms: int
    agent_method_order: list[str]
    agent_iteration_policy: str
    # Numeric typing policy (spec 40, 51 §Numeric typing contract, 52).
    # v0 defaults preserve the existing behavior for configs written pre-spec.
    count_rounding_mode: str = "half_up"
    amount_scale_dp: int = 2
    amount_rounding_mode: str = "half_up"

    @field_validator("agent_method_order")
    @classmethod
    def must_be_onboard_transact(cls, v: list) -> list:
        if v != ["Onboard", "Transact"]:
            raise ValueError(
                f"E_METHOD_ORDER_INVALID: must be ['Onboard', 'Transact'], got {v}"
            )
        return v

    @field_validator("count_rounding_mode", "amount_rounding_mode")
    @classmethod
    def known_rounding_mode(cls, v: str) -> str:
        if v not in _ROUNDING_MODES:
            raise ValueError(
                f"E_ROUNDING_MODE_INVALID: rounding mode must be one of {_ROUNDING_MODES}, got '{v}'"
            )
        return v

    @field_validator("amount_scale_dp")
    @classmethod
    def amount_scale_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"E_AMOUNT_SCALE_INVALID: amount_scale_dp must be >= 0, got {v}")
        return v

    @field_validator("tick_wall_clock_base_ms")
    @classmethod
    def tick_wall_clock_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError(
                f"E_TICK_WALL_CLOCK_INVALID: tick_wall_clock_base_ms must be >= 0, got {v}"
            )
        return v

    @field_validator("intake_window_ms")
    @classmethod
    def intake_window_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError(
                f"E_INTAKE_WINDOW_INVALID: intake_window_ms must be >= 1, got {v}"
            )
        return v

    @field_validator("debug_history_max_ticks", "debug_history_default_ticks")
    @classmethod
    def debug_window_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError(
                f"E_DEBUG_WINDOW_INVALID: debug_history_* must be >= 1, got {v}"
            )
        return v

    @model_validator(mode="after")
    def intake_within_tick_total(self) -> SimulationConfig:
        """tick_wall_clock_base_ms is the TOTAL tick wall-clock duration; intake
        is the portion at the start of the tick reserved for command intake.
        Intake therefore cannot exceed the total. tick_wall_clock_base_ms=0 is a
        legacy 'no pacing' mode that disables this constraint (intake still runs
        on its own timer; ticks proceed back-to-back with no inter-tick wait)."""
        if (self.tick_wall_clock_base_ms > 0
                and self.intake_window_ms > self.tick_wall_clock_base_ms):
            raise ValueError(
                f"E_INTAKE_EXCEEDS_TICK: intake_window_ms ({self.intake_window_ms}) "
                f"must be <= tick_wall_clock_base_ms ({self.tick_wall_clock_base_ms})"
            )
        return self


class ControlDefaultsConfig(BaseModel):
    accepting_onboard: bool
    accepting_transact: bool


# =============================================================================
# v2 foundations: Money / Currency Catalog / FX / Calendar / Region (spec 40)
# =============================================================================


_WEEKEND_PROFILES = ("sat_sun", "fri_sat")
_FX_SOURCE_POLICIES = ("local_only", "frankfurter_only", "local_override_then_frankfurter")
_HOLIDAY_SOURCE_POLICIES = ("local_only", "nager_only", "local_override_then_nager")
_CURRENCY_CATALOG_FORMATS = ("yaml", "json")
_FX_LOCAL_FORMATS = ("yaml", "json", "csv")
_ISO_3166_ALPHA2 = re.compile(r"^[A-Z]{2}$")
_ISO_4217_ALPHA3 = re.compile(r"^[A-Z]{3}$")


def is_currency_code(value: Any) -> bool:
    """Whether `value` is an ISO 4217 alpha-3 code as this config spells one."""
    return isinstance(value, str) and bool(_ISO_4217_ALPHA3.match(value))


class MoneyConfig(BaseModel):
    """Money typing/rounding defaults (spec 40 §money)."""
    amount_rounding_mode: str = "half_up"
    default_currency: str
    enforce_money_object: bool = True

    @field_validator("amount_rounding_mode")
    @classmethod
    def known_mode(cls, v: str) -> str:
        if v not in _ROUNDING_MODES:
            raise ValueError(
                f"E_ROUNDING_MODE_INVALID: amount_rounding_mode must be one of {_ROUNDING_MODES}, got '{v}'"
            )
        return v

    @field_validator("default_currency")
    @classmethod
    def iso_alpha3(cls, v: str) -> str:
        if not _ISO_4217_ALPHA3.match(v):
            raise ValueError(
                f"E_DEFAULT_CURRENCY_INVALID: default_currency must be ISO 4217 alpha-3, got '{v}'"
            )
        return v


class CurrencyCatalogLocalFile(BaseModel):
    path: str
    format: str = "yaml"

    @field_validator("format")
    @classmethod
    def known_format(cls, v: str) -> str:
        if v not in _CURRENCY_CATALOG_FORMATS:
            raise ValueError(
                f"E_CURRENCY_CATALOG_FORMAT_INVALID: must be one of {_CURRENCY_CATALOG_FORMATS}, got '{v}'"
            )
        return v


class CurrencyCatalogConfig(BaseModel):
    """Currency catalog source (spec 40 §currency_catalog). v2 supports local_file only."""
    source_type: Literal["local_file"]
    local_file: CurrencyCatalogLocalFile
    allow_local_overrides: bool = False


class FXLocalFileSource(BaseModel):
    enabled: bool = True
    path: str
    format: str = "yaml"

    @field_validator("format")
    @classmethod
    def known_format(cls, v: str) -> str:
        if v not in _FX_LOCAL_FORMATS:
            raise ValueError(
                f"E_FX_LOCAL_FORMAT_INVALID: must be one of {_FX_LOCAL_FORMATS}, got '{v}'"
            )
        return v


class FXSources(BaseModel):
    """The `fx.sources` sub-object — currently only local_file is first-class."""
    local_file: Optional[FXLocalFileSource] = None


class FrankfurterSourceConfig(BaseModel):
    """A configured Frankfurter endpoint (spec 40 §fx). Multiple instances allowed."""
    source_id: str
    enabled: bool = True
    base_url: str = "https://api.frankfurter.dev/v2"
    base_country: str
    country_provider_map: Optional[dict[str, str]] = None
    default_provider: Optional[str] = None

    @field_validator("base_country")
    @classmethod
    def iso_alpha2(cls, v: str) -> str:
        if not _ISO_3166_ALPHA2.match(v):
            raise ValueError(
                f"E_COUNTRY_CODE_INVALID: base_country must be ISO 3166-1 alpha-2, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def must_be_resolvable(self) -> FrankfurterSourceConfig:
        """Spec 40 §fx: missing country_provider_map only allowed if explicit
        default_provider exists. No implicit silent fallback."""
        has_map = bool(self.country_provider_map)
        has_default = bool(self.default_provider)
        if not has_map and not has_default:
            raise ValueError(
                "E_FRANKFURTER_PROVIDER_UNRESOLVED: source must define either "
                "country_provider_map or default_provider"
            )
        return self


class FXConfig(BaseModel):
    """FX selection and source list (spec 40 §fx)."""
    source_policy: str
    sources: Optional[FXSources] = None
    frankfurter_sources: list[FrankfurterSourceConfig] = []
    source_refs: Optional[list[str]] = None

    @field_validator("source_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _FX_SOURCE_POLICIES:
            raise ValueError(
                f"E_FX_POLICY_INVALID: source_policy must be one of {_FX_SOURCE_POLICIES}, got '{v}'"
            )
        return v


class LocalHolidaySource(BaseModel):
    enabled: bool = True
    path: str


class NagerDateSource(BaseModel):
    enabled: bool = True
    base_url: str = "https://date.nager.at/api/v3"
    country_code: Optional[str] = None
    types: Optional[list[str]] = None

    @field_validator("country_code")
    @classmethod
    def iso_alpha2(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not _ISO_3166_ALPHA2.match(v):
            raise ValueError(
                f"E_COUNTRY_CODE_INVALID: country_code must be ISO 3166-1 alpha-2, got '{v}'"
            )
        return v


class HolidaySources(BaseModel):
    local_file: Optional[LocalHolidaySource] = None
    nager_date: Optional[NagerDateSource] = None


class CalendarConfig(BaseModel):
    calendar_id: str
    weekend_profile: str = "sat_sun"
    non_working_overrides: list[str] = []
    holiday_source_policy: str = "local_only"
    holiday_sources: Optional[HolidaySources] = None

    @field_validator("weekend_profile")
    @classmethod
    def known_weekend(cls, v: str) -> str:
        if v not in _WEEKEND_PROFILES:
            raise ValueError(
                f"E_WEEKEND_PROFILE_INVALID: must be one of {_WEEKEND_PROFILES}, got '{v}'"
            )
        return v

    @field_validator("holiday_source_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _HOLIDAY_SOURCE_POLICIES:
            raise ValueError(
                f"E_HOLIDAY_POLICY_INVALID: must be one of {_HOLIDAY_SOURCE_POLICIES}, got '{v}'"
            )
        return v

    @field_validator("non_working_overrides")
    @classmethod
    def valid_dates(cls, v: list[str]) -> list[str]:
        for d in v:
            try:
                _date_t.fromisoformat(d)
            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"E_NON_WORKING_DATE_INVALID: '{d}' is not a valid YYYY-MM-DD date: {exc}"
                )
        return v


class RegionConfig(BaseModel):
    region_id: str
    calendar_id: str
    label: Optional[str] = None


# =============================================================================
# v2/v3 pipeline contracts (spec 40 §pipeline, ADR-0002)
# Runtime-binding when pipeline_schema_version == "v3_runtime".
# =============================================================================


_VALUE_DATE_POLICIES = (
    "same_day",
    "next_day_plus_x",
    "next_working_day_plus_x",
    "next_month_day_plus_x",
)
_PIPELINE_SCHEMA_VERSIONS = ("v2_foundations", "v3_runtime")
_CURRENCY_MODES = ("inherit", "fixed_currency", "fx_convert")
# Spec 33 §Fan-out completion semantics + spec 40 §Routing completion mode.
# Default is `synchronous` when omitted.
_ROUTING_COMPLETION_MODES = ("synchronous", "asynchronous")


def _check_offset_for_policy(policy: str, offset: Optional[int], field_label: str) -> None:
    """Spec 40 §Value-date offset rules: when policy contains plus_x, offset is required."""
    requires = "plus_x" in policy
    if requires and offset is None:
        raise ValueError(
            f"E_VALUE_DATE_OFFSET_REQUIRED: {field_label} requires an offset when "
            f"policy is '{policy}'"
        )


class FeeAmountInput(BaseModel):
    """Money-object input form for fee count_cost (spec 40)."""
    amount: float
    currency: str

    @field_validator("currency")
    @classmethod
    def iso_alpha3(cls, v: str) -> str:
        if not _ISO_4217_ALPHA3.match(v):
            raise ValueError(
                f"E_FEE_CURRENCY_INVALID: fee currency must be ISO 4217 alpha-3, got '{v}'"
            )
        return v


# =============================================================================
# Non-payment consequences (ADR-0007, spec 40 fee / settlement-demand
# `non_payment_sequence`, spec 50 §Non-payment consequences validation set).
# =============================================================================


NON_PAYMENT_EVENT_TYPES = ("warning", "penalty", "disable_tx")
NON_PAYMENT_RECURRENCE_ANCHORS = ("previous_fire", "payment_due_date")
_NON_PAYMENT_PENALTY_FIELDS = (
    "penalty_fee_id", "amount_percentage", "fixed_amount", "continue_while_unpaid",
    "recurrence_date_policy", "recurrence_date_offset_days", "recurrence_anchor",
)
_NON_PAYMENT_RECURRENCE_FIELDS = (
    "recurrence_date_policy", "recurrence_date_offset_days", "recurrence_anchor",
)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_offset(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class NonPaymentStepConfig(BaseModel):
    """One step of a creditor-authored non-payment sequence (ADR-0007).

    The step date is `date_policy` / `date_offset_days` counted from the
    `payment_due_date` of the oldest unpaid invoice of the contract; with
    `overdue_amount` the unpaid aggregate must also be above that amount.
    A penalty step issues a fee invoice `penalty_fee_id` for
    `amount_percentage` of the unpaid aggregate, `fixed_amount`, or both.
    """
    event_type: str
    date_policy: str
    date_offset_days: Optional[int] = None
    text: str
    overdue_amount: Optional[float] = None
    penalty_fee_id: Optional[str] = None
    amount_percentage: Optional[float] = None
    fixed_amount: Optional[FeeAmountInput] = None
    # None when not authored, so a normalized warning / disable_tx step does
    # not gain a penalty field it never had.
    continue_while_unpaid: Optional[bool] = None
    recurrence_date_policy: Optional[str] = None
    recurrence_date_offset_days: Optional[int] = None
    recurrence_anchor: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def step_contract(cls, data):
        """Spec 50 §Non-payment consequences validation set. Checked on the
        authored mapping so every failure carries its stable code."""
        if not isinstance(data, dict):
            raise ValueError(
                "E_NON_PAYMENT_STEP_INVALID: a non_payment_sequence step must be a mapping")
        event_type = data.get("event_type")
        if event_type not in NON_PAYMENT_EVENT_TYPES:
            raise ValueError(
                f"E_NON_PAYMENT_EVENT_TYPE_INVALID: event_type must be one of "
                f"{NON_PAYMENT_EVENT_TYPES}, got {event_type!r}")
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(
                f"E_NON_PAYMENT_STEP_INVALID: a {event_type} step needs a non-empty text")
        policy = data.get("date_policy")
        if policy not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_NON_PAYMENT_STEP_INVALID: date_policy must be one of "
                f"{_VALUE_DATE_POLICIES}, got {policy!r}")
        offset = data.get("date_offset_days")
        if offset is not None and not _is_offset(offset):
            raise ValueError(
                f"E_NON_PAYMENT_STEP_INVALID: date_offset_days must be an integer >= 0, "
                f"got {offset!r}")
        if "plus_x" in policy and offset is None:
            raise ValueError(
                f"E_NON_PAYMENT_STEP_INVALID: date_policy '{policy}' requires date_offset_days")
        if "overdue_amount" in data and data["overdue_amount"] is not None:
            overdue = data["overdue_amount"]
            if isinstance(overdue, dict):
                overdue = overdue.get("amount")
            if not _is_number(overdue) or overdue <= 0:
                raise ValueError(
                    f"E_NON_PAYMENT_STEP_INVALID: overdue_amount must be above zero, "
                    f"got {data['overdue_amount']!r}")
        authored = [k for k in _NON_PAYMENT_PENALTY_FIELDS if data.get(k) is not None]
        if event_type != "penalty":
            if authored:
                raise ValueError(
                    f"E_NON_PAYMENT_PENALTY_INVALID: a {event_type} step carries penalty "
                    f"field(s) {authored}")
            return data
        penalty_fee_id = data.get("penalty_fee_id")
        if not isinstance(penalty_fee_id, str) or not penalty_fee_id.strip():
            raise ValueError(
                "E_NON_PAYMENT_PENALTY_ID_INVALID: a penalty step needs penalty_fee_id")
        percentage = data.get("amount_percentage")
        fixed = data.get("fixed_amount")
        if percentage is None and fixed is None:
            raise ValueError(
                "E_NON_PAYMENT_PENALTY_INVALID: a penalty step needs amount_percentage, "
                "fixed_amount, or both")
        if percentage is not None and (not _is_number(percentage) or percentage <= 0):
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: amount_percentage must be above zero, "
                f"got {percentage!r}")
        if fixed is not None:
            amount = fixed.get("amount") if isinstance(fixed, dict) else None
            currency = fixed.get("currency") if isinstance(fixed, dict) else None
            if not _is_number(amount) or amount < 0:
                raise ValueError(
                    f"E_NON_PAYMENT_PENALTY_INVALID: fixed_amount.amount must be a number "
                    f">= 0, got {fixed!r}")
            if not isinstance(currency, str) or not _ISO_4217_ALPHA3.match(currency):
                raise ValueError(
                    f"E_NON_PAYMENT_PENALTY_INVALID: fixed_amount.currency must be ISO 4217 "
                    f"alpha-3, got {currency!r}")
        continuing = data.get("continue_while_unpaid")
        if continuing is not None and not isinstance(continuing, bool):
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: continue_while_unpaid must be a boolean, "
                f"got {continuing!r}")
        recurrence = [k for k in _NON_PAYMENT_RECURRENCE_FIELDS if data.get(k) is not None]
        if not continuing:
            if recurrence:
                raise ValueError(
                    f"E_NON_PAYMENT_PENALTY_INVALID: recurrence field(s) {recurrence} are "
                    "present while continue_while_unpaid is false")
            return data
        r_policy = data.get("recurrence_date_policy")
        if r_policy not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: recurrence_date_policy must be one of "
                f"{_VALUE_DATE_POLICIES}, got {r_policy!r}")
        r_offset = data.get("recurrence_date_offset_days")
        if r_offset is not None and not _is_offset(r_offset):
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: recurrence_date_offset_days must be an "
                f"integer >= 0, got {r_offset!r}")
        if "plus_x" in r_policy and r_offset is None:
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: recurrence_date_policy '{r_policy}' "
                "requires recurrence_date_offset_days")
        if data.get("recurrence_anchor") not in NON_PAYMENT_RECURRENCE_ANCHORS:
            raise ValueError(
                f"E_NON_PAYMENT_PENALTY_INVALID: recurrence_anchor must be one of "
                f"{NON_PAYMENT_RECURRENCE_ANCHORS}, got {data.get('recurrence_anchor')!r}")
        return data

    @field_validator("overdue_amount", mode="before")
    @classmethod
    def overdue_scalar(cls, v):
        """`overdue_amount` is an amount: a number or a money object."""
        if isinstance(v, dict):
            return v.get("amount")
        return v

    @property
    def continues(self) -> bool:
        return bool(self.continue_while_unpaid)


def _penalty_fee_ids(sequence: Optional[list[NonPaymentStepConfig]]) -> list[str]:
    return [s.penalty_fee_id for s in (sequence or []) if s.penalty_fee_id]


class TransactionDestinationConfig(BaseModel):
    destination_role: str
    outgoing_intent_id: str
    value_date_policy: str
    value_date_offset_days: Optional[int] = None
    amount_basis: str = "transaction_intent_amount"
    currency_mode: str = "inherit"
    # Spec 40 §Routing completion mode (v4 semantics): default synchronous when
    # omitted. Synchronous legs block root success within the current tick;
    # asynchronous legs are pending on origin tick and resolve on/after value date
    # (spec 33 §Fan-out completion semantics).
    routing_completion_mode: str = "synchronous"

    @field_validator("value_date_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @field_validator("outgoing_intent_id")
    @classmethod
    def outgoing_id_not_reserved(cls, v: str) -> str:
        """Spec 50 §Stage 2 `E_PIPELINE_INTENT_ID_RESERVED`: channel message ids
        and Pop-emitted root ids are produced by the channel, never relabeled
        into by a profile."""
        if v in RESERVED_INTENT_IDS:
            raise ValueError(
                f"E_PIPELINE_INTENT_ID_RESERVED: outgoing_intent_id '{v}' is a reserved "
                f"channel message id or Pop-emitted root id ({RESERVED_INTENT_IDS})"
            )
        return v

    @field_validator("currency_mode")
    @classmethod
    def known_currency_mode(cls, v: str) -> str:
        if v not in _CURRENCY_MODES:
            raise ValueError(
                f"E_CURRENCY_MODE_INVALID: must be one of {_CURRENCY_MODES}, got '{v}'"
            )
        return v

    @field_validator("routing_completion_mode")
    @classmethod
    def known_routing_mode(cls, v: str) -> str:
        if v not in _ROUTING_COMPLETION_MODES:
            raise ValueError(
                f"E_ROUTING_COMPLETION_MODE_INVALID: must be one of "
                f"{_ROUTING_COMPLETION_MODES}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def offset_required_for_plus_x(self) -> "TransactionDestinationConfig":
        _check_offset_for_policy(self.value_date_policy, self.value_date_offset_days,
                                  "destination.value_date_offset_days")
        # Spec 33 §Fan-out completion semantics: synchronous legs MUST resolve
        # within the current tick execution boundary. Any non-same_day policy
        # implies a deferred resolution, which is invalid for a synchronous leg
        # and must fail config load.
        if (self.routing_completion_mode == "synchronous"
                and self.value_date_policy != "same_day"):
            raise ValueError(
                f"E_SYNC_LEG_VALUE_DATE_INVALID: synchronous destinations must use "
                f"value_date_policy='same_day' (got '{self.value_date_policy}'); "
                f"deferred resolution is only allowed for routing_completion_mode='asynchronous'"
            )
        return self


class TransactionIntentConfig(BaseModel):
    """Pipeline routing/execution contract for an intent (spec 40 §pipeline).

    Per ADR-0003 §2 + spec 40 §pipeline §"transaction_intents[] is a routing/
    execution contract, not a behavior-generation contract": this object holds
    transport contracts only. Behavior-generation fields (e.g.
    `source_volume_ratio` or any equivalent ratio/coefficient that would
    synthesize new economic intent families from prior outcomes) are
    explicitly forbidden and rejected at config load with
    `E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN`.

    Refund-intent generation policy lives on Pop (`refund_to_purchase_ratio`).
    """
    # extra="forbid" guarantees Pydantic rejects undeclared keys; the
    # model_validator below issues a stable, spec-aligned error code so
    # operators see the exact policy violation rather than a generic Pydantic
    # "extra inputs are not permitted" message.
    model_config = {"extra": "forbid"}

    intent_id: str
    destinations: list[TransactionDestinationConfig] = []

    # Spec 40 §pipeline + ADR-0003 §4 + spec 50 §Hard errors. Any of these
    # key names appearing on a transaction_intents[] item is a release-blocking
    # boundary violation: pipeline must not encode behavior-generation
    # coefficients. The set is open-ended ("or any equivalent ratio/
    # coefficient") so the validator runs in mode="before" and refuses any
    # non-listed extra key, falling back to the stable code on the canonical
    # examples too.
    _FORBIDDEN_BEHAVIOR_FIELDS: ClassVar[tuple[str, ...]] = (
        "source_volume_ratio",
        # Future-proofing: equivalent coefficients that would smuggle Pop
        # behavior into pipeline contracts. Any new spelling must be added
        # here AND surfaced via E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN.
        "purchase_to_refund_ratio",
        "refund_ratio",
        "behavior_ratio",
        "intent_volume_ratio",
    )

    @model_validator(mode="before")
    @classmethod
    def reject_pipeline_behavior_fields(cls, data):
        """Spec 50 + ADR-0003 §4: pipeline `transaction_intents[]` must not
        carry behavior-generation knobs. Surface E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN
        for the canonical names, and also for any unknown extra key (caught by
        extra='forbid' below if this guard misses it)."""
        if not isinstance(data, dict):
            return data
        for field in cls._FORBIDDEN_BEHAVIOR_FIELDS:
            if field in data:
                raise ValueError(
                    f"E_PIPELINE_BEHAVIOR_FIELD_FORBIDDEN: pipeline.transaction_intents[] "
                    f"must not carry behavior-generation field '{field}' — Pop config "
                    f"owns intent-generation knobs (ADR-0003)."
                )
        return data


class LedgerConstructionConfig(BaseModel):
    ledger_ref: str
    path_pattern: str
    normal_side: Optional[str] = None

    @field_validator("normal_side")
    @classmethod
    def known_side(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ("debit", "credit"):
            raise ValueError(
                f"E_LEDGER_NORMAL_SIDE_INVALID: normal_side must be debit|credit, got '{v}'"
            )
        return v


class PostingRuleConfig(BaseModel):
    trigger_id: str
    source_ledger_ref: str
    destination_ledger_ref: str
    amount_basis: str = "transaction_intent_amount"
    value_date_policy: str
    value_date_offset_days: Optional[int] = None

    @field_validator("value_date_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def offset_required(self) -> "PostingRuleConfig":
        _check_offset_for_policy(self.value_date_policy, self.value_date_offset_days,
                                  "posting_rules.value_date_offset_days")
        return self


class ValueContainerConstructionConfig(BaseModel):
    container_ref: str
    path_pattern: str


def claim_side_error(side: str, container_ref, claim, where: str) -> Optional[str]:
    """Spec 50 `E_CLAIM_SOURCE_INVALID`: one side names a container or a
    claim, never both and never neither. Returns the message when the side
    breaks that. The loader reports it (`_validate_money_storage`), in the
    place spec 50 §Money storage gives the code (ADR-0008 decision 103), so
    the models below accept the side as authored."""
    if (container_ref is None) == (claim is None):
        both = "both" if claim is not None else "neither"
        return (f"{where} authors {both} of {side}_container_ref "
                f"and {side}_claim; exactly one is required")
    return None


class AssetTransferRuleConfig(BaseModel):
    trigger_id: str
    # Spec 40 §Money storage (ADR-0008 decision 46): each side names a local
    # container or a claim of the owning product at a custodian.
    source_container_ref: Optional[str] = None
    destination_container_ref: Optional[str] = None
    source_claim: Optional[ClaimEndpointConfig] = None
    destination_claim: Optional[ClaimEndpointConfig] = None
    amount_basis: str = "transaction_intent_amount"
    value_date_policy: str
    value_date_offset_days: Optional[int] = None

    def claim_side_errors(self) -> list[str]:
        """`E_CLAIM_SOURCE_INVALID` messages of this rule's two sides."""
        where = f"asset_transfer_rules[{self.trigger_id}]"
        errors = [claim_side_error("source", self.source_container_ref, self.source_claim, where),
                  claim_side_error("destination", self.destination_container_ref,
                                   self.destination_claim, where)]
        return [e for e in errors if e is not None]

    @field_validator("value_date_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def offset_required(self) -> "AssetTransferRuleConfig":
        _check_offset_for_policy(self.value_date_policy, self.value_date_offset_days,
                                  "asset_transfer_rules.value_date_offset_days")
        return self


class FeeConfig(BaseModel):
    fee_id: str
    trigger_ids: list[str] = []
    beneficiary_role: str
    # Spec 40 §Intent of payer_role (ADR-0008 decision 101): a payable fee
    # names its payer here, or the product binds the role `payer_role`. A
    # payable fee with neither is `E_FEE_PAYER_MISSING`, which the loader
    # reports per product that binds the profile. A non-payable statement
    # (`non_payable_statement`) may omit it.
    payer_role: Optional[str] = None
    beneficiary_product_role: Optional[str] = None
    # Legacy v3 settlement fields retained for back-compat. When the explicit
    # v4 lifecycle-date fields below are omitted, loader derives
    # invoice_issue_date_policy/offset and payment_due_date_policy/offset from
    # these legacy fields (same policy/offset for both issue and due).
    settlement_value_date_policy: str
    settlement_value_date_offset_days: Optional[int] = None
    # Spec 40 §Lifecycle date semantics (v4): explicit and separate issue/due
    # policies. Aggregation keys use invoice_issue_date; overdue semantics use
    # payment_due_date. Populated from settlement_value_date_* if omitted.
    invoice_issue_date_policy: Optional[str] = None
    invoice_issue_date_offset_days: Optional[int] = None
    payment_due_date_policy: Optional[str] = None
    payment_due_date_offset_days: Optional[int] = None
    settlement_trigger_event: Optional[str] = None
    allow_settlement_netting: Optional[bool] = None
    # Spec 33 §Cardholder fee statement rule + spec 40 §settlement_payment_policies:
    # when true, advisement is informational-only (payable=false, settlement status
    # netted_internal) and must not enter payable queues or expose payment actions.
    non_payable_statement: Optional[bool] = None
    filter: Optional[dict] = None
    count_cost: Optional[FeeAmountInput] = None
    amount_percentage: Optional[float] = None
    # Spec 40 §Refund/purchase netting rule: formula_ref is accepted in schema
    # for forward-compat but runtime execution stays on count_cost / amount_percentage
    # in this iteration (expansion out of scope).
    formula_ref: Optional[str] = None
    # ADR-0007: the creditor's non-payment steps for this fee contract.
    # Omitted means no non-payment consequences.
    non_payment_sequence: Optional[list[NonPaymentStepConfig]] = None

    @property
    def is_payable(self) -> bool:
        """Spec 33 §Cardholder fee statement rule: a fee is payable unless it
        is authored as a non-payable statement."""
        return not self.non_payable_statement

    @field_validator("settlement_value_date_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @field_validator("invoice_issue_date_policy", "payment_due_date_policy")
    @classmethod
    def known_lifecycle_policy(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def settlement_offset_required(self) -> "FeeConfig":
        _check_offset_for_policy(self.settlement_value_date_policy,
                                  self.settlement_value_date_offset_days,
                                  "fees.settlement_value_date_offset_days")
        # v4 lifecycle dates: if a policy is specified, its offset must follow
        # the plus_x rule; if omitted, loader will backfill from legacy fields.
        if self.invoice_issue_date_policy is not None:
            _check_offset_for_policy(self.invoice_issue_date_policy,
                                      self.invoice_issue_date_offset_days,
                                      "fees.invoice_issue_date_offset_days")
        if self.payment_due_date_policy is not None:
            _check_offset_for_policy(self.payment_due_date_policy,
                                      self.payment_due_date_offset_days,
                                      "fees.payment_due_date_offset_days")
        # At least one amount driver required (spec 40: count_cost / amount_percentage / formula_ref)
        drivers = [self.count_cost is not None,
                   self.amount_percentage is not None,
                   self.formula_ref is not None]
        if not any(drivers):
            raise ValueError(
                "E_FEE_DRIVER_MISSING: fee must declare at least one of "
                "count_cost / amount_percentage / formula_ref"
            )
        return self

    # ------------------------------------------------------------------ helpers

    def effective_invoice_issue_date_policy(self) -> str:
        """Spec 40 §Lifecycle date semantics: when explicit policy omitted, fall
        back to the legacy settlement_value_date_policy (preserves v3 behavior)."""
        return self.invoice_issue_date_policy or self.settlement_value_date_policy

    def effective_invoice_issue_date_offset_days(self) -> Optional[int]:
        if self.invoice_issue_date_policy is not None:
            return self.invoice_issue_date_offset_days
        return self.settlement_value_date_offset_days

    def effective_payment_due_date_policy(self) -> str:
        return self.payment_due_date_policy or self.settlement_value_date_policy

    def effective_payment_due_date_offset_days(self) -> Optional[int]:
        if self.payment_due_date_policy is not None:
            return self.payment_due_date_offset_days
        return self.settlement_value_date_offset_days


class FeeSequenceConfig(BaseModel):
    sequence_id: str
    fees: list[FeeConfig] = []


# =============================================================================
# Settlement-demand contracts (spec 33 §SettlementDemandResult, spec 40
# §settlement_demand_sequences). Distinct from fees: directionality can flip
# by net outcome and opposing-direction accruals net naturally by aggregation.
# =============================================================================


_INVOICE_CATEGORIES = ("fee", "settlement_demand")


class SettlementDemandConfig(BaseModel):
    settlement_demand_id: str
    trigger_ids: list[str] = []
    creditor_role: str
    debtor_role: str
    invoice_category: str = "settlement_demand"
    invoice_issue_date_policy: str
    invoice_issue_date_offset_days: Optional[int] = None
    payment_due_date_policy: str
    payment_due_date_offset_days: Optional[int] = None
    # Spec 40 §settlement_demand_sequences (ADR-0005 decision 45): when true
    # the demand joins the signed aggregation of the other netting demands in
    # its grouping tuple; when false it is invoiced and paid for its own
    # amount. The engine never decides this from the demand id.
    netting: bool = True
    # Amount drivers (spec 40): amount_percentage primary; formula_ref accepted
    # in schema but not runtime-expanded in this iteration.
    amount_percentage: Optional[float] = None
    count_cost: Optional[FeeAmountInput] = None
    formula_ref: Optional[str] = None
    # ADR-0007: same step contract as on a fee.
    non_payment_sequence: Optional[list[NonPaymentStepConfig]] = None

    @model_validator(mode="before")
    @classmethod
    def netting_is_boolean(cls, data):
        """Spec 50 §Stage 5 `E_NETTING_INVALID`: `netting`, when present, is a boolean."""
        if isinstance(data, dict) and "netting" in data and not isinstance(data["netting"], bool):
            raise ValueError(
                f"E_NETTING_INVALID: settlement_demands[].netting must be a boolean, "
                f"got {data['netting']!r} on '{data.get('settlement_demand_id', '?')}'"
            )
        return data

    @field_validator("invoice_category")
    @classmethod
    def must_be_demand(cls, v: str) -> str:
        if v != "settlement_demand":
            raise ValueError(
                f"E_INVOICE_CATEGORY_INVALID: settlement_demand rules must use "
                f"invoice_category='settlement_demand', got '{v}'"
            )
        return v

    @field_validator("invoice_issue_date_policy", "payment_due_date_policy")
    @classmethod
    def known_policy(cls, v: str) -> str:
        if v not in _VALUE_DATE_POLICIES:
            raise ValueError(
                f"E_VALUE_DATE_POLICY_INVALID: must be one of {_VALUE_DATE_POLICIES}, got '{v}'"
            )
        return v

    @model_validator(mode="after")
    def offsets_required(self) -> "SettlementDemandConfig":
        _check_offset_for_policy(self.invoice_issue_date_policy,
                                  self.invoice_issue_date_offset_days,
                                  "settlement_demands.invoice_issue_date_offset_days")
        _check_offset_for_policy(self.payment_due_date_policy,
                                  self.payment_due_date_offset_days,
                                  "settlement_demands.payment_due_date_offset_days")
        # Amount driver required (same principle as FeeConfig).
        drivers = [self.count_cost is not None,
                   self.amount_percentage is not None,
                   self.formula_ref is not None]
        if not any(drivers):
            raise ValueError(
                "E_SETTLEMENT_DEMAND_DRIVER_MISSING: settlement demand must declare "
                "at least one of count_cost / amount_percentage / formula_ref"
            )
        return self


class SettlementDemandSequenceConfig(BaseModel):
    sequence_id: str
    settlement_demands: list[SettlementDemandConfig] = []


# =============================================================================
# Settlement payment policies (spec 40 §settlement_payment_policies) + opening
# balances (spec 40 §Container balance handling).
# =============================================================================


class SettlementPaymentPolicyConfig(BaseModel):
    applies_to_category: str        # "fee" | "settlement_demand"
    # Spec 40 §Money storage (ADR-0008 decision 37): a policy pays from a local
    # container, or from a claim of the paying product at a custodian.
    source_container_ref: Optional[str] = None
    source_claim: Optional[ClaimEndpointConfig] = None
    auto_pay_enabled: bool = True
    hold_default: bool = False
    grace_ticks: int = 0
    non_payable_statement: bool = False

    @field_validator("applies_to_category")
    @classmethod
    def known_category(cls, v: str) -> str:
        if v not in _INVOICE_CATEGORIES:
            raise ValueError(
                f"E_INVOICE_CATEGORY_INVALID: applies_to_category must be one of "
                f"{_INVOICE_CATEGORIES}, got '{v}'"
            )
        return v

    def claim_side_errors(self) -> list[str]:
        """`E_CLAIM_SOURCE_INVALID` messages of this policy's source."""
        error = claim_side_error("source", self.source_container_ref, self.source_claim,
                                 f"settlement_payment_policies[{self.applies_to_category}]")
        return [] if error is None else [error]

    @field_validator("grace_ticks")
    @classmethod
    def grace_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError(
                f"E_GRACE_TICKS_INVALID: grace_ticks must be >= 0, got {v}"
            )
        return v


class ValueContainerOpeningBalanceConfig(BaseModel):
    """Spec 40 §Container balance handling (v4 semantics)."""
    container_ref: str
    opening_amount: float
    currency: str

    @field_validator("currency")
    @classmethod
    def iso_alpha3(cls, v: str) -> str:
        if not _ISO_4217_ALPHA3.match(v):
            raise ValueError(
                f"E_OPENING_BALANCE_CURRENCY_INVALID: currency must be ISO 4217 alpha-3, got '{v}'"
            )
        return v


# Resolve the forward reference in PipelineRoleBindings now that the referenced
# class is defined.
PipelineRoleBindings.model_rebuild()


class LedgerValueContainerMapConfig(BaseModel):
    ledger_ref: str
    # Spec 40 §Money storage: a ledger maps to a local container, or to a
    # claim (`custodian_role`, `claim_ref`) of the product at a custodian.
    container_ref: Optional[str] = None
    custodian_role: Optional[str] = None
    claim_ref: Optional[str] = None
    mapping_mode: str = "one_to_one"

    def claim_side_errors(self) -> list[str]:
        """`E_CLAIM_SOURCE_INVALID` messages of this entry's target: one of
        a container and a claim, and a claim names both of its parts."""
        claim = self.custodian_role is not None or self.claim_ref is not None
        if claim and (self.custodian_role is None or self.claim_ref is None):
            return [f"ledger_value_container_map[{self.ledger_ref}] "
                    "names a claim and must author both custodian_role and claim_ref"]
        if (self.container_ref is None) == (not claim):
            return [f"ledger_value_container_map[{self.ledger_ref}] "
                    "must author exactly one of container_ref and a claim"]
        return []

    @field_validator("mapping_mode")
    @classmethod
    def known_mode(cls, v: str) -> str:
        if v not in ("one_to_one", "aggregate"):
            raise ValueError(
                f"E_MAPPING_MODE_INVALID: must be one_to_one|aggregate, got '{v}'"
            )
        return v


class PipelineProfileConfig(BaseModel):
    pipeline_profile_id: str
    transaction_intents: list[TransactionIntentConfig] = []
    ledger_construction: list[LedgerConstructionConfig] = []
    posting_rules: list[PostingRuleConfig] = []
    value_container_construction: list[ValueContainerConstructionConfig] = []
    asset_transfer_rules: list[AssetTransferRuleConfig] = []
    fee_sequences: list[FeeSequenceConfig] = []
    # Spec 40 §settlement_demand_sequences (v4): directional settlement claims
    # distinct from fees; net by agent-pair + issue date + category.
    settlement_demand_sequences: list[SettlementDemandSequenceConfig] = []
    # Spec 40 §settlement_payment_policies (v4): payer-side payment execution
    # controls per invoice category.
    settlement_payment_policies: list[SettlementPaymentPolicyConfig] = []
    ledger_value_container_map: list[LedgerValueContainerMapConfig] = []

    def holder_scoped_refs(self) -> list[str]:
        """Context-scoped containers of the profile (path has `{ctx.holder}`)."""
        return [c.container_ref for c in self.value_container_construction
                if is_holder_scoped_pattern(c.path_pattern)]

    def cash_container_ref(self) -> Optional[str]:
        """Spec 40 §Money storage: the cash container of a custodian profile
        is the container its payment policies are sourced from (the
        `settlement_demand` policy first); a profile without such a policy
        falls back to its first container that is not context-scoped. The
        custodian names its own containers, so no name is looked for."""
        policies = sorted(self.settlement_payment_policies,
                          key=lambda p: p.applies_to_category != "settlement_demand")
        for policy in policies:
            if policy.source_container_ref is not None:
                return policy.source_container_ref
        scoped = set(self.holder_scoped_refs())
        for c in self.value_container_construction:
            if c.container_ref not in scoped:
                return c.container_ref
        return None

    def container_pattern(self, container_ref: Optional[str]) -> Optional[str]:
        return next((c.path_pattern for c in self.value_container_construction
                     if c.container_ref == container_ref), None)

    @model_validator(mode="after")
    def penalty_ids_distinct(self) -> "PipelineProfileConfig":
        """Spec 50 `E_NON_PAYMENT_PENALTY_ID_INVALID`: a `penalty_fee_id` must
        not collide with a `fee_id` or `settlement_demand_id` of this profile."""
        fees = [f for seq in self.fee_sequences for f in seq.fees]
        demands = [d for seq in self.settlement_demand_sequences for d in seq.settlement_demands]
        taken = {f.fee_id for f in fees} | {d.settlement_demand_id for d in demands}
        for contract in fees + demands:
            for penalty_fee_id in _penalty_fee_ids(contract.non_payment_sequence):
                if penalty_fee_id in taken:
                    raise ValueError(
                        f"E_NON_PAYMENT_PENALTY_ID_INVALID: penalty_fee_id '{penalty_fee_id}' "
                        f"collides with a fee_id or settlement_demand_id of profile "
                        f"'{self.pipeline_profile_id}'")
        return self


class PipelineConfig(BaseModel):
    pipeline_schema_version: str
    pipeline_profiles: list[PipelineProfileConfig] = []

    @field_validator("pipeline_schema_version")
    @classmethod
    def known_version(cls, v: str) -> str:
        if v not in _PIPELINE_SCHEMA_VERSIONS:
            raise ValueError(
                f"E_PIPELINE_SCHEMA_VERSION_INVALID: must be one of "
                f"{_PIPELINE_SCHEMA_VERSIONS}, got '{v}'"
            )
        return v

    @property
    def is_runtime(self) -> bool:
        """ADR-0002 gating: runtime-binding only when v3_runtime is declared."""
        return self.pipeline_schema_version == "v3_runtime"


class PrototypeConfig(BaseModel):
    config_version: str
    scenario: ScenarioConfig
    simulation: SimulationConfig
    world: WorldConfig
    control_defaults: ControlDefaultsConfig
    # v2 foundations (spec 40). All optional so v0 configs continue to load.
    money: Optional[MoneyConfig] = None
    currency_catalog: Optional[CurrencyCatalogConfig] = None
    fx: Optional[FXConfig] = None
    calendars: list[CalendarConfig] = []
    regions: list[RegionConfig] = []
    pipeline: Optional[PipelineConfig] = None
