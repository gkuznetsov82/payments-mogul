"""TransactionIntent and IntentContext (spec 33 §canonical artifacts, ADR-0005).

- `intent_stage` + `root_intent_id` — spec 33 §Transaction-intent log visibility
  (original + routed-derivative observability with shared correlation key).
- `routing_completion_mode` — spec 40 §Routing completion mode; carried so the
  realtime payload (spec 52 §transaction_intent_event) can surface the declared
  sync/async mode on every routed leg.
- `status` + `reason_code` — spec 33 §Acceptance ratio. `pending` for in-flight
  async legs on origin tick, `executed` for a committed hop, `rejected` when the
  path ratio is zero (reason = first failing product in evaluation order; the
  `SYNC_SUBDEP_FAILED:<reason>` form below the origin product).
- `context` — spec 33 §Intent context (ADR-0005 decision 11). Set by the Pop on
  the root, copied hop by hop with only `upstream` replaced. Pipeline config
  cannot alter it.

Counts are kept as floats internally (spec 40/51/52 numeric typing); they are
rounded to integers only at the emission boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date as _date_t
from typing import Optional


MESSAGE_KIND_FINANCIAL = "financial"
MESSAGE_KIND_AUTHORIZATION = "authorization"
MESSAGE_KIND_CLEARING = "clearing"


@dataclass(frozen=True)
class IntentContext:
    """Spec 33 §Intent context (+ §Stage 2 Context additions).

    `upstream_*` is None on the root. `message_kind` is set by the channel
    (`financial` | `authorization` | `clearing`) and copied unchanged by every
    hop; `root_tick_id` is the tick in which the Pop emitted the root, so a
    clearing submitted in a later tick still carries it.
    """
    root_kind: str
    pop_id: str
    instrument_vendor_id: str
    instrument_product_id: str
    origin_vendor_id: str
    origin_product_id: str
    upstream_vendor_id: Optional[str] = None
    upstream_product_id: Optional[str] = None
    message_kind: Optional[str] = None
    root_tick_id: Optional[int] = None
    # Spec 33 §Stage 5: the spending need of a `Spend` / `Return`, set by the
    # Pop (geography, category, presence), and the merchant coding the channel
    # adds when it forwards the spend (`mcc`, `threeds_rate`). Later hops copy
    # both unchanged; pipeline config cannot alter them.
    geography: Optional[str] = None
    category: Optional[str] = None
    presence: Optional[str] = None
    mcc: Optional[str] = None
    threeds_rate: Optional[float] = None

    def with_upstream(self, vendor_id: str, product_id: str) -> "IntentContext":
        """Context for the next hop: everything copied, only upstream replaced."""
        return replace(self, upstream_vendor_id=vendor_id, upstream_product_id=product_id)

    def with_message(self, message_kind: str, root_tick_id: Optional[int] = None) -> "IntentContext":
        """Context for a channel message of this root (spec 33 §Channel messages)."""
        return replace(self, message_kind=message_kind,
                       root_tick_id=self.root_tick_id if root_tick_id is None else root_tick_id)

    def with_coding(self, mcc: Optional[str], threeds_rate: Optional[float]) -> "IntentContext":
        """Context once the channel has coded the spend (ADR-0005 decision 34)."""
        return replace(self, mcc=mcc, threeds_rate=threeds_rate)

    @property
    def need_key(self) -> Optional[tuple[str, str, str]]:
        if self.geography is None or self.category is None or self.presence is None:
            return None
        return (self.geography, self.category, self.presence)

    @property
    def is_purchase(self) -> bool:
        return self.root_kind == "Spend"

    @property
    def applies_friction(self) -> bool:
        """Spec 33 §What applies to each message: friction applies to the
        approval message of a `Spend` only (`financial` or `authorization`);
        never to a clearing, never to any message of a `Return`."""
        return self.is_purchase and self.message_kind != MESSAGE_KIND_CLEARING

    @property
    def moves_money(self) -> bool:
        """`financial` and `clearing` messages move money; an authorization
        does not. Absent kind (no channel) behaves as `financial`."""
        return self.message_kind != MESSAGE_KIND_AUTHORIZATION

    @property
    def instrument(self) -> tuple[str, str]:
        return (self.instrument_vendor_id, self.instrument_product_id)

    @property
    def origin(self) -> tuple[str, str]:
        return (self.origin_vendor_id, self.origin_product_id)

    @property
    def upstream(self) -> Optional[tuple[str, str]]:
        if self.upstream_vendor_id is None or self.upstream_product_id is None:
            return None
        return (self.upstream_vendor_id, self.upstream_product_id)

    def as_event_fields(self) -> dict:
        """Spec 52 §Channel-directed spend fields. Upstream keys are absent on
        the root rather than null."""
        fields = {
            "root_kind": self.root_kind,
            "pop_id": self.pop_id,
            "instrument_vendor_id": self.instrument_vendor_id,
            "instrument_product_id": self.instrument_product_id,
            "origin_vendor_id": self.origin_vendor_id,
            "origin_product_id": self.origin_product_id,
        }
        if self.upstream is not None:
            fields["upstream_vendor_id"] = self.upstream_vendor_id
            fields["upstream_product_id"] = self.upstream_product_id
        # Spec 52 §Stage 2: present on every intent of a root a channel handles.
        if self.message_kind is not None:
            fields["message_kind"] = self.message_kind
        if self.root_tick_id is not None:
            fields["root_tick_id"] = self.root_tick_id
        # Spec 52 §Stage 5: the need on a Spend / Return, and the channel's
        # coding from the channel onward.
        if self.need_key is not None:
            fields["geography"] = self.geography
            fields["category"] = self.category
            fields["presence"] = self.presence
        if self.mcc is not None:
            fields["mcc"] = self.mcc
        if self.threeds_rate is not None:
            fields["threeds_rate"] = self.threeds_rate
        return fields


@dataclass(frozen=True)
class TransactionIntent:
    intent_id: str                # for routed_outgoing: the destination's outgoing_intent_id.
                                  # for original_incoming: the Pop-emitted root id.
    parent_intent_id: Optional[str]  # the forwarding product's incoming intent id, or None for the root
    tick_id: int
    simulation_date: _date_t
    pipeline_profile_id: str       # profile that materialized this intent
    source_product_id: str
    destination_role: str           # empty for original_incoming stage
    destination_product_id: str     # resolved; empty for original_incoming stage
    destination_vendor_id: str      # resolved; empty for original_incoming stage
    txn_count: float
    amount: float                   # in default currency
    currency: str
    value_date_policy: str
    value_date_offset_days: Optional[int]
    resolved_value_date: _date_t
    # Spec 33 §Transaction-intent log visibility + spec 52 §transaction_intent_event.
    intent_stage: str = "routed_outgoing"      # "original_incoming" | "routed_outgoing"
    root_intent_id: str = ""                   # stable key shared by original + derivatives
    # Spec 40 §Routing completion mode. Empty-string for original_incoming roots.
    routing_completion_mode: str = "synchronous"
    # Spec 33 §Acceptance ratio.
    status: str = "executed"                   # "pending" | "executed" | "rejected"
    reason_code: str = "OK"                    # OK / OK_UPSTREAM / TRANSACT_CLOSED / ...
    # Spec 33 §Intent context (ADR-0005).
    context: Optional[IntentContext] = None
    # Spec 33 §Clearing chain / spec 52 §Stage 2: on `clearing` intents, the
    # authorization quantity being closed (so the instrument releases a Spend
    # hold in full even when `capture_rate < 1`). None on other messages.
    authorized_txn_count: Optional[float] = None
    authorized_amount: Optional[float] = None
