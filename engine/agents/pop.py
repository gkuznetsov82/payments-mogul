"""GenericPop — Mesa agent representing a stock-flow pop segment (spec 31,
ADR-0003, ADR-0005 §GenericPop (channel-directed), §Stage 3 and §Stage 5
contracts).

The Pop is the sole generator of root intents (ADR-0003). It emits five
roots: `Onboard` in `Onboard()`; `Load`, `Spend`, `Return` and `Withdraw` in
`Transact()`, in that order. Its **own funds** are the balance of a built-in
container (spec 33 §Stage 5); its **instrument balance** per link is observed
at the issuer and never stored here (spec 32 §Consumer funds).

Stage 5 (share of wallet, ADR-0005 decisions 31–44):

- A Pop may be onboarded to several instruments at once; each link's
  `onboarded_count` is limited by `pop_count` on its own. Exclusive
  onboarding and `MAL` mass are retired.
- Spending needs decide what people pay for; loaded funds decide which
  instrument pays. Each need is split across instruments and `MAL` in
  proportion to funds, so its category mix is preserved.
- A `Load` is addressed to the instrument's funding rail and settles through
  settlement demands; the instrument balance rises only once the rail has
  paid the issuer, in the post-step pass. `Spend` reads the balance as it
  stands.
- Per link, onboarded mass splits into active and dormant by `daily_attrition`.
- `MAL` absorption is a settlement demand from the Pop to `MAL`.
"""

from __future__ import annotations

from dataclasses import dataclass

import mesa

from engine.agents.mal import ABSORB_INTENT_KIND, REASON_OK_MAL_ABSORBED
from engine.agents.product import balance_covers, floor_amount
from engine.config.models import FUNDING_RAIL_ROLE, PopConfig, SpendingNeedConfig
from engine.numeric import round_amount, round_count


def _monthly_share(times_per_month: float) -> float:
    """Spec 31 §Stage 3 / spec 32 (ADR-0005 decision 47): the share of the
    active mass that acts on one tick when it acts `times_per_month` times
    per 30 ticks: `min(1, times / 30)`."""
    return min(1.0, max(0.0, float(times_per_month)) / 30.0)


@dataclass
class ProductLinkState:
    """An instrument the Pop holds (spec 31: `products` means instruments held),
    with the Stage 3 funding parameters and the Stage 5 stocks of the link."""
    vendor_id: str
    product_id: str
    known: bool
    onboarded_count: float
    load_target_amount: float = 0.0
    # Spec 31 §Stage 3 (ADR-0005 decision 47): times per 30 ticks; the share
    # of the active mass that loads / withdraws on a tick is `min(1, times / 30)`.
    loads_per_month: float = 0.0
    withdraws_per_month: float = 0.0
    daily_attrition: float = 0.0
    # Spec 31 §Stage 5: onboarded = active + dormant. Only active mass transacts.
    active_count: float = 0.0
    dormant_count: float = 0.0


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
    vendor_id: str        # Spend / Return: the channel's vendor; Load: the rail's;
                          # Onboard / Withdraw: the instrument's; `mal_id` for absorbed spend
    product_id: str | None  # the addressed product; None for MAL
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
    # Spec 52 §Stage 5: the spending need of a Spend / Return, and of an
    # absorbed need; absent on a funds-share absorption that covers several.
    geography: str | None = None
    category: str | None = None
    presence: str | None = None

    def as_dict(self,
                count_mode: str = "half_up",
                amount_scale_dp: int = 2,
                amount_mode: str = "half_up") -> dict:
        """Emit outcome per spec 40/51/52 numeric typing: counts as integers,
        amounts scaled to configured decimal places. An absorbed-spend outcome
        (spec 52 §Stage 4) carries `product_id` null and no instrument fields."""
        out = {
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
        }
        if self.intent_kind != ABSORB_INTENT_KIND:
            out["instrument_vendor_id"] = self.instrument_vendor_id
            out["instrument_product_id"] = self.instrument_product_id
            out["message_pattern"] = self.message_pattern
        if self.category is not None:
            out["geography"] = self.geography
            out["category"] = self.category
            out["presence"] = self.presence
        return out


class GenericPop(mesa.Agent):
    def __init__(self, model: mesa.Model, cfg: PopConfig) -> None:
        super().__init__(model)
        self.pop_id = cfg.pop_id
        self.pop_label = cfg.pop_label
        self.pop_count = cfg.pop_count
        self.daily_onboard = cfg.daily_onboard
        self.daily_active = cfg.daily_active
        self.daily_transact_amount = cfg.daily_transact_amount
        # Spec 31 §Stage 5 §Spending needs, in authored order.
        self.spending_needs: list[SpendingNeedConfig] = list(cfg.spending_needs)
        # Spec 31 §Pop config + ADR-0003 §3: `Return` generation is a Pop-owned
        # behavior knob: share of the accepted `Spend` per instrument and
        # channel pair, same tick.
        self.refund_to_purchase_ratio = cfg.refund_to_purchase_ratio
        # Spec 31 §Money storage (ADR-0008): own funds are cash-in-hand (the
        # built-in container `pop_cash`) plus the Pop's claim at its custodian.
        # The executor registers both and binds them here. `cash_share` splits
        # the opening amount and each tick's income between the two.
        self.daily_income: float = float(cfg.own_funds.daily_income)
        self.opening_own_funds: float = float(cfg.pop_count) * float(cfg.own_funds.opening_amount)
        self.cash_share: float = cfg.own_funds.effective_cash_share
        self.opening_cash: float = self.opening_own_funds * self.cash_share
        bound = cfg.own_funds.custodian_product
        self.custodian: tuple[str, str] | None = (
            (bound.vendor_id, bound.product_id) if bound is not None else None)
        self.claim_ref: str = cfg.own_funds.claim_ref
        self._funds_store = None
        self._funds_ref: str | None = None
        self._claim = None
        self.last_income: float = 0.0
        sim = getattr(model, "cfg", None)
        self._amount_scale_dp: int = int(sim.simulation.amount_scale_dp) if sim is not None else 2
        # Spec 52 §Stage 5: the funds split used for the committed tick's
        # allocation: W, F, and B_i per instrument link.
        self.last_wallet: dict = {"W": 0.0, "F": 0.0, "balances": {}}
        # Pieces MAL absorbs this tick: (need or None, count, amount).
        self._mal_pieces: list[tuple[SpendingNeedConfig | None, float, float]] = []
        # Instruments held: vendor_id -> product_id -> ProductLinkState
        self.products: dict[str, dict[str, ProductLinkState]] = {}
        for link in cfg.product_links:
            self.products.setdefault(link.vendor_id, {})[link.product_id] = ProductLinkState(
                vendor_id=link.vendor_id,
                product_id=link.product_id,
                known=link.known,
                onboarded_count=link.onboarded_count,
                load_target_amount=float(link.load_target_amount),
                loads_per_month=float(link.loads_per_month),
                withdraws_per_month=float(link.withdraws_per_month),
                daily_attrition=float(link.daily_attrition),
                # Spec 31 §Stage 5: active starts equal to onboarded_count.
                active_count=float(link.onboarded_count),
                dormant_count=0.0,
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

    # ------------------------------------------------------------------ own funds (Stage 5)

    def bind_funds_store(self, store, container_ref: str, claim=None) -> None:
        """Called by the executor once the Pop's cash container is registered.
        `claim` is the Pop's deposit row at its custodian (with the custodian
        cash behind it), or None for an unbanked Pop."""
        self._funds_store = store
        self._funds_ref = container_ref
        self._claim = claim

    @property
    def cash_in_hand(self) -> float:
        """Spec 31 §Money storage: the balance of `pop_cash`."""
        if self._funds_store is None:
            return self.opening_cash
        return float(self._funds_store.balance(self.pop_id, self._funds_ref))

    @property
    def bank_claim(self) -> float:
        """The Pop's claim at its custodian; zero for an unbanked Pop."""
        if self._funds_store is None or self._claim is None:
            return 0.0
        return float(self._funds_store.balance(*self._claim.key))

    @property
    def own_funds(self) -> float:
        """Spec 32 §Money storage: cash-in-hand plus the claim."""
        if self._funds_store is None:
            return self.opening_own_funds
        return self.cash_in_hand + self.bank_claim

    def _executor(self):
        return getattr(self.model, "pipeline_executor", None)

    def _reserved_own_funds(self) -> float:
        """ADR-0005 decision 43: own funds promised to unpaid settlement
        demands of which the Pop is debtor."""
        executor = self._executor()
        return float(executor.reserved_for_pop(self.pop_id)) if executor is not None else 0.0

    def unreserved_own_funds(self) -> float:
        """`F`: own funds the Pop can pay from, minus the reserved amount,
        never negative. The claim counts only while its custodian can act
        (spec 31 §Custody, ADR-0008 decision 67); cash always does."""
        payable = self.own_funds
        if self._claim is not None:
            executor = self._executor()
            if executor is not None and not executor.pop_claim_payable(self.pop_id):
                payable = self.cash_in_hand
        return max(0.0, payable - self._reserved_own_funds())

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
        """Spec 33 §Available balance, read from the issuer (the Pop's
        `customer_funds` ledger row − open authorization holds)."""
        product = self._instrument_product(vendor_id, product_id)
        reader = getattr(product, "available_balance", None)
        return float(reader(self.pop_id)) if reader is not None else 0.0

    def held_amount(self, vendor_id: str, product_id: str) -> float:
        product = self._instrument_product(vendor_id, product_id)
        reader = getattr(product, "held_for_pop", None)
        return float(reader(self.pop_id)) if reader is not None else 0.0

    def _funding_rail(self, link: ProductLinkState) -> tuple[str, str] | None:
        """Spec 40 §Stage 5: the `(vendor_id, product_id)` of the funding rail
        bound as `funding_rail_product` on the instrument, if any."""
        product = self._instrument_product(link.vendor_id, link.product_id)
        rail_pid = product.bound_product_id(FUNDING_RAIL_ROLE) if product is not None else None
        if not rail_pid:
            return None
        for vendor_id in sorted(self.model.vendors.keys()):
            if rail_pid in self.model.vendors[vendor_id].products:
                return (vendor_id, rail_pid)
        return None

    def _known_links(self) -> list[ProductLinkState]:
        """Known instrument links whose vendor exists, in sorted order."""
        out: list[ProductLinkState] = []
        for vendor_id in sorted(self.products.keys()):
            if vendor_id not in self.model.vendors:
                continue
            for product_id in sorted(self.products[vendor_id].keys()):
                link = self.products[vendor_id][product_id]
                if link.known:
                    out.append(link)
        return out

    def _active_links(self) -> list[ProductLinkState]:
        """Known links with active (transacting) mass (spec 31 §Stage 5)."""
        return [l for l in self._known_links() if l.active_count > 0]

    @property
    def resolved_count(self) -> float:
        """`Σ onboarded_count` over every instrument link. With multi-provider
        onboarding this may exceed `pop_count`."""
        return sum(link.onboarded_count
                   for products in self.products.values()
                   for link in products.values())

    def _record(self, **kwargs) -> None:
        self.model.record_outcome(ActionOutcome(tick_id=self.model.steps, pop_id=self.pop_id, **kwargs))

    # ------------------------------------------------------------------ Onboard

    def Onboard(self) -> None:
        """Mesa step entrypoint (spec 31 §Stage 3 and §Stage 5 §GenericPop
        `Onboard()`): one `Onboard` root per known instrument link, addressed
        to the instrument and resolved along its route inside the call.

        Stock-flow contract (spec 31-agents §pops, spec 40 §pops):
        - `daily_onboard` is the share of `pop_count` attempting per tick, per link.
        - Requests are limited **per link** to `pop_count − onboarded_count`
          (ADR-0005 decision 7, end state): a Pop can be fully onboarded to
          several instruments at once.
        - Rejected mass is not offboarded (decision 36): it stays outside
          `onboarded_count` and may apply again in a later tick.
        - Nothing lowers `onboarded_count` (decision 27). Accepted mass joins
          the active stock of the link (decision 35).
        """
        vendors = self.model.vendors
        for link in self._known_links():
            remaining = max(0.0, float(self.pop_count) - link.onboarded_count)
            requested = min(self.pop_count * self.daily_onboard, remaining)
            if requested <= 0:
                continue
            vendor = vendors[link.vendor_id]
            result = vendor.handle_onboard_from_pop(self.pop_id, link.product_id, "Onboard", requested)
            # accepted <= requested <= remaining; the min only absorbs float noise.
            accepted = min(result.accepted_pop_count, remaining)
            link.onboarded_count += accepted
            link.active_count += accepted
            self._record(
                action_type="Onboard",
                vendor_id=link.vendor_id,
                product_id=link.product_id,
                status="accepted" if result.accepted_pop_count > 0 else "rejected",
                reason_code=result.reason_code,
                accepted_pop_count=result.accepted_pop_count,
                rejected_pop_count=result.rejected_pop_count,
                intent_kind="Onboard",
                instrument_vendor_id=link.vendor_id,
                instrument_product_id=link.product_id,
            )

    # ------------------------------------------------------------------ Transact

    def _channel_product(self, vendor_id: str, product_id: str):
        vendor = self.model.vendors.get(vendor_id)
        if vendor is None:
            return None
        return vendor.products.get(product_id)

    def _channel_accepts(self, vendor_id: str, product_id: str, instrument_class: str) -> bool:
        channel = self._channel_product(vendor_id, product_id)
        accepts = getattr(channel, "accepts_instrument_class", None)
        return bool(accepts is not None and accepts(instrument_class))

    def Transact(self) -> None:
        """Mesa step entrypoint (spec 31 §Stage 5 §GenericPop), in this fixed
        order (spec 30 §Tick order, ADR-0005 §Staging):

        1. **Income.** The container is credited `pop_count × daily_income`.
        2. **Load pass.** For each instrument link with active stock, a `Load`
           addressed to the instrument's funding rail for the gap to the
           target balance × the loading share `min(1, loads_per_month / 30)`
           (decision 47); the loads of the tick are scaled by one factor so
           that together they never exceed the own funds not reserved by
           unpaid demands. An accepted `Load` does not raise the balance: the
           rail and the issuer settle in the post-step pass.
        3. **Spend pass.** For each spending need, the funds split across
           instruments and `MAL`; `Spend` and `Return` per instrument and
           matching channel; the needs no channel serves go to `MAL`.
        4. **Withdraw pass.** For each active link with `withdraws_per_month > 0`,
           a `Withdraw` to the issuer for available balance × the withdrawing
           share `min(1, withdraws_per_month / 30)`, capped at the largest
           amount for which that amount plus the fees taken from the same
           `customer_funds` row fit in available balance (ADR-0008
           decision 105).
        5. **Attrition.** Active mass moves to dormant by `daily_attrition`.
        6. **MAL pass.** The absorbed pieces, capped by the unreserved own
           funds, are handed to `MarketAtLarge.AbsorbFromPop` and accrue the
           built-in demand `sd_mal_absorb` (paid in the post-step pass).

        ADR-0003 + ADR-0005: the Pop is the SOLE generator of root intents. It
        decides that a spend exists, its count and amount, the instrument used
        and the channel addressed. A Pop never calls the instrument product for
        spend, and never calls a channel for `Load` or `Withdraw`.
        """
        self._income()
        self._load_pass()
        self._spend_pass()
        self._withdraw_pass()
        self._attrition_pass()
        self._mal_pass()

    def _income(self) -> None:
        """Income is credited from outside the model: the cash share to
        `pop_cash`, the rest to the claim and to the custodian cash behind it
        (spec 31 §Money storage). An unbanked Pop takes all of it as cash."""
        self.last_income = float(self.pop_count) * self.daily_income
        if self._funds_store is None or self.last_income <= 0:
            return
        to_cash = self.last_income if self._claim is None else self.last_income * self.cash_share
        to_claim = self.last_income - to_cash
        if to_cash:
            self._funds_store.adjust(self.pop_id, self._funds_ref, to_cash)
        if to_claim:
            claim = self._claim
            self._funds_store.adjust(claim.product_id, claim.container_ref, to_claim,
                                     holder_id=claim.holder_id, claim_ref=claim.claim_ref)
            if claim.backing is not None:
                self._funds_store.adjust(claim.backing[0], claim.backing[1], to_claim)

    # ------------------------------------------------------------------ load

    def _load_pass(self) -> None:
        requests: list[tuple[ProductLinkState, tuple[str, str], float, float]] = []
        for link in self._active_links():
            share = _monthly_share(link.loads_per_month)
            if share <= 0 or link.load_target_amount <= 0:
                continue
            rail = self._funding_rail(link)
            if rail is None:
                # No rail bound on the instrument: nothing to address the Load
                # to (E_FUNDING_RAIL_UNBOUND covers instruments with a balance).
                continue
            available = self.available_balance(link.vendor_id, link.product_id)
            # Spec 31 §Stage 5: `onboarded_count` sizes the target; only active
            # mass loads.
            gap = max(0.0, link.onboarded_count * link.load_target_amount - available)
            amount = gap * share
            count = link.active_count * share
            if amount <= 0:
                continue
            requests.append((link, rail, count, amount))
        if not requests:
            return
        total = sum(amount for _, _, _, amount in requests)
        # Spec 31 §Stage 5 Load pass: scaled to own funds not reserved by
        # unpaid demands of which the Pop is debtor (decision 43).
        limit = self.unreserved_own_funds()
        scale = 1.0
        if total > limit:
            scale = (limit / total) if total > 0 else 0.0
        for link, rail, count, amount in requests:
            # Floor to the amount scale so the loads of a tick, once rounded
            # for emission, never add up to more than the limit.
            amount = floor_amount(amount * scale, self._amount_scale_dp)
            count = count * scale
            if amount <= 0:
                continue
            self._rail_root(link, rail, count, amount)

    def _rail_root(self, link: ProductLinkState, rail: tuple[str, str], count: float, amount: float) -> None:
        """Spec 31 §Money storage: a banked Pop addresses `Load` to its
        custodian, which forwards `Load-Funding` to the instrument's rail; an
        unbanked Pop addresses it to the rail. The instrument is in the
        context. The outcome names the addressed product as `vendor_id` /
        `product_id` (spec 52 §Money storage)."""
        rail_vendor_id, rail_product_id = self.custodian or rail
        vendor = self.model.vendors.get(rail_vendor_id)
        if vendor is None:
            return
        result = vendor.handle_transact_from_pop(
            self.pop_id, rail_product_id, "Load", (link.vendor_id, link.product_id),
            count, count, amount,
        )
        self._record(
            action_type="Transact",
            vendor_id=rail_vendor_id,
            product_id=rail_product_id,
            status="success" if result.successful_txn_count > 0 else "failure",
            reason_code=result.reason_code,
            successful_txn_count=result.successful_txn_count,
            failed_txn_count=result.failed_txn_count,
            successful_total_amount=result.successful_total_amount,
            failed_total_amount=result.failed_total_amount,
            intent_kind="Load",
            instrument_vendor_id=link.vendor_id,
            instrument_product_id=link.product_id,
            message_pattern=result.message_pattern,
        )

    # ------------------------------------------------------------------ withdraw + attrition

    def _withdraw_pass(self) -> None:
        for link in self._active_links():
            share = _monthly_share(link.withdraws_per_month)
            if share <= 0:
                continue
            available = self.available_balance(link.vendor_id, link.product_id)
            amount = floor_amount(available * share, self._amount_scale_dp)
            count = link.active_count * share
            if amount > 0:
                amount = self._withdraw_leaving_room_for_fees(link, count, amount, available)
            if amount <= 0:
                continue
            self._issuer_root("Withdraw", link, count, amount)

    def _withdraw_leaving_room_for_fees(self, link: ProductLinkState, count: float,
                                        amount: float, available: float) -> float:
        """Spec 31 §Withdraw pass, Room for fees (ADR-0008 decision 105). The
        Pop asks the issuer's vendor which fees a `Withdraw` of this count
        and amount would take from the same `customer_funds` row. When the
        amount plus those fees exceed the available balance, the Pop
        requests the largest smaller amount, in whole units of
        `amount_scale_dp`, for which the amount plus the fees quoted for it
        fit; `0` when no positive amount fits. A request that already fits
        is unchanged, and so is the count.

        The search is a bisection over whole units: it takes amount plus
        fees as not falling when the amount rises."""
        vendor = self.model.vendors.get(link.vendor_id)
        if vendor is None:
            return 0.0      # nobody to ask and nobody to send a `Withdraw` to

        def fits(candidate: float) -> bool:
            fees = vendor.quote_withdraw_fees(self.pop_id, link.product_id, count, candidate)
            return balance_covers(available, self._amount_scale_dp, candidate, fees)

        if fits(amount):
            return amount
        units_per_one = 10 ** self._amount_scale_dp
        low, high = 0, int(round(amount * units_per_one)) - 1   # whole units below the request
        while low < high:
            middle = (low + high + 1) // 2
            if fits(middle / units_per_one):
                low = middle
            else:
                high = middle - 1
        return low / units_per_one

    def _attrition_pass(self) -> None:
        """Spec 31 §Stage 5 (ADR-0005 decision 35): once per tick, after
        `Withdraw`, `active × daily_attrition` moves to dormant;
        `onboarded_count` does not change. No resurrection."""
        for link in self._known_links():
            if link.daily_attrition <= 0 or link.active_count <= 0:
                continue
            moved = link.active_count * link.daily_attrition
            link.active_count -= moved
            link.dormant_count += moved

    def _issuer_root(self, intent_id: str, link: ProductLinkState, count: float, amount: float) -> None:
        """`Withdraw` goes to the instrument's vendor with the instrument as
        both `product_id` and `instrument` (spec 31 §Stage 3, §Stage 5)."""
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

    # ------------------------------------------------------------------ spend (share of wallet)

    def _matching_channels(self, need: SpendingNeedConfig) -> list[ChannelLinkState]:
        """Known channel links whose channel serves the need, in sorted order."""
        out: list[ChannelLinkState] = []
        for ch_vendor_id in sorted(self.channels.keys()):
            if ch_vendor_id not in self.model.vendors:
                continue
            for ch_product_id in sorted(self.channels[ch_vendor_id].keys()):
                clink = self.channels[ch_vendor_id][ch_product_id]
                if not clink.known or clink.spend_share <= 0:
                    continue
                channel = self._channel_product(ch_vendor_id, ch_product_id)
                serves = getattr(channel, "serves", None)
                if serves is not None and serves(*need.key):
                    out.append(clink)
        return out

    def _spend_pass(self) -> None:
        """Spec 31 §Stage 5 §GenericPop, Spend after the Load pass:

        1. Needs are product-agnostic; an instrument pays only if its
           `active_count` is above zero.
        2. Per need: amount = `pop_count × daily_active × daily_transact_amount
           × share`; count = amount / `avg_ticket`.
        3. Funds over instruments with active mass: `B_i` the available
           balance, `F` the unreserved own funds, `W = Σ B_i + F`.
        4. `W` zero: nothing is spent.
        5. Each need is split by those funds: instrument `i` gets `need × B_i
           / W`, `MAL` gets `need × F / W`.
        6. The instrument's slice goes to the channels that serve the need
           and accept the instrument, split by `spend_share`; `Return`
           follows accepted `Spend` of the same need.
        7. A need no channel serves goes to `MAL` in full.
        The `MAL` pieces are capped and accrued in the MAL pass.
        """
        self._mal_pieces = []
        links = self._active_links()
        balances: dict[tuple[str, str], float] = {}
        for link in links:
            key = (link.vendor_id, link.product_id)
            balances[key] = max(0.0, self.available_balance(*key))
        F = self.unreserved_own_funds()
        W = sum(balances.values()) + F
        self.last_wallet = {"W": W, "F": F, "balances": balances}
        if W <= 0:
            return
        ratio = float(self.refund_to_purchase_ratio)
        funds_share_count = 0.0
        funds_share_amount = 0.0
        for need in self.spending_needs:
            amount = float(self.pop_count) * self.daily_active * self.daily_transact_amount * float(need.share)
            if amount <= 0:
                continue
            count = amount / float(need.avg_ticket)
            persons = float(self.pop_count) * self.daily_active * float(need.share)
            matching = self._matching_channels(need)
            if not matching:
                # Spec 31 §Stage 5 step 7: unmatched needs go to MAL in full.
                self._mal_pieces.append((need, count, amount))
                continue
            for link in links:
                key = (link.vendor_id, link.product_id)
                share_i = balances[key] / W
                if share_i <= 0:
                    continue
                instrument_class = self._instrument_class(*key)
                if instrument_class is None:
                    continue
                for clink in matching:
                    if not self._channel_accepts(clink.vendor_id, clink.product_id, instrument_class):
                        continue
                    factor = share_i * float(clink.spend_share)
                    self._spend_and_return(
                        ch_vendor=self.model.vendors[clink.vendor_id],
                        ch_product_id=clink.product_id,
                        instrument=key,
                        need=need,
                        requested_pop_count=persons * factor,
                        requested_txn=count * factor,
                        requested_amt=amount * factor,
                        refund_ratio=ratio,
                    )
            if F > 0:
                funds_share_count += count * F / W
                funds_share_amount += amount * F / W
        if funds_share_amount > 0:
            self._mal_pieces.append((None, funds_share_count, funds_share_amount))

    def _spend_and_return(self, *, ch_vendor, ch_product_id: str,
                          instrument: tuple[str, str], need: SpendingNeedConfig,
                          requested_pop_count: float,
                          requested_txn: float, requested_amt: float,
                          refund_ratio: float) -> None:
        inst_vendor_id, inst_product_id = instrument
        need_fields = dict(geography=need.geography, category=need.category, presence=need.presence)
        # Spend before Return for the same instrument and channel pair (spec 33
        # §Determinism).
        spend = ch_vendor.handle_transact_from_pop(
            self.pop_id, ch_product_id, "Spend", instrument,
            requested_pop_count, requested_txn, requested_amt, need=need.key,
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
            **need_fields,
        )
        if refund_ratio <= 0 or spend.successful_txn_count <= 0:
            return
        # Spec 31 §Stage 2 §GenericPop: the Return basis is the quantity the
        # channel returned — authorized under dual_message (known simplification).
        ret_txn = float(spend.successful_txn_count) * refund_ratio
        ret_amt = float(spend.successful_total_amount) * refund_ratio
        ret = ch_vendor.handle_transact_from_pop(
            self.pop_id, ch_product_id, "Return", instrument,
            requested_pop_count * refund_ratio, ret_txn, ret_amt, need=need.key,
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
            **need_fields,
        )

    # ------------------------------------------------------------------ MAL

    def _mal_pass(self) -> None:
        """Spec 31 §Stage 5 step 8: `MAL` absorbs `min(its total, F)`, the
        count scaled by the same factor; each piece (an unserved need, or the
        funds share of the matched needs) is one `action_outcome`
        (`intent_kind = Absorb`, reason `OK_MAL_ABSORBED`). The total accrues
        the built-in demand `sd_mal_absorb` (decision 42), paid from own
        funds in the post-step pass. A pass with nothing to absorb records
        nothing."""
        pieces = self._mal_pieces
        self._mal_pieces = []
        total = sum(amount for _, _, amount in pieces)
        if total <= 0:
            return
        F = self.unreserved_own_funds()
        factor = min(1.0, F / total)
        if factor <= 0:
            return
        mal = self.model.mal
        absorbed_txn = absorbed_amt = 0.0
        for need, count, amount in pieces:
            amt = amount * factor
            txn = count * factor
            if amt <= 0:
                continue
            absorbed_txn += txn
            absorbed_amt += amt
            mal.AbsorbFromPop(self.pop_id, txn, amt)
            self._record(
                action_type="Transact",
                vendor_id=mal.mal_id,
                product_id=None,
                status="success",
                reason_code=REASON_OK_MAL_ABSORBED,
                successful_txn_count=txn,
                successful_total_amount=amt,
                intent_kind=ABSORB_INTENT_KIND,
                geography=need.geography if need is not None else None,
                category=need.category if need is not None else None,
                presence=need.presence if need is not None else None,
            )
        executor = self._executor()
        if executor is not None and absorbed_amt > 0:
            executor.accrue_mal_absorption(self.pop_id, absorbed_txn, absorbed_amt)

    # ------------------------------------------------------------------ snapshot

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        """Emit pop snapshot per spec 40/52 numeric typing, with `channel_links`
        next to `product_links` (spec 52 §Channel-directed spend fields), the
        Stage 3 fields (`own_funds`, balances per link) and the Stage 5
        fields: `wallet_funds_total`, `mal_wallet_share`, and per link
        `wallet_share`, `active_count`, `dormant_count`."""
        W = float(self.last_wallet.get("W", 0.0))
        F = float(self.last_wallet.get("F", 0.0))
        balances = self.last_wallet.get("balances", {})
        links = []
        for products in self.products.values():
            for link in products.values():
                key = (link.vendor_id, link.product_id)
                onboarded = round_count(link.onboarded_count, count_mode)
                active = min(onboarded, round_count(link.active_count, count_mode))
                links.append({
                    "vendor_id": link.vendor_id,
                    "product_id": link.product_id,
                    "known": link.known,
                    "onboarded_count": onboarded,
                    # Spec 52 §Stage 5: onboarded = active + dormant on the wire too.
                    "active_count": active,
                    "dormant_count": onboarded - active,
                    "instrument_balance": round_amount(
                        self.instrument_balance(*key), amount_scale_dp, amount_mode),
                    "available_balance": round_amount(
                        self.available_balance(*key), amount_scale_dp, amount_mode),
                    "held_amount": round_amount(
                        self.held_amount(*key), amount_scale_dp, amount_mode),
                    "load_target_amount": round_amount(link.load_target_amount, amount_scale_dp, amount_mode),
                    "loads_per_month": link.loads_per_month,
                    "withdraws_per_month": link.withdraws_per_month,
                    "daily_attrition": link.daily_attrition,
                    "wallet_share": (balances.get(key, 0.0) / W) if W > 0 else 0.0,
                })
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
            # Spec 52 §Money storage: the two stocks of own funds.
            "cash_in_hand": round_amount(self.cash_in_hand, amount_scale_dp, amount_mode),
            "bank_claim": round_amount(self.bank_claim, amount_scale_dp, amount_mode),
            "custodian_vendor_id": self.custodian[0] if self.custodian else None,
            "custodian_product_id": self.custodian[1] if self.custodian else None,
            "cash_share": self.cash_share,
            "daily_income": round_amount(self.daily_income, amount_scale_dp, amount_mode),
            "wallet_funds_total": round_amount(W, amount_scale_dp, amount_mode),
            "mal_wallet_share": (F / W) if W > 0 else 0.0,
            "product_links": links,
            "channel_links": channel_links,
        }
