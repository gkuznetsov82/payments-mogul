"""GenericPop — Mesa agent representing a stock-flow pop segment (spec 31,
ADR-0003, ADR-0005 §GenericPop (channel-directed))."""

from __future__ import annotations

from dataclasses import dataclass

import mesa

from engine.config.models import PopConfig
from engine.numeric import round_amount, round_count


@dataclass
class ProductLinkState:
    """An instrument the Pop holds (spec 31: `products` means instruments held)."""
    vendor_id: str
    product_id: str
    known: bool
    onboarded_count: float


@dataclass
class ChannelLinkState:
    """A channel the Pop spends at (spec 31 §GenericPop additional properties)."""
    vendor_id: str
    product_id: str
    known: bool
    spend_share: float


@dataclass
class ActionOutcome:
    tick_id: int
    action_type: str      # "Onboard" or "Transact"
    pop_id: str
    vendor_id: str        # for Transact: the channel's vendor (spec 52)
    product_id: str       # for Transact: the channel product
    status: str           # "accepted", "rejected", "success", "failure"
    reason_code: str
    accepted_pop_count: float = 0.0
    rejected_pop_count: float = 0.0
    successful_txn_count: float = 0.0
    failed_txn_count: float = 0.0
    successful_total_amount: float = 0.0
    failed_total_amount: float = 0.0
    # Spec 52 §Channel-directed spend fields: the Pop-emitted root id
    # (`Spend` / `Return`; `Onboard` for onboarding outcomes) and the
    # instrument the Pop paid with.
    intent_kind: str = ""
    instrument_vendor_id: str = ""
    instrument_product_id: str = ""
    # Spec 52 §Stage 2: the channel's message pattern on Spend / Return
    # outcomes; counts and amounts are the authorized quantity under
    # `dual_message`. None on onboarding outcomes.
    message_pattern: str | None = None

    def as_dict(self,
                count_mode: str = "half_up",
                amount_scale_dp: int = 2,
                amount_mode: str = "half_up") -> dict:
        """Emit outcome per spec 40/51/52 numeric typing: counts as integers,
        amounts scaled to configured decimal places."""
        return {
            "tick_id": self.tick_id,
            "action_type": self.action_type,
            "pop_id": self.pop_id,
            "vendor_id": self.vendor_id,
            "product_id": self.product_id,
            "status": self.status,
            "reason_code": self.reason_code,
            "accepted_pop_count": round_count(self.accepted_pop_count, count_mode),
            "rejected_pop_count": round_count(self.rejected_pop_count, count_mode),
            "successful_txn_count": round_count(self.successful_txn_count, count_mode),
            "failed_txn_count": round_count(self.failed_txn_count, count_mode),
            "successful_total_amount": round_amount(self.successful_total_amount, amount_scale_dp, amount_mode),
            "failed_total_amount": round_amount(self.failed_total_amount, amount_scale_dp, amount_mode),
            "intent_kind": self.intent_kind,
            "instrument_vendor_id": self.instrument_vendor_id,
            "instrument_product_id": self.instrument_product_id,
            "message_pattern": self.message_pattern,
        }


class GenericPop(mesa.Agent):
    def __init__(self, model: mesa.Model, cfg: PopConfig) -> None:
        super().__init__(model)
        self.pop_id = cfg.pop_id
        self.pop_label = cfg.pop_label
        self.pop_count = cfg.pop_count
        self.daily_onboard = cfg.daily_onboard
        self.daily_active = cfg.daily_active
        self.daily_transact_count = cfg.daily_transact_count
        self.daily_transact_amount = cfg.daily_transact_amount
        # Spec 31 §Pop config + ADR-0003 §3: `Return` generation is a Pop-owned
        # behavior knob: share of the accepted `Spend` per instrument and
        # channel pair, same tick.
        self.refund_to_purchase_ratio = cfg.refund_to_purchase_ratio
        # Instruments held: vendor_id -> product_id -> ProductLinkState
        self.products: dict[str, dict[str, ProductLinkState]] = {}
        for link in cfg.product_links:
            self.products.setdefault(link.vendor_id, {})[link.product_id] = ProductLinkState(
                vendor_id=link.vendor_id,
                product_id=link.product_id,
                known=link.known,
                onboarded_count=link.onboarded_count,
            )
        # Channels used: vendor_id -> product_id -> ChannelLinkState
        self.channels: dict[str, dict[str, ChannelLinkState]] = {}
        for clink in cfg.channel_links:
            self.channels.setdefault(clink.vendor_id, {})[clink.product_id] = ChannelLinkState(
                vendor_id=clink.vendor_id,
                product_id=clink.product_id,
                known=clink.known,
                spend_share=clink.spend_share,
            )

    # ------------------------------------------------------------------ Onboard

    def Onboard(self) -> None:
        """Mesa step entrypoint: generate onboarding requests for known instrument links.

        Stock-flow contract (spec 31-agents §pops, spec 40 §pops):
        - `daily_onboard` is the share of `pop_count` attempting per tick.
        - `onboarded_count` MUST stay <= `pop_count` at runtime, not just at config load.
        - Once a link is saturated (onboarded_count >= pop_count) the pop emits no
          further requests for that link; vendor sees no traffic for it.

        Unchanged in Stage 1 (ADR-0005): onboarding goes to instrument
        products only, outside the pipeline. A Pop does not onboard to a channel.
        """
        tick_id = self.model.steps
        vendors = self.model.vendors
        for vendor_id in sorted(self.products.keys()):
            vendor = vendors.get(vendor_id)
            if vendor is None:
                continue
            for product_id in sorted(self.products[vendor_id].keys()):
                link = self.products[vendor_id][product_id]
                if not link.known:
                    continue
                # Cap the request at remaining unonboarded headroom for this link.
                remaining = max(0.0, float(self.pop_count) - link.onboarded_count)
                if remaining <= 0:
                    continue  # link saturated — no more onboarding traffic
                attempts = self.pop_count * self.daily_onboard
                requested = min(attempts, remaining)
                result = vendor.handle_onboard_from_pop(self.pop_id, product_id, requested)
                # Belt-and-suspenders: never let the running count exceed the cap,
                # even if friction sampling somehow returned more than requested.
                link.onboarded_count = min(
                    link.onboarded_count + result.accepted_pop_count,
                    float(self.pop_count),
                )
                status = "accepted" if result.accepted_pop_count > 0 else "rejected"
                self.model.record_outcome(ActionOutcome(
                    tick_id=tick_id,
                    action_type="Onboard",
                    pop_id=self.pop_id,
                    vendor_id=vendor_id,
                    product_id=product_id,
                    status=status,
                    reason_code=result.reason_code,
                    accepted_pop_count=result.accepted_pop_count,
                    rejected_pop_count=result.rejected_pop_count,
                    intent_kind="Onboard",
                    instrument_vendor_id=vendor_id,
                    instrument_product_id=product_id,
                ))

    # ------------------------------------------------------------------ Transact

    def _instrument_class(self, vendor_id: str, product_id: str) -> str | None:
        vendor = self.model.vendors.get(vendor_id)
        if vendor is None:
            return None
        product = vendor.products.get(product_id)
        return product.product_class if product is not None else None

    def _channel_accepts(self, vendor_id: str, product_id: str, instrument_class: str) -> bool:
        vendor = self.model.vendors.get(vendor_id)
        if vendor is None:
            return False
        channel = vendor.products.get(product_id)
        accepts = getattr(channel, "accepts_instrument_class", None)
        return bool(accepts is not None and accepts(instrument_class))

    def Transact(self) -> None:
        """Mesa step entrypoint (spec 31 §GenericPop (channel-directed) §Transact()).

        ADR-0003 + ADR-0005: the Pop is the SOLE generator of root intents. It
        decides that a spend exists, its count and amount, the instrument used
        and the channel addressed. For each instrument link with onboarded
        stock, in sorted order:

        1. Spend demand from `daily_active`, `daily_transact_count`,
           `daily_transact_amount` (as the v1 contract computed transact demand).
        2. For each known channel link, in sorted order, whose channel accepts
           the instrument: a `Spend` root for `demand x spend_share`, handed to
           the channel's vendor; the outcome is the accepted quantity for the
           whole path.
        3. If `refund_to_purchase_ratio > 0` and the Spend was accepted in part
           or in full: a `Return` root for `accepted Spend x ratio`, same
           instrument, same channel, same tick.

        Share that falls on a channel which does not accept the instrument
        generates no intent and is not redistributed. A Pop never calls the
        instrument product for spend.
        """
        tick_id = self.model.steps
        vendors = self.model.vendors
        ratio = float(self.refund_to_purchase_ratio)
        for inst_vendor_id in sorted(self.products.keys()):
            for inst_product_id in sorted(self.products[inst_vendor_id].keys()):
                link = self.products[inst_vendor_id][inst_product_id]
                if not link.known or link.onboarded_count <= 0:
                    continue
                instrument_class = self._instrument_class(inst_vendor_id, inst_product_id)
                if instrument_class is None:
                    continue
                active_count = link.onboarded_count * self.daily_active
                demand_txn = active_count * self.daily_transact_count
                demand_amt = active_count * self.daily_transact_amount
                for ch_vendor_id in sorted(self.channels.keys()):
                    ch_vendor = vendors.get(ch_vendor_id)
                    if ch_vendor is None:
                        continue
                    for ch_product_id in sorted(self.channels[ch_vendor_id].keys()):
                        clink = self.channels[ch_vendor_id][ch_product_id]
                        if not clink.known or clink.spend_share <= 0:
                            continue
                        if not self._channel_accepts(ch_vendor_id, ch_product_id, instrument_class):
                            continue
                        share = float(clink.spend_share)
                        self._spend_and_return(
                            tick_id=tick_id,
                            ch_vendor=ch_vendor,
                            ch_product_id=ch_product_id,
                            instrument=(inst_vendor_id, inst_product_id),
                            requested_pop_count=active_count * share,
                            requested_txn=demand_txn * share,
                            requested_amt=demand_amt * share,
                            refund_ratio=ratio,
                        )

    def _spend_and_return(self, *, tick_id: int, ch_vendor, ch_product_id: str,
                          instrument: tuple[str, str], requested_pop_count: float,
                          requested_txn: float, requested_amt: float,
                          refund_ratio: float) -> None:
        inst_vendor_id, inst_product_id = instrument
        # Spend before Return for the same instrument and channel pair (spec 33
        # §Determinism).
        spend = ch_vendor.handle_transact_from_pop(
            self.pop_id, ch_product_id, "Spend", instrument,
            requested_pop_count, requested_txn, requested_amt,
        )
        self.model.record_outcome(ActionOutcome(
            tick_id=tick_id,
            action_type="Transact",
            pop_id=self.pop_id,
            vendor_id=ch_vendor.vendor_id,
            product_id=ch_product_id,
            status="success" if spend.successful_txn_count > 0 else "failure",
            reason_code=spend.reason_code,
            successful_txn_count=spend.successful_txn_count,
            failed_txn_count=spend.failed_txn_count,
            successful_total_amount=spend.successful_total_amount,
            failed_total_amount=spend.failed_total_amount,
            intent_kind="Spend",
            instrument_vendor_id=inst_vendor_id,
            instrument_product_id=inst_product_id,
            message_pattern=spend.message_pattern,
        ))
        if refund_ratio <= 0 or spend.successful_txn_count <= 0:
            return
        # Spec 31 §Stage 2 §GenericPop: the Return basis is the quantity the
        # channel returned — authorized under dual_message (known simplification).
        ret_txn = float(spend.successful_txn_count) * refund_ratio
        ret_amt = float(spend.successful_total_amount) * refund_ratio
        ret = ch_vendor.handle_transact_from_pop(
            self.pop_id, ch_product_id, "Return", instrument,
            requested_pop_count * refund_ratio, ret_txn, ret_amt,
        )
        self.model.record_outcome(ActionOutcome(
            tick_id=tick_id,
            action_type="Transact",
            pop_id=self.pop_id,
            vendor_id=ch_vendor.vendor_id,
            product_id=ch_product_id,
            status="success" if ret.successful_txn_count > 0 else "failure",
            reason_code=ret.reason_code,
            successful_txn_count=ret.successful_txn_count,
            failed_txn_count=ret.failed_txn_count,
            successful_total_amount=ret.successful_total_amount,
            failed_total_amount=ret.failed_total_amount,
            intent_kind="Return",
            instrument_vendor_id=inst_vendor_id,
            instrument_product_id=inst_product_id,
            message_pattern=ret.message_pattern,
        ))

    # ------------------------------------------------------------------ snapshot

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Emit pop snapshot per spec 40/52 numeric typing, with `channel_links`
        next to `product_links` (spec 52 §Channel-directed spend fields)."""
        links = [
            {
                "vendor_id": link.vendor_id,
                "product_id": link.product_id,
                "known": link.known,
                "onboarded_count": round_count(link.onboarded_count, count_mode),
            }
            for products in self.products.values()
            for link in products.values()
        ]
        channel_links = [
            {
                "vendor_id": clink.vendor_id,
                "product_id": clink.product_id,
                "known": clink.known,
                "spend_share": clink.spend_share,
            }
            for channels in self.channels.values()
            for clink in channels.values()
        ]
        return {
            "pop_id": self.pop_id,
            "pop_label": self.pop_label,
            "pop_count": int(self.pop_count),
            "product_links": links,
            "channel_links": channel_links,
        }
