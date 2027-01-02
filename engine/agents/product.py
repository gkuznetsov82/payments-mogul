"""Product classes: GenericProduct, RetailPaymentCardPrepaid, SinkProduct,
SinkChannelProduct, CustodianProduct (spec 31 §Product classes, ADR-0002,
ADR-0005, ADR-0008).

Under ADR-0005 a Pop spends at a channel product; the spend reaches the
instrument (issuer) product through the routed path. Products do not
adjudicate Pop spend directly. Instead every product on a route answers two
questions for the pipeline executor (spec 33 §Acceptance ratio):

- `own_ratio(ctx, rng, requested_amount)`: `0` with a reason when a gate
  fails, `1 - friction` for classes that apply transaction friction to that
  intent, the balance factor at the instrument (Stage 3), `1` otherwise.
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

Stage 3 (spec 31 §Stage 3 contracts, spec 33 §Stage 3):

- `Onboard`, `Load` and `Withdraw` are Pop-emitted roots addressed to an
  instrument product and adjudicated along their route like any root. The
  instrument's own ratio for them follows spec 33 §Issuer-directed roots.
- The instrument balance is the Pop's balance in the product's
  `balance_container_ref` (a context-scoped container of the balance store).
  Available balance is the Pop's row of the instrument's `customer_funds`
  ledger minus open authorization holds (ADR-0008 decisions 93 and 94); the
  container row does not decide it. A `Spend` approval at the instrument is
  `(1 − friction) × min(1, available / requested)`.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

from engine.config.models import (
    CONTEXT_REF_PREFIX,
    ISSUER_ROOT_INTENT_IDS,
    POP_ROOT_INTENT_IDS,
    ClaimEndpointConfig,
    ProductConfig,
)
from engine.numeric import round_amount, round_count
from engine.pipeline.intents import (
    MESSAGE_KIND_AUTHORIZATION,
    MESSAGE_KIND_CLEARING,
    MESSAGE_KIND_FINANCIAL,
    IntentContext,
)
from engine.pipeline.postings import CUSTOMER_FUNDS_LEDGER_REF


# Reason codes (spec 50 §Runtime reason codes introduced + existing gate codes).
REASON_TRANSACT_CLOSED = "TRANSACT_CLOSED"
REASON_ONBOARD_CLOSED = "ONBOARD_CLOSED"
REASON_SINK_NO_POP_TRAFFIC = "SINK_PRODUCT_NO_POP_TRAFFIC"
REASON_CHANNEL_INSTRUMENT_NOT_ACCEPTED = "CHANNEL_INSTRUMENT_NOT_ACCEPTED"
# ADR-0005 decision 8: a Pop no longer transacts with an instrument product
# under any config. Spend addressed to a non-channel product is refused.
REASON_POP_SPEND_REQUIRES_CHANNEL = "POP_SPEND_REQUIRES_CHANNEL"
REASON_UNSUPPORTED_ROOT_INTENT = "UNSUPPORTED_ROOT_INTENT"
# Spec 50 §Stage 3 runtime reason codes.
REASON_INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
REASON_NO_BALANCE_CONTAINER = "NO_BALANCE_CONTAINER"
# ADR-0007: the product has closed its gate for the counterparty of the intent.
REASON_COUNTERPARTY_TX_DISABLED = "COUNTERPARTY_TX_DISABLED"

SINGLE_MESSAGE = "single_message"
DUAL_MESSAGE = "dual_message"


def floor_amount(value: float, scale_dp: int) -> float:
    """Round an amount down to `scale_dp` decimals (a tiny epsilon absorbs
    binary representation noise). Used where a request must never exceed the
    stock it is drawn from after the emission rounding of the transfer."""
    scale = 10 ** int(scale_dp)
    return math.floor(float(value) * scale + 1e-9) / scale


def balance_covers(available: float, scale_dp: int, amount: float, fees: float = 0.0) -> bool:
    """Spec 33 §Available balance (ADR-0008 decisions 97 and 105): whether
    an available balance, floored to `scale_dp`, covers `amount` plus the
    `fees` taken from the same row. The instrument judges a `Withdraw` with
    it and the Pop sizes its request with it, so the two never disagree."""
    return floor_amount(available, scale_dp) + 1e-9 >= float(amount) + float(fees)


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
    `message_pattern` is the channel's pattern, for the Pop's outcome; None
    for issuer-directed roots."""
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
    """Instrument product without friction (spec 31 §GenericProduct). Pops
    onboard to it, load it and pay with it; spend reaches it along the route."""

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
        # ADR-0008: the claims this product holds at custodians and the two
        # that receive settlement and fee payments, each named as
        # `{custodian_role, claim_ref}` (decision 76).
        self.claims = list(cfg.claims)
        self.settlement_claim_ref: ClaimEndpointConfig | None = cfg.settlement_claim_ref
        self.fee_claim_ref: ClaimEndpointConfig | None = cfg.fee_claim_ref
        self.is_sink: bool = cfg.is_sink
        self.is_instrument: bool = cfg.is_instrument
        self.is_custodian: bool = cfg.is_custodian
        # Spec 33 §Stage 3 §Instrument balance: the context-scoped container
        # that IS the instrument balance. The executor binds its balance store
        # here; the product reads balances through it and never copies them.
        self.balance_container_ref: Optional[str] = cfg.balance_container_ref
        self._balance_store = None
        # Spec 33 §Available balance (ADR-0008 decisions 93, 94): the ledger
        # rows of every product; this product reads its holders'
        # `customer_funds` rows there.
        self._ledger_store = None
        self._amount_scale_dp: int = 2
        # ADR-0007 per-counterparty gate (spec 31 §Non-payment consequences).
        # A counterparty is closed by the operator (`DisableTx`), by one or
        # more non-payment sequences, or both. `accepting_transact` is a
        # separate gate and is never changed from here.
        # A sequence closes the gate for one debtor: a Pop, keyed
        # `(pop_id, None)`, or one product of a vendor, keyed
        # `(vendor_id, product_id)` (ADR-0007 decision 19). The operator
        # closes it for a whole counterparty.
        self._tx_disabled_by_operator: set[str] = set()
        self._tx_disabled_by_sequence: dict[tuple[str, Optional[str]], set[tuple]] = {}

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

    # ------------------------------------------------------------------ counterparty gate (ADR-0007)

    def disable_tx(self, counterparty_id: str) -> None:
        """`DisableTx`: the operator closes the gate for one counterparty."""
        self._tx_disabled_by_operator.add(counterparty_id)

    def enable_tx(self, counterparty_id: str) -> None:
        """`EnableTx`: lifts the gate for one counterparty, whoever closed it
        (ADR-0007 decision 13), for every product of that counterparty a
        sequence closed it for. A sequence whose conditions still hold
        closes it again at its next evaluation."""
        self._tx_disabled_by_operator.discard(counterparty_id)
        for key in [k for k in self._tx_disabled_by_sequence if k[0] == counterparty_id]:
            del self._tx_disabled_by_sequence[key]

    def sequence_disable_tx(self, counterparty_id: str, contract_key: tuple,
                            counterparty_product_id: Optional[str] = None) -> None:
        """A `disable_tx` step of the contract `contract_key` fired. When the
        debtor is a vendor the gate closes for the debtor product named on
        the overdue invoices only (ADR-0007 decision 19)."""
        self._tx_disabled_by_sequence.setdefault(
            (counterparty_id, counterparty_product_id), set()).add(contract_key)

    def sequence_lift_tx(self, counterparty_id: str, contract_key: tuple,
                         counterparty_product_id: Optional[str] = None) -> None:
        """The unpaid aggregate of `contract_key` was paid (ADR-0007 decision
        6). An operator `DisableTx` and other contracts' closures stay."""
        key = (counterparty_id, counterparty_product_id)
        closers = self._tx_disabled_by_sequence.get(key)
        if closers is None:
            return
        closers.discard(contract_key)
        if not closers:
            del self._tx_disabled_by_sequence[key]

    def _sequence_closers(self, counterparty_id: str,
                          counterparty_product_id: Optional[str]) -> set[tuple]:
        """The contracts whose sequence closed the gate for this
        counterparty: for the counterparty as a whole, or for the product of
        it this service is delivered to."""
        closers = set(self._tx_disabled_by_sequence.get((counterparty_id, None), ()))
        if counterparty_product_id is not None:
            closers |= self._tx_disabled_by_sequence.get(
                (counterparty_id, counterparty_product_id), set())
        return closers

    def tx_disabled_only_by(self, counterparty_id: str, contract_keys: set,
                            counterparty_product_id: Optional[str] = None) -> bool:
        """Whether the gate is closed for `counterparty_id` by sequences only,
        one of them among `contract_keys`. A payment that settles such a
        contract's overdue aggregate is accepted through the closed gate
        (spec 31 §Non-payment consequences); an operator `DisableTx` is not
        lifted by paying, so it still refuses."""
        if counterparty_id in self._tx_disabled_by_operator:
            return False
        closers = self._sequence_closers(counterparty_id, counterparty_product_id)
        return bool(closers) and bool(closers & set(contract_keys))

    def is_tx_disabled(self, counterparty_id: Optional[str],
                       counterparty_product_id: Optional[str] = None) -> bool:
        """Whether this product refuses its service to `counterparty_id`.
        `counterparty_product_id`: the product of that counterparty the
        service is delivered to, when the counterparty is a vendor."""
        return bool(counterparty_id) and (
            counterparty_id in self._tx_disabled_by_operator
            or bool(self._sequence_closers(counterparty_id, counterparty_product_id)))

    @property
    def disabled_counterparties(self) -> list[str]:
        return sorted(self._tx_disabled_by_operator
                      | {key[0] for key in self._tx_disabled_by_sequence})

    def counterparty_of(self, ctx: IntentContext, funding_rail: bool = False) -> str:
        """Spec 31 §Non-payment consequences: the party this product serves
        when it handles an intent. The Pop, at the product the Pop addresses
        (the root's origin) and at the instrument it pays with; the issuer of
        the instrument at every other product of the route. `funding_rail`
        says this product is the funding rail the instrument binds: there the
        counterparty of a `Load` is the Pop, whether the Pop addressed the
        rail itself or instructed its custodian (ADR-0008)."""
        if self.key in (ctx.origin, ctx.instrument):
            return ctx.pop_id
        if funding_rail and ctx.root_kind == "Load":
            return ctx.pop_id
        return ctx.instrument_vendor_id

    def counterparty_gate_reason(self, ctx: IntentContext,
                                 funding_rail: bool = False) -> Optional[str]:
        counterparty = self.counterparty_of(ctx, funding_rail)
        # When the counterparty is the issuer, the service is delivered to
        # the instrument of the intent.
        product_id = None if counterparty == ctx.pop_id else ctx.instrument_product_id
        if self.is_tx_disabled(counterparty, product_id):
            return REASON_COUNTERPARTY_TX_DISABLED
        return None

    # ------------------------------------------------------------------ balances (Stage 3)

    def bind_balance_store(self, store, amount_scale_dp: int, ledger_store) -> None:
        self._balance_store = store
        self._ledger_store = ledger_store
        self._amount_scale_dp = int(amount_scale_dp)

    @property
    def has_balance_container(self) -> bool:
        return self.balance_container_ref is not None and self._balance_store is not None

    def instrument_balance(self, pop_id: str) -> float:
        """The Pop's balance in the product's balance container (0 without one)."""
        if not self.has_balance_container:
            return 0.0
        return self._balance_store.balance(self.product_id, self.balance_container_ref, holder_id=pop_id)

    def customer_funds_ledger(self, pop_id: str) -> float:
        """The holder's row of this instrument's `customer_funds` ledger
        (spec 31 §Holds). It opens at the link's opening balance, rises when
        a load credit or a refund is posted, and falls in the tick a `Spend`
        that moves money or a `Withdraw` is accepted, whether or not the
        asset transfer of that message has run."""
        if not self.has_balance_container or self._ledger_store is None:
            return 0.0
        return self._ledger_store.balance(self.product_id, CUSTOMER_FUNDS_LEDGER_REF, pop_id)

    # Holds (spec 31 §Holds). Only an open `Spend` authorization is held; the
    # card product keeps those. An accepted clearing, single-message `Spend`
    # or `Withdraw` has already left the ledger and places no hold.

    @property
    def held_amount(self) -> float:
        """Total held over Pops."""
        return 0.0

    def held_for_pop(self, pop_id: str) -> float:
        return 0.0

    def available_balance(self, pop_id: str) -> float:
        """Spec 33 §Available balance: the Pop's `customer_funds` ledger
        balance − its open authorization holds. The correspondent asset
        transfer does not decide it."""
        return max(0.0, self.customer_funds_ledger(pop_id) - self.held_for_pop(pop_id))

    @property
    def customer_balance_amount(self) -> float:
        if not self.has_balance_container:
            return 0.0
        return self._balance_store.total_balance(self.product_id, self.balance_container_ref)

    def bound_product_id(self, role: str) -> Optional[str]:
        """Spec 40 §Stage 5: the product a bound role of this instrument names
        (the funding rail is `funding_rail_product`)."""
        if self.cfg_role_bindings is None:
            return None
        sel = self.cfg_role_bindings.entity_roles.get(role)
        return sel.product_id if sel is not None else None

    # ------------------------------------------------------------------ Pop-origin roots

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        """Reason a Pop-emitted root must be refused at this product, or None.

        Spec 31 §Stage 3: an instrument accepts Pop-origin `Onboard`, `Load`
        and `Withdraw`; only a SinkChannelProduct accepts `Spend` / `Return`.
        """
        if intent_id in ISSUER_ROOT_INTENT_IDS:
            return None
        if intent_id in POP_ROOT_INTENT_IDS:
            return REASON_POP_SPEND_REQUIRES_CHANNEL
        return REASON_UNSUPPORTED_ROOT_INTENT

    def gate_reason(self) -> Optional[str]:
        """Product-level gate for transact intents (spec 31 §Control gates)."""
        if not self.accepting_transact:
            return REASON_TRANSACT_CLOSED
        return None

    def own_ratio(self, ctx: IntentContext, rng: random.Random,
                  requested_amount: float = 0.0) -> tuple[float, str]:
        """Spec 33 §Acceptance ratio, §Stage 2 §What applies to each message and
        §Stage 3 §Issuer-directed roots / §Available balance. `0` + reason when
        a gate fails; friction is drawn at most once per call, and never for a
        clearing or a Return. The balance factor applies only at the product
        that is the intent's instrument."""
        at_instrument = ctx.instrument == self.key
        if ctx.root_kind in ISSUER_ROOT_INTENT_IDS and at_instrument:
            return self._issuer_root_ratio(ctx, rng, requested_amount)
        reason = self.gate_reason()
        if reason is not None:
            return 0.0, reason
        if not ctx.applies_friction:
            return 1.0, "OK"
        # Spec 33 §Stage 3 Determinism: the friction draw is made whenever the
        # gates are open, whatever the balance.
        acceptance = self._acceptance(ctx, rng)
        if not at_instrument:
            return acceptance, "OK"
        factor = self._balance_factor(ctx.pop_id, requested_amount)
        if factor <= 0.0:
            return 0.0, REASON_INSUFFICIENT_BALANCE
        return acceptance * factor, "OK"

    def _issuer_root_ratio(self, ctx: IntentContext, rng: random.Random,
                           requested_amount: float) -> tuple[float, str]:
        """Spec 33 §Stage 3 §Issuer-directed roots: own ratio at the instrument."""
        if ctx.root_kind == "Onboard":
            if not self.accepting_onboard:
                return 0.0, REASON_ONBOARD_CLOSED
            return self._onboard_acceptance(rng), "OK"
        reason = self.gate_reason()
        if reason is not None:
            return 0.0, reason
        if ctx.root_kind == "Load":
            if not self.has_balance_container:
                return 0.0, REASON_NO_BALANCE_CONTAINER
            return 1.0, "OK"
        # Withdraw (spec 33 §Issuer-directed roots, ADR-0008 decision 97):
        # `0` when the available balance is less than the requested amount,
        # otherwise `1`: the request is accepted or rejected whole (decision
        # 106), and the amount is not reduced.
        # The fees the `Withdraw` takes from the same row are known once its
        # route is: the executor adds them (`covers_withdraw`).
        if self.has_balance_container and not self.covers_withdraw(ctx.pop_id, requested_amount):
            return 0.0, REASON_INSUFFICIENT_BALANCE
        factor = self._balance_factor(ctx.pop_id, requested_amount)
        if factor <= 0.0:
            return 0.0, REASON_INSUFFICIENT_BALANCE
        return factor, "OK"

    def covers_withdraw(self, pop_id: str, amount: float, fees: float = 0.0) -> bool:
        """Spec 33 §Issuer-directed roots (ADR-0008 decision 97): whether the
        holder's available balance covers a `Withdraw` of `amount` plus the
        `fees` its acceptance takes from the same `customer_funds` row."""
        return balance_covers(self.available_balance(pop_id), self._amount_scale_dp, amount, fees)

    def _balance_factor(self, pop_id: str, requested_amount: float) -> float:
        """`min(1, available / requested)`; `1` when nothing is requested; `0`
        without a balance container. The available balance is floored to the
        amount scale so the approved amount, once rounded for emission, never
        exceeds the balance it is drawn from."""
        if not self.has_balance_container:
            return 0.0
        if requested_amount <= 0.0:
            return 1.0
        available = floor_amount(self.available_balance(pop_id), self._amount_scale_dp)
        if available <= 0.0:
            return 0.0
        return min(1.0, available / float(requested_amount))

    def _onboard_acceptance(self, rng: random.Random) -> float:
        return 1.0

    def _acceptance(self, ctx: IntentContext, rng: random.Random) -> float:
        """Acceptance for the approval message of a Spend. Classes with
        transaction friction draw it here."""
        return 1.0

    def commit_transact(self, ctx: IntentContext, count: float, amount: float,
                        authorized_amount: float = 0.0) -> None:
        """Record the path's accepted quantity (spec 33 §One quantity on the
        whole path) in the counter the message kind selects (spec 33 §What
        applies to each message). `authorized_amount` is set on a clearing: the
        authorization it closes. No message of a Return changes a counter. An
        accepted `Onboard` at the instrument raises `onboarded_pop_count`."""
        if ctx.root_kind == "Onboard":
            if ctx.instrument == self.key:
                self.onboarded_pop_count += float(count)
            return
        if not ctx.is_purchase:
            return
        if ctx.message_kind == MESSAGE_KIND_AUTHORIZATION:
            self.authorized_transact_count += float(count)
            self.authorized_transact_amount += float(amount)
        else:
            self.successful_transact_count += float(count)
            self.successful_transact_amount += float(amount)

    def bound_products(self) -> list[dict]:
        """Spec 52 §Neighborhood flows (ADR-0011 decision 6): the role and
        product id of every `pipeline_role_bindings` entry that names a
        product, ordered by role. A role that names only an agent, a local
        sink or a context reference is omitted. Observability only: nothing
        in the simulation reads it."""
        bindings = self.cfg_role_bindings
        if bindings is None:
            return []
        return [
            {"role": role, "product_id": selector.product_id}
            for role, selector in sorted(bindings.entity_roles.items())
            if selector.product_id and not selector.product_id.startswith(CONTEXT_REF_PREFIX)
        ]

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Emit product snapshot per spec 40/52 numeric typing."""
        snap = {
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
            # Spec 52 §Non-payment consequences: counterparty ids whose gate
            # is closed on this product; empty when none.
            "disabled_counterparties": self.disabled_counterparties,
            # Spec 52 §Neighborhood flows (ADR-0011 decision 6).
            "bound_products": self.bound_products(),
        }
        if self.is_instrument:
            # Spec 52 §Stage 3: total customer balance over Pops.
            snap["balance_container_ref"] = self.balance_container_ref
            snap["customer_balance_amount"] = round_amount(
                self.customer_balance_amount, amount_scale_dp, amount_mode)
            snap["held_amount"] = round_amount(self.held_amount, amount_scale_dp, amount_mode)
        return snap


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
    """Instrument product (spec 31 §RetailPayment-Card-Prepaid, Stages 2–3).

    - Pops onboard to it, load it and pay with it; it receives no Pop-origin spend.
    - Adjudicates intents that reach it from upstream: gates apply to every
      intent; `transaction_friction` is drawn and applied on `authorization`
      and `financial` messages of a `Spend`, never on a clearing or a Return;
      the approval is further limited by the Pop's available balance.
    - `onboarding_friction` is drawn on `Onboard`.
    - Holds per Pop: an accepted Spend authorization adds its authorized
      amount; its accepted clearing subtracts the authorized amount it
      closes. Nothing else is held: the cleared amount has left the Pop's
      `customer_funds` ledger (ADR-0008 decision 93). Holds are product
      state, not a value container (ADR-0005 decision 20).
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

    def _onboard_acceptance(self, rng: random.Random) -> float:
        return 1.0 - rng.uniform(self._ob_min, self._ob_max)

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


class CustodianProduct(GenericProduct):
    """Custodian of deposits (spec 31 §Money storage §CustodianProduct,
    ADR-0008 decision 25).

    An ordinary vendor product with the ordinary gates. It holds one deposit
    row per `(holder_id, claim_ref)` and the cash behind them; the executor
    moves both when a claim is paid from or into. A Pop addresses its `Load`
    here; the profile forwards `Load-Funding` to the instrument's rail. It is
    not an instrument: a Pop neither onboards to it nor spends with it.
    """

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        if intent_id == "Load":
            return None
        if intent_id in POP_ROOT_INTENT_IDS:
            return REASON_POP_SPEND_REQUIRES_CHANNEL
        return REASON_UNSUPPORTED_ROOT_INTENT


class SinkProduct(GenericProduct):
    """Path sink (spec 31 §SinkProduct, ADR-0002/ADR-0005).

    Pop-origin traffic stays rejected. Upstream traffic is adjudicated by gates
    only (own ratio 0 or 1) and forwarded according to the product's profile.
    Sink balance rules: containers may go negative.
    """

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        return REASON_SINK_NO_POP_TRAFFIC


class SinkChannelProduct(_FrictionMixin, SinkProduct):
    """Pop-facing acceptance channel (spec 31 §SinkChannelProduct, ADR-0005
    decision 15; Stage 2 contracts, decisions 16–18).

    - Accepts Pop-origin `Spend` and `Return` when the instrument's product
      class is listed in `accepted_instrument_classes`. Rejects `Onboard`,
      `Load` and `Withdraw` (a Pop holds no relationship stock with a channel).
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
        # Spec 31 §Stage 5 §SinkChannelProduct: the needs the channel serves
        # and the table it codes spend with (ADR-0005 decisions 32-34).
        self._served_needs: frozenset[tuple[str, str, str]] = frozenset(
            n.key for n in (cfg.served_needs or ()))
        self._coding_table = dict(cfg.coding_table or {})

    def accepts_instrument_class(self, instrument_class: str) -> bool:
        return instrument_class in self.accepted_instrument_classes

    def serves(self, geography: str, category: str, presence: str) -> bool:
        """Spec 31 §Stage 5: a channel with no `served_needs` matches nothing."""
        return (geography, category, presence) in self._served_needs

    @property
    def served_needs(self) -> list[tuple[str, str, str]]:
        return sorted(self._served_needs)

    def coding_for(self, category: str):
        """The coding entry (`mcc`, `threeds_rate`) for a category, or the
        `default` entry when the category is absent from the table."""
        if not self._coding_table:
            return None
        return self._coding_table.get(category) or self._coding_table.get("default")

    def pop_root_rejection(self, intent_id: str, instrument_class: str) -> Optional[str]:
        if intent_id not in POP_ROOT_INTENT_IDS:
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
        # Spec 52 §Stage 5: the needs a channel serves.
        snap["served_needs"] = [
            {"geography": g, "category": c, "presence": p} for g, c, p in self.served_needs]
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
    if cfg.product_class == "CustodianProduct":
        return CustodianProduct(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
    return GenericProduct(cfg, owner_vendor_id, accepting_onboard, accepting_transact)
