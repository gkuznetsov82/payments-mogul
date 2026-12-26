"""VendorAgent — Mesa agent that routes pop requests to owned product decision methods."""

from __future__ import annotations

import mesa

from engine.agents.product import (
    GenericProduct,
    OnboardDecisionResult,
    SinkChannelProduct,
    TransactDecisionResult,
    build_product,
)
from engine.config.models import ControlDefaultsConfig, VendorAgentConfig
from engine.pipeline.intents import IntentContext


REASON_VENDOR_NOT_OPERATIONAL = "VENDOR_NOT_OPERATIONAL"
REASON_PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"
REASON_INSTRUMENT_NOT_FOUND = "INSTRUMENT_NOT_FOUND"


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
        requested_pop_count: float,
    ) -> OnboardDecisionResult:
        if not self.operational:
            return OnboardDecisionResult(0.0, requested_pop_count, REASON_VENDOR_NOT_OPERATIONAL)
        product = self.products.get(product_id)
        if product is None:
            return OnboardDecisionResult(0.0, requested_pop_count, REASON_PRODUCT_NOT_FOUND)
        return product.onboard_product(pop_id, requested_pop_count, self.model.random)

    def handle_transact_from_pop(
        self,
        pop_id: str,
        product_id: str,
        intent_id: str,
        instrument: tuple[str, str],
        requested_pop_count: float,
        requested_txn_count: float,
        requested_total_amount: float,
    ) -> TransactDecisionResult:
        """Spec 31 §VendorAgent (channel-directed), unchanged signature in
        Stage 2.

        `product_id` is the channel the Pop addresses, `intent_id` the
        Pop-emitted root id (`Spend` / `Return`), `instrument` the
        `(vendor_id, product_id)` the Pop pays with. Returns the accepted
        quantity for the whole synchronous path (spec 33 §Acceptance ratio):
        under `dual_message` that is the authorized quantity.
        """
        product = self.products.get(product_id)
        if product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_PRODUCT_NOT_FOUND
            )
        pattern = getattr(product, "message_pattern", None)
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
