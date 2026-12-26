"""VendorAgent — Mesa agent that routes pop requests to owned product decision methods."""

from __future__ import annotations

import mesa

from engine.agents.product import (
    GenericProduct,
    OnboardDecisionResult,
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

    # Mesa tick entrypoints — noop for VendorAgent in Stage 1 (Stage 2 adds
    # clearing submission in Transact()).
    def Onboard(self) -> None:
        pass

    def Transact(self) -> None:
        pass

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
        """Spec 31 §VendorAgent (channel-directed).

        `product_id` is the channel the Pop addresses, `intent_id` the
        Pop-emitted root id (`Spend` / `Return`), `instrument` the
        `(vendor_id, product_id)` the Pop pays with. Returns the accepted
        quantity for the whole synchronous path (spec 33 §Acceptance ratio).
        """
        product = self.products.get(product_id)
        if product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_PRODUCT_NOT_FOUND
            )
        inst_vendor_id, inst_product_id = instrument
        inst_vendor = self.model.vendors.get(inst_vendor_id)
        inst_product = inst_vendor.products.get(inst_product_id) if inst_vendor else None
        if inst_product is None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, REASON_INSTRUMENT_NOT_FOUND
            )
        rejection = product.pop_root_rejection(intent_id, inst_product.product_class)
        if rejection is not None:
            return TransactDecisionResult.rejected(
                requested_txn_count, requested_total_amount, rejection
            )

        ctx = IntentContext(
            root_kind=intent_id,
            pop_id=pop_id,
            instrument_vendor_id=inst_vendor_id,
            instrument_product_id=inst_product_id,
            origin_vendor_id=self.vendor_id,
            origin_product_id=product_id,
        )

        executor = getattr(self.model, "pipeline_executor", None)
        if executor is not None and executor.is_runtime:
            # The whole synchronous route is resolved inside this call
            # (spec 30 §Tick order for channel-directed spend).
            return executor.route_root(
                origin_vendor=self,
                origin_product=product,
                ctx=ctx,
                requested_txn_count=requested_txn_count,
                requested_total_amount=requested_total_amount,
            )

        # Spec 33 §Chained routing: without an executable pipeline the channel
        # is the terminal for every Spend / Return. The channel records the
        # accepted quantity; the instrument product records nothing. The
        # vendor gate is honored here; with an executor it is evaluated as the
        # first step of the path so the rejected root is still observable.
        reason = self.gate_reason()
        if reason is not None:
            return TransactDecisionResult.rejected(requested_txn_count, requested_total_amount, reason)
        ratio, reason = product.own_ratio(ctx, self.model.random)
        if ratio <= 0.0:
            return TransactDecisionResult.rejected(requested_txn_count, requested_total_amount, reason)
        accepted_count = float(requested_txn_count) * ratio
        accepted_amount = float(requested_total_amount) * ratio
        product.commit_transact(ctx, accepted_count, accepted_amount)
        return TransactDecisionResult(
            accepted_count,
            float(requested_txn_count) - accepted_count,
            accepted_amount,
            float(requested_total_amount) - accepted_amount,
            "OK",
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
