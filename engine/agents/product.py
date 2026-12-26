"""Product classes: GenericProduct, RetailPaymentCardPrepaid, SinkProduct,
SinkChannelProduct (spec 31 §Product classes, ADR-0002, ADR-0005).

Under ADR-0005 a Pop spends at a channel product; the spend reaches the
instrument (issuer) product through the routed path. Products no longer
adjudicate Pop spend directly. Instead every product on a route answers two
questions for the pipeline executor (spec 33 §Acceptance ratio):

- `own_ratio(ctx, rng)`: `0` with a reason when a gate fails, `1 - friction` for
  classes that apply transaction friction to that intent, `1` otherwise.
- `commit_transact(ctx, count, amount, ...)`: record the accepted quantity once
  the whole synchronous path has been evaluated.

Stage 2 (spec 31 §Stage 2 contracts, spec 33 §Stage 2 — message patterns):

- The channel product turns a root into channel messages according to its
  `message_pattern`; a dual-message channel keeps open authorizations and
  submits their clearings in a later tick (`submit_due_clearings`).
- Counters split into authorized and successful. Friction applies to the
  approval message of a `Spend` only; a clearing is stopped only by gates.
- The instrument product keeps holds per Pop: an accepted `Spend`
  authorization adds its amount, its clearing releases the authorized amount.

Onboarding is unchanged: Pop -> instrument product, outside the pipeline.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Optional

from engine.config.models import ProductConfig
from engine.numeric import round_amount, round_count
from engine.pipeline.intents import (
    MESSAGE_KIND_AUTHORIZATION,
    MESSAGE_KIND_CLEARING,
    MESSAGE_KIND_FINANCIAL,
    IntentContext,
)


# Reason codes (spec 50 §Runtime reason codes introduced + existing gate codes).
REASON_TRANSACT_CLOSED = "TRANSACT_CLOSED"
REASON_ONBOARD_CLOSED = "ONBOARD_CLOSED"
REASON_SINK_NO_POP_TRAFFIC = "SINK_PRODUCT_NO_POP_TRAFFIC"
REASON_CHANNEL_INSTRUMENT_NOT_ACCEPTED = "CHANNEL_INSTRUMENT_NOT_ACCEPTED"
# ADR-0005 decision 8: a Pop no longer transacts with an instrument product
# under any config. Spend addressed to a non-channel product is refused.
REASON_POP_SPEND_REQUIRES_CHANNEL = "POP_SPEND_REQUIRES_CHANNEL"
REASON_UNSUPPORTED_ROOT_INTENT = "UNSUPPORTED_ROOT_INTENT"

SINGLE_MESSAGE = "single_message"
DUAL_MESSAGE = "dual_message"


@dataclass
class OnboardDecisionResult:
    accepted_pop_count: float
    rejected_pop_count: float
    reason_code: str


@dataclass
class TransactDecisionResult:
    """Spec 31 §VendorAgent (channel-directed): successful count/amount are the
    accepted quantity for the whole synchronous path. Under `dual_message`
    that is the authorized quantity (spec 31 §Stage 2 §VendorAgent).
    `message_pattern` is the channel's pattern, for the Pop's outcome."""
    successful_txn_count: float
    failed_txn_count: float
    successful_total_amount: float
    failed_total_amount: float
    reason_code: str
    message_pattern: Optional[str] = None

    @classmethod
    def rejected(cls, requested_txn_count: float, requested_total_amount: float,
                 reason_code: str, message_pattern: Optional[str] = None) -> "TransactDecisionResult":
        return cls(0.0, float(requested_txn_count), 0.0, float(requested_total_amount),
                   reason_code, message_pattern)


@dataclass
class OpenAuthorization:
    """Spec 31 §SinkChannelProduct (Stage 2) — open authorization state: one
    record per authorized root: context, authorized quantity, due tick."""
    root_intent_id: str
    ctx: IntentContext                 # message_kind=authorization, root_tick_id set
    authorized_txn_count: float
    authorized_amount: float
    capture_due_tick: int

    @property
    def is_purchase(self) -> bool:
        return self.ctx.root_kind == "Spend"

    def submission_key(self) -> tuple:
        """Spec 33 §Stage 2 Determinism: clearing submissions within one
        channel are ordered by root_tick_id, pop_id, instrument vendor_id,
        instrument product_id, then Spend before Return."""
        return (self.ctx.root_tick_id or 0, self.ctx.pop_id,
                self.ctx.instrument_vendor_id, self.ctx.instrument_product_id,
                0 if self.is_purchase else 1)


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
        # Spec 31 §Stage 2 §All product classes: successful counters count
        # money-moving messages of a Spend (financial, clearing); authorized
        # counters count Spend authorizations. No message of a Return counts.
        self.successful_transact_count: float = 0.0
        self.successful_transact_amount: float = 0.0
        self.authorized_transact_count: float = 0.0
        self.authorized_transact_amount: float = 0.0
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

    @property
    def key(self) -> tuple[str, str]:
        return (self.owner_vendor_id, self.product_id)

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
        class's acceptance for this intent. Draws friction at most once per
        call, and never for a clearing or a Return (spec 33 §What applies to
        each message)."""
        reason = self.gate_reason()
        if reason is not None:
            return 0.0, reason
        if not ctx.applies_friction:
            return 1.0, "OK"
        return self._acceptance(ctx, rng), "OK"

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        """Acceptance for the approval message of a Spend. Classes with
        transaction friction draw it here."""
        return 1.0

    def commit_transact(self, ctx: IntentContext, count: float, amount: float,
                        authorized_amount: float = 0.0) -> None:
        """Record the path's accepted quantity (spec 33 §One quantity on the
        whole path) in the counter the message kind selects (spec 33 §What
        applies to each message). `authorized_amount` is set on a clearing: the
        authorization it closes. No message of a Return changes a counter."""
        if not ctx.is_purchase:
            return
        if ctx.message_kind == MESSAGE_KIND_AUTHORIZATION:
            self.authorized_transact_count += float(count)
            self.authorized_transact_amount += float(amount)
        else:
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
            "authorized_transact_count": round_count(self.authorized_transact_count, count_mode),
            "authorized_transact_amount": round_amount(self.authorized_transact_amount, amount_scale_dp, amount_mode),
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
    """Instrument product (spec 31 §RetailPayment-Card-Prepaid, Stage 2).

    - Pops onboard to it and pay with it; it receives no Pop-origin spend.
    - Adjudicates intents that reach it from upstream: gates apply to every
      intent; `transaction_friction` is drawn and applied on `authorization`
      and `financial` messages of a `Spend`, never on a clearing or a Return.
    - Holds per Pop: an accepted Spend authorization adds its authorized
      amount; its clearing subtracts the authorized amount it closes. Holds
      are product state, not a value container (ADR-0005 decision 20).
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
        self._holds: dict[str, float] = {}

    def _apply_onboard_friction(self, requested: float, rng: random.Random) -> float:
        friction = rng.uniform(self._ob_min, self._ob_max)
        return requested * (1.0 - friction)

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        return 1.0 - self._draw_transaction_friction(rng)

    @property
    def held_amount(self) -> float:
        return sum(self._holds.values())

    def held_for_pop(self, pop_id: str) -> float:
        return self._holds.get(pop_id, 0.0)

    def commit_transact(self, ctx: IntentContext, count: float, amount: float,
                        authorized_amount: float = 0.0) -> None:
        super().commit_transact(ctx, count, amount, authorized_amount)
        if not ctx.is_purchase or ctx.instrument != self.key:
            return
        if ctx.message_kind == MESSAGE_KIND_AUTHORIZATION:
            self._holds[ctx.pop_id] = self._holds.get(ctx.pop_id, 0.0) + float(amount)
        elif ctx.message_kind == MESSAGE_KIND_CLEARING:
            remaining = self._holds.get(ctx.pop_id, 0.0) - float(authorized_amount)
            if remaining <= 1e-9:
                self._holds.pop(ctx.pop_id, None)
            else:
                self._holds[ctx.pop_id] = remaining

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        snap = super().snapshot(count_mode, amount_scale_dp, amount_mode)
        snap["held_amount"] = round_amount(self.held_amount, amount_scale_dp, amount_mode)
        return snap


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
    decision 15; Stage 2 contracts, decisions 16–18).

    - Accepts Pop-origin `Spend` and `Return` when the instrument's product
      class is listed in `accepted_instrument_classes`.
    - Rejects onboarding (a Pop holds no relationship stock with a channel).
    - Own ratio is 1 when its gates are open; optional `transaction_friction`
      models acceptance failures at the channel on the approval message of a
      `Spend` only.
    - `message_pattern` decides how a root becomes channel messages. Under
      `dual_message` the channel records an open authorization per accepted
      root and submits its clearing `capture_delay_days` ticks later. Capture
      is the channel's decision; a Pop never asks for it.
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
        self.message_pattern: str = cfg.message_pattern or SINGLE_MESSAGE
        self.capture_delay_days: int = int(cfg.capture_delay_days or 0)
        self.capture_rate: float = cfg.effective_capture_rate
        # root_intent_id -> OpenAuthorization (spec 31 §SinkChannelProduct state).
        self._open_authorizations: dict[str, OpenAuthorization] = {}

    def accepts_instrument_class(self, instrument_class: str) -> bool:
        return instrument_class in self.accepted_instrument_classes

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        if intent_id not in ("Spend", "Return"):
            return REASON_UNSUPPORTED_ROOT_INTENT
        if not self.accepts_instrument_class(instrument_class):
            return REASON_CHANNEL_INSTRUMENT_NOT_ACCEPTED
        return None

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        if self._has_tx_friction:
            return 1.0 - self._draw_transaction_friction(rng)
        return 1.0

    # ------------------------------------------------------------------ channel messages (Stage 2)

    @property
    def is_dual_message(self) -> bool:
        return self.message_pattern == DUAL_MESSAGE

    def approval_message(self, root_kind: str) -> tuple[str, str]:
        """Spec 33 §Channel messages: the `(message id, message kind)` the
        channel produces for a root in the tick of the root."""
        if self.is_dual_message:
            return f"{root_kind}-Authorization", MESSAGE_KIND_AUTHORIZATION
        return root_kind, MESSAGE_KIND_FINANCIAL

    @staticmethod
    def clearing_message(root_kind: str) -> tuple[str, str]:
        return f"{root_kind}-Clearing", MESSAGE_KIND_CLEARING

    def record_authorization(self, root_intent_id: str, ctx: IntentContext,
                             authorized_txn_count: float, authorized_amount: float) -> OpenAuthorization:
        """Spec 33 §Authorization chain: the channel records an open
        authorization with `capture_due_tick = root_tick_id + capture_delay_days`."""
        auth = OpenAuthorization(
            root_intent_id=root_intent_id,
            ctx=ctx,
            authorized_txn_count=float(authorized_txn_count),
            authorized_amount=float(authorized_amount),
            capture_due_tick=int(ctx.root_tick_id or 0) + self.capture_delay_days,
        )
        self._open_authorizations[root_intent_id] = auth
        return auth

    def close_authorization(self, root_intent_id: str) -> None:
        self._open_authorizations.pop(root_intent_id, None)

    def due_authorizations(self, tick_id: int) -> list[OpenAuthorization]:
        """Open authorizations whose clearing is due, in submission order
        (spec 33 §Stage 2 Determinism)."""
        return sorted((a for a in self._open_authorizations.values()
                       if a.capture_due_tick <= tick_id),
                      key=OpenAuthorization.submission_key)

    def cleared_quantity(self, auth: OpenAuthorization) -> tuple[float, float]:
        """Spec 33 §Clearing chain quantity: a Spend clears authorized ×
        `capture_rate`; a Return clears the authorized quantity in full."""
        if auth.is_purchase:
            return (auth.authorized_txn_count * self.capture_rate,
                    auth.authorized_amount * self.capture_rate)
        return auth.authorized_txn_count, auth.authorized_amount

    def submit_due_clearings(self, tick_id: int, submit) -> None:
        """Spec 31 §SinkChannelProduct `SubmitDueClearings()`: for each open
        authorization with `capture_due_tick <= tick_id`, submit one clearing
        chain through `submit(auth) -> bool`; close the record when the chain
        is accepted, keep it open otherwise (retried next tick)."""
        for auth in self.due_authorizations(tick_id):
            if submit(auth):
                self.close_authorization(auth.root_intent_id)

    @property
    def open_authorizations(self) -> list[OpenAuthorization]:
        return list(self._open_authorizations.values())

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        snap = super().snapshot(count_mode, amount_scale_dp, amount_mode)
        snap["accepted_instrument_classes"] = list(self.accepted_instrument_classes)
        # Spec 52 §Stage 2 channel product fields.
        purchases = [a for a in self._open_authorizations.values() if a.is_purchase]
        refunds = [a for a in self._open_authorizations.values() if not a.is_purchase]
        snap["message_pattern"] = self.message_pattern
        snap["capture_delay_days"] = self.capture_delay_days if self.is_dual_message else None
        snap["capture_rate"] = self.capture_rate if self.is_dual_message else None
        snap["open_authorization_count"] = round_count(
            sum(a.authorized_txn_count for a in purchases), count_mode)
        snap["open_authorization_amount"] = round_amount(
            sum(a.authorized_amount for a in purchases), amount_scale_dp, amount_mode)
        snap["open_refund_authorization_count"] = round_count(
            sum(a.authorized_txn_count for a in refunds), count_mode)
        snap["open_refund_authorization_amount"] = round_amount(
            sum(a.authorized_amount for a in refunds), amount_scale_dp, amount_mode)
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
