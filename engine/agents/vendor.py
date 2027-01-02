"""VendorAgent — Mesa agent that routes pop requests to owned product decision methods."""

from __future__ import annotations

import mesa

from engine.agents.product import (
    REASON_COUNTERPARTY_TX_DISABLED,
    REASON_NO_BALANCE_CONTAINER,
    GenericProduct,
    OnboardDecisionResult,
    SinkChannelProduct,
    TransactDecisionResult,
    build_product,
)
from engine.config.models import ISSUER_ROOT_INTENT_IDS, ControlDefaultsConfig, VendorAgentConfig
from engine.pipeline.intents import IntentContext


REASON_VENDOR_NOT_OPERATIONAL = "VENDOR_NOT_OPERATIONAL"
REASON_PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"
REASON_INSTRUMENT_NOT_FOUND = "INSTRUMENT_NOT_FOUND"
# Spec 31 §Stage 5: a `Load` is addressed to the funding rail bound on the
# instrument; a rail that is not that product refuses it.
REASON_NOT_FUNDING_RAIL = "NOT_FUNDING_RAIL_OF_INSTRUMENT"


class VendorAgent(mesa.Agent):
    def __init__(
        self,
        model: mesa.Model,
        cfg: VendorAgentConfig,
        defaults: ControlDefaultsConfig,
    ) -> None:
        super().__init__(model)
        self.vendor_id = cfg.vendor_id
        self.vendor_label = cfg.vendor_label
        self.operational = cfg.operational
        self.region_id = cfg.region_id  # v2 foundations: drives calendar lookup
        self.products: dict[str, GenericProduct] = {
            p.product_id: build_product(
                p,
                cfg.vendor_id,
                defaults.accepting_onboard,
                defaults.accepting_transact,
            )
            for p in cfg.products
        }

    # ------------------------------------------------------------------ Mesa tick entrypoints

    def Onboard(self) -> None:
        pass

    def Transact(self) -> None:
        """Spec 31 §Stage 2 §VendorAgent: for each owned channel product, in
        sorted `product_id` order, submit the clearings that are due. Vendors
        run before any Pop (spec 30 §Tick order), so a clearing settles before
        the same tick's new authorizations. This is not intent generation in
        the sense of ADR-0003: a clearing is a derivative of a root a Pop
        emitted."""
        executor = self._executor()
        tick_id = executor.current_tick_id()
        for product_id in sorted(self.products.keys()):
            product = self.products[product_id]
            if not isinstance(product, SinkChannelProduct):
                continue
            product.submit_due_clearings(
                tick_id,
                lambda auth, _p=product: executor.route_clearing(self, _p, auth),
            )

    def _executor(self):
        executor = getattr(self.model, "pipeline_executor", None)
        if executor is None:
            raise RuntimeError(
                "PaymentsMogulModel.pipeline_executor is not set; the engine wires a "
                "PipelineExecutor for every config (ADR-0005)"
            )
        return executor

    # ------------------------------------------------------------------ gates

    def gate_reason(self) -> str | None:
        """Vendor-level gate honored at every hop (spec 31 §Control gates)."""
        if not self.operational:
            return REASON_VENDOR_NOT_OPERATIONAL
        return None

    # ------------------------------------------------------------------ Pop requests

    def handle_onboard_from_pop(
        self,
        pop_id: str,
        product_id: str,
        intent_id: str,
        requested_pop_count: float,
    ) -> OnboardDecisionResult:
        """Spec 31 §Stage 3 §VendorAgent `HandleOnboardFromPop`: `Onboard` is
        a Pop-emitted root addressed to the instrument. Its count is
        population and its amount zero; the accepted count is the accepted
        quantity for the whole synchronous path."""
        product = self.products.get(product_id)
        if product is None:
            return OnboardDecisionResult(0.0, requested_pop_count, REASON_PRODUCT_NOT_FOUND)
        rejection = product.pop_root_rejection(intent_id, product.product_class)
        if rejection is not None:
            return OnboardDecisionResult(0.0, requested_pop_count, rejection)
        result = self._route_issuer_root(pop_id, product, intent_id,
                                         requested_txn_count=requested_pop_count,
                                         requested_total_amount=0.0)
        return OnboardDecisionResult(
            result.successful_txn_count, result.failed_txn_count, result.reason_code)

    def handle_transact_from_pop(
        self,
        pop_id: str,
        product_id: str,
        intent_id: str,
        instrument: tuple[str, str],
        requested_pop_count: float,
        requested_txn_count: float,
        requested_total_amount: float,
        need: tuple[str, str, str] | None = None,
    ) -> TransactDecisionResult:
        """Spec 31 §VendorAgent (channel-directed).

        `product_id` is the product the Pop addresses: a channel for `Spend`
        / `Return`, the instrument itself for `Withdraw` (Stage 3), the
        instrument's funding rail for `Load` (Stage 5). `intent_id` is the
        Pop-emitted root id, `instrument` the `(vendor_id, product_id)` the
        Pop pays with, `need` the `(geography, category, presence)` of a
        `Spend` / `Return` (Stage 5). Returns the accepted quantity for the
        whole synchronous path (spec 33 §Acceptance ratio): under
        `dual_message` that is the authorized quantity.
        """
        product = self.products.get(product_id)
        if product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_PRODUCT_NOT_FOUND
            )
        pattern = getattr(product, "message_pattern", None)
        if intent_id == "Load":
            return self._route_load(pop_id, product, instrument,
                                    requested_txn_count, requested_total_amount)
        if intent_id in ISSUER_ROOT_INTENT_IDS:
            rejection = product.pop_root_rejection(intent_id, product.product_class)
            if rejection is not None:
                return TransactDecisionResult.rejected(
                    requested_txn_count, requested_total_amount, rejection
                )
            return self._route_issuer_root(pop_id, product, intent_id,
                                           requested_txn_count, requested_total_amount)
        inst_vendor_id, inst_product_id = instrument
        inst_vendor = self.model.vendors.get(inst_vendor_id)
        inst_product = inst_vendor.products.get(inst_product_id) if inst_vendor else None
        if inst_product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_INSTRUMENT_NOT_FOUND, pattern
            )
        rejection = product.pop_root_rejection(intent_id, inst_product.product_class)
        if rejection is not None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, rejection, pattern
            )

        ctx = IntentContext(
            root_kind=intent_id,
            pop_id=pop_id,
            instrument_vendor_id=inst_vendor_id,
            instrument_product_id=inst_product_id,
            origin_vendor_id=self.vendor_id,
            origin_product_id=product_id,
            geography=need[0] if need else None,
            category=need[1] if need else None,
            presence=need[2] if need else None,
        )
        # The whole synchronous route is resolved inside this call (spec 30
        # §Tick order for channel-directed spend). Without an executable
        # pipeline the executor treats the channel as the terminal for every
        # root (spec 33 §Chained routing) and emits no pipeline events.
        return self._executor().route_root(
            origin_vendor=self,
            origin_product=product,
            ctx=ctx,
            requested_txn_count=requested_txn_count,
            requested_total_amount=requested_total_amount,
        )

    def _route_load(self, pop_id: str, rail: GenericProduct, instrument: tuple[str, str],
                    requested_txn_count: float,
                    requested_total_amount: float) -> TransactDecisionResult:
        """Spec 33 §Stage 5 / §Money storage: a `Load` is addressed to the
        Pop's custodian when it has one, else to the instrument's funding
        rail (`rail` is the addressed product either way). It is the origin;
        the instrument is named in the context
        so the rail's rules can bill it and name it as a settlement party.
        The Pop is debtor to the rail for the accepted amount; the instrument
        balance does not move here."""
        inst_vendor_id, inst_product_id = instrument
        inst_vendor = self.model.vendors.get(inst_vendor_id)
        inst_product = inst_vendor.products.get(inst_product_id) if inst_vendor else None
        if inst_product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_INSTRUMENT_NOT_FOUND)
        # Spec 33 §Money storage: a banked Pop addresses the Load to its
        # custodian, which forwards `Load-Funding` to the rail; an unbanked
        # Pop addresses the instrument's rail itself.
        pop = self.model.pops.get(pop_id)
        pop_custodian = getattr(pop, "custodian", None)
        if pop_custodian is not None:
            addressed_ok = rail.is_custodian and pop_custodian == (self.vendor_id, rail.product_id)
        else:
            addressed_ok = inst_product.bound_product_id("funding_rail_product") == rail.product_id
        if not addressed_ok:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_NOT_FUNDING_RAIL)
        # Spec 33 §Stage 5 (ADR-0005 decision 46): the Load is rejected, and no
        # demand accrues, when the instrument cannot take it: its issuer is
        # not operational, it is not accepting transact, or it has no balance
        # container. The rail's own gates apply on the route below.
        issuer_gate = inst_vendor.gate_reason()
        if issuer_gate is not None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, issuer_gate)
        product_gate = inst_product.gate_reason()
        if product_gate is not None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, product_gate)
        if not inst_product.has_balance_container:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_NO_BALANCE_CONTAINER)
        # Spec 31 §Non-payment consequences: at the instrument the counterparty
        # of a `Load` is the Pop; an instrument that has closed its gate for
        # the Pop does not take the load.
        if inst_product.is_tx_disabled(pop_id):
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_COUNTERPARTY_TX_DISABLED)
        ctx = IntentContext(
            root_kind="Load",
            pop_id=pop_id,
            instrument_vendor_id=inst_vendor_id,
            instrument_product_id=inst_product_id,
            origin_vendor_id=self.vendor_id,
            origin_product_id=rail.product_id,
        )
        return self._executor().route_root(
            origin_vendor=self,
            origin_product=rail,
            ctx=ctx,
            requested_txn_count=requested_txn_count,
            requested_total_amount=requested_total_amount,
        )

    def _issuer_root_ctx(self, pop_id: str, product: GenericProduct,
                         intent_id: str) -> IntentContext:
        """Spec 33 §Stage 3 §Issuer-directed roots: `instrument` and `origin`
        are both the addressed instrument product; `message_kind` is absent."""
        return IntentContext(
            root_kind=intent_id,
            pop_id=pop_id,
            instrument_vendor_id=self.vendor_id,
            instrument_product_id=product.product_id,
            origin_vendor_id=self.vendor_id,
            origin_product_id=product.product_id,
        )

    def _route_issuer_root(self, pop_id: str, product: GenericProduct, intent_id: str,
                           requested_txn_count: float,
                           requested_total_amount: float) -> TransactDecisionResult:
        return self._executor().route_root(
            origin_vendor=self,
            origin_product=product,
            ctx=self._issuer_root_ctx(pop_id, product, intent_id),
            requested_txn_count=requested_txn_count,
            requested_total_amount=requested_total_amount,
        )

    def quote_withdraw_fees(self, pop_id: str, product_id: str,
                            requested_txn_count: float,
                            requested_total_amount: float) -> float:
        """Spec 31 §VendorAgent `QuoteWithdrawFees` (ADR-0008 decision 105):
        the total of the fees that accepting a `Withdraw` of this count and
        amount would take from the Pop's `customer_funds` row at the
        instrument `product_id`, priced by the pipeline as the acceptance
        check prices them, with every gate on the synchronous route read as
        open. Read-only: no state changes, no event, no draw. A product
        that takes no `Withdraw` from a Pop takes no fee for one."""
        product = self.products.get(product_id)
        if product is None or product.pop_root_rejection(
                "Withdraw", product.product_class) is not None:
            return 0.0
        return self._executor().quote_withdraw_fees(
            origin_vendor=self,
            origin_product=product,
            ctx=self._issuer_root_ctx(pop_id, product, "Withdraw"),
            requested_txn_count=requested_txn_count,
            requested_total_amount=requested_total_amount,
        )

    def snapshot(self,
                 count_mode: str = "half_up",
                 amount_scale_dp: int = 2,
                 amount_mode: str = "half_up") -> dict:
        return {
            "vendor_id": self.vendor_id,
            "vendor_label": self.vendor_label,
            "operational": self.operational,
            "products": {
                pid: p.snapshot(count_mode, amount_scale_dp, amount_mode)
                for pid, p in self.products.items()
            },
        }
