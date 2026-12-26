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


@dataclass(frozen=True)
class IntentContext:
    """Spec 33 §Intent context. `upstream_*` is None on the root."""
    root_kind: str
    pop_id: str
    instrument_vendor_id: str
    instrument_product_id: str
    origin_vendor_id: str
    origin_product_id: str
    upstream_vendor_id: Optional[str] = None
    upstream_product_id: Optional[str] = None

    def with_upstream(self, vendor_id: str, product_id: str) -> "IntentContext":
        """Context for the next hop: everything copied, only upstream replaced."""
        return replace(self, upstream_vendor_id=vendor_id, upstream_product_id=product_id)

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
