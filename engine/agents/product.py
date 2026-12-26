"""Product classes: GenericProduct, RetailPaymentCardPrepaid, SinkProduct,
SinkChannelProduct (spec 31 §Product classes, ADR-0002, ADR-0005).

Under ADR-0005 a Pop spends at a channel product; the spend reaches the
instrument (issuer) product through the routed path. Products no longer
adjudicate Pop spend directly. Instead every product on a route answers two
questions for the pipeline executor (spec 33 §Acceptance ratio):

- `own_ratio(ctx, rng)`: `0` with a reason when a gate fails, `1 - friction` for
  classes that apply transaction friction to that intent, `1` otherwise.
- `commit_transact(count, amount)`: record the accepted quantity once the whole
  synchronous path has been evaluated.

Onboarding is unchanged: Pop -> instrument product, outside the pipeline.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Optional

from engine.config.models import ProductConfig
from engine.numeric import round_amount, round_count
from engine.pipeline.intents import IntentContext


# Reason codes (spec 50 §Runtime reason codes introduced + existing gate codes).
REASON_TRANSACT_CLOSED = "TRANSACT_CLOSED"
REASON_ONBOARD_CLOSED = "ONBOARD_CLOSED"
REASON_SINK_NO_POP_TRAFFIC = "SINK_PRODUCT_NO_POP_TRAFFIC"
REASON_CHANNEL_INSTRUMENT_NOT_ACCEPTED = "CHANNEL_INSTRUMENT_NOT_ACCEPTED"
# ADR-0005 decision 8: a Pop no longer transacts with an instrument product
# under any config. Spend addressed to a non-channel product is refused.
REASON_POP_SPEND_REQUIRES_CHANNEL = "POP_SPEND_REQUIRES_CHANNEL"
REASON_UNSUPPORTED_ROOT_INTENT = "UNSUPPORTED_ROOT_INTENT"


@dataclass
class OnboardDecisionResult:
    accepted_pop_count: float
    rejected_pop_count: float
    reason_code: str


@dataclass
class TransactDecisionResult:
    """Spec 31 §VendorAgent (channel-directed): successful count/amount are the
    accepted quantity for the whole synchronous path."""
    successful_txn_count: float
    failed_txn_count: float
    successful_total_amount: float
    failed_total_amount: float
    reason_code: str

    @classmethod
    def rejected(cls, requested_txn_count: float, requested_total_amount: float,
                 reason_code: str) -> "TransactDecisionResult":
        return cls(0.0, float(requested_txn_count), 0.0, float(requested_total_amount), reason_code)


class GenericProduct:
    """Accepts all valid requests under gate checks; no friction."""

    def __init__(
        self,
        cfg: ProductConfig,
        owner_vendor_id: str,
        accepting_onboard: bool,
        accepting_transact: bool,
    ) -> None:
        self.product_id = cfg.product_id
        self.product_label = cfg.product_label
        self.product_class = cfg.product_class
        self.owner_vendor_id = owner_vendor_id
        self.accepting_onboard = accepting_onboard
        self.accepting_transact = accepting_transact
        self.onboarded_pop_count: float = 0.0
        self.successful_transact_count: float = 0.0
        self.successful_transact_amount: float = 0.0
        # v3_runtime pipeline binding (spec 40 §pipeline + product_class).
        self.cfg_profile_id: str | None = cfg.pipeline_profile_id
        self.cfg_role_bindings = cfg.pipeline_role_bindings
        self.is_sink: bool = cfg.is_sink

    # Control methods — applied during tick_user_inputs_processed
    def close_onboarding(self) -> None:
        self.accepting_onboard = False

    def open_onboarding(self) -> None:
        self.accepting_onboard = True

    def close_transacting(self) -> None:
        self.accepting_transact = False

    def open_transacting(self) -> None:
        self.accepting_transact = True

    # ------------------------------------------------------------------ onboarding (unchanged)

    def onboard_product(
        self,
        pop_id: str,
        requested_pop_count: float,
        rng: random.Random,
    ) -> OnboardDecisionResult:
        if not self.accepting_onboard:
            return OnboardDecisionResult(0.0, requested_pop_count, REASON_ONBOARD_CLOSED)
        accepted = self._apply_onboard_friction(requested_pop_count, rng)
        self.onboarded_pop_count += accepted
        return OnboardDecisionResult(accepted, requested_pop_count - accepted, "OK")

    def _apply_onboard_friction(self, requested: float, rng: random.Random) -> float:
        return requested

    # ------------------------------------------------------------------ channel-directed spend

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        """Reason a Pop-emitted root must be refused at this product, or None.

        Spec 31: only a SinkChannelProduct accepts Pop-origin `Spend`/`Return`.
        """
        return REASON_POP_SPEND_REQUIRES_CHANNEL

    def gate_reason(self) -> Optional[str]:
        """Product-level gate for transact intents (spec 31 §Control gates)."""
        if not self.accepting_transact:
            return REASON_TRANSACT_CLOSED
        return None

    def own_ratio(self, ctx: IntentContext, rng: random.Random) -> tuple[float, str]:
        """Spec 33 §Acceptance ratio: `0` + reason when a gate fails, else the
        class's acceptance for this intent. Draws friction at most once per call."""
        reason = self.gate_reason()
        if reason is not None:
            return 0.0, reason
        return self._acceptance(ctx, rng), "OK"

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        return 1.0

    def commit_transact(self, ctx: IntentContext, count: float, amount: float) -> None:
        """Record the path's accepted quantity (spec 33 §One quantity on the
        whole path). Transact counters count `Spend`; a `Return` moves money
        through the profile stages but is not a purchase (spec 31 Stage 2
        confirms: no message of a Return changes a transact counter)."""
        if ctx.root_kind != "Spend":
            return
        self.successful_transact_count += float(count)
        self.successful_transact_amount += float(amount)

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Emit product snapshot per spec 40/52 numeric typing."""
        return {
            "product_id": self.product_id,
            "product_label": self.product_label,
            "product_class": self.product_class,
            "accepting_onboard": self.accepting_onboard,
            "accepting_transact": self.accepting_transact,
            "onboarded_pop_count": round_count(self.onboarded_pop_count, count_mode),
            "successful_transact_count": round_count(self.successful_transact_count, count_mode),
            "successful_transact_amount": round_amount(self.successful_transact_amount, amount_scale_dp, amount_mode),
        }


class _FrictionMixin:
    """Shared friction sampling from configured ranges via model.random."""

    def _init_friction(self, cfg: ProductConfig) -> None:
        ob = cfg.onboarding_friction
        tx = cfg.transaction_friction
        self._ob_min = ob.min if ob else 0.0
        self._ob_max = ob.max if ob else 0.0
        self._tx_min = tx.min if tx else 0.0
        self._tx_max = tx.max if tx else 0.0
        self._has_tx_friction = tx is not None

    def _draw_transaction_friction(self, rng: random.Random) -> float:
        return rng.uniform(self._tx_min, self._tx_max)


class RetailPaymentCardPrepaid(_FrictionMixin, GenericProduct):
    """Instrument product (spec 31 §RetailPayment-Card-Prepaid, channel-directed).

    - Pops onboard to it and pay with it; it receives no Pop-origin spend.
    - Adjudicates intents that reach it from upstream: gates apply to every
      intent, `transaction_friction` is drawn and applied when `root_kind` is
      `Spend`, no friction on `Return`.
    """

    def __init__(
        self,
        cfg: ProductConfig,
        owner_vendor_id: str,
        accepting_onboard: bool,
        accepting_transact: bool,
    ) -> None:
        super().__init__(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
        self._init_friction(cfg)

    def _apply_onboard_friction(self, requested: float, rng: random.Random) -> float:
        friction = rng.uniform(self._ob_min, self._ob_max)
        return requested * (1.0 - friction)

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        if ctx.root_kind == "Spend":
            return 1.0 - self._draw_transaction_friction(rng)
        return 1.0


class SinkProduct(GenericProduct):
    """Path sink (spec 31 §SinkProduct, ADR-0002/ADR-0005).

    Pop-origin traffic stays rejected. Upstream traffic is adjudicated by gates
    only (own ratio 0 or 1) and forwarded according to the product's profile.
    Sink balance rules: containers may go negative.
    """

    def onboard_product(
        self,
        pop_id: str,
        requested_pop_count: float,
        rng: random.Random,
    ) -> OnboardDecisionResult:
        return OnboardDecisionResult(0.0, requested_pop_count, REASON_SINK_NO_POP_TRAFFIC)

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        return REASON_SINK_NO_POP_TRAFFIC


class SinkChannelProduct(_FrictionMixin, SinkProduct):
    """Pop-facing acceptance channel (spec 31 §SinkChannelProduct, ADR-0005
    decision 15).

    - Accepts Pop-origin `Spend` and `Return` when the instrument's product
      class is listed in `accepted_instrument_classes`.
    - Rejects onboarding (a Pop holds no relationship stock with a channel).
    - Own ratio is 1 when its gates are open; optional `transaction_friction`
      models acceptance failures at the channel and applies to `Spend` only.
    """

    def __init__(
        self,
        cfg: ProductConfig,
        owner_vendor_id: str,
        accepting_onboard: bool,
        accepting_transact: bool,
    ) -> None:
        super().__init__(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
        self._init_friction(cfg)
        self.accepted_instrument_classes: tuple[str, ...] = tuple(
            cfg.accepted_instrument_classes or ()
        )

    def accepts_instrument_class(self, instrument_class: str) -> bool:
        return instrument_class in self.accepted_instrument_classes

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        if intent_id not in ("Spend", "Return"):
            return REASON_UNSUPPORTED_ROOT_INTENT
        if not self.accepts_instrument_class(instrument_class):
            return REASON_CHANNEL_INSTRUMENT_NOT_ACCEPTED
        return None

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        if ctx.root_kind == "Spend" and self._has_tx_friction:
            return 1.0 - self._draw_transaction_friction(rng)
        return 1.0

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        snap = super().snapshot(count_mode, amount_scale_dp, amount_mode)
        snap["accepted_instrument_classes"] = list(self.accepted_instrument_classes)
        return snap


def build_product(
    cfg: ProductConfig,
    owner_vendor_id: str,
    accepting_onboard: bool,
    accepting_transact: bool,
) -> GenericProduct:
    if cfg.product_class == "RetailPayment-Card-Prepaid":
        return RetailPaymentCardPrepaid(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
    if cfg.product_class == "SinkChannelProduct":
        return SinkChannelProduct(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
    if cfg.product_class == "SinkProduct":
        return SinkProduct(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
    return GenericProduct(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
