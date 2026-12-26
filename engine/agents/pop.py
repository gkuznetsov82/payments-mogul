"""GenericPop — Mesa agent representing a stock-flow pop segment (spec 31,
ADR-0003, ADR-0005 §GenericPop (channel-directed), §Stage 3 contracts).

The Pop is the sole generator of root intents (ADR-0003). Under Stage 3 it
emits five roots: `Onboard` in `Onboard()`; `Load`, `Spend`, `Return` and
`Withdraw` in `Transact()`, in that order. It owns two kinds of money stock:
its **own funds** (macroeconomic, fed by exogenous income) and, observed at
the issuer, its **instrument balance** per instrument link (spec 32 §Consumer
funds: two stocks, not one). The Pop never stores an instrument balance; it
reads balance and available balance from the instrument product.
"""

from __future__ import annotations

from dataclasses import dataclass

import mesa

from engine.agents.product import floor_amount
from engine.config.models import PopConfig
from engine.numeric import round_amount, round_count


@dataclass
class ProductLinkState:
    """An instrument the Pop holds (spec 31: `products` means instruments held),
    with the Stage 3 funding parameters of the link."""
    vendor_id: str
    product_id: str
    known: bool
    onboarded_count: float
    load_target_amount: float = 0.0
    daily_load: float = 0.0
    daily_withdraw: float = 0.0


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
    vendor_id: str        # for Spend / Return: the channel's vendor; else the instrument's (spec 52)
    product_id: str       # for Spend / Return: the channel product; else the instrument
    status: str           # "accepted", "rejected", "success", "failure"
    reason_code: str
    accepted_pop_count: float = 0.0
    rejected_pop_count: float = 0.0
    successful_txn_count: float = 0.0
    failed_txn_count: float = 0.0
    successful_total_amount: float = 0.0
    failed_total_amount: float = 0.0
    # Spec 52 §Channel-directed spend fields + §Stage 3: the Pop-emitted root
    # id (`Onboard`, `Load`, `Spend`, `Return`, `Withdraw`) and the instrument
    # the Pop paid with (the instrument itself for issuer-directed roots).
    intent_kind: str = ""
    instrument_vendor_id: str = ""
    instrument_product_id: str = ""
    # Spec 52 §Stage 2: the channel's message pattern on Spend / Return
    # outcomes; counts and amounts are the authorized quantity under
    # `dual_message`. None on issuer-directed roots.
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
        # Spec 31 §Stage 3 §GenericPop: own funds (`pop_count × opening_amount`
        # at world start), income per unit per tick, and the income of the
        # last tick for the `tick_committed` summary.
        self.daily_income: float = float(cfg.own_funds.daily_income)
        self.own_funds: float = float(cfg.pop_count) * float(cfg.own_funds.opening_amount)
        self.last_income: float = 0.0
        sim = getattr(model, "cfg", None)
        self._amount_scale_dp: int = int(sim.simulation.amount_scale_dp) if sim is not None else 2
        # Instruments held: vendor_id -> product_id -> ProductLinkState
        self.products: dict[str, dict[str, ProductLinkState]] = {}
        for link in cfg.product_links:
            self.products.setdefault(link.vendor_id, {})[link.product_id] = ProductLinkState(
                vendor_id=link.vendor_id,
                product_id=link.product_id,
                known=link.known,
                onboarded_count=link.onboarded_count,
                load_target_amount=float(link.load_target_amount),
                daily_load=float(link.daily_load),
                daily_withdraw=float(link.daily_withdraw),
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

    # ------------------------------------------------------------------ helpers

    def _instrument_product(self, vendor_id: str, product_id: str):
        vendor = self.model.vendors.get(vendor_id)
        if vendor is None:
            return None
        return vendor.products.get(product_id)

    def _instrument_class(self, vendor_id: str, product_id: str) -> str | None:
        product = self._instrument_product(vendor_id, product_id)
        return product.product_class if product is not None else None

    def instrument_balance(self, vendor_id: str, product_id: str) -> float:
        """The Pop's balance at the instrument, read from the issuer."""
        product = self._instrument_product(vendor_id, product_id)
        reader = getattr(product, "instrument_balance", None)
        return float(reader(self.pop_id)) if reader is not None else 0.0

    def available_balance(self, vendor_id: str, product_id: str) -> float:
        """Spec 33 §Available balance, read from the issuer (balance − holds)."""
        product = self._instrument_product(vendor_id, product_id)
        reader = getattr(product, "available_balance", None)
        return float(reader(self.pop_id)) if reader is not None else 0.0

    def held_amount(self, vendor_id: str, product_id: str) -> float:
        product = self._instrument_product(vendor_id, product_id)
        reader = getattr(product, "held_for_pop", None)
        return float(reader(self.pop_id)) if reader is not None else 0.0

    def _active_links(self) -> list[ProductLinkState]:
        """Known instrument links with onboarded stock, in sorted order."""
        out: list[ProductLinkState] = []
        for vendor_id in sorted(self.products.keys()):
            for product_id in sorted(self.products[vendor_id].keys()):
                link = self.products[vendor_id][product_id]
                if link.known and link.onboarded_count > 0:
                    out.append(link)
        return out

    def _record(self, **kwargs) -> None:
        self.model.record_outcome(ActionOutcome(tick_id=self.model.steps, pop_id=self.pop_id, **kwargs))

    # ------------------------------------------------------------------ Onboard

    def Onboard(self) -> None:
        """Mesa step entrypoint (spec 31 §Stage 3 §GenericPop `Onboard()`):
        one `Onboard` root per known instrument link, addressed to the
        instrument and resolved along its route inside the call.

        Stock-flow contract (spec 31-agents §pops, spec 40 §pops):
        - `daily_onboard` is the share of `pop_count` attempting per tick.
        - `onboarded_count` stays <= `pop_count` at runtime, not just at config load.
        - Once a link is saturated (onboarded_count >= pop_count) the pop emits no
          further requests for that link; a request with zero count is not emitted.
        - Nothing lowers `onboarded_count`: a Pop does not offboard (ADR-0005
          decision 27).
        """
        vendors = self.model.vendors
        for vendor_id in sorted(self.products.keys()):
            vendor = vendors.get(vendor_id)
            if vendor is None:
                continue
            for product_id in sorted(self.products[vendor_id].keys()):
                link = self.products[vendor_id][product_id]
                if not link.known:
                    continue
                remaining = max(0.0, float(self.pop_count) - link.onboarded_count)
                if remaining <= 0:
                    continue  # link saturated — no more onboarding traffic
                requested = min(self.pop_count * self.daily_onboard, remaining)
                if requested <= 0:
                    continue
                result = vendor.handle_onboard_from_pop(self.pop_id, product_id, "Onboard", requested)
                # Never let the running count exceed the cap.
                link.onboarded_count = min(
                    link.onboarded_count + result.accepted_pop_count,
                    float(self.pop_count),
                )
                self._record(
                    action_type="Onboard",
                    vendor_id=vendor_id,
                    product_id=product_id,
                    status="accepted" if result.accepted_pop_count > 0 else "rejected",
                    reason_code=result.reason_code,
                    accepted_pop_count=result.accepted_pop_count,
                    rejected_pop_count=result.rejected_pop_count,
                    intent_kind="Onboard",
                    instrument_vendor_id=vendor_id,
                    instrument_product_id=product_id,
                )

    # ------------------------------------------------------------------ Transact

    def _channel_accepts(self, vendor_id: str, product_id: str, instrument_class: str) -> bool:
        vendor = self.model.vendors.get(vendor_id)
        if vendor is None:
            return False
        channel = vendor.products.get(product_id)
        accepts = getattr(channel, "accepts_instrument_class", None)
        return bool(accepts is not None and accepts(instrument_class))

    def Transact(self) -> None:
        """Mesa step entrypoint (spec 31 §Stage 3 §GenericPop `Transact()`), in
        this fixed order (spec 30 §Tick order, spec 33 §Stage 3 Determinism):

        1. **Income.** `own_funds += pop_count × daily_income`.
        2. **Load pass.** For each instrument link with onboarded stock, a `Load`
           for the gap to the target balance × `daily_load`; all loads of the
           tick are scaled by one factor so that together they never exceed
           own funds.
        3. **Spend pass.** `Spend` and `Return` exactly as in Stage 2. The Pop
           does not cap its demand by the balance; the issuer does.
        4. **Withdraw pass.** For each instrument link with onboarded stock and
           `daily_withdraw > 0`, a `Withdraw` for available balance × `daily_withdraw`.

        ADR-0003 + ADR-0005: the Pop is the SOLE generator of root intents. It
        decides that a spend exists, its count and amount, the instrument used
        and the channel addressed. A Pop never calls the instrument product for
        spend, and never calls a channel for `Load` or `Withdraw`.
        """
        self._income()
        self._load_pass()
        self._spend_pass()
        self._withdraw_pass()

    def _income(self) -> None:
        self.last_income = float(self.pop_count) * self.daily_income
        self.own_funds += self.last_income

    def _load_pass(self) -> None:
        requests: list[tuple[ProductLinkState, float, float]] = []
        for link in self._active_links():
            if link.daily_load <= 0 or link.load_target_amount <= 0:
                continue
            available = self.available_balance(link.vendor_id, link.product_id)
            gap = max(0.0, link.onboarded_count * link.load_target_amount - available)
            amount = gap * link.daily_load
            count = link.onboarded_count * link.daily_load
            if amount <= 0:
                continue
            requests.append((link, count, amount))
        if not requests:
            return
        total = sum(amount for _, _, amount in requests)
        scale = 1.0
        if total > self.own_funds:
            scale = (self.own_funds / total) if total > 0 else 0.0
        for link, count, amount in requests:
            # Floor to the amount scale so the loads of a tick, once rounded
            # for emission, never add up to more than own funds.
            amount = floor_amount(amount * scale, self._amount_scale_dp)
            count = count * scale
            if amount <= 0:
                continue
            self._issuer_root("Load", link, count, amount)

    def _withdraw_pass(self) -> None:
        for link in self._active_links():
            if link.daily_withdraw <= 0:
                continue
            available = self.available_balance(link.vendor_id, link.product_id)
            amount = floor_amount(available * link.daily_withdraw, self._amount_scale_dp)
            count = link.onboarded_count * link.daily_withdraw
            if amount <= 0:
                continue
            self._issuer_root("Withdraw", link, count, amount)

    def _issuer_root(self, intent_id: str, link: ProductLinkState, count: float, amount: float) -> None:
        """`Load` / `Withdraw` go to the instrument's vendor with the instrument
        as both `product_id` and `instrument` (spec 31 §Stage 3)."""
        vendor = self.model.vendors.get(link.vendor_id)
        if vendor is None:
            return
        result = vendor.handle_transact_from_pop(
            self.pop_id, link.product_id, intent_id, (link.vendor_id, link.product_id),
            count, count, amount,
        )
        self._record(
            action_type="Transact",
            vendor_id=link.vendor_id,
            product_id=link.product_id,
            status="success" if result.successful_txn_count > 0 else "failure",
            reason_code=result.reason_code,
            successful_txn_count=result.successful_txn_count,
            failed_txn_count=result.failed_txn_count,
            successful_total_amount=result.successful_total_amount,
            failed_total_amount=result.failed_total_amount,
            intent_kind=intent_id,
            instrument_vendor_id=link.vendor_id,
            instrument_product_id=link.product_id,
            message_pattern=result.message_pattern,
        )

    def _spend_pass(self) -> None:
        """Spec 31 §GenericPop (channel-directed) §Transact(): for each
        instrument link with onboarded stock, in sorted order:

        1. Spend demand from `daily_active`, `daily_transact_count`,
           `daily_transact_amount`.
        2. For each known channel link, in sorted order, whose channel accepts
           the instrument: a `Spend` root for `demand x spend_share`, handed to
           the channel's vendor; the outcome is the accepted quantity for the
           whole path.
        3. If `refund_to_purchase_ratio > 0` and the Spend was accepted in part
           or in full: a `Return` root for `accepted Spend x ratio`, same
           instrument, same channel, same tick.

        Share that falls on a channel which does not accept the instrument
        generates no intent and is not redistributed.
        """
        vendors = self.model.vendors
        ratio = float(self.refund_to_purchase_ratio)
        for link in self._active_links():
            instrument_class = self._instrument_class(link.vendor_id, link.product_id)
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
                        ch_vendor=ch_vendor,
                        ch_product_id=ch_product_id,
                        instrument=(link.vendor_id, link.product_id),
                        requested_pop_count=active_count * share,
                        requested_txn=demand_txn * share,
                        requested_amt=demand_amt * share,
                        refund_ratio=ratio,
                    )

    def _spend_and_return(self, *, ch_vendor, ch_product_id: str,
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
        self._record(
            action_type="Transact",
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
        )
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
        self._record(
            action_type="Transact",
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
        )

    # ------------------------------------------------------------------ snapshot

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Emit pop snapshot per spec 40/52 numeric typing, with `channel_links`
        next to `product_links` (spec 52 §Channel-directed spend fields) and the
        Stage 3 fields: `own_funds`, and per link the instrument balance,
        available balance, held amount and funding parameters."""
        links = [
            {
                "vendor_id": link.vendor_id,
                "product_id": link.product_id,
                "known": link.known,
                "onboarded_count": round_count(link.onboarded_count, count_mode),
                "instrument_balance": round_amount(
                    self.instrument_balance(link.vendor_id, link.product_id), amount_scale_dp, amount_mode),
                "available_balance": round_amount(
                    self.available_balance(link.vendor_id, link.product_id), amount_scale_dp, amount_mode),
                "held_amount": round_amount(
                    self.held_amount(link.vendor_id, link.product_id), amount_scale_dp, amount_mode),
                "load_target_amount": round_amount(link.load_target_amount, amount_scale_dp, amount_mode),
                "daily_load": link.daily_load,
                "daily_withdraw": link.daily_withdraw,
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
            "own_funds": round_amount(self.own_funds, amount_scale_dp, amount_mode),
            "daily_income": round_amount(self.daily_income, amount_scale_dp, amount_mode),
            "product_links": links,
            "channel_links": channel_links,
        }
