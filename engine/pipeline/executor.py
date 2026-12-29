"""Pipeline executor — v3_runtime semantics under ADR-0005 (Stages 1 and 2).

Routing (spec 33 §Channel-directed spend and chained routing) runs
synchronously inside the Pop's `Transact()` call: `route_root` turns a
Pop-emitted root (`Spend` / `Return`) into the channel's approval message
(spec 33 §Channel messages), evaluates the whole synchronous path of that
message depth-first, computes the acceptance ratio, then commits one accepted
quantity on every product of the path and runs each product's stages in
post-order. Fees, settlement demands, postings and transfers keep their v4
semantics (aggregated invoices by issue date, transfer-backed settlement,
operator holds and pay-now).

Stage 2 (spec 33 §Stage 2 — message patterns): at a `dual_message` channel the
approval message is an authorization that decides the root and moves no money;
the channel keeps an open authorization and `route_clearing` submits its
clearing chain `capture_delay_days` ticks later, from the vendor's
`Transact()`, before any Pop transacts. A clearing is stopped only by gates
and makes no pseudo-random draw.

Asynchronous legs carry their parent's accepted quantity, are emitted as
`pending` on the origin tick and resolve on or after their value date without
ever changing the already-resolved root.

Without an executable pipeline (`pipeline_schema_version != v3_runtime`, or no
`pipeline` section) the executor still runs: every product is the terminal for
every intent (spec 33 §Chained routing), and no pipeline event is emitted.

Stage 5 (spec 33 §Stage 5 §Settlement of funding and of MAL): the Pop and
`MAL` are settlement parties with built-in containers. `ctx.pop` resolves to
the Pop of a demand; a settlement demand id may trigger a later demand or an
asset-transfer rule, which run when that demand is `paid`; the post-step pass
repeats until no due payable demand remains (ADR-0005 decision 44).

Money storage (ADR-0008, spec 33 §Money storage): money is cash a holder
keeps, or a claim on a custodian. A claim is a row `(holder_id, claim_ref)` of
a custodian's deposit container; the cash behind it sits in the custodian's
cash container and moves with the row. An instrument balance is such a claim
on the issuer, backed by `customer_funds_cash_container`. Every payment and
asset transfer runs between two endpoints (`_Endpoint`): a debit is drawn
from the endpoint's parts in order (a Pop's own funds: claim first, then
cash), a custodian whose gate is closed refuses the instruction, and the
whole movement is all-or-nothing. `load_payer` names the custodian a Pop
instructed as debtor of the rail's demand; the Pop's own funds pay it.

Non-payment consequences (ADR-0007, spec 33 §Non-payment consequences): after
that pass, every authored `non_payment_sequence` is evaluated against the
unpaid aggregate of its contract per creditor product and debtor. A step
warns once per unpaid episode, issues a penalty fee invoice, or closes the
creditor product's gate for that debtor; `_evaluate_path` refuses an intent
at a product whose gate is closed for the intent's counterparty.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import date as _date_t
from typing import Callable, Optional

from engine.agents.product import (
    REASON_COUNTERPARTY_TX_DISABLED,
    GenericProduct,
    OpenAuthorization,
    SinkChannelProduct,
    TransactDecisionResult,
)
from engine.calendars.calendar import Calendar
from engine.config.models import (
    CTX_HOLDER_PLACEHOLDER,
    CTX_POP_OWN_FUNDS,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    FUNDING_RAIL_ROLE,
    ISSUER_ROOT_INTENT_IDS,
    LOAD_PAYER_ROLE,
    MAL_SINK_CONTAINER_REF,
    POP_CASH_CONTAINER_REF,
    SD_MAL_ABSORB,
    AssetTransferRuleConfig,
    ClaimEndpointConfig,
    FeeConfig,
    NonPaymentStepConfig,
    PipelineProfileConfig,
    PipelineRoleBindings,
    PostingRuleConfig,
    PrototypeConfig,
    SettlementDemandConfig,
    SettlementPaymentPolicyConfig,
    TransactionDestinationConfig,
    is_holder_scoped_pattern,
)
from engine.numeric import round_amount, round_count
from engine.pipeline.balances import ContainerBalanceStore
from engine.pipeline.fees import FeeAccrual
from engine.pipeline.intents import (
    MESSAGE_KIND_AUTHORIZATION,
    MESSAGE_KIND_CLEARING,
    IntentContext,
    TransactionIntent,
)
from engine.pipeline.invoices import (
    InvoiceEvent,
    SettlementDemandAccrual,
    SettlementResolution,
)
from engine.pipeline.postings import PostingEntry
from engine.pipeline.role_resolver import RoleResolutionError, RoleResolver
from engine.pipeline.transfers import AssetTransfer
from engine.pipeline.value_dates import resolve_value_date


_INTENT_NS = uuid.UUID("00000000-0000-0000-0000-000000000033")  # spec 33 namespace


# --------------------------------------------------------------------------- internal plans

@dataclass
class _LegPlan:
    """One `destinations[]` leg of a matched `transaction_intents[]` entry.

    `intent` is a template carrying no quantity; the accepted quantity is
    substituted at commit (spec 33 §Acceptance ratio: evaluation and
    commitment are separate steps).
    """
    intent: TransactionIntent
    sync: bool
    child: Optional["_PathNode"]          # evaluated destination, sync legs only
    reason_code: str = "OK_UPSTREAM"      # leg-level failure (unresolved destination)


@dataclass
class _PathNode:
    """Evaluation of one product on a route (spec 33 §Chained routing).

    `own_ratio` is the product's own acceptance; `path_ratio` multiplies in the
    path ratios of its synchronous legs. `fail_reason` is the own reason of
    the first failing product in evaluation order, unwrapped; the root wraps
    it once as `SYNC_SUBDEP_FAILED:<reason>` when the failure is below it.
    """
    vendor: object
    product: GenericProduct
    profile: Optional[PipelineProfileConfig]
    incoming_intent_id: str
    ctx: IntentContext
    own_ratio: float
    own_reason: str
    legs: list[_LegPlan] = field(default_factory=list)
    path_ratio: float = 1.0
    fail_reason: str = "OK"

    @property
    def vendor_id(self) -> str:
        return self.vendor.vendor_id


@dataclass
class _PendingAsync:
    """Async leg awaiting resolution on or after its resolved_value_date."""
    intent: TransactionIntent
    source_vendor_id: str
    source_product_id: str


@dataclass
class _FeeInvoiceGroup:
    """Fee-category aggregation (spec 33 §Invoice aggregation).

    v4: aggregation key uses `invoice_issue_date` (not payment_due_date);
    emission tick is determined by invoice_issue_date. payment_due_date is
    stored separately for autopay ordering and overdue semantics.
    """
    key: tuple  # (fee_id, beneficiary_agent_id, beneficiary_product_id, payer_agent_id, invoice_issue_date_iso, currency, non_payable)
    invoice_id: str
    pipeline_profile_id: str
    fee_id: str
    beneficiary_agent_id: str
    beneficiary_product_id: str
    payer_agent_id: str
    payer_product_id: Optional[str]
    invoice_issue_date: _date_t
    payment_due_date: _date_t
    currency: str
    non_payable: bool = False
    total_amount: float = 0.0
    component_count: int = 0
    component_tick_ids: list[int] = field(default_factory=list)
    earliest_tick_id: Optional[int] = None
    earliest_accrual_date: Optional[_date_t] = None
    # The product whose profile authored the fee (ADR-0007: the contract a
    # non-payment sequence belongs to is identified by it).
    issuing_product_id: Optional[str] = None


@dataclass
class _OpenPayable:
    """An emitted payable invoice awaiting payment (until settlement resolves).

    Enables operator actions bound to entity IDs (spec 33 §Operator action
    binding, spec 52 §Operator action ack event).
    """
    invoice_id: str
    invoice_category: str              # "fee" | "settlement_demand"
    pipeline_profile_id: str
    payer_agent_id: str
    payer_product_id: Optional[str]
    creditor_agent_id: str
    creditor_product_id: Optional[str]
    amount: float
    currency: str
    invoice_issue_date: _date_t
    payment_due_date: _date_t
    fee_id: Optional[str]
    # Representative (canonical/sorted-first) settlement_demand_id when the
    # invoice aggregates demands.
    settlement_demand_id: Optional[str]
    # All component settlement_demand_ids folded into this invoice. Spec 73 §R4
    # requires operator actions by settlement_demand_id to resolve
    # deterministically even when the operator references a non-canonical
    # component id.
    component_settlement_demand_ids: tuple[str, ...] = ()
    # Which profile / product owns the source_container_ref for payment
    # execution (i.e. the payer's product, resolved through their
    # settlement_payment_policies).
    payer_source_profile_id: Optional[str] = None
    # Spec 33 §Stage 5: the payer's policy, authored for a vendor product or
    # built in for a Pop and for `MAL`.
    payer_policy: Optional[SettlementPaymentPolicyConfig] = None
    # ADR-0008: where the payment is drawn from. A vault, a claim at a
    # custodian, or a Pop's own funds (claim first, then cash).
    payer_source: Optional["_Endpoint"] = None
    # ADR-0008 decision 49: the Pop whose own funds pay this invoice although
    # its debtor is the custodian the Pop instructed.
    funding_pop_id: Optional[str] = None
    # The demand accruals folded into this invoice, each with the context its
    # follow-ups run in when the invoice is paid.
    components: tuple["_DemandComponent", ...] = ()
    resolved: bool = False             # flipped True once settlement_resolution_event fires
    # Spec 52 §Message and action acknowledgement contract (ADR-0005 decision
    # 48): the condition last reported for this invoice as (message_type,
    # reason, residual), None while none holds. A message is emitted when the
    # condition starts or changes, and once more when it ends.
    notified_condition: Optional[tuple] = None
    # Spec 33 §Stage 5: a payable that failed in this pass is attempted again
    # in a later round only when its source balance is higher than at the
    # failure. Reset at the start of every tick's pass.
    failed_in_pass: bool = False
    failure_source_balance: Optional[float] = None
    # ADR-0008 decision 63: the failure was a custodian that could not act.
    # Such a payable is attempted again once the custodian can.
    failed_on_gate: bool = False
    # ADR-0007: the product whose profile authored the contract, and whether
    # this invoice is a penalty. A penalty invoice is outside every unpaid
    # aggregate and starts or advances no sequence (decision 14).
    issuing_product_id: Optional[str] = None
    is_penalty: bool = False


@dataclass(frozen=True)
class _NonPaymentContract:
    """One fee or settlement-demand contract that authors a
    `non_payment_sequence`, as issued by one product (spec 33 §Non-payment
    consequences)."""
    product_id: str                 # product whose profile authors the contract
    vendor_id: str
    profile_id: str
    category: str                   # "fee" | "settlement_demand"
    contract_id: str                # fee_id | settlement_demand_id
    steps: tuple[NonPaymentStepConfig, ...]
    payment_due_date_policy: str
    payment_due_date_offset_days: Optional[int]


@dataclass
class _NonPaymentEpisode:
    """State of one unpaid episode: a contract's aggregate owed by one debtor
    to one creditor product, from the first tick it is unpaid at or after its
    due date until it is paid."""
    warned_steps: set[int] = field(default_factory=set)
    # step index -> date the penalty step last fired.
    penalty_fired_on: dict[int, _date_t] = field(default_factory=dict)


@dataclass(frozen=True)
class _DemandComponent:
    """One settlement-demand accrual inside an invoice group (spec 33 §Stage 5).

    Carries the intent context of the chain that accrued it, so that items a
    profile triggers on this demand id (a later demand, an asset-transfer rule)
    run for the right Pop, instrument and rail once the invoice is paid."""
    demand_id: str
    creditor_agent_id: str
    debtor_agent_id: str
    txn_count: float
    amount: float
    ctx: Optional[IntentContext]
    issuing_vendor_id: str
    issuing_product_id: str
    profile_id: str


@dataclass
class _DemandInvoiceGroup:
    """Settlement-demand aggregation with signed directional netting.

    Spec 40 §Refund/purchase netting rule: purchase and refund demands between
    the same two agents on the same invoice_issue_date aggregate naturally via
    signed amounts. Canonical axis = `agent_pair[0]` (sorted lexically); a
    component accrual contributes `+amount` when its creditor_role resolves to
    `agent_pair[0]`, else `-amount`. Final creditor/debtor on emission follow
    the sign of the net total.

    Key:
      (invoice_category="settlement_demand", sorted_agent_pair,
       invoice_issue_date, currency, issuing_product_scope)
    — `settlement_demand_id` is NOT part of the key so refund/purchase pairs net.
    `issuing_product_scope` = (profile_id, issuing_product_id) to prevent
    accidental cross-product netting.
    """
    key: tuple
    invoice_id: str
    pipeline_profile_id: str
    issuing_product_id: str
    agent_a_id: str                 # canonical sorted lower id
    agent_b_id: str                 # canonical sorted higher id
    agent_a_product_id: Optional[str]
    agent_b_product_id: Optional[str]
    invoice_issue_date: _date_t
    payment_due_date: _date_t       # inherits from first component; all components
                                    # within a group are expected to share due-date policy.
    currency: str
    net_amount: float = 0.0         # signed per agent_a canonical axis
    component_count: int = 0
    component_tick_ids: list[int] = field(default_factory=list)
    component_demand_ids: list[str] = field(default_factory=list)
    components: list[_DemandComponent] = field(default_factory=list)
    earliest_tick_id: Optional[int] = None
    earliest_accrual_date: Optional[_date_t] = None
    # ADR-0008 decision 49: a banked Load demand. The custodian is debtor; the
    # Pop's own funds pay and stay reserved until then.
    funding_pop_id: Optional[str] = None
    funding_debtor_id: Optional[str] = None


@dataclass
class _PendingTransfer:
    """An asset-transfer rule whose claim end a custodian refused (spec 31
    §CustodianProduct, ADR-0008 decision 63). Nothing moved. It is attempted
    again at the start of every later tick and in every later round of the
    settlement pass, and executes the first time the custodian can act."""
    source: "_Endpoint"
    destination: "_Endpoint"
    amount: float
    value_date: _date_t
    reason: str
    event: AssetTransfer
    # Decision 71: `(instrument key, pop_id, instruction)` when this transfer
    # is the customer-funds debit of an accepted Spend or Withdraw. The
    # instrument keeps that instruction's hold while the transfer waits.
    hold: Optional[tuple] = None


@dataclass(frozen=True)
class _Custodian:
    """A `CustodianProduct` as the executor uses it (spec 31 §Money storage):
    its one deposit container and the cash container behind every row. The
    custodian names both; neither name is interpreted."""
    vendor_id: str
    product_id: str
    deposit_ref: str
    deposit_pattern: str
    cash_ref: Optional[str]


# --------------------------------------------------------------------------- executor


class PipelineExecutor:
    """Runs pipeline stages: synchronous routing inside the Pop's `Transact()`
    call (ADR-0005), then the per-tick lifecycle passes after the Mesa step.

    State retained across ticks:
    - `_pending_async`: async legs awaiting resolution.
    - `_fee_invoice_groups` / `_demand_invoice_groups`: invoice aggregation.
    - `_open_payables`, `_holds`, `_pending_pay_now`: payment lifecycle.
    """

    def __init__(self,
                 cfg: PrototypeConfig,
                 model,
                 default_currency: str,
                 calendar_lookup: Callable[[str], Optional[Calendar]],
                 emit: Callable[[str, dict], None]) -> None:
        self.cfg = cfg
        self.model = model
        self.default_currency = default_currency or "USD"
        self.calendar_lookup = calendar_lookup
        self.emit = emit
        self._profile_index = self._index_profiles(cfg)
        # (vendor_id, product_id) -> PipelineRoleBindings, for `ctx.instrument.<role>`.
        self._bindings_index: dict[tuple[str, str], Optional[PipelineRoleBindings]] = {
            (v.vendor_id, p.product_id): p.pipeline_role_bindings
            for v in cfg.world.vendor_agents
            for p in v.products
        }
        self._pending_async: list[_PendingAsync] = []
        self._fee_invoice_groups: dict[tuple, _FeeInvoiceGroup] = {}
        self._demand_invoice_groups: dict[tuple, _DemandInvoiceGroup] = {}
        # Payable invoices emitted but not yet paid. Keyed by invoice_id so
        # operator actions can target them (spec 52 §Operator action ack).
        self._open_payables: dict[str, _OpenPayable] = {}
        # Operator hold state (entity_id -> True). Spec 33 §Operator action binding.
        self._holds: set[str] = set()
        # Pending operator `pay_now` requests to process next tick.
        self._pending_pay_now: set[str] = set()
        # Tick context for routing that happens inside the Mesa step. Set by
        # `begin_tick`; falls back to the model's step counter.
        self._tick_id: Optional[int] = None
        self._simulation_date: Optional[_date_t] = None
        # Spec 52 §Stage 2 `tick_committed` summary: authorized and cleared
        # totals of the tick, for purchases and for refunds. Reset by
        # `begin_tick`; summed at the origin channel on acceptance.
        self.tick_totals: dict[str, float] = self._empty_totals()
        # Spec 40 §Container balance handling: balance store with opening
        # balances from pipeline_role_bindings.value_container_balances and,
        # for context-scoped containers, from product_links[].opening_balance.
        self.balance_store = ContainerBalanceStore()
        # ADR-0008: custodians by product id, the customer-funds cash container
        # of each instrument that holds balances, and each banked Pop's claim.
        self._custodians: dict[str, _Custodian] = {}
        self._customer_cash: dict[str, str] = {}
        self._pop_claims: dict[str, _Part] = {}
        # Asset transfers a custodian refused, in the order they were refused.
        self._pending_transfers: list[_PendingTransfer] = []
        # ADR-0008 decision 71: waiting customer-funds debits per held
        # instruction, and the cached answer to "does this instrument's
        # profile author a customer-funds debit for this incoming intent".
        self._waiting_debits: dict[tuple, list[float]] = {}
        self._debit_expected_cache: dict[tuple[str, str], bool] = {}
        # Spec 52 (decision 74): per-tick serial of asset transfers, keyed
        # (owning product, trigger, Pop).
        self._transfer_serials: dict[tuple, int] = {}
        if self.is_runtime:
            self._register_opening_balances()
        self._register_custodians()
        # Spec 31 §Money storage: a Pop's cash-in-hand and MAL's sink are
        # built-in containers of the same store, in every world.
        self._register_builtin_containers()
        # Invoice ids repeat their aggregation key; a key re-emitted on the same
        # date (a same-day follow-up demand) gets a round suffix.
        self._invoice_id_counts: dict[str, int] = {}
        # Per-demand serial for demands with `netting` false, which get a
        # group of their own (spec 40 §Refund/purchase netting direction rule).
        self._unnetted_serial: int = 0
        # ADR-0007: contracts that author a non-payment sequence, in stable
        # order of (product_id, contract id), and the open unpaid episodes
        # keyed (product_id, category, contract_id, creditor_agent_id,
        # creditor_product_id, debtor_agent_id).
        self._non_payment_contracts: list[_NonPaymentContract] = self._index_non_payment_contracts()
        self._non_payment_episodes: dict[tuple, _NonPaymentEpisode] = {}
        # Spec 33 §Stage 3 §Instrument balance: the instrument reads its Pop
        # balances from the store; it keeps no copy.
        for vendor in self.model.vendors.values():
            for product in vendor.products.values():
                product.bind_balance_store(self.balance_store, cfg.simulation.amount_scale_dp)

    def _register_custodians(self) -> None:
        """Spec 40 §Money storage: every `CustodianProduct` with a profile
        gets its cash container and one deposit row per opening row
        (`deposit_opening_balances[]`), per claim a product declares at it
        (`claims[]`) and per Pop that binds it. A world without a `pipeline`
        section has no profile, so no custodian is registered there."""
        if self.cfg.pipeline is None:
            return
        profiles = {p.pipeline_profile_id: p for p in self.cfg.pipeline.pipeline_profiles}
        sim = self.cfg.simulation
        for vendor in self.cfg.world.vendor_agents:
            for product in vendor.products:
                if not product.is_custodian:
                    continue
                profile = profiles.get(product.pipeline_profile_id or "")
                scoped = profile.holder_scoped_refs() if profile is not None else []
                if len(scoped) != 1:
                    continue
                cash_ref = profile.cash_container_ref()
                custodian = _Custodian(
                    vendor_id=vendor.vendor_id, product_id=product.product_id,
                    deposit_ref=scoped[0],
                    deposit_pattern=profile.container_pattern(scoped[0]) or "",
                    cash_ref=cash_ref)
                self._custodians[product.product_id] = custodian
                if cash_ref is not None and not self.balance_store.exists(product.product_id, cash_ref):
                    bindings = product.pipeline_role_bindings
                    opening = sum(float(ob.opening_amount)
                                  for ob in (bindings.value_container_balances if bindings else [])
                                  if ob.container_ref == cash_ref)
                    self.balance_store.register(
                        product_id=product.product_id, container_ref=cash_ref,
                        path=self._static_path(product.pipeline_role_bindings,
                                               profile.container_pattern(cash_ref) or cash_ref),
                        currency=self.default_currency, is_sink=product.is_sink,
                        opening_amount=opening)
                for row in product.deposit_opening_balances:
                    self._ensure_claim_row(
                        custodian, row.holder_id, row.claim_ref,
                        round_amount(float(row.opening_amount), sim.amount_scale_dp,
                                     sim.amount_rounding_mode),
                        currency=row.currency)
        for vendor in self.cfg.world.vendor_agents:
            for product in vendor.products:
                for claim in product.claims:
                    custodian = self._custodian_of_role(product.pipeline_role_bindings,
                                                        claim.custodian_role)
                    if custodian is not None:
                        self._ensure_claim_row(custodian, product.product_id, claim.claim_ref)
                if (self.is_runtime and product.is_instrument
                        and product.balance_container_ref is not None):
                    profile = profiles.get(product.pipeline_profile_id or "")
                    if profile is not None and profile.container_pattern(
                            CUSTOMER_FUNDS_CASH_CONTAINER_REF) is not None:
                        self._customer_cash[product.product_id] = CUSTOMER_FUNDS_CASH_CONTAINER_REF
        for pop_cfg in self.cfg.world.pops:
            bound = pop_cfg.own_funds.custodian_product
            custodian = self._custodians.get(bound.product_id) if bound is not None else None
            if custodian is None or custodian.vendor_id != bound.vendor_id:
                continue
            self._ensure_claim_row(custodian, pop_cfg.pop_id, pop_cfg.own_funds.claim_ref)
            self._pop_claims[pop_cfg.pop_id] = self._claim_part(
                custodian, pop_cfg.pop_id, pop_cfg.own_funds.claim_ref)

    @staticmethod
    def _static_path(bindings: Optional[PipelineRoleBindings], pattern: str) -> str:
        try:
            return RoleResolver(bindings).expand_path(pattern)
        except RoleResolutionError:
            return pattern

    def _custodian_of_role(self, bindings: Optional[PipelineRoleBindings],
                           role: str) -> Optional[_Custodian]:
        sel = bindings.entity_roles.get(role) if bindings is not None else None
        if sel is None or not sel.product_id:
            return None
        return self._custodians.get(sel.product_id)

    def _claim_path(self, custodian: _Custodian, holder_id: str, claim_ref: str) -> str:
        bindings = self._bindings_index.get((custodian.vendor_id, custodian.product_id))
        try:
            base = RoleResolver(bindings).expand_path(custodian.deposit_pattern, holder_id=holder_id)
        except RoleResolutionError:
            base = custodian.deposit_pattern.replace("{" + CTX_HOLDER_PLACEHOLDER + "}", holder_id)
        # One holder may keep several claims at a custodian (decision 54).
        return f"{base}[{claim_ref}]"

    def _ensure_claim_row(self, custodian: _Custodian, holder_id: str, claim_ref: str,
                          opening_amount: float = 0.0,
                          currency: Optional[str] = None) -> None:
        self.balance_store.register(
            product_id=custodian.product_id, container_ref=custodian.deposit_ref,
            path=self._claim_path(custodian, holder_id, claim_ref),
            currency=currency or self.default_currency, is_sink=False,
            opening_amount=opening_amount, holder_id=holder_id, claim_ref=claim_ref)

    def _claim_part(self, custodian: _Custodian, holder_id: str, claim_ref: str) -> "_Part":
        """The claim `(holder_id, claim_ref)` at `custodian` as a money part:
        the row, the cash that moves with it, and the custodian whose gates
        guard an instruction to pay from it."""
        return _Part(
            product_id=custodian.product_id, container_ref=custodian.deposit_ref,
            path=self._claim_path(custodian, holder_id, claim_ref),
            agent_id=custodian.vendor_id, holder_id=holder_id, claim_ref=claim_ref,
            backing=((custodian.product_id, custodian.cash_ref)
                     if custodian.cash_ref is not None else None),
            custodian=(custodian.vendor_id, custodian.product_id))

    def _claim_endpoint(self, bindings: Optional[PipelineRoleBindings],
                        claim: ClaimEndpointConfig, holder_id: str) -> "_Endpoint":
        """Spec 40 §Money storage: a `{custodian_role, claim_ref}` end of a
        policy or rule. The holder is the product that owns it."""
        custodian = self._custodian_of_role(bindings, claim.custodian_role)
        if custodian is None:
            raise RoleResolutionError(
                f"custodian_role {claim.custodian_role!r} does not resolve to a CustodianProduct")
        self._ensure_claim_row(custodian, holder_id, claim.claim_ref)
        return _Endpoint((self._claim_part(custodian, holder_id, claim.claim_ref),))

    def _register_builtin_containers(self) -> None:
        """Spec 31 §Money storage: one cash-in-hand container `pop_cash` per
        Pop, opened at the cash share of `pop_count × own_funds.opening_amount`
        (credited from outside the model, not a settlement demand), and one
        sink container for `MAL`. Neither is authored in the world. A banked
        Pop's claim opens at the row authored on its custodian."""
        for pop_id in sorted(self.model.pops):
            pop = self.model.pops[pop_id]
            self.balance_store.register(
                product_id=pop_id,
                container_ref=POP_CASH_CONTAINER_REF,
                path=f"[Cash][{pop_id}]",
                currency=self.default_currency,
                is_sink=False,
                opening_amount=pop.opening_cash,
            )
            pop.bind_funds_store(self.balance_store, POP_CASH_CONTAINER_REF,
                                 self._pop_claims.get(pop_id))
        mal = getattr(self.model, "mal", None)
        if mal is not None:
            self.balance_store.register(
                product_id=mal.mal_id,
                container_ref=MAL_SINK_CONTAINER_REF,
                path=f"[Sink][{mal.mal_id}]",
                currency=self.default_currency,
                is_sink=True,
                opening_amount=0.0,
            )
            mal.bind_store(self.balance_store, MAL_SINK_CONTAINER_REF)

    # ------------------------------------------------------------------ parties (Stage 5)

    def _is_pop(self, agent_id: Optional[str]) -> bool:
        return bool(agent_id) and agent_id in self.model.pops

    def _is_mal(self, agent_id: Optional[str]) -> bool:
        mal = getattr(self.model, "mal", None)
        return mal is not None and agent_id == mal.mal_id

    def _is_funding_rail_of(self, product: GenericProduct, ctx: IntentContext) -> bool:
        """Whether `product` is the funding rail the instrument of `ctx` binds
        (`funding_rail_product`, spec 40 §Stage 5)."""
        bindings = self._bindings_index.get(ctx.instrument)
        sel = bindings.entity_roles.get(FUNDING_RAIL_ROLE) if bindings is not None else None
        return bool(sel is not None and sel.product_id == product.product_id)

    def _is_custodian_product(self, vendor_id: str, product_id: str) -> bool:
        vendor = self.model.vendors.get(vendor_id)
        product = vendor.products.get(product_id) if vendor is not None else None
        return bool(product is not None and product.is_custodian)

    def _pop_endpoint(self, pop_id: str) -> "_Endpoint":
        """Spec 31 §Money storage: a Pop's own funds. A debit draws the claim
        first, then cash; a credit lands on the claim when the Pop is banked,
        on cash otherwise."""
        cash = self.balance_store.get(pop_id, POP_CASH_CONTAINER_REF)
        parts: list[_Part] = []
        claim = self._pop_claims.get(pop_id)
        if claim is not None:
            parts.append(claim)
        parts.append(_Part(product_id=pop_id, container_ref=POP_CASH_CONTAINER_REF,
                           path=cash.path if cash is not None else POP_CASH_CONTAINER_REF,
                           agent_id=pop_id))
        return _Endpoint(tuple(parts), pop_id=pop_id)

    def _party_endpoint(self, agent_id: str) -> Optional["_Endpoint"]:
        """The money endpoint of a built-in party: a Pop's own funds, `MAL`'s
        sink container. None for a vendor."""
        if self._is_pop(agent_id):
            return self._pop_endpoint(agent_id)
        if self._is_mal(agent_id):
            sink = self.balance_store.get(agent_id, MAL_SINK_CONTAINER_REF)
            return _Endpoint((_Part(product_id=agent_id, container_ref=MAL_SINK_CONTAINER_REF,
                                    path=sink.path if sink is not None else MAL_SINK_CONTAINER_REF,
                                    agent_id=agent_id),))
        return None

    @staticmethod
    def _builtin_policy(invoice_category: str, container_ref: str) -> SettlementPaymentPolicyConfig:
        return SettlementPaymentPolicyConfig(
            applies_to_category=invoice_category if invoice_category in ("fee", "settlement_demand")
            else "settlement_demand",
            source_container_ref=container_ref, auto_pay_enabled=True, hold_default=False)

    # ------------------------------------------------------------------ money endpoints (ADR-0008)

    def _endpoint_balance(self, endpoint: "_Endpoint") -> float:
        return sum(self.balance_store.balance(*part.key) for part in endpoint.parts)

    def _custodian_gate_reason(self, part: "_Part",
                               payable: Optional[_OpenPayable] = None) -> Optional[str]:
        """Spec 31 §CustodianProduct (ADR-0008 decision 63): a closed,
        non-operational or counterparty-disabled custodian refuses every
        movement of a claim it holds: a payment from it, a credit to it, and
        either end of an asset-transfer rule. The gates are the ordinary
        vendor and product gates. The counterparty of a Pop's claim is the
        Pop; of a product's claim, the vendor that owns that product (spec 31
        §Non-payment consequences, decision 72: `DisableTx` and `EnableTx`
        name the issuer vendor; the row stays keyed by the product).

        `payable`: the invoice this movement pays. A payment that settles the
        overdue aggregate behind a sequence `disable_tx` of this custodian is
        accepted although that gate is closed, so that paying can lift it
        (spec 31 §Non-payment consequences, decision 66)."""
        if part.custodian is None:
            return None
        vendor = self.model.vendors.get(part.custodian[0])
        product = vendor.products.get(part.custodian[1]) if vendor is not None else None
        if product is None or not product.is_custodian:
            return None
        reason = vendor.gate_reason() or product.gate_reason()
        if reason is not None:
            return reason
        holder = part.holder_id or ""
        counterparty = holder if self._is_pop(holder) else (
            _vendor_of_product(self.model, holder) or holder)
        if not product.is_tx_disabled(counterparty):
            return None
        if payable is not None and product.tx_disabled_only_by(
                counterparty, self._overdue_aggregate_keys(payable)):
            return None
        return REASON_COUNTERPARTY_TX_DISABLED

    def _overdue_aggregate_keys(self, payable: _OpenPayable) -> set[tuple]:
        """The unpaid-aggregate keys (spec 33 §Non-payment consequences) an
        open invoice belongs to today: one per contract that authors a
        sequence, when the invoice is of that contract and its due date has
        been reached."""
        _tick_id, simulation_date = self._current_tick()
        if payable.resolved or payable.payment_due_date > simulation_date:
            return set()
        return {self._aggregate_key(contract, payable)
                for contract in self._non_payment_contracts
                if self._payable_of_contract(payable, contract)}

    def pop_claim_payable(self, pop_id: str) -> bool:
        """Whether the Pop's custodian can pay from the Pop's claim now (spec
        31 §Custody: a claim counts in `F` only when its custodian can act).
        False for an unbanked Pop."""
        claim = self._pop_claims.get(pop_id)
        return claim is not None and self._custodian_gate_reason(claim) is None

    def _payer_endpoint(self, payable: _OpenPayable) -> Optional["_Endpoint"]:
        """The stocks a payment of `payable` may draw now. A Pop that pays as
        the party of the invoice keeps paying from cash when its custodian
        cannot act (decision 67): the blocked claim is left out. A banked
        `Load` is the custodian's own instruction and fails with it."""
        source = payable.payer_source
        if source is None or source.pop_id is None or payable.funding_pop_id is not None:
            return source
        if len(source.parts) < 2:
            return source
        open_parts = tuple(part for part in source.parts
                           if self._custodian_gate_reason(part, payable) is None)
        if not open_parts or len(open_parts) == len(source.parts):
            return source
        return _Endpoint(open_parts, pop_id=source.pop_id)

    def _movement_gate_reason(self, source: Optional["_Endpoint"],
                              destination: Optional["_Endpoint"],
                              payable: Optional[_OpenPayable] = None) -> Optional[str]:
        """The custodian gate over both ends of a movement: every stock it
        may draw and the stock it credits."""
        parts = list(source.parts) if source is not None else []
        if destination is not None:
            parts.append(destination.parts[0])
        for part in parts:
            reason = self._custodian_gate_reason(part, payable)
            if reason is not None:
                return reason
        return None

    def _debit_endpoint(self, endpoint: "_Endpoint", amount: float, value_date: _date_t,
                        simulation_date: _date_t, reason: str,
                        payable: Optional[_OpenPayable] = None,
                        ) -> tuple[bool, str, list[tuple["_Part", float]]]:
        """Draw `amount` from the endpoint, all-or-nothing. Parts are drawn in
        order, each for all it holds, the last for the remainder (spec 33
        §Money storage: claim first, then cash). A claim falls together with
        the custodian cash behind it, and only if the custodian can act.
        Returns `(executed, reason, draws)`; nothing moves on failure.

        An earlier part gives its whole float balance, not a rounded one: the
        payment fails only when the parts together cannot cover the amount
        (spec 33 §Money storage), so no part may keep back a fraction of a
        cent that the last part then lacks."""
        store = self.balance_store
        draws: list[tuple[_Part, float]] = []
        remaining = float(amount)
        last = len(endpoint.parts) - 1
        for index, part in enumerate(endpoint.parts):
            if index == last:
                take = remaining
            else:
                row = store.get(*part.key)
                held = max(0.0, row.current_balance) if row is not None else 0.0
                take = min(held, remaining)
            if take > _MONEY_EPS:
                draws.append((part, take))
                remaining -= take
        for part, take in draws:
            gate = self._custodian_gate_reason(part, payable)
            if gate is not None:
                return False, gate, []
            ok, why = store.can_debit(*part.key[:2], take, value_date, simulation_date,
                                      holder_id=part.holder_id, claim_ref=part.claim_ref)
            if ok and part.backing is not None:
                ok, why = store.can_debit(*part.backing, take, value_date, simulation_date)
            if not ok:
                return False, why, []
        for part, take in draws:
            store.try_debit(product_id=part.product_id, container_ref=part.container_ref,
                            amount=take, value_date=value_date,
                            simulation_date=simulation_date, reason=reason,
                            holder_id=part.holder_id, claim_ref=part.claim_ref)
            if part.backing is not None:
                store.try_debit(product_id=part.backing[0], container_ref=part.backing[1],
                                amount=take, value_date=value_date,
                                simulation_date=simulation_date, reason=reason)
        return True, "OK", draws

    def _credit_endpoint(self, endpoint: "_Endpoint", amount: float, value_date: _date_t,
                         simulation_date: _date_t, reason: str) -> "_Part":
        """Credit the endpoint's first part; a claim rises together with the
        custodian cash behind it."""
        part = endpoint.parts[0]
        self.balance_store.credit(product_id=part.product_id, container_ref=part.container_ref,
                                  amount=amount, value_date=value_date,
                                  simulation_date=simulation_date, reason=reason,
                                  holder_id=part.holder_id, claim_ref=part.claim_ref)
        if part.backing is not None:
            self.balance_store.credit(product_id=part.backing[0], container_ref=part.backing[1],
                                      amount=amount, value_date=value_date,
                                      simulation_date=simulation_date, reason=reason)
        return part

    def reserved_for_pop(self, pop_id: str) -> float:
        """Spec 33 §Stage 5 (ADR-0005 decision 43): own funds promised to
        unpaid settlement demands of which the Pop is debtor: emitted payable
        invoices not yet resolved, plus accruals of the tick not yet invoiced
        (netted within their group). ADR-0008 decision 49: an unpaid banked
        `Load` demand reserves the Pop's own funds as well, although its
        debtor is the custodian the Pop instructed."""
        reserved = 0.0
        for payable in self._open_payables.values():
            if payable.resolved:
                continue
            if payable.payer_agent_id == pop_id or payable.funding_pop_id == pop_id:
                reserved += float(payable.amount)
        for group in self._demand_invoice_groups.values():
            if group.funding_pop_id == pop_id:
                # A funded group holds only the banked `Load` demands of this
                # Pop. Read the amounts from the components: the signed total
                # cannot say who owes when the custodian and the rail belong
                # to one vendor.
                owed = sum(comp.amount for comp in group.components
                           if comp.debtor_agent_id == group.funding_debtor_id)
            elif pop_id in (group.agent_a_id, group.agent_b_id):
                # net_amount is signed on the canonical axis: + when agent_a is owed.
                owed = -group.net_amount if group.agent_a_id == pop_id else group.net_amount
            else:
                continue
            if owed > 0:
                reserved += owed
        return reserved

    def accrue_mal_absorption(self, pop_id: str, txn_count: float, amount: float) -> None:
        """Spec 33 §Stage 5: `MAL` absorption accrues the built-in demand
        `sd_mal_absorb`, creditor `MAL`, debtor the Pop, same-day dates. The
        Pop pays it from its own funds (claim first, then cash) in the post-step pass; no
        intent, route or spend event is involved (ADR-0005 decision 42)."""
        mal = self.model.mal
        tick_id, simulation_date = self._current_tick()
        sim = self.cfg.simulation
        total = round_amount(amount, sim.amount_scale_dp, sim.amount_rounding_mode)
        if total <= 0:
            return
        demand = SettlementDemandAccrual(
            settlement_demand_id=SD_MAL_ABSORB,
            sequence_id="mal_builtin",
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id="",
            product_id=mal.mal_id,
            trigger_id="Absorb",
            creditor_role="mal",
            debtor_role="ctx.pop",
            creditor_agent_id=mal.mal_id,
            creditor_product_id=None,
            debtor_agent_id=pop_id,
            debtor_product_id=None,
            invoice_category="settlement_demand",
            txn_count_basis=round_count(txn_count, sim.count_rounding_mode),
            amount_basis=total,
            amount=total,
            currency=self.default_currency,
            accrual_date=simulation_date,
            invoice_issue_date=simulation_date,
            payment_due_date=simulation_date,
            status="accrued",
            pop_id=pop_id,
            netting=False,
        )
        self._emit_settlement_demand(demand)
        self._queue_settlement_demand_component(
            demand=demand, issuing_product_id=mal.mal_id,
            issuing_vendor_id=mal.mal_id, ctx=None, txn_count=txn_count)

    @staticmethod
    def _empty_totals() -> dict[str, float]:
        return {
            "spend_authorized_count": 0.0, "spend_authorized_amount": 0.0,
            "spend_cleared_count": 0.0, "spend_cleared_amount": 0.0,
            "return_authorized_count": 0.0, "return_authorized_amount": 0.0,
            "return_cleared_count": 0.0, "return_cleared_amount": 0.0,
            "loaded_count": 0.0, "loaded_amount": 0.0,
            "withdrawn_count": 0.0, "withdrawn_amount": 0.0,
            "onboarded_count": 0.0,
        }

    def _tally(self, ctx: IntentContext, count: float, amount: float) -> None:
        if ctx.root_kind == "Load":
            self.tick_totals["loaded_count"] += float(count)
            self.tick_totals["loaded_amount"] += float(amount)
            return
        if ctx.root_kind == "Withdraw":
            self.tick_totals["withdrawn_count"] += float(count)
            self.tick_totals["withdrawn_amount"] += float(amount)
            return
        if ctx.root_kind == "Onboard":
            self.tick_totals["onboarded_count"] += float(count)
            return
        side = "spend" if ctx.is_purchase else "return"
        step = "authorized" if ctx.message_kind == MESSAGE_KIND_AUTHORIZATION else "cleared"
        self.tick_totals[f"{side}_{step}_count"] += float(count)
        self.tick_totals[f"{side}_{step}_amount"] += float(amount)

    # ------------------------------------------------------------------ opening balances

    def _register_opening_balances(self) -> None:
        """Seed ContainerBalanceStore from each product's value_container_balances.

        Spec 40 §Product-level role resolution: non-sink products must have
        opening_amount >= 0 (loader enforces this). Sink products (every class
        that extends SinkProduct, spec 31 §Sink semantics) allow negative
        balances.
        """
        if self.cfg.pipeline is None:
            return
        profiles = {p.pipeline_profile_id: p for p in self.cfg.pipeline.pipeline_profiles}
        sim = self.cfg.simulation
        for vendor in self.cfg.world.vendor_agents:
            for product in vendor.products:
                if product.pipeline_profile_id is None:
                    continue
                profile = profiles.get(product.pipeline_profile_id)
                if profile is None:
                    continue
                is_sink = product.is_sink
                resolver = RoleResolver(product.pipeline_role_bindings)
                container_paths = {
                    c.container_ref: c.path_pattern
                    for c in profile.value_container_construction
                }
                bindings = product.pipeline_role_bindings
                balances = bindings.value_container_balances if bindings else []
                # Register every container defined in the profile at zero so
                # transfers and payments can always look up the record; opening
                # balances overlay onto that. A context-scoped container (spec
                # 33 §Stage 3) gets one row per Pop that holds the instrument,
                # opened at the link's opening_balance.
                for c_cfg in profile.value_container_construction:
                    if is_holder_scoped_pattern(c_cfg.path_pattern):
                        if product.is_custodian:
                            # Deposit rows are keyed (holder_id, claim_ref):
                            # `_register_custodians` opens them.
                            continue
                        for pop_cfg in self.cfg.world.pops:
                            for link in pop_cfg.product_links:
                                if (link.vendor_id, link.product_id) != (vendor.vendor_id, product.product_id):
                                    continue
                                ctx = IntentContext(
                                    root_kind="Load", pop_id=pop_cfg.pop_id,
                                    instrument_vendor_id=vendor.vendor_id,
                                    instrument_product_id=product.product_id,
                                    origin_vendor_id=vendor.vendor_id,
                                    origin_product_id=product.product_id,
                                )
                                opening = (round_amount(float(link.opening_balance),
                                                        sim.amount_scale_dp, sim.amount_rounding_mode)
                                           if c_cfg.container_ref == product.balance_container_ref else 0.0)
                                self._register_pop_container(product.product_id, c_cfg.container_ref,
                                                             c_cfg.path_pattern, is_sink, ctx, opening)
                        continue
                    try:
                        path = resolver.expand_path(c_cfg.path_pattern)
                    except RoleResolutionError:
                        path = c_cfg.path_pattern
                    self.balance_store.register(
                        product_id=product.product_id,
                        container_ref=c_cfg.container_ref,
                        path=path,
                        currency=self.default_currency,
                        is_sink=is_sink,
                        opening_amount=0.0,
                    )
                for ob in balances:
                    # Overlay opening amount if the container exists in this profile.
                    if ob.container_ref not in container_paths:
                        continue
                    try:
                        path = resolver.expand_path(container_paths[ob.container_ref])
                    except RoleResolutionError:
                        path = container_paths[ob.container_ref]
                    self.balance_store.register(
                        product_id=product.product_id,
                        container_ref=ob.container_ref,
                        path=path,
                        currency=ob.currency,
                        is_sink=is_sink,
                        opening_amount=0.0,
                    )
                    # Apply opening amount AS opening_balance + current_balance
                    # so spec 52 §Container balance visibility contract reports
                    # both authoritative current and original opening amounts.
                    if ob.opening_amount:
                        c_obj = self.balance_store.get(product.product_id, ob.container_ref)
                        if c_obj is not None:
                            c_obj.current_balance = float(ob.opening_amount)
                            c_obj.opening_balance = float(ob.opening_amount)

    def _register_pop_container(self, product_id: str, container_ref: str, path_pattern: str,
                                is_sink: bool, ctx: IntentContext, opening_amount: float = 0.0) -> None:
        """Register (idempotently) the row of a context-scoped container for
        the Pop of `ctx`, with its path expanded for that Pop."""
        if self.balance_store.exists(product_id, container_ref, holder_id=ctx.pop_id):
            return
        resolver = RoleResolver(self._bindings_index.get(_key_of_product(self.model, product_id)),
                                ctx=ctx, bindings_lookup=self._bindings_lookup)
        try:
            path = resolver.expand_path(path_pattern)
        except RoleResolutionError:
            path = path_pattern.replace("{" + CTX_HOLDER_PLACEHOLDER + "}", ctx.pop_id)
        self.balance_store.register(
            product_id=product_id,
            container_ref=container_ref,
            path=path,
            currency=self.default_currency,
            is_sink=is_sink,
            opening_amount=opening_amount,
            holder_id=ctx.pop_id,
        )

    @staticmethod
    def _index_profiles(cfg: PrototypeConfig) -> dict[str, PipelineProfileConfig]:
        """Profiles are executable only under `v3_runtime` (ADR-0002 gating);
        otherwise every product is terminal and no stage runs."""
        if not cfg_pipeline_runtime(cfg):
            return {}
        return {p.pipeline_profile_id: p for p in cfg.pipeline.pipeline_profiles}

    @property
    def is_runtime(self) -> bool:
        return cfg_pipeline_runtime(self.cfg)

    # ------------------------------------------------------------------ tick context

    def begin_tick(self, tick_id: int, simulation_date: _date_t) -> None:
        """Called by the engine before `model.step()` for the tick about to run.

        Fixes the tick context for routing performed inside `Transact()`,
        resets the tick totals, promotes due balance deltas, and resolves
        async legs from earlier ticks before any new root is processed (spec
        52 §Ordering requirement: cross-tick resolution is observable at the
        top of the tick stream).
        """
        self._tick_id = tick_id
        self._simulation_date = simulation_date
        self.tick_totals = self._empty_totals()
        self._transfer_serials = {}
        self.balance_store.apply_due_deltas(simulation_date)
        if not self.is_runtime:
            return
        # Spec 33 §Money storage: a claim movement a custodian refused is
        # attempted again on a later tick. Before the day's roots, so that an
        # older movement of a row goes before a newer one.
        self._retry_pending_transfers(tick_id, simulation_date)
        self._resolve_pending_async(tick_id, simulation_date)

    def current_tick_id(self) -> int:
        return self._current_tick()[0]

    def _current_tick(self) -> tuple[int, _date_t]:
        if self._tick_id is not None and self._simulation_date is not None:
            return self._tick_id, self._simulation_date
        # Fallback when begin_tick was not called: the Mesa step counter and
        # the scenario start date are the best available context.
        tick_id = int(getattr(self.model, "steps", 0))
        start = getattr(self.cfg.scenario, "start_date", None)
        base = start if isinstance(start, _date_t) else _date_t.today()
        return tick_id, base

    def run_post_adjudication(self,
                              tick_id: int,
                              simulation_date: _date_t) -> None:
        """Per-tick lifecycle passes after the Mesa step (spec 30 §v3_runtime).

        Routing, fees, postings and transfers for the tick's roots already ran
        inside the Pops' `Transact()` calls (ADR-0005). What remains:
        same-tick async resolution, invoice emission, autopay.

        Stage 5 (ADR-0005 decision 44): invoice emission and autopay repeat,
        in the existing payment order, until a round pays nothing. A demand
        that accrues because an earlier demand was paid (a same-day follow-up)
        is therefore paid in this same pass. The pass has no fixed round cap;
        if a round pays a demand id that an earlier round of this pass already
        paid, the demands are triggering one another in a cycle (spec 33
        §Stage 5): the pass stops and emits an operator message. The built-in
        settlement of Pops and `MAL` runs in every world, with or without an
        executable pipeline.
        """
        self._tick_id = tick_id
        self._simulation_date = simulation_date

        # 1. Same-tick async resolution: any pending async intent whose
        # resolved_value_date == today resolves within the same tick AFTER the
        # root already resolved (async never flips root — spec 33).
        if self.is_runtime:
            self._resolve_pending_async(tick_id, simulation_date)

        # Spec 33 §Stage 5: the next tick attempts every unpaid due payable again.
        for payable in self._open_payables.values():
            payable.failed_in_pass = False
            payable.failure_source_balance = None
            payable.failed_on_gate = False

        paid_in_pass: set[tuple] = set()
        while True:
            # Spec 33 §Money storage: a claim movement a custodian refused is
            # attempted again, on a later tick and in a later round.
            self._retry_pending_transfers(tick_id, simulation_date)

            # 2. Emit invoices whose invoice_issue_date == simulation_date
            # (spec 40 §Lifecycle date semantics: aggregation key is invoice_issue_date).
            self._emit_due_invoices(tick_id, simulation_date)

            # 3. Autopay pass for payable invoices whose payment_due_date has
            # arrived, deterministic ordering per spec 40 §Container balance
            # handling. Transfer-backed resolution per spec 33.
            paid_now = self._attempt_autopay(tick_id, simulation_date)
            if not paid_now:
                break
            repeated = sorted({demand_id for demand_id, _chain in paid_now & paid_in_pass})
            if repeated:
                self._emit_operator_message(
                    severity="warning",
                    message_type="settlement_cycle_detected",
                    agent_id="",
                    body=(f"settlement pass stopped: demand(s) {repeated} were paid again in "
                          "the same pass; the demands trigger one another in a cycle"),
                    tick_id=tick_id,
                    simulation_date=simulation_date,
                    message_id=f"msg_{tick_id}_warning_settlement_cycle_detected",
                )
                break
            paid_in_pass |= paid_now

        self._release_finished_holds()

        # Spec 33 §Non-payment consequences: sequences are evaluated after the
        # settlement pass, so a payment that landed on this tick is counted
        # before any step fires.
        self._evaluate_non_payment(tick_id, simulation_date)

    # ------------------------------------------------------------------ non-payment consequences (ADR-0007)

    def _index_non_payment_contracts(self) -> list[_NonPaymentContract]:
        contracts: list[_NonPaymentContract] = []
        if not self.is_runtime:
            return contracts
        for vendor_id, vendor in self.model.vendors.items():
            for product_id, product in vendor.products.items():
                profile = (self._profile_index.get(product.cfg_profile_id)
                           if product.cfg_profile_id else None)
                if profile is None:
                    continue
                for seq in profile.fee_sequences:
                    for fee in seq.fees:
                        if fee.non_payment_sequence:
                            contracts.append(_NonPaymentContract(
                                product_id=product_id, vendor_id=vendor_id,
                                profile_id=profile.pipeline_profile_id, category="fee",
                                contract_id=fee.fee_id,
                                steps=tuple(fee.non_payment_sequence),
                                payment_due_date_policy=fee.effective_payment_due_date_policy(),
                                payment_due_date_offset_days=(
                                    fee.effective_payment_due_date_offset_days())))
                for seq in profile.settlement_demand_sequences:
                    for demand in seq.settlement_demands:
                        if demand.non_payment_sequence:
                            contracts.append(_NonPaymentContract(
                                product_id=product_id, vendor_id=vendor_id,
                                profile_id=profile.pipeline_profile_id,
                                category="settlement_demand",
                                contract_id=demand.settlement_demand_id,
                                steps=tuple(demand.non_payment_sequence),
                                payment_due_date_policy=demand.payment_due_date_policy,
                                payment_due_date_offset_days=demand.payment_due_date_offset_days))
        contracts.sort(key=lambda c: (c.product_id, c.contract_id, c.category))
        return contracts

    def _payable_of_contract(self, payable: _OpenPayable, contract: _NonPaymentContract) -> bool:
        """Whether an open payable is an invoice of `contract`. A demand
        invoice may net several demand ids: it belongs to the contract when
        one of its components is that demand and the invoice's creditor is
        that component's creditor."""
        if payable.is_penalty or payable.invoice_category != contract.category:
            return False
        if payable.issuing_product_id != contract.product_id:
            return False
        if contract.category == "fee":
            return payable.fee_id == contract.contract_id
        return any(comp.demand_id == contract.contract_id
                   and comp.creditor_agent_id == payable.creditor_agent_id
                   for comp in payable.components)

    def _unpaid_aggregates(self, contract: _NonPaymentContract,
                           simulation_date: _date_t) -> list[tuple[tuple, list[_OpenPayable]]]:
        """The unpaid payable invoices of `contract` whose `payment_due_date`
        has been reached, grouped per creditor product and debtor, in stable
        id order. Penalty invoices are excluded."""
        groups: dict[tuple, list[_OpenPayable]] = {}
        for payable in self._open_payables.values():
            if payable.resolved or payable.payment_due_date > simulation_date:
                continue
            if not self._payable_of_contract(payable, contract):
                continue
            groups.setdefault(self._aggregate_key(contract, payable), []).append(payable)
        return sorted(groups.items())

    @staticmethod
    def _aggregate_key(contract: _NonPaymentContract, payable: _OpenPayable) -> tuple:
        """`(authoring product, category, contract, creditor agent, creditor
        product, debtor)`. The debtor of a banked `Load` demand is the Pop of
        the demand, although `load_payer` resolved to its custodian: the
        aggregate, `disable_tx` and the penalty are per Pop (spec 33
        §Non-payment consequences, ADR-0008 decision 65)."""
        creditor_product = payable.creditor_product_id or (
            contract.product_id if payable.creditor_agent_id == contract.vendor_id else "")
        return (contract.product_id, contract.category, contract.contract_id,
                payable.creditor_agent_id, creditor_product,
                payable.funding_pop_id or payable.payer_agent_id)

    def _evaluate_non_payment(self, tick_id: int, simulation_date: _date_t) -> None:
        """Spec 33 §Non-payment consequences: contracts in stable order of
        `(product_id, contract id)`, debtors in stable id order, steps in
        authored order. An episode whose aggregate has been paid ends: its
        sequence `disable_tx` is lifted and its steps may fire again in a
        later unpaid episode."""
        if not self._non_payment_contracts:
            return
        live: set[tuple] = set()
        for contract in self._non_payment_contracts:
            for key, payables in self._unpaid_aggregates(contract, simulation_date):
                live.add(key)
                self._run_non_payment_steps(contract, key, payables, tick_id, simulation_date)
        for key in sorted(k for k in self._non_payment_episodes if k not in live):
            del self._non_payment_episodes[key]
            gate = self._gate_product(key[3], key[4])
            if gate is not None:
                gate.sequence_lift_tx(key[5], key)

    def _gate_product(self, creditor_agent_id: str,
                      creditor_product_id: str) -> Optional[GenericProduct]:
        vendor = self.model.vendors.get(creditor_agent_id)
        if vendor is None or not creditor_product_id:
            return None
        return vendor.products.get(creditor_product_id)

    def _run_non_payment_steps(self, contract: _NonPaymentContract, key: tuple,
                               payables: list[_OpenPayable], tick_id: int,
                               simulation_date: _date_t) -> None:
        sim = self.cfg.simulation
        creditor_agent_id, creditor_product_id, debtor_agent_id = key[3], key[4], key[5]
        aggregate = round_amount(sum(float(p.amount) for p in payables),
                                 sim.amount_scale_dp, sim.amount_rounding_mode)
        if aggregate <= 0:
            return
        oldest = min(payables, key=lambda p: (p.payment_due_date, p.invoice_issue_date,
                                              p.invoice_id))
        episode = self._non_payment_episodes.setdefault(key, _NonPaymentEpisode())
        calendar = self._calendar_for_vendor(creditor_agent_id)
        for index, step in enumerate(contract.steps):
            # Both criteria must hold (ADR-0007 decision 12).
            if step.overdue_amount is not None and not aggregate > float(step.overdue_amount):
                continue
            step_date = resolve_value_date(oldest.payment_due_date, step.date_policy,
                                           step.date_offset_days, calendar=calendar)
            if simulation_date < step_date:
                continue
            if step.event_type == "warning":
                if index in episode.warned_steps:
                    continue
                episode.warned_steps.add(index)
                self._emit_operator_message(
                    severity="warning",
                    message_type="non_payment_warning",
                    agent_id=debtor_agent_id,
                    invoice_id=oldest.invoice_id,
                    settlement_demand_id=(contract.contract_id
                                          if contract.category == "settlement_demand" else None),
                    body=step.text,
                    tick_id=tick_id,
                    simulation_date=simulation_date,
                    message_id=(f"msg_{tick_id}_non_payment_warning_{contract.product_id}_"
                                f"{contract.contract_id}_{index}_{debtor_agent_id}"),
                    extra={
                        "text": step.text,
                        "unpaid_aggregate": self._money(aggregate, oldest.currency),
                        "creditor_agent_id": creditor_agent_id,
                        "creditor_product_id": creditor_product_id or None,
                        "debtor_agent_id": debtor_agent_id,
                        "fee_id": contract.contract_id if contract.category == "fee" else None,
                        "payment_due_date": oldest.payment_due_date.isoformat(),
                    },
                )
            elif step.event_type == "penalty":
                last = episode.penalty_fired_on.get(index)
                if last is not None:
                    if not step.continues or simulation_date <= last:
                        continue
                    if simulation_date < self._next_penalty_date(
                            step, last, oldest.payment_due_date, calendar):
                        continue
                episode.penalty_fired_on[index] = simulation_date
                self._issue_penalty_invoice(contract, step, key, oldest, aggregate,
                                            tick_id, simulation_date, calendar)
            else:  # disable_tx
                gate = self._gate_product(creditor_agent_id, creditor_product_id)
                if gate is not None:
                    # Fires on every evaluation while its conditions hold, so
                    # a gate lifted by `EnableTx` closes again (decision 16).
                    gate.sequence_disable_tx(debtor_agent_id, key)

    @staticmethod
    def _next_penalty_date(step: NonPaymentStepConfig, last_fire: _date_t,
                           payment_due_date: _date_t,
                           calendar: Optional[Calendar]) -> _date_t:
        """Recurrence date of a continuing penalty (ADR-0007 decision 17).
        `previous_fire`: the recurrence policy counted from the last fire.
        `payment_due_date`: the policy applied repeatedly from the due date;
        the next date of that series after the last fire."""
        policy, offset = step.recurrence_date_policy, step.recurrence_date_offset_days
        if step.recurrence_anchor == "previous_fire":
            return resolve_value_date(last_fire, policy, offset, calendar=calendar)
        current = payment_due_date
        while True:
            following = resolve_value_date(current, policy, offset, calendar=calendar)
            if following <= current:
                # A policy that does not advance recurs on every tick.
                return last_fire
            if following > last_fire:
                return following
            current = following

    def _issue_penalty_invoice(self, contract: _NonPaymentContract, step: NonPaymentStepConfig,
                               key: tuple, oldest: _OpenPayable, aggregate: float,
                               tick_id: int, simulation_date: _date_t,
                               calendar: Optional[Calendar]) -> None:
        """Spec 33 §Non-payment consequences: one fee invoice from the
        creditor to the debtor, issued on the fire date, due by the
        originating contract's payment-due policy, paid by the debtor with its
        fee payment policy."""
        sim = self.cfg.simulation
        creditor_agent_id, creditor_product_id, debtor_agent_id = key[3], key[4], key[5]
        amount = 0.0
        if step.amount_percentage is not None:
            amount += float(step.amount_percentage) * aggregate
        currency = oldest.currency
        if step.fixed_amount is not None:
            amount += float(step.fixed_amount.amount)
        amount = round_amount(amount, sim.amount_scale_dp, sim.amount_rounding_mode)
        if amount <= 0:
            return
        try:
            due_date = resolve_value_date(simulation_date, contract.payment_due_date_policy,
                                          contract.payment_due_date_offset_days,
                                          calendar=calendar)
        except Exception:
            due_date = simulation_date
        # The debtor's product as the overdue invoice names it; none when the
        # debtor is the Pop of a banked `Load` (it pays from its own funds).
        debtor_product_id = (oldest.payer_product_id
                             if debtor_agent_id == oldest.payer_agent_id else None)
        invoice_id = (f"inv_{step.penalty_fee_id}_{simulation_date.isoformat()}_"
                      f"{creditor_product_id or creditor_agent_id}_{debtor_agent_id}_penalty")
        seen = self._invoice_id_counts.get(invoice_id, 0)
        self._invoice_id_counts[invoice_id] = seen + 1
        if seen:
            invoice_id = f"{invoice_id}_r{seen + 1}"
        invoice = InvoiceEvent(
            invoice_id=invoice_id,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=contract.profile_id,
            invoice_category="fee",
            creditor_agent_id=creditor_agent_id,
            creditor_product_id=creditor_product_id or None,
            debtor_agent_id=debtor_agent_id,
            debtor_product_id=debtor_product_id,
            beneficiary_product_id=creditor_product_id or creditor_agent_id,
            payer_agent_id=debtor_agent_id,
            payer_product_id=debtor_product_id,
            fee_id=step.penalty_fee_id,
            settlement_demand_id=None,
            accrual_date=simulation_date,
            invoice_issue_date=simulation_date,
            payment_due_date=due_date,
            accrual_tick_id=tick_id,
            amount=amount,
            currency=currency,
            status="invoiced",
            payable=True,
            settlement_status="pending",
            component_count=1,
            component_tick_ids=(tick_id,),
        )
        self._emit_invoice(invoice)
        self._register_open_payable(invoice, issuing_product_id=contract.product_id,
                                    is_penalty=True)

    # ------------------------------------------------------------------ root routing (ADR-0005)

    def route_root(self,
                   origin_vendor,
                   origin_product: GenericProduct,
                   ctx: IntentContext,
                   requested_txn_count: float,
                   requested_total_amount: float) -> TransactDecisionResult:
        """Resolve a Pop-emitted root along its whole synchronous route and
        commit one accepted quantity on every product of the path (spec 33
        §Acceptance ratio, §Stage execution along the path).

        Stage 2 (spec 33 §Channel messages): the channel first turns the root
        into its approval message — the root id itself (`financial`) under
        `single_message`, `<root>-Authorization` under `dual_message` — and
        that message is matched in the channel's profile. The approval chain
        alone decides the root; what the Pop receives is the accepted
        quantity (the authorized quantity under `dual_message`).

        Called from `VendorAgent.handle_transact_from_pop` inside the Pop's
        `Transact()` so the Pop receives the path result in the same call.
        """
        tick_id, simulation_date = self._current_tick()
        requested_txn_count = float(requested_txn_count)
        requested_total_amount = float(requested_total_amount)
        channel = origin_product if isinstance(origin_product, SinkChannelProduct) else None
        if channel is not None:
            message_id, message_kind = channel.approval_message(ctx.root_kind)
            pattern: Optional[str] = channel.message_pattern
        else:
            # Spec 33 §Stage 3 §Issuer-directed roots: `Onboard`, `Load` and
            # `Withdraw` at the instrument; message_kind is absent.
            message_id, message_kind, pattern = ctx.root_kind, None, None
        ctx = replace(ctx, message_kind=message_kind, root_tick_id=tick_id)
        if channel is not None and ctx.category is not None:
            # Spec 33 §Stage 5 (ADR-0005 decision 34): the merchant codes the
            # spend from its coding table and the need's category; every
            # later hop copies the fields. No draw is made for 3DS.
            coding = channel.coding_for(ctx.category)
            if coding is not None:
                ctx = ctx.with_coding(coding.mcc, float(coding.threeds_rate))
        root_intent_id = self._root_intent_id(ctx, tick_id)

        node = self._evaluate_path(
            vendor=origin_vendor,
            product=origin_product,
            incoming_intent_id=message_id,
            ctx=ctx,
            visited=frozenset(),
            tick_id=tick_id,
            simulation_date=simulation_date,
            requested_amount=requested_total_amount,
        )
        # The root is still emitted once, as original_incoming with the root
        # id (spec 33 §Channel messages); legs carry the message id as parent.
        original = self._original_intent(
            intent_id=ctx.root_kind, node=node, origin_product=origin_product,
            ctx=ctx, root_intent_id=root_intent_id, tick_id=tick_id,
            simulation_date=simulation_date, txn_count=requested_txn_count,
            amount=requested_total_amount,
        )

        reason: Optional[str] = None
        if node.path_ratio <= 0.0:
            # Spec 33 §Path ratio of zero: root rejected, nothing committed
            # anywhere. Reason = first failing product; failures below the
            # origin keep the SYNC_SUBDEP_FAILED:<reason> form.
            reason = self._root_fail_reason(node)
        elif ctx.is_purchase and ctx.applies_friction and not _path_reaches(node, ctx.instrument):
            # Spec 33 §Stage 3 §Approval needs the instrument: an approval
            # message whose synchronous route does not include the instrument
            # has path ratio 0.
            reason = "INSTRUMENT_NOT_ON_ROUTE"
        if reason is not None:
            self._emit_intent(replace(original, status="rejected", reason_code=reason))
            self._emit_rejected_legs(node, root_intent_id)
            return TransactDecisionResult.rejected(requested_txn_count, requested_total_amount,
                                                   reason, pattern)

        accepted_count = requested_txn_count * node.path_ratio
        accepted_amount = requested_total_amount * node.path_ratio
        self._emit_intent(replace(original, txn_count=accepted_count, amount=accepted_amount,
                                  status="executed", reason_code="OK"))
        self._commit_path(node, accepted_count, accepted_amount, root_intent_id,
                          tick_id, simulation_date)
        self._tally(ctx, accepted_count, accepted_amount)
        if channel is not None and message_kind == MESSAGE_KIND_AUTHORIZATION:
            # Spec 33 §Authorization chain: the channel records an open
            # authorization; its clearing follows capture_delay_days later.
            channel.record_authorization(root_intent_id, ctx, accepted_count, accepted_amount)
        return TransactDecisionResult(
            accepted_count,
            requested_txn_count - accepted_count,
            accepted_amount,
            requested_total_amount - accepted_amount,
            "OK",
            pattern,
        )

    def route_clearing(self, origin_vendor, channel: SinkChannelProduct,
                       auth: OpenAuthorization) -> bool:
        """Submit the clearing chain of an open authorization (spec 33
        §Clearing chain; spec 31 §SinkChannelProduct `SubmitDueClearings()`).

        The chain is synchronous inside the current tick, matched from
        `<root>-Clearing` at the channel, and stopped only by gates: own ratio
        of every product is 1 or 0, so the path ratio is 0 or 1 and no draw is
        made. With path ratio 1 every product runs its stages with the cleared
        quantity and, for a Spend, commits it to its successful counters; the
        instrument releases the hold of the authorization being closed. With
        path ratio 0 nothing is committed, `rejected` events carry the reason
        and the authorization stays open (retried next tick). A clearing
        produces no `action_outcome`. Returns True when the chain was accepted.
        """
        tick_id, simulation_date = self._current_tick()
        message_id, message_kind = channel.clearing_message(auth.ctx.root_kind)
        ctx = auth.ctx.with_message(message_kind)
        cleared_count, cleared_amount = channel.cleared_quantity(auth)

        node = self._evaluate_path(
            vendor=origin_vendor,
            product=channel,
            incoming_intent_id=message_id,
            ctx=ctx,
            visited=frozenset(),
            tick_id=tick_id,
            simulation_date=simulation_date,
            requested_amount=cleared_amount,
        )
        original = self._original_intent(
            intent_id=message_id, node=node, origin_product=channel, ctx=ctx,
            root_intent_id=auth.root_intent_id, tick_id=tick_id,
            simulation_date=simulation_date, txn_count=cleared_count,
            amount=cleared_amount, authorized=(auth.authorized_txn_count, auth.authorized_amount),
        )
        if node.path_ratio <= 0.0:
            reason = self._root_fail_reason(node)
            self._emit_intent(replace(original, status="rejected", reason_code=reason))
            self._emit_rejected_legs(node, auth.root_intent_id,
                                     authorized=(auth.authorized_txn_count, auth.authorized_amount))
            return False

        self._emit_intent(replace(original, status="executed", reason_code="OK"))
        self._commit_path(node, cleared_count, cleared_amount, auth.root_intent_id,
                          tick_id, simulation_date,
                          authorized=(auth.authorized_txn_count, auth.authorized_amount))
        self._tally(ctx, cleared_count, cleared_amount)
        return True

    def _original_intent(self, *, intent_id: str, node: "_PathNode",
                         origin_product: GenericProduct, ctx: IntentContext,
                         root_intent_id: str, tick_id: int, simulation_date: _date_t,
                         txn_count: float, amount: float,
                         authorized: Optional[tuple[float, float]] = None) -> TransactionIntent:
        """The `original_incoming` event of a chain at the channel."""
        return TransactionIntent(
            intent_id=intent_id,
            parent_intent_id=None,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=node.profile.pipeline_profile_id if node.profile else "",
            source_product_id=origin_product.product_id,
            destination_role="",
            destination_product_id="",
            destination_vendor_id="",
            txn_count=txn_count,
            amount=amount,
            currency=self.default_currency,
            value_date_policy="same_day",
            value_date_offset_days=0,
            resolved_value_date=simulation_date,
            intent_stage="original_incoming",
            root_intent_id=root_intent_id,
            routing_completion_mode="",
            context=ctx,
            authorized_txn_count=authorized[0] if authorized else None,
            authorized_amount=authorized[1] if authorized else None,
        )

    @staticmethod
    def _root_intent_id(ctx: IntentContext, tick_id: int) -> str:
        """Deterministic key shared by a root and all its derivatives, unique
        per root instance (tick, Pop, instrument, origin, root kind). A
        clearing in a later tick repeats the id of its authorization (ADR-0005
        decision 21)."""
        base = (f"{ctx.root_kind}:t{tick_id}:{ctx.pop_id}:"
                f"{ctx.instrument_vendor_id}/{ctx.instrument_product_id}:"
                f"{ctx.origin_vendor_id}/{ctx.origin_product_id}")
        if ctx.need_key is not None:
            # Spec 33 §Stage 5: one Spend root per need, instrument and channel.
            base += f":{ctx.geography}/{ctx.category}/{ctx.presence}"
        return base

    @staticmethod
    def _root_fail_reason(node: "_PathNode") -> str:
        if node.own_ratio <= 0.0:
            return node.own_reason
        return f"SYNC_SUBDEP_FAILED:{node.fail_reason}"

    def available_balance(self, vendor_id: str, product_id: str, pop_id: str) -> float:
        """Spec 33 §Available balance of a Pop at an instrument, as the
        instrument reports it (balance − holds)."""
        vendor = self.model.vendors.get(vendor_id)
        product = vendor.products.get(product_id) if vendor is not None else None
        if product is None:
            return 0.0
        return float(product.available_balance(pop_id))

    def _evaluate_path(self,
                       vendor,
                       product: GenericProduct,
                       incoming_intent_id: str,
                       ctx: IntentContext,
                       visited: frozenset,
                       tick_id: int,
                       simulation_date: _date_t,
                       requested_amount: float = 0.0) -> _PathNode:
        """Depth-first evaluation of a product and its synchronous legs
        (spec 33 §Chained routing, §Acceptance ratio, §Determinism: products
        depth-first along the route, legs in authoring order; one friction
        draw per product per incoming intent). `requested_amount` is the
        root's requested amount, which every leg carries, for the balance
        factor at the instrument (spec 33 §Stage 3). Nothing is mutated here."""
        profile = (self._profile_index.get(product.cfg_profile_id)
                   if product.cfg_profile_id else None)
        key = (vendor.vendor_id, product.product_id, incoming_intent_id)
        if key in visited:
            return _PathNode(vendor=vendor, product=product, profile=profile,
                             incoming_intent_id=incoming_intent_id, ctx=ctx,
                             own_ratio=0.0, own_reason="ROUTE_CYCLE",
                             path_ratio=0.0, fail_reason="ROUTE_CYCLE")
        visited = visited | {key}

        own_reason = vendor.gate_reason()
        if own_reason is None:
            # ADR-0007: the product refuses the service it delivers to a
            # counterparty whose gate it has closed. Like any gate it stops a
            # clearing too and makes no draw.
            own_reason = product.counterparty_gate_reason(
                ctx, funding_rail=self._is_funding_rail_of(product, ctx))
        if own_reason is not None:
            own_ratio = 0.0
        else:
            own_ratio, own_reason = product.own_ratio(ctx, self.model.random, requested_amount)
        node = _PathNode(vendor=vendor, product=product, profile=profile,
                         incoming_intent_id=incoming_intent_id, ctx=ctx,
                         own_ratio=own_ratio, own_reason=own_reason,
                         path_ratio=own_ratio,
                         fail_reason=(own_reason if own_ratio <= 0.0 else "OK"))
        if own_ratio <= 0.0 or profile is None:
            # A closed product forwards nothing; a product without a profile
            # is the terminal for every intent.
            return node

        # Spec 33 §Incoming intent matching: exact match, else terminal.
        intent_cfg = next(
            (i for i in profile.transaction_intents if i.intent_id == incoming_intent_id),
            None,
        )
        if intent_cfg is None:
            return node

        child_ctx = ctx.with_upstream(vendor.vendor_id, product.product_id)
        resolver = self._resolver_for(product, ctx)
        for dest in intent_cfg.destinations:  # authoring order
            leg_intent, dest_vendor, dest_product, leg_reason = self._materialize_leg(
                profile=profile,
                source_product=product,
                source_vendor_id=vendor.vendor_id,
                parent_intent_id=incoming_intent_id,
                dest=dest,
                resolver=resolver,
                ctx=child_ctx,
                tick_id=tick_id,
                simulation_date=simulation_date,
            )
            if leg_intent is None:
                # Destination resolved to a local sink (no forwarding).
                continue
            sync = dest.routing_completion_mode == "synchronous"
            if dest_vendor is None or dest_product is None:
                leg = _LegPlan(intent=leg_intent, sync=sync, child=None, reason_code=leg_reason)
                node.legs.append(leg)
                if sync:
                    node.path_ratio = 0.0
                    if node.fail_reason == "OK":
                        node.fail_reason = leg_reason
                continue
            if not sync:
                node.legs.append(_LegPlan(intent=leg_intent, sync=False, child=None))
                continue
            child = self._evaluate_path(
                vendor=dest_vendor, product=dest_product,
                incoming_intent_id=dest.outgoing_intent_id, ctx=child_ctx,
                visited=visited, tick_id=tick_id, simulation_date=simulation_date,
                requested_amount=requested_amount,
            )
            node.legs.append(_LegPlan(intent=leg_intent, sync=True, child=child))
            node.path_ratio *= child.path_ratio
            if child.path_ratio <= 0.0 and node.fail_reason == "OK":
                node.fail_reason = child.fail_reason
        return node

    def _commit_path(self,
                     node: _PathNode,
                     accepted_count: float,
                     accepted_amount: float,
                     root_intent_id: str,
                     tick_id: int,
                     simulation_date: _date_t,
                     authorized: Optional[tuple[float, float]] = None) -> None:
        """Commit one accepted quantity on every product of the path.

        Events for forwarded intents are emitted in forwarding order; the
        products' stages run in post-order: a product's stages run after the
        stages of the products it routed to, legs in authoring order (spec 33
        §Stage execution along the path). `authorized` is set on a clearing
        chain: the authorization quantity it closes, carried on every event
        and handed to the instrument so it releases the hold in full. A
        clearing of zero quantity (`capture_rate` 0) still releases the hold
        but runs no stage (spec 33 §Zero cleared quantity).
        """
        triggers: dict[str, tuple[float, float]] = {
            node.incoming_intent_id: (accepted_count, accepted_amount),
        }
        auth_count = authorized[0] if authorized else None
        auth_amount = authorized[1] if authorized else None
        for leg in node.legs:
            intent = replace(leg.intent, txn_count=accepted_count, amount=accepted_amount,
                             root_intent_id=root_intent_id,
                             authorized_txn_count=auth_count, authorized_amount=auth_amount)
            if leg.sync:
                self._emit_intent(replace(intent, status="executed", reason_code="OK_UPSTREAM"))
                if leg.child is not None:
                    self._commit_path(leg.child, accepted_count, accepted_amount,
                                      root_intent_id, tick_id, simulation_date, authorized)
                triggers[intent.intent_id] = (accepted_count, accepted_amount)
            else:
                # Spec 33 §Asynchronous legs: carry the parent's accepted
                # quantity; emitted pending, resolved on/after value date.
                pending = replace(intent, status="pending", reason_code="OK")
                self._emit_intent(pending)
                self._pending_async.append(_PendingAsync(
                    intent=pending,
                    source_vendor_id=node.vendor_id,
                    source_product_id=node.product.product_id,
                ))
        node.product.commit_transact(node.ctx, accepted_count, accepted_amount,
                                     authorized_amount=auth_amount or 0.0)
        self._hold_for_debit(node, accepted_amount)
        zero_quantity = accepted_count <= 0.0 and accepted_amount <= 0.0
        if node.profile is not None and not zero_quantity:
            self._run_profile_stages(
                profile=node.profile,
                owning_product=node.product,
                owning_vendor_id=node.vendor_id,
                resolver=self._resolver_for(node.product, node.ctx),
                tick_id=tick_id,
                simulation_date=simulation_date,
                trigger_amounts=triggers,
            )

    # ------------------------------------------------------------------ pending-debit holds (decision 71)

    @staticmethod
    def _instruction_key(ctx: IntentContext) -> tuple:
        """One accepted root of a Pop at an instrument: root kind, Pop,
        instrument, origin, root tick and need. A clearing shares it with
        its authorization."""
        return (ctx.root_kind, ctx.pop_id, ctx.instrument_vendor_id, ctx.instrument_product_id,
                ctx.origin_vendor_id, ctx.origin_product_id, ctx.root_tick_id,
                ctx.geography, ctx.category, ctx.presence)

    def _debit_hold_of(self, product: GenericProduct, ctx: Optional[IntentContext]) -> Optional[tuple]:
        """The hold an instruction of `ctx` places at `product`, or None: a
        `Spend` message that moves money, or a `Withdraw`, at the instrument
        of the context, when that instrument has a balance container."""
        if ctx is None or ctx.instrument != product.key or not product.has_balance_container:
            return None
        if ctx.root_kind == "Spend":
            if not ctx.moves_money:
                return None
        elif ctx.root_kind != "Withdraw":
            return None
        return (product.key, ctx.pop_id, self._instruction_key(ctx))

    def _debit_expected(self, product: GenericProduct, incoming_intent_id: str) -> bool:
        """Whether the instrument's profile authors a customer-funds debit
        that an accepted `incoming_intent_id` leads to: an asset-transfer
        rule that draws the balance container for the amount of an intent of
        that chain, or of a settlement demand (of any profile) that follows
        from one."""
        cache_key = (product.product_id, incoming_intent_id)
        known = self._debit_expected_cache.get(cache_key)
        if known is not None:
            return known
        profile = self._profile_index.get(product.cfg_profile_id) if product.cfg_profile_id else None
        expected = False
        if profile is not None:
            fee_ids = {f.fee_id for other in self._profile_index.values()
                       for seq in other.fee_sequences for f in seq.fees}
            # A rule that takes a fee from the row is not the debit of the
            # instruction's own amount.
            debit_triggers = {rule.trigger_id for rule in profile.asset_transfer_rules
                              if rule.source_container_ref == product.balance_container_ref
                              and rule.amount_basis != "fee_amount"
                              and rule.trigger_id not in fee_ids}
            # The intent ids of the chain the incoming intent belongs to, up
            # and down the authored routes, then every fee and demand that
            # follows from them. Reading too wide costs nothing: a hold with
            # no debit left to wait for ends with the settlement pass.
            reached = {incoming_intent_id}
            grew = bool(debit_triggers)
            while grew:
                grew = False
                for other in self._profile_index.values():
                    for intent_cfg in other.transaction_intents:
                        chain = {intent_cfg.intent_id} | {
                            d.outgoing_intent_id for d in intent_cfg.destinations}
                        if reached & chain and not chain <= reached:
                            reached |= chain
                            grew = True
                    items = [(f.fee_id, f.trigger_ids) for seq in other.fee_sequences for f in seq.fees]
                    items += [(d.settlement_demand_id, d.trigger_ids)
                              for seq in other.settlement_demand_sequences
                              for d in seq.settlement_demands]
                    for item_id, trigger_ids in items:
                        if item_id not in reached and reached.intersection(trigger_ids):
                            reached.add(item_id)
                            grew = True
            expected = bool(debit_triggers & reached)
        self._debit_expected_cache[cache_key] = expected
        return expected

    def _hold_for_debit(self, node: _PathNode, accepted_amount: float) -> None:
        """Spec 31 §Holds (decision 71): an accepted `Spend` that moves money
        and an accepted `Withdraw` reduce the Pop's available balance at the
        instrument until their customer-funds debit executes or is
        terminally rejected. No hold where the profile authors no such debit."""
        hold = self._debit_hold_of(node.product, node.ctx)
        if hold is None or accepted_amount <= 0.0:
            return
        if not self._debit_expected(node.product, node.incoming_intent_id):
            return
        node.product.hold_pending_debit(hold[1], hold[2], accepted_amount)

    def _instrument_of_hold(self, hold: tuple) -> Optional[GenericProduct]:
        vendor = self.model.vendors.get(hold[0][0])
        return vendor.products.get(hold[0][1]) if vendor is not None else None

    def _debit_waits(self, pending: "_PendingTransfer") -> None:
        """A customer-funds debit was refused by a custodian that cannot act:
        not a terminal rejection. The instruction's hold stays; a debit of
        an instruction whose hold has already ended holds its own amount."""
        hold = pending.hold
        if hold is None:
            return
        waiting = self._waiting_debits.setdefault(hold, [])
        waiting.append(pending.amount)
        # The hold covers what will be drawn from the row: the waiting
        # amounts as the transfers carry them (rounded for the wire).
        product = self._instrument_of_hold(hold)
        if product is not None:
            product.hold_pending_debit_at_least(hold[1], hold[2], sum(waiting))

    def _debit_done(self, pending: "_PendingTransfer", waited: bool) -> None:
        """A customer-funds debit executed or was terminally rejected: its
        amount leaves the hold of its instruction. A debit of that
        instruction that still waits keeps its own amount held."""
        hold = pending.hold
        if hold is None:
            return
        product = self._instrument_of_hold(hold)
        if waited:
            waiting = self._waiting_debits.get(hold, [])
            if pending.amount in waiting:
                waiting.remove(pending.amount)
            if not waiting:
                self._waiting_debits.pop(hold, None)
        still_waiting = self._waiting_debits.get(hold)
        if product is None:
            return
        # The part of the hold this debit stood for ends; what is left of
        # the instruction (another debit of it not yet run) stays held.
        half_unit = 0.5 * 10 ** (-self.cfg.simulation.amount_scale_dp)
        product.reduce_pending_debit(hold[1], hold[2], pending.amount, tolerance=half_unit)
        if still_waiting:
            product.hold_pending_debit_at_least(hold[1], hold[2], sum(still_waiting))

    def _release_finished_holds(self) -> None:
        """End of the settlement pass: an instruction with no debit waiting
        and nothing of its chain outstanding (no demand still to be invoiced
        or paid) has no customer-funds debit left to wait for."""
        held = [(product, pop_id, instruction)
                for vendor_id in sorted(self.model.vendors)
                for product_id, product in sorted(self.model.vendors[vendor_id].products.items())
                for pop_id, instruction in product.pending_debit_instructions()]
        if not held:
            return
        outstanding: set[tuple] = set()
        for group in self._demand_invoice_groups.values():
            outstanding.update(self._instruction_key(c.ctx) for c in group.components
                               if c.ctx is not None)
        for payable in self._open_payables.values():
            if not payable.resolved:
                outstanding.update(self._instruction_key(c.ctx) for c in payable.components
                                   if c.ctx is not None)
        for product, pop_id, instruction in held:
            if instruction in outstanding:
                continue
            if self._waiting_debits.get((product.key, pop_id, instruction)):
                continue
            product.release_pending_debit(pop_id, instruction)

    def _emit_rejected_legs(self, node: _PathNode, root_intent_id: str,
                            authorized: Optional[tuple[float, float]] = None) -> None:
        """Observability for a rejected path: every planned forwarded intent is
        emitted once as `rejected` with the requested quantity."""
        auth_count = authorized[0] if authorized else None
        auth_amount = authorized[1] if authorized else None
        for leg in node.legs:
            child = leg.child
            if child is None:
                reason = leg.reason_code if leg.reason_code != "OK_UPSTREAM" else "ROOT_REJECTED"
            elif child.own_ratio <= 0.0:
                reason = child.own_reason
            elif child.path_ratio <= 0.0:
                reason = f"SYNC_SUBDEP_FAILED:{child.fail_reason}"
            else:
                reason = "ROOT_REJECTED"
            self._emit_intent(replace(leg.intent, status="rejected", reason_code=reason,
                                      root_intent_id=root_intent_id,
                                      authorized_txn_count=auth_count,
                                      authorized_amount=auth_amount))
            if child is not None:
                self._emit_rejected_legs(child, root_intent_id, authorized)

    # ------------------------------------------------------------------ async resolution

    def _resolve_pending_async(self,
                                tick_id: int,
                                simulation_date: _date_t) -> None:
        """Resolve pending async legs whose resolved_value_date <= simulation_date.

        Spec 52 §Ordering requirement (async): resolution tick emits routed
        intent as executed or rejected; destination processing follows if
        executed, as for any routed intent arriving at a product (spec 33
        §Chained routing). Preserves `intent_id` + `root_intent_id` from the
        origin tick for correlation continuity. Never changes the already
        resolved root.
        """
        if not self._pending_async:
            return
        still_pending: list[_PendingAsync] = []
        due_now: list[_PendingAsync] = []
        for p in self._pending_async:
            if p.intent.resolved_value_date <= simulation_date:
                due_now.append(p)
            else:
                still_pending.append(p)
        # Deterministic order so replays emit identical streams.
        due_now.sort(key=lambda p: (p.intent.resolved_value_date,
                                     p.intent.root_intent_id,
                                     p.intent.intent_id,
                                     p.intent.destination_product_id))
        self._pending_async = still_pending
        for p in due_now:
            dest_vendor = self.model.vendors.get(p.intent.destination_vendor_id)
            dest_product = (dest_vendor.products.get(p.intent.destination_product_id)
                            if dest_vendor is not None else None)
            if dest_vendor is None or dest_product is None or p.intent.context is None:
                self._emit_intent(replace(p.intent, tick_id=tick_id,
                                          simulation_date=simulation_date,
                                          status="rejected", reason_code="PRODUCT_NOT_FOUND"))
                continue
            node = self._evaluate_path(
                vendor=dest_vendor, product=dest_product,
                incoming_intent_id=p.intent.intent_id, ctx=p.intent.context,
                visited=frozenset(), tick_id=tick_id, simulation_date=simulation_date,
                requested_amount=float(p.intent.amount),
            )
            if node.path_ratio <= 0.0:
                self._emit_intent(replace(p.intent, tick_id=tick_id,
                                          simulation_date=simulation_date,
                                          status="rejected",
                                          reason_code=self._root_fail_reason(node)))
                self._emit_rejected_legs(node, p.intent.root_intent_id)
                continue
            accepted_count = float(p.intent.txn_count) * node.path_ratio
            accepted_amount = float(p.intent.amount) * node.path_ratio
            self._emit_intent(replace(p.intent, tick_id=tick_id, simulation_date=simulation_date,
                                      txn_count=accepted_count, amount=accepted_amount,
                                      status="executed", reason_code="OK_UPSTREAM"))
            self._commit_path(node, accepted_count, accepted_amount, p.intent.root_intent_id,
                              tick_id, simulation_date)

    # ------------------------------------------------------------------ resolvers + materialization

    def _bindings_lookup(self, vendor_id: str, product_id: str) -> Optional[PipelineRoleBindings]:
        return self._bindings_index.get((vendor_id, product_id))

    def _resolver_for(self, product: GenericProduct, ctx: Optional[IntentContext]) -> RoleResolver:
        """Role resolver for `product` processing an intent with context `ctx`
        (spec 33 §Context-resolved role references)."""
        return RoleResolver(product.cfg_role_bindings, ctx=ctx,
                            bindings_lookup=self._bindings_lookup,
                            custodian_lookup=self._is_custodian_product)

    def _materialize_leg(self,
                         profile: PipelineProfileConfig,
                         source_product: GenericProduct,
                         source_vendor_id: str,
                         parent_intent_id: str,
                         dest: TransactionDestinationConfig,
                         resolver: RoleResolver,
                         ctx: IntentContext,
                         tick_id: int,
                         simulation_date: _date_t):
        """Build the outgoing intent template for one destination leg.

        Returns `(intent, dest_vendor, dest_product, reason)`. `intent` is None
        for a local-sink destination (nothing to forward). `dest_vendor` /
        `dest_product` are None when the destination does not resolve to an
        existing product; `reason` then names why.
        """
        reason = "OK_UPSTREAM"
        dest_product_id = ""
        dest_vendor_id = ""
        try:
            resolved = resolver.resolve(dest.destination_role)
        except RoleResolutionError:
            resolved = None
            reason = "DESTINATION_UNRESOLVED"
        if resolved is not None:
            if resolved.local:
                return None, None, None, "LOCAL"
            dest_product_id = resolved.product_id or ""
            dest_vendor_id = resolved.agent_id or ""
            if dest_product_id and not dest_vendor_id:
                dest_vendor_id = _vendor_of_product(self.model, dest_product_id) or ""
            if not dest_product_id:
                reason = "DESTINATION_UNRESOLVED"
        dest_vendor = self.model.vendors.get(dest_vendor_id) if dest_vendor_id else None
        dest_product = dest_vendor.products.get(dest_product_id) if dest_vendor is not None else None
        if (dest_vendor is None or dest_product is None) and reason == "OK_UPSTREAM":
            reason = "PRODUCT_NOT_FOUND"
        cal = self._calendar_for_vendor(source_vendor_id)
        try:
            v_date = resolve_value_date(simulation_date, dest.value_date_policy,
                                        dest.value_date_offset_days, calendar=cal)
        except Exception:
            v_date = simulation_date
        intent = TransactionIntent(
            intent_id=dest.outgoing_intent_id,
            parent_intent_id=parent_intent_id,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=profile.pipeline_profile_id,
            source_product_id=source_product.product_id,
            destination_role=dest.destination_role,
            destination_product_id=dest_product_id,
            destination_vendor_id=dest_vendor_id,
            txn_count=0.0,
            amount=0.0,
            currency=self.default_currency,
            value_date_policy=dest.value_date_policy,
            value_date_offset_days=dest.value_date_offset_days,
            resolved_value_date=v_date,
            intent_stage="routed_outgoing",
            root_intent_id="",
            routing_completion_mode=dest.routing_completion_mode,
            status="pending",
            reason_code="",
            context=ctx,
        )
        if dest_vendor is None or dest_product is None:
            return intent, None, None, reason
        return intent, dest_vendor, dest_product, reason

    # ------------------------------------------------------------------ destination / source stages

    def _run_profile_stages(self,
                            profile: PipelineProfileConfig,
                            owning_product: GenericProduct,
                            owning_vendor_id: str,
                            resolver: RoleResolver,
                            tick_id: int,
                            simulation_date: _date_t,
                            trigger_amounts: dict[str, tuple[float, float]]) -> None:
        """Stages 2-4 of v3_runtime (fees / postings / transfers)."""
        cal = self._calendar_for_vendor(owning_vendor_id)
        fee_amounts: dict[str, tuple[int, float]] = {}
        for seq in profile.fee_sequences:
            for fee_cfg in seq.fees:
                total_count = 0
                total_basis = 0.0
                fired: Optional[str] = None
                for tid in fee_cfg.trigger_ids:
                    if tid in trigger_amounts:
                        c, a = trigger_amounts[tid]
                    elif tid in fee_amounts:
                        c, a = fee_amounts[tid]
                    else:
                        continue
                    total_count += c
                    total_basis += a
                    fired = fired or tid
                if total_count == 0 and total_basis == 0:
                    continue
                fee = self._compute_fee(
                    fee_cfg=fee_cfg,
                    sequence_id=seq.sequence_id,
                    profile=profile,
                    owning_product=owning_product,
                    owning_vendor_id=owning_vendor_id,
                    resolver=resolver,
                    tick_id=tick_id,
                    simulation_date=simulation_date,
                    txn_count=total_count,
                    amount_basis=total_basis,
                    calendar=cal,
                    trigger_id=fired,
                )
                if fee is None:
                    continue
                fee_amounts[fee_cfg.fee_id] = (total_count, fee.fee_amount)
                self._emit_fee(fee)
                # Deferred-settlement fees (including non-payable advisements)
                # fold into the fee invoice aggregation table. Aggregation key
                # is invoice_issue_date, emission happens on that date.
                if fee.settlement_trigger_event == "invoice_transaction_event":
                    self._queue_fee_invoice_component(fee, fee_cfg, resolver.ctx)

        # Spec 40 §settlement_demand_sequences (v4): settlement-demand accruals
        # execute after fees in the profile so fee amounts can feed demand
        # triggers when authored that way. Each accrual folds into its group
        # via signed directional aggregation for natural refund/purchase netting.
        for seq in profile.settlement_demand_sequences:
            for dcfg in seq.settlement_demands:
                total_count = 0
                total_basis = 0.0
                fired = None
                for tid in dcfg.trigger_ids:
                    if tid in trigger_amounts:
                        c, a = trigger_amounts[tid]
                    elif tid in fee_amounts:
                        c, a = fee_amounts[tid]
                    else:
                        continue
                    total_count += c
                    total_basis += a
                    fired = fired or tid
                if total_count == 0 and total_basis == 0:
                    continue
                demand = self._compute_settlement_demand(
                    dcfg=dcfg,
                    sequence_id=seq.sequence_id,
                    profile=profile,
                    owning_product=owning_product,
                    owning_vendor_id=owning_vendor_id,
                    resolver=resolver,
                    tick_id=tick_id,
                    simulation_date=simulation_date,
                    txn_count=total_count,
                    amount_basis=total_basis,
                    calendar=cal,
                    trigger_id=fired,
                )
                if demand is None:
                    continue
                self._emit_settlement_demand(demand)
                self._queue_settlement_demand_component(
                    demand=demand,
                    issuing_product_id=owning_product.product_id,
                    issuing_vendor_id=owning_vendor_id,
                    ctx=resolver.ctx,
                    txn_count=total_count,
                )

        for rule in profile.posting_rules:
            self._maybe_post(rule, profile, owning_product, resolver, tick_id,
                             simulation_date, trigger_amounts, fee_amounts, cal)

        for rule in profile.asset_transfer_rules:
            self._maybe_transfer(rule, profile, owning_product, owning_vendor_id,
                                 resolver, tick_id, simulation_date,
                                 trigger_amounts, fee_amounts, cal)

    # ------------------------------------------------------------------ fee / posting / transfer

    def _compute_fee(self,
                     fee_cfg: FeeConfig,
                     sequence_id: str,
                     profile: PipelineProfileConfig,
                     owning_product: GenericProduct,
                     owning_vendor_id: str,
                     resolver: RoleResolver,
                     tick_id: int,
                     simulation_date: _date_t,
                     txn_count: float,
                     amount_basis: float,
                     calendar: Optional[Calendar],
                     trigger_id: Optional[str] = None) -> Optional[FeeAccrual]:
        sim = self.cfg.simulation
        fixed = 0.0
        if fee_cfg.count_cost is not None:
            fixed = float(fee_cfg.count_cost.amount) * float(txn_count)
        percent = 0.0
        if fee_cfg.amount_percentage is not None:
            percent = float(fee_cfg.amount_percentage) * float(amount_basis)
        total = round_amount(fixed + percent, sim.amount_scale_dp, sim.amount_rounding_mode)

        try:
            beneficiary = resolver.resolve(fee_cfg.beneficiary_role)
        except RoleResolutionError:
            return None
        beneficiary_product_id: Optional[str] = None
        if fee_cfg.beneficiary_product_role:
            try:
                bp = resolver.resolve(fee_cfg.beneficiary_product_role)
                beneficiary_product_id = bp.product_id
            except RoleResolutionError:
                pass

        # Spec 40 §Intent of payer_role: prefer the fee_cfg's explicit
        # payer_role when present; else attempt the conventional "payer_role"
        # binding.
        payer_agent_id: Optional[str] = None
        payer_product_id: Optional[str] = None
        payer_role_name = fee_cfg.payer_role or "payer_role"
        try:
            payer_resolved = resolver.resolve(payer_role_name)
            payer_agent_id = payer_resolved.agent_id
            payer_product_id = payer_resolved.product_id
        except RoleResolutionError:
            pass

        currency = (fee_cfg.count_cost.currency if fee_cfg.count_cost else self.default_currency)

        # Spec 40 §Lifecycle date semantics: three separate dates. Derived
        # from explicit v4 fields when set; back-compat from legacy
        # settlement_value_date_* otherwise (same policy/offset for both).
        try:
            invoice_issue_date = resolve_value_date(
                simulation_date,
                fee_cfg.effective_invoice_issue_date_policy(),
                fee_cfg.effective_invoice_issue_date_offset_days(),
                calendar=calendar,
            )
        except Exception:
            invoice_issue_date = simulation_date
        try:
            payment_due_date = resolve_value_date(
                simulation_date,
                fee_cfg.effective_payment_due_date_policy(),
                fee_cfg.effective_payment_due_date_offset_days(),
                calendar=calendar,
            )
        except Exception:
            payment_due_date = invoice_issue_date

        return FeeAccrual(
            fee_id=fee_cfg.fee_id,
            sequence_id=sequence_id,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=profile.pipeline_profile_id,
            product_id=owning_product.product_id,
            # The first authored trigger that occurred in this stage run.
            trigger_id=trigger_id or (fee_cfg.trigger_ids[0] if fee_cfg.trigger_ids else ""),
            beneficiary_role=fee_cfg.beneficiary_role,
            beneficiary_agent_id=beneficiary.agent_id or owning_vendor_id,
            beneficiary_product_id=beneficiary_product_id or owning_product.product_id,
            payer_role=payer_role_name if payer_agent_id else None,
            payer_agent_id=payer_agent_id,
            payer_product_id=payer_product_id,
            txn_count_basis=round_count(txn_count, sim.count_rounding_mode),
            amount_basis=round_amount(amount_basis, sim.amount_scale_dp, sim.amount_rounding_mode),
            fixed_component=round_amount(fixed, sim.amount_scale_dp, sim.amount_rounding_mode),
            percent_component=round_amount(percent, sim.amount_scale_dp, sim.amount_rounding_mode),
            fee_amount=total,
            currency=currency,
            settlement_value_date_policy=fee_cfg.settlement_value_date_policy,
            settlement_value_date_offset_days=fee_cfg.settlement_value_date_offset_days,
            accrual_date=simulation_date,
            invoice_issue_date=invoice_issue_date,
            payment_due_date=payment_due_date,
            non_payable=bool(fee_cfg.non_payable_statement),
            settlement_trigger_event=fee_cfg.settlement_trigger_event,
            status="accrued",
        )

    def _compute_settlement_demand(self,
                                     dcfg: SettlementDemandConfig,
                                     sequence_id: str,
                                     profile: PipelineProfileConfig,
                                     owning_product: GenericProduct,
                                     owning_vendor_id: str,
                                     resolver: RoleResolver,
                                     tick_id: int,
                                     simulation_date: _date_t,
                                     txn_count: float,
                                     amount_basis: float,
                                     calendar: Optional[Calendar],
                                     trigger_id: Optional[str] = None,
                                     ) -> Optional[SettlementDemandAccrual]:
        """Spec 33 §SettlementDemandResult + spec 40 §settlement_demand_sequences."""
        sim = self.cfg.simulation
        fixed = 0.0
        if dcfg.count_cost is not None:
            fixed = float(dcfg.count_cost.amount) * float(txn_count)
        percent = 0.0
        if dcfg.amount_percentage is not None:
            percent = float(dcfg.amount_percentage) * float(amount_basis)
        total = round_amount(fixed + percent, sim.amount_scale_dp, sim.amount_rounding_mode)
        if total <= 0:
            return None

        try:
            creditor = resolver.resolve(dcfg.creditor_role)
            debtor = resolver.resolve(dcfg.debtor_role, allow_load_payer=True)
        except RoleResolutionError:
            return None
        # A product-only selector (`{ product_id: X }`) names a party through
        # the product's owner (spec 40 §pipeline_role_bindings).
        creditor_agent = creditor.agent_id or (
            _vendor_of_product(self.model, creditor.product_id) if creditor.product_id else None)
        debtor_agent = debtor.agent_id or (
            _vendor_of_product(self.model, debtor.product_id) if debtor.product_id else None)

        try:
            issue_date = resolve_value_date(
                simulation_date,
                dcfg.invoice_issue_date_policy,
                dcfg.invoice_issue_date_offset_days,
                calendar=calendar,
            )
        except Exception:
            issue_date = simulation_date
        try:
            due_date = resolve_value_date(
                simulation_date,
                dcfg.payment_due_date_policy,
                dcfg.payment_due_date_offset_days,
                calendar=calendar,
            )
        except Exception:
            due_date = issue_date

        currency = (dcfg.count_cost.currency if dcfg.count_cost else self.default_currency)
        return SettlementDemandAccrual(
            settlement_demand_id=dcfg.settlement_demand_id,
            sequence_id=sequence_id,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=profile.pipeline_profile_id,
            product_id=owning_product.product_id,
            trigger_id=trigger_id or (dcfg.trigger_ids[0] if dcfg.trigger_ids else ""),
            creditor_role=dcfg.creditor_role,
            debtor_role=dcfg.debtor_role,
            creditor_agent_id=creditor_agent or owning_vendor_id,
            creditor_product_id=creditor.product_id,
            debtor_agent_id=debtor_agent or "",
            debtor_product_id=debtor.product_id,
            invoice_category="settlement_demand",
            txn_count_basis=round_count(txn_count, sim.count_rounding_mode),
            amount_basis=round_amount(amount_basis, sim.amount_scale_dp, sim.amount_rounding_mode),
            amount=total,
            currency=currency,
            accrual_date=simulation_date,
            invoice_issue_date=issue_date,
            payment_due_date=due_date,
            status="accrued",
            pop_id=resolver.ctx.pop_id if resolver.ctx is not None else None,
            netting=bool(dcfg.netting),
            # ADR-0008 decision 41: `load_payer` named the custodian the Pop
            # instructed; the Pop's own funds pay.
            funding_pop_id=(resolver.ctx.pop_id
                            if dcfg.debtor_role == LOAD_PAYER_ROLE
                            and resolver.load_payer_is_custodian() else None),
        )

    def _emit_settlement_demand(self, d: SettlementDemandAccrual) -> None:
        """Spec 52 §settlement_demand_event."""
        self.emit("settlement_demand_event", {
            "tick_id": d.tick_id,
            "simulation_date": d.simulation_date.isoformat(),
            "pipeline_profile_id": d.pipeline_profile_id,
            "product_id": d.product_id,
            "settlement_demand_id": d.settlement_demand_id,
            "trigger_id": d.trigger_id,
            "invoice_category": d.invoice_category,
            "creditor_role": d.creditor_role,
            "debtor_role": d.debtor_role,
            "creditor_agent_id": d.creditor_agent_id,
            "creditor_product_id": d.creditor_product_id,
            "debtor_agent_id": d.debtor_agent_id,
            "debtor_product_id": d.debtor_product_id,
            "txn_count_basis": d.txn_count_basis,
            "amount_basis": {"amount": self._amt(d.amount_basis), "currency": d.currency},
            "amount": {"amount": self._amt(d.amount), "currency": d.currency},
            "accrual_date": d.accrual_date.isoformat(),
            "invoice_issue_date": d.invoice_issue_date.isoformat(),
            "payment_due_date": d.payment_due_date.isoformat(),
            "status": d.status,
            # Spec 52 §Stage 5: the Pop of the demand, when there is one.
            "pop_id": d.pop_id,
            "netting": d.netting,
        })

    def _maybe_post(self,
                    rule: PostingRuleConfig,
                    profile: PipelineProfileConfig,
                    owning_product: GenericProduct,
                    resolver: RoleResolver,
                    tick_id: int,
                    simulation_date: _date_t,
                    trigger_amounts: dict[str, tuple[int, float]],
                    fee_amounts: dict[str, tuple[int, float]],
                    calendar: Optional[Calendar]) -> None:
        amt = self._amount_for_trigger(rule.trigger_id, rule.amount_basis,
                                       trigger_amounts, fee_amounts)
        if amt is None or amt <= 0.0:
            # No posting for a zero amount (an `Onboard` carries no money).
            return
        ledger_paths = {l.ledger_ref: l.path_pattern for l in profile.ledger_construction}
        try:
            src = resolver.expand_path(ledger_paths[rule.source_ledger_ref])
            dst = resolver.expand_path(ledger_paths[rule.destination_ledger_ref])
        except (KeyError, RoleResolutionError):
            return
        try:
            v_date = resolve_value_date(simulation_date, rule.value_date_policy,
                                        rule.value_date_offset_days, calendar=calendar)
        except Exception:
            v_date = simulation_date
        sim = self.cfg.simulation
        posting = PostingEntry(
            posting_id=f"post_{profile.pipeline_profile_id}_{rule.trigger_id}_{tick_id}",
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=profile.pipeline_profile_id,
            product_id=owning_product.product_id,
            trigger_id=rule.trigger_id,
            source_ledger_ref=rule.source_ledger_ref,
            destination_ledger_ref=rule.destination_ledger_ref,
            source_ledger_path=src,
            destination_ledger_path=dst,
            amount=round_amount(amt, sim.amount_scale_dp, sim.amount_rounding_mode),
            currency=self.default_currency,
            value_date_policy=rule.value_date_policy,
            resolved_value_date=v_date,
            status="posted",
        )
        self._emit_posting(posting)

    def _maybe_transfer(self,
                        rule: AssetTransferRuleConfig,
                        profile: PipelineProfileConfig,
                        owning_product: GenericProduct,
                        owning_vendor_id: str,
                        resolver: RoleResolver,
                        tick_id: int,
                        simulation_date: _date_t,
                        trigger_amounts: dict[str, tuple[int, float]],
                        fee_amounts: dict[str, tuple[int, float]],
                        calendar: Optional[Calendar]) -> None:
        """Spec 33 §AssetTransfer + spec 40 §Container balance handling (v4):
        transfer execution reads/writes source and destination container
        balances with non-sink >=0 enforcement. All-or-nothing: insufficient
        funds emits a failed value_transfer_event with reason code and
        does NOT mutate balances.

        Stage 3 (spec 33 §Stage 3): an endpoint may be a context-scoped
        container (the balance of the Pop in the triggering intent's context).
        Stage 5 retired the `ctx.pop.own_funds` endpoint: own funds move only
        through settlement payments."""
        amt = self._amount_for_trigger(rule.trigger_id, rule.amount_basis,
                                       trigger_amounts, fee_amounts)
        if amt is None or amt <= 0.0:
            # No transfer for a zero amount (an `Onboard` carries no money).
            return
        ctx = resolver.ctx
        try:
            source = self._transfer_endpoint(rule.source_container_ref, rule.source_claim,
                                             profile, resolver, ctx, owning_product,
                                             owning_vendor_id)
            destination = self._transfer_endpoint(rule.destination_container_ref,
                                                  rule.destination_claim, profile, resolver,
                                                  ctx, owning_product, owning_vendor_id)
        except (KeyError, RoleResolutionError):
            return
        try:
            v_date = resolve_value_date(simulation_date, rule.value_date_policy,
                                        rule.value_date_offset_days, calendar=calendar)
        except Exception:
            v_date = simulation_date
        sim = self.cfg.simulation
        rounded_amount = round_amount(amt, sim.amount_scale_dp, sim.amount_rounding_mode)

        pop_scoped = ctx is not None and bool(source.pop_id or destination.pop_id)
        # Spec 52 (decision 74): the id names the owning product, and carries
        # a per-tick serial, from 1 in emission order, among the transfers of
        # that product, trigger and Pop. Any of them can repeat within a tick
        # (several needs or channels, two rules on one trigger, an older
        # chain settled late), so the serial is always present.
        serial_key = (owning_product.product_id, rule.trigger_id,
                      ctx.pop_id if pop_scoped else None)
        serial = self._transfer_serials.get(serial_key, 0) + 1
        self._transfer_serials[serial_key] = serial
        transfer_id = f"xfer_{owning_product.product_id}_{rule.trigger_id}_{tick_id}"
        if pop_scoped:
            transfer_id = f"{transfer_id}_{ctx.pop_id}"
        transfer_id = f"{transfer_id}_{serial}"
        src_part = source.parts[0]
        dst_part = destination.parts[0]
        # Decision 71: this is the customer-funds debit of an accepted Spend
        # or Withdraw when it draws the Pop's balance row for the amount of
        # the instruction itself (the intent's or a demand's, not a fee's).
        hold = None
        if rule.amount_basis != "fee_amount" and rule.trigger_id in trigger_amounts:
            hold = self._debit_hold_of(owning_product, ctx)
        if hold is not None and not (
                src_part.product_id == owning_product.product_id
                and src_part.container_ref == owning_product.balance_container_ref
                and src_part.holder_id == ctx.pop_id):
            hold = None
        self._run_transfer(_PendingTransfer(
            source=source, destination=destination, amount=rounded_amount, value_date=v_date,
            reason=f"transfer_rule:{rule.trigger_id}", hold=hold,
            event=AssetTransfer(
                transfer_id=transfer_id,
                tick_id=tick_id,
                simulation_date=simulation_date,
                pipeline_profile_id=profile.pipeline_profile_id,
                product_id=owning_product.product_id,
                trigger_id=rule.trigger_id,
                source_container_ref=src_part.container_ref,
                destination_container_ref=dst_part.container_ref,
                source_container_path=src_part.path,
                destination_container_path=dst_part.path,
                amount=rounded_amount,
                currency=self.default_currency,
                value_date_policy=rule.value_date_policy,
                resolved_value_date=v_date,
                status="executed",
                source_product_id=src_part.product_id,
                source_agent_id=src_part.agent_id,
                destination_product_id=dst_part.product_id,
                destination_agent_id=dst_part.agent_id,
                pop_id=ctx.pop_id if pop_scoped else None,
                source_holder_id=src_part.holder_id,
                source_claim_ref=src_part.claim_ref,
                destination_holder_id=dst_part.holder_id,
                destination_claim_ref=dst_part.claim_ref,
            )), tick_id, simulation_date, first=True)

    def _run_transfer(self, pending: _PendingTransfer, tick_id: int,
                      simulation_date: _date_t, first: bool) -> bool:
        """Execute one asset transfer, all-or-nothing. Returns False while it
        stays queued.

        A custodian that cannot act refuses a claim end (decision 63): the
        failed event is emitted once, nothing moves, and the transfer waits
        in `_pending_transfers`. Any other failure (a short source) is final,
        as it always was (spec 52: failed status with a reason)."""
        value_date = max(pending.value_date, simulation_date)
        event = pending.event if first else replace(
            pending.event, tick_id=tick_id, simulation_date=simulation_date,
            resolved_value_date=value_date)
        gate = self._movement_gate_reason(pending.source, pending.destination)
        if gate is not None:
            if first:
                self._emit_transfer(replace(event, status="failed", reason_code=gate))
                self._pending_transfers.append(pending)
                self._debit_waits(pending)
            return False
        # Debit the source (non-sink enforced by the balance store; a claim
        # or a customer-funds row falls with the cash behind it), then the
        # symmetric credit.
        accepted, reason, _draws = self._debit_endpoint(
            pending.source, pending.amount, value_date, simulation_date, pending.reason)
        if not accepted:
            self._emit_transfer(replace(event, status="failed", reason_code=reason))
            self._debit_done(pending, waited=not first)
            return True
        self._credit_endpoint(pending.destination, pending.amount, value_date, simulation_date,
                              pending.reason)
        self._emit_transfer(event)
        self._emit_backing_transfer(event, pending.source.parts[0], pending.destination.parts[0])
        self._debit_done(pending, waited=not first)
        return True

    def _retry_pending_transfers(self, tick_id: int, simulation_date: _date_t) -> None:
        if not self._pending_transfers:
            return
        waiting, self._pending_transfers = self._pending_transfers, []
        for pending in waiting:
            if not self._run_transfer(pending, tick_id, simulation_date, first=False):
                self._pending_transfers.append(pending)

    def _emit_backing_transfer(self, leg: AssetTransfer, src_part: Optional["_Part"],
                               dst_part: Optional["_Part"]) -> None:
        """Spec 52 §Money storage (decision 68): the cash behind a row moves
        with it, and that movement is an event of its own. It names the cash
        container on each side that has one: the custodian's cash behind a
        claim, the issuer's `customer_funds_cash_container` behind a
        customer-funds row. A side with no backing is left empty, because the
        leg event already names that stock. Nothing is emitted when both
        rows are backed by the same cash (a claim to a claim at one
        custodian). The id is the leg's id with `_cash`, and
        `backing_of_transfer_id` names the leg."""
        src = src_part.backing if src_part is not None else None
        dst = dst_part.backing if dst_part is not None else None
        if src == dst or leg.amount <= 0.0:
            return

        def side(backing: Optional[tuple[str, str]]) -> tuple:
            if backing is None:
                return (None, None, None, None)
            row = self.balance_store.get(*backing)
            return (backing[1], row.path if row is not None else backing[1], backing[0],
                    _vendor_of_product(self.model, backing[0]))

        s_ref, s_path, s_product, s_agent = side(src)
        d_ref, d_path, d_product, d_agent = side(dst)
        self._emit_transfer(replace(
            leg,
            transfer_id=f"{leg.transfer_id}_cash",
            backing_of_transfer_id=leg.transfer_id,
            product_id=s_product or d_product,
            source_container_ref=s_ref, source_container_path=s_path,
            source_product_id=s_product, source_agent_id=s_agent,
            destination_container_ref=d_ref, destination_container_path=d_path,
            destination_product_id=d_product, destination_agent_id=d_agent,
            source_holder_id=None, source_claim_ref=None,
            destination_holder_id=None, destination_claim_ref=None,
            pop_id=None))

    def _transfer_endpoint(self, ref: Optional[str], claim: Optional[ClaimEndpointConfig],
                           profile: PipelineProfileConfig, resolver: RoleResolver,
                           ctx: Optional[IntentContext], owning_product: GenericProduct,
                           owning_vendor_id: str) -> "_Endpoint":
        """Resolve one side of an asset-transfer rule: a claim of the owning
        product at a custodian (spec 40 §Money storage), an ordinary container
        of the owning product, or the Pop's row of a context-scoped one. A
        customer-funds row moves together with the issuer's
        `customer_funds_cash_container`."""
        if claim is not None:
            return self._claim_endpoint(owning_product.cfg_role_bindings, claim,
                                        owning_product.product_id)
        if ref == CTX_POP_OWN_FUNDS:
            raise RoleResolutionError(f"{CTX_POP_OWN_FUNDS} is retired (ADR-0005 Stage 5)")
        container_paths = {c.container_ref: c.path_pattern for c in profile.value_container_construction}
        pattern = container_paths[ref]  # KeyError -> caller skips the rule
        if is_holder_scoped_pattern(pattern):
            if ctx is None:
                raise RoleResolutionError(f"context-scoped container {ref!r} used without an intent context")
            if owning_product.is_custodian:
                raise RoleResolutionError(
                    f"deposit container {ref!r} of a custodian is reached through a claim end")
            self._register_pop_container(owning_product.product_id, ref, pattern,
                                         owning_product.is_sink, ctx)
            backing = None
            cash_ref = self._customer_cash.get(owning_product.product_id)
            if cash_ref is not None and ref == owning_product.balance_container_ref:
                backing = (owning_product.product_id, cash_ref)
            return _Endpoint((_Part(product_id=owning_product.product_id, container_ref=ref,
                                    path=resolver.expand_path(pattern), agent_id=owning_vendor_id,
                                    holder_id=ctx.pop_id, backing=backing),),
                             pop_id=ctx.pop_id)
        return _Endpoint((_Part(product_id=owning_product.product_id, container_ref=ref,
                                path=resolver.expand_path(pattern), agent_id=owning_vendor_id),))

    @staticmethod
    def _amount_for_trigger(trigger_id: str,
                            amount_basis: str,
                            trigger_amounts: dict[str, tuple[int, float]],
                            fee_amounts: dict[str, tuple[int, float]]) -> Optional[float]:
        if amount_basis == "fee_amount":
            if trigger_id in fee_amounts:
                return fee_amounts[trigger_id][1]
            return None
        if trigger_id in trigger_amounts:
            return trigger_amounts[trigger_id][1]
        if trigger_id in fee_amounts:
            return fee_amounts[trigger_id][1]
        return None

    # ------------------------------------------------------------------ invoice aggregation (v4)

    def _party_product(self, agent_id: Optional[str], product_id: Optional[str],
                       issuing_product_id: Optional[str],
                       ctx: Optional[IntentContext]) -> Optional[str]:
        """The product a vendor side of an invoice settles through (spec 40
        §Lifecycle date semantics, decision 77: invoices are per product).
        The product its role names; for a role that names the vendor only,
        the product that accrued the item when the vendor owns it, else the
        instrument of the chain when the vendor owns it, else the vendor's
        only product. None for a Pop or `MAL`, and when none of these names
        one."""
        vendor = self.model.vendors.get(agent_id) if agent_id else None
        if vendor is None:
            return None
        if product_id and product_id in vendor.products:
            return product_id
        if issuing_product_id and issuing_product_id in vendor.products:
            return issuing_product_id
        if (ctx is not None and ctx.instrument_vendor_id == agent_id
                and ctx.instrument_product_id in vendor.products):
            return ctx.instrument_product_id
        if len(vendor.products) == 1:
            return next(iter(vendor.products))
        return None

    def _own_product_or_none(self, agent_id: Optional[str],
                             product_id: Optional[str]) -> Optional[str]:
        """`product_id` when `agent_id` is a vendor that owns it, or is not a
        vendor at all; None for a vendor's side labelled with a product of
        another vendor."""
        vendor = self.model.vendors.get(agent_id) if agent_id else None
        if vendor is not None and product_id not in vendor.products:
            return None
        return product_id

    def _queue_fee_invoice_component(self, fee: FeeAccrual,
                                      fee_cfg: FeeConfig,
                                      ctx: Optional[IntentContext] = None) -> None:
        """Fold an accrued fee into its invoice group (spec 33 §Invoice aggregation).

        Key: `(fee_id, beneficiary_agent_id, beneficiary_product_id,
        payer_agent_id, payer_product_id, invoice_issue_date, currency,
        non_payable)`. The invoice is per product on each vendor side
        (decision 77): fees two instruments of one vendor owe do not share
        an invoice. non_payable splits payable vs informational groups.
        """
        non_payable = bool(fee_cfg.non_payable_statement)
        issue_date_iso = fee.invoice_issue_date.isoformat()
        beneficiary_product_id = self._party_product(
            fee.beneficiary_agent_id, fee.beneficiary_product_id, fee.product_id, ctx
        ) or fee.beneficiary_product_id
        payer_product_id = self._party_product(
            fee.payer_agent_id, fee.payer_product_id, fee.product_id, ctx
        ) or fee.payer_product_id
        key = (
            "fee",
            fee.fee_id,
            fee.beneficiary_agent_id,
            beneficiary_product_id or "",
            fee.payer_agent_id or "",
            payer_product_id or "",
            issue_date_iso,
            fee.currency,
            non_payable,
        )
        group = self._fee_invoice_groups.get(key)
        if group is None:
            suffix = "advisement" if non_payable else "payable"
            invoice_id = (
                f"inv_{fee.fee_id}_{issue_date_iso}_"
                f"{beneficiary_product_id or fee.beneficiary_agent_id or 'self'}_"
                f"{payer_product_id or fee.payer_agent_id or 'self'}_{suffix}"
            )
            group = _FeeInvoiceGroup(
                key=key,
                invoice_id=invoice_id,
                pipeline_profile_id=fee.pipeline_profile_id,
                fee_id=fee.fee_id,
                beneficiary_agent_id=fee.beneficiary_agent_id,
                beneficiary_product_id=beneficiary_product_id or fee.product_id,
                payer_agent_id=fee.payer_agent_id or "",
                payer_product_id=payer_product_id,
                invoice_issue_date=fee.invoice_issue_date,
                payment_due_date=fee.payment_due_date,
                currency=fee.currency,
                non_payable=non_payable,
                issuing_product_id=fee.product_id,
            )
            self._fee_invoice_groups[key] = group
        sim = self.cfg.simulation
        group.total_amount = round_amount(
            group.total_amount + float(fee.fee_amount),
            sim.amount_scale_dp,
            sim.amount_rounding_mode,
        )
        group.component_count += 1
        group.component_tick_ids.append(fee.tick_id)
        if group.earliest_tick_id is None or fee.tick_id < group.earliest_tick_id:
            group.earliest_tick_id = fee.tick_id
            group.earliest_accrual_date = fee.simulation_date

    def _queue_settlement_demand_component(self,
                                            demand: SettlementDemandAccrual,
                                            issuing_product_id: str,
                                            issuing_vendor_id: str = "",
                                            ctx: Optional[IntentContext] = None,
                                            txn_count: float = 0.0) -> None:
        """Spec 40 §Refund/purchase netting rule: signed aggregation by
        agent-pair + the product of each vendor side + invoice_issue_date +
        issuer product scope. Canonical direction: +amount if the creditor
        is the lexically-lower (agent id, product id) side. Each accrual is kept as a component with
        its context (spec 33 §Stage 5). The invoice is per product (decision
        77): demands of two instruments of one vendor do not net together,
        and each invoice is paid by, and to, the product it names. A demand
        with `netting` false (ADR-0005 decision 45) gets a group of its own
        and is invoiced and paid for its own amount.
        """
        creditor_product = self._party_product(
            demand.creditor_agent_id, demand.creditor_product_id, issuing_product_id, ctx
        ) or demand.creditor_product_id
        debtor_product = self._party_product(
            demand.debtor_agent_id, demand.debtor_product_id, issuing_product_id, ctx
        ) or demand.debtor_product_id
        # The canonical side is fixed by agent id, then by product id, so two
        # products of one vendor keep one sign and their purchases and
        # refunds net like those of two vendors.
        creditor_side = (demand.creditor_agent_id, creditor_product or "")
        debtor_side = (demand.debtor_agent_id, debtor_product or "")
        side_a, side_b = sorted([creditor_side, debtor_side])
        a, b = side_a[0], side_b[0]
        creditor_is_a = (creditor_side == side_a)
        signed_amount = float(demand.amount) if creditor_is_a else -float(demand.amount)
        # Which product belongs to which canonical side.
        if creditor_is_a:
            agent_a_product = creditor_product
            agent_b_product = debtor_product
        else:
            agent_a_product = debtor_product
            agent_b_product = creditor_product

        issue_date_iso = demand.invoice_issue_date.isoformat()
        key = (
            "settlement_demand",
            a, b,
            issue_date_iso,
            demand.currency,
            # Issuing product scope (user guardrail): profile_id + issuing_product
            # so cross-product accruals don't net accidentally.
            demand.pipeline_profile_id,
            issuing_product_id,
            agent_a_product or "",
            agent_b_product or "",
        )
        invoice_id = (f"inv_sd_{demand.pipeline_profile_id}_{agent_a_product or a}_vs_"
                      f"{agent_b_product or b}_{issue_date_iso}")
        if demand.funding_pop_id is not None:
            # A demand one Pop's own funds pay never nets with another Pop's.
            key = key + ("funded", demand.funding_pop_id)
            invoice_id = f"{invoice_id}_{demand.funding_pop_id}"
        if not demand.netting:
            self._unnetted_serial += 1
            key = key + ("unnetted", demand.settlement_demand_id, self._unnetted_serial)
            invoice_id = f"{invoice_id}_{demand.settlement_demand_id}_{self._unnetted_serial}"
        group = self._demand_invoice_groups.get(key)
        if group is None:
            group = _DemandInvoiceGroup(
                key=key,
                invoice_id=invoice_id,
                pipeline_profile_id=demand.pipeline_profile_id,
                issuing_product_id=issuing_product_id,
                agent_a_id=a,
                agent_b_id=b,
                agent_a_product_id=agent_a_product,
                agent_b_product_id=agent_b_product,
                invoice_issue_date=demand.invoice_issue_date,
                payment_due_date=demand.payment_due_date,
                currency=demand.currency,
                funding_pop_id=demand.funding_pop_id,
                funding_debtor_id=(demand.debtor_agent_id
                                   if demand.funding_pop_id is not None else None),
            )
            self._demand_invoice_groups[key] = group
        sim = self.cfg.simulation
        group.net_amount = round_amount(
            group.net_amount + signed_amount,
            sim.amount_scale_dp,
            sim.amount_rounding_mode,
        )
        group.component_count += 1
        group.component_tick_ids.append(demand.tick_id)
        group.component_demand_ids.append(demand.settlement_demand_id)
        group.components.append(_DemandComponent(
            demand_id=demand.settlement_demand_id,
            creditor_agent_id=demand.creditor_agent_id,
            debtor_agent_id=demand.debtor_agent_id,
            txn_count=float(txn_count),
            amount=float(demand.amount),
            ctx=ctx,
            issuing_vendor_id=issuing_vendor_id or _vendor_of_product(self.model, issuing_product_id) or "",
            issuing_product_id=issuing_product_id,
            profile_id=demand.pipeline_profile_id,
        ))
        if group.earliest_tick_id is None or demand.tick_id < group.earliest_tick_id:
            group.earliest_tick_id = demand.tick_id
            group.earliest_accrual_date = demand.simulation_date

    def _emit_due_invoices(self,
                            tick_id: int,
                            simulation_date: _date_t) -> None:
        """Emit invoices whose `invoice_issue_date == simulation_date`.

        v4: aggregation key is `invoice_issue_date` (not payment_due_date);
        emission happens on issue date, payment attempt happens on
        payment_due_date (see `_attempt_autopay`).
        """
        self._emit_due_fee_invoices(tick_id, simulation_date)
        self._emit_due_demand_invoices(tick_id, simulation_date)

    def _emit_due_fee_invoices(self,
                                tick_id: int,
                                simulation_date: _date_t) -> None:
        if not self._fee_invoice_groups:
            return
        due_keys = sorted(k for k, g in self._fee_invoice_groups.items()
                          if g.invoice_issue_date == simulation_date)
        for key in due_keys:
            group = self._fee_invoice_groups.pop(key)
            # Spec 33 §Cardholder fee statement rule: non-payable items emit
            # an informational invoice and do NOT emit settlement_resolution.
            invoice = InvoiceEvent(
                invoice_id=group.invoice_id,
                tick_id=tick_id,
                simulation_date=simulation_date,
                pipeline_profile_id=group.pipeline_profile_id,
                invoice_category="fee",
                creditor_agent_id=group.beneficiary_agent_id,
                # The creditor product is a product of the beneficiary. A fee
                # with no `beneficiary_product_role` is labelled with the
                # product that accrued it, which another vendor may own: that
                # is not where the beneficiary receives.
                creditor_product_id=self._own_product_or_none(
                    group.beneficiary_agent_id, group.beneficiary_product_id),
                debtor_agent_id=group.payer_agent_id,
                debtor_product_id=group.payer_product_id,
                beneficiary_product_id=group.beneficiary_product_id,
                payer_agent_id=group.payer_agent_id,
                payer_product_id=group.payer_product_id,
                fee_id=group.fee_id,
                settlement_demand_id=None,
                accrual_date=group.earliest_accrual_date or simulation_date,
                invoice_issue_date=group.invoice_issue_date,
                payment_due_date=group.payment_due_date,
                accrual_tick_id=group.earliest_tick_id or tick_id,
                amount=group.total_amount,
                currency=group.currency,
                status="invoiced",
                payable=(not group.non_payable),
                settlement_status=("netted_internal" if group.non_payable else "pending"),
                component_count=group.component_count,
                component_tick_ids=tuple(sorted(group.component_tick_ids)),
            )
            self._emit_invoice(invoice)
            if group.non_payable:
                # Non-payable cardholder statement: informational only.
                continue
            # Queue payable for autopay (payment_due_date check in _attempt_autopay).
            self._register_open_payable(invoice, issuing_product_id=group.issuing_product_id)

    def _emit_due_demand_invoices(self,
                                   tick_id: int,
                                   simulation_date: _date_t) -> None:
        if not self._demand_invoice_groups:
            return
        due_keys = sorted(k for k, g in self._demand_invoice_groups.items()
                          if g.invoice_issue_date == simulation_date)
        for key in due_keys:
            group = self._demand_invoice_groups.pop(key)
            # A key re-emitted on the same date (a same-day follow-up demand,
            # ADR-0005 decision 44) needs its own invoice id.
            seen = self._invoice_id_counts.get(group.invoice_id, 0)
            self._invoice_id_counts[group.invoice_id] = seen + 1
            if seen:
                group.invoice_id = f"{group.invoice_id}_r{seen + 1}"
            net = group.net_amount
            # Zero-net: still emit an informational invoice so auditors see the
            # net-zero result; no payment action needed.
            if abs(net) < 1e-9:
                creditor_agent = group.agent_a_id
                debtor_agent = group.agent_b_id
                creditor_product = group.agent_a_product_id
                debtor_product = group.agent_b_product_id
                amount = 0.0
                payable = False
                settlement_status = "netted_internal"
            elif net > 0:
                # Creditor = agent_a (canonical). Debtor = agent_b.
                creditor_agent = group.agent_a_id
                creditor_product = group.agent_a_product_id
                debtor_agent = group.agent_b_id
                debtor_product = group.agent_b_product_id
                amount = net
                payable = True
                settlement_status = "pending"
            else:
                # Direction flipped: creditor = agent_b, debtor = agent_a.
                creditor_agent = group.agent_b_id
                creditor_product = group.agent_b_product_id
                debtor_agent = group.agent_a_id
                debtor_product = group.agent_a_product_id
                amount = -net
                payable = True
                settlement_status = "pending"

            invoice = InvoiceEvent(
                invoice_id=group.invoice_id,
                tick_id=tick_id,
                simulation_date=simulation_date,
                pipeline_profile_id=group.pipeline_profile_id,
                invoice_category="settlement_demand",
                creditor_agent_id=creditor_agent,
                creditor_product_id=creditor_product,
                debtor_agent_id=debtor_agent,
                debtor_product_id=debtor_product,
                beneficiary_product_id=creditor_product or creditor_agent,
                payer_agent_id=debtor_agent,
                payer_product_id=debtor_product,
                fee_id=None,
                # For demand invoices use a stable representative demand id
                # (first component's id, sorted) for cross-view drill-down.
                settlement_demand_id=(sorted(group.component_demand_ids)[0]
                                       if group.component_demand_ids else None),
                accrual_date=group.earliest_accrual_date or simulation_date,
                invoice_issue_date=group.invoice_issue_date,
                payment_due_date=group.payment_due_date,
                accrual_tick_id=group.earliest_tick_id or tick_id,
                amount=round_amount(amount, self.cfg.simulation.amount_scale_dp,
                                     self.cfg.simulation.amount_rounding_mode),
                currency=group.currency,
                status="invoiced",
                payable=payable,
                settlement_status=settlement_status,
                component_count=group.component_count,
                component_tick_ids=tuple(sorted(group.component_tick_ids)),
            )
            self._emit_invoice(invoice)
            if not payable:
                # Spec 33 §Stage 5: opposite demands that net to zero are
                # settled by the netting itself; what each of them triggers
                # runs now, as it would have on payment.
                self._settle_components(tuple(group.components), tick_id, simulation_date)
                continue
            self._register_open_payable(
                invoice,
                component_demand_ids=tuple(sorted(group.component_demand_ids)),
                components=tuple(group.components),
                issuing_product_id=group.issuing_product_id,
                funding_pop_id=(group.funding_pop_id
                                if debtor_agent == group.funding_debtor_id else None),
            )

    def _register_open_payable(self,
                                invoice: InvoiceEvent,
                                component_demand_ids: tuple[str, ...] = (),
                                components: tuple["_DemandComponent", ...] = (),
                                issuing_product_id: Optional[str] = None,
                                is_penalty: bool = False,
                                funding_pop_id: Optional[str] = None) -> None:
        """Look up the payer's settlement_payment_policy to resolve where to
        debit from, then track the invoice in _open_payables for autopay."""
        payer_source = self._resolve_payer_source(
            invoice.payer_agent_id,
            invoice.payer_product_id,
            invoice.invoice_category,
            funding_pop_id,
            preferred_product_id=self._settling_product(
                invoice.payer_agent_id, issuing_product_id, components),
        )
        self._open_payables[invoice.invoice_id] = _OpenPayable(
            invoice_id=invoice.invoice_id,
            invoice_category=invoice.invoice_category,
            pipeline_profile_id=invoice.pipeline_profile_id,
            payer_agent_id=invoice.payer_agent_id,
            payer_product_id=invoice.payer_product_id,
            creditor_agent_id=invoice.creditor_agent_id,
            creditor_product_id=invoice.creditor_product_id,
            amount=invoice.amount,
            currency=invoice.currency,
            invoice_issue_date=invoice.invoice_issue_date,
            payment_due_date=invoice.payment_due_date,
            fee_id=invoice.fee_id,
            settlement_demand_id=invoice.settlement_demand_id,
            component_settlement_demand_ids=component_demand_ids,
            payer_source_profile_id=payer_source[0] if payer_source else None,
            payer_source=payer_source[1] if payer_source else None,
            payer_policy=payer_source[2] if payer_source else None,
            funding_pop_id=funding_pop_id,
            components=components,
            issuing_product_id=issuing_product_id,
            is_penalty=is_penalty,
        )

    def _settling_product(self, agent_id: str,
                          issuing_product_id: Optional[str],
                          components: tuple["_DemandComponent", ...]) -> Optional[str]:
        """The product through which a vendor party pays or is paid when the
        invoice names it by agent only. Its money still sits with one of its
        products (a container, or a claim it holds at a custodian): the one
        that issued the invoice when the party owns it, else the instrument
        of the chain when the party owns it and every component agrees on
        it. None when neither is known. The callers look at this product
        first and then at the party's other products in id order."""
        vendor = self.model.vendors.get(agent_id)
        if vendor is None:
            return None
        if issuing_product_id and issuing_product_id in vendor.products:
            return issuing_product_id
        instruments = {comp.ctx.instrument_product_id for comp in components
                       if comp.ctx is not None and comp.ctx.instrument_vendor_id == agent_id}
        if len(instruments) == 1:
            found = next(iter(instruments))
            if found in vendor.products:
                return found
        return None

    @staticmethod
    def _products_in_order(vendor, preferred_product_id: Optional[str]) -> list[str]:
        ids = sorted(vendor.products.keys())
        if preferred_product_id in vendor.products:
            ids.remove(preferred_product_id)
            ids.insert(0, preferred_product_id)
        return ids

    def _resolve_payer_source(self,
                               payer_agent_id: str,
                               payer_product_id: Optional[str],
                               invoice_category: str,
                               funding_pop_id: Optional[str] = None,
                               preferred_product_id: Optional[str] = None) -> Optional[tuple]:
        """Where a payable is paid from: `(profile_id, endpoint, policy)`.

        A Pop pays from its own funds, claim first, then cash (spec 31 §Money
        storage); `MAL` from its sink. A banked `Load` demand names the
        custodian as debtor and is paid from the instructing Pop's own funds
        (ADR-0008 decision 43). A vendor pays as the matching
        `settlement_payment_policy` of its product's profile says: from a
        local container, or from a claim at a custodian (`source_claim`).

        None when no policy is configured, in which case the invoice stays in
        the unpaid queue and a warning message is emitted (spec 40 §Payment
        action binding).
        """
        if not payer_agent_id:
            return None
        party = self._party_endpoint(funding_pop_id or payer_agent_id)
        if party is not None:
            return (None, party, self._builtin_policy(invoice_category, party.parts[-1].container_ref))
        vendor = self.model.vendors.get(payer_agent_id)
        if vendor is None:
            return None
        # The explicit payer_product_id if the invoice names one; else the
        # product the party settles this invoice through, then its other
        # products in id order, looking for a policy.
        product_ids = ([payer_product_id] if payer_product_id
                       else self._products_in_order(vendor, preferred_product_id))
        for pid in product_ids:
            product = vendor.products.get(pid) if pid else None
            if product is None or product.cfg_profile_id is None:
                continue
            profile = self._profile_index.get(product.cfg_profile_id)
            if profile is None:
                continue
            for policy in profile.settlement_payment_policies:
                if policy.applies_to_category != invoice_category:
                    continue
                if policy.source_claim is not None:
                    try:
                        endpoint = self._claim_endpoint(product.cfg_role_bindings,
                                                        policy.source_claim, product.product_id)
                    except RoleResolutionError:
                        return None
                    return (profile.pipeline_profile_id, endpoint, policy)
                row = self.balance_store.get(product.product_id, policy.source_container_ref)
                endpoint = _Endpoint((_Part(
                    product_id=product.product_id, container_ref=policy.source_container_ref,
                    path=row.path if row is not None else policy.source_container_ref,
                    agent_id=payer_agent_id),))
                return (profile.pipeline_profile_id, endpoint, policy)
        return None

    def _payer_policy(self, payable: _OpenPayable) -> Optional[SettlementPaymentPolicyConfig]:
        return payable.payer_policy

    # ------------------------------------------------------------------ autopay + payment execution

    def _attempt_autopay(self,
                          tick_id: int,
                          simulation_date: _date_t) -> None:
        """Spec 33 §Invoice and settlement lifecycle: on payment_due_date (or
        after, under grace_ticks), attempt payment for payable invoices in
        deterministic order:
          1) earliest payment_due_date
          2) earliest invoice_issue_date
          3) lexical entity ID (invoice_id / settlement_demand_id)

        Transfer-backed resolution (spec 33): final_status=paid only when
        transfer executes for settled amount. Insufficient funds → failed
        resolution with full residual (all-or-nothing, spec 40).

        Returns what was paid in this round as `(settlement demand id, chain)`
        (a fee invoice counts as its invoice id), so the post-step pass can
        repeat while payments keep being made and detect a demand paid twice
        (spec 33 §Stage 5). The chain is the root the demand accrued for: a
        demand re-triggers itself only within one chain, while an older
        invoice of the same demand id that is paid late (a payment a
        custodian refused, spec 33 §Money storage) belongs to another.
        """
        paid: set[tuple] = set()

        def ids_of(p: _OpenPayable) -> set[tuple]:
            if p.invoice_category != "settlement_demand":
                return {(p.invoice_id, None)}
            if p.components:
                return {(c.demand_id, self._chain_key(c.ctx)) for c in p.components}
            return {(d, None) for d in p.component_settlement_demand_ids} or {
                (p.settlement_demand_id or p.invoice_id, None)}

        # 1) Honor operator `pay_now` requests regardless of due date.
        pay_now_ids = sorted(self._pending_pay_now & self._open_payables.keys())
        self._pending_pay_now.clear()
        for eid in pay_now_ids:
            payable = self._open_payables.get(eid)
            if payable is None or payable.resolved:
                continue
            if self._execute_payment(payable, tick_id, simulation_date,
                                     reason="operator_pay_now"):
                paid |= ids_of(payable)

        # 2) Due-today autopay: collect payables whose payment_due_date <=
        # simulation_date AND not on hold AND not already resolved.
        due_payables: list[_OpenPayable] = []
        for payable in self._open_payables.values():
            if payable.resolved:
                continue
            if payable.payment_due_date > simulation_date:
                continue
            if payable.invoice_id in self._holds:
                # Spec 40 §Payment action binding + spec 52: a warning when the
                # hold first skips the item, not on every pass.
                self._report_condition(
                    payable, ("autopay_skipped_hold", "ON_HOLD", round(float(payable.amount), 6)),
                    tick_id, simulation_date,
                    body=f"autopay skipped for {payable.invoice_id}: on hold")
                continue
            policy = self._payer_policy(payable)
            if policy is None or not policy.auto_pay_enabled:
                # No autopay policy — keep unpaid + emit once-per-tick reminder.
                continue
            if payable.failed_in_pass and not (
                    self._source_balance_rose(payable)
                    or (payable.failed_on_gate and self._payment_gate_reason(payable) is None)):
                # Spec 33 §Stage 5 (decision 48): nothing changed since the
                # failure earlier in this pass; the attempt would fail again.
                # A payment a custodian refused is attempted again once that
                # custodian can act (spec 33 §Money storage).
                continue
            due_payables.append(payable)

        # Deterministic ordering (spec 40 §Container balance handling).
        due_payables.sort(key=lambda p: (
            p.payment_due_date,
            p.invoice_issue_date,
            p.invoice_id,
        ))
        for payable in due_payables:
            if self._execute_payment(payable, tick_id, simulation_date, reason="autopay"):
                paid |= ids_of(payable)
        return paid

    def _source_balance(self, payable: _OpenPayable) -> Optional[float]:
        """What the payer can pay from: a container balance, a claim, or a
        Pop's claim plus cash (spec 33 §Money storage, retry rule)."""
        source = self._payer_endpoint(payable)
        if source is None:
            return None
        return self._endpoint_balance(source)

    def _creditor_endpoint(self, payable: _OpenPayable) -> Optional["_Endpoint"]:
        return self._resolve_creditor_destination(
            payable.creditor_agent_id,
            payable.creditor_product_id,
            payable.invoice_category,
            payable.currency,
            preferred_product_id=self._settling_product(
                payable.creditor_agent_id, payable.issuing_product_id, payable.components),
        )

    @staticmethod
    def _chain_key(ctx: Optional[IntentContext]) -> Optional[tuple]:
        """The root a demand accrued for: its kind, Pop, instrument, tick and
        need. Every follow-up of a chain carries the same context fields."""
        if ctx is None:
            return None
        return (ctx.root_kind, ctx.pop_id, ctx.instrument_vendor_id, ctx.instrument_product_id,
                ctx.root_tick_id, ctx.geography, ctx.category, ctx.presence)

    def _payment_gate_reason(self, payable: _OpenPayable) -> Optional[str]:
        """The custodian gate over a payment: the claims it may draw and the
        claim it credits (decision 63)."""
        return self._movement_gate_reason(self._payer_endpoint(payable),
                                          self._creditor_endpoint(payable), payable)

    def _source_balance_rose(self, payable: _OpenPayable) -> bool:
        """Whether the payer's source container holds more than it did when
        the payable last failed in this pass (spec 33 §Stage 5)."""
        current = self._source_balance(payable)
        if current is None or payable.failure_source_balance is None:
            return False
        return current > payable.failure_source_balance + 1e-9

    _CONDITION_SEVERITY = {
        "insufficient_funds": "critical",
        "autopay_skipped_hold": "warning",
        "missing_container_mapping": "warning",
    }

    def _report_condition(self, payable: _OpenPayable, condition: Optional[tuple],
                          tick_id: int, simulation_date: _date_t,
                          body: Optional[str] = None) -> None:
        """Spec 52 §Message and action acknowledgement contract (ADR-0005
        decision 48): emit the message when `condition` (message_type, reason,
        residual) first holds for the invoice or differs from the last one
        reported; when the item leaves a reported condition, say so once with
        severity `info`. Nothing is emitted while the same condition goes on."""
        if condition == payable.notified_condition:
            return
        previous = payable.notified_condition
        payable.notified_condition = condition
        if condition is None:
            if previous is None:
                return
            self._emit_operator_message(
                severity="info",
                message_type=previous[0],
                agent_id=payable.payer_agent_id,
                invoice_id=payable.invoice_id,
                settlement_demand_id=payable.settlement_demand_id,
                body=f"{previous[0]} no longer holds for {payable.invoice_id}: paid",
                tick_id=tick_id,
                simulation_date=simulation_date,
            )
            return
        message_type = condition[0]
        self._emit_operator_message(
            severity=self._CONDITION_SEVERITY.get(message_type, "warning"),
            message_type=message_type,
            agent_id=payable.payer_agent_id,
            invoice_id=payable.invoice_id,
            settlement_demand_id=payable.settlement_demand_id,
            body=body or f"{message_type} for {payable.invoice_id}",
            tick_id=tick_id,
            simulation_date=simulation_date,
        )

    def _execute_payment(self,
                          payable: _OpenPayable,
                          tick_id: int,
                          simulation_date: _date_t,
                          reason: str) -> bool:
        """Attempt the transfer backing a payable invoice. On success, emit
        value_transfer_event + settlement_resolution_event(paid), then run the
        items the paid demands trigger (spec 33 §Stage 5). On failure, emit
        settlement_resolution_event(failed) with full residual +
        operator_message_event (spec 33 §Invoice and settlement lifecycle).
        Returns True when the invoice was paid."""
        if payable.resolved:
            return False
        sim = self.cfg.simulation
        amount = round_amount(payable.amount, sim.amount_scale_dp, sim.amount_rounding_mode)
        # Missing container mapping — can't execute; warn when it first holds (spec 40, 52).
        if payable.payer_source is None:
            payable.failed_in_pass = True
            payable.failure_source_balance = None
            self._report_condition(
                payable, ("missing_container_mapping", "MISSING_CONTAINER_MAPPING", amount),
                tick_id, simulation_date,
                body=(f"no settlement_payment_policy source container mapped for "
                      f"{payable.invoice_category} on payer "
                      f"{payable.payer_agent_id}; item stays unpaid"))
            return False

        # Where the payment lands. A creditor that keeps its money as a claim
        # is credited by its custodian; when that custodian cannot act the
        # payment is not made (spec 33 §Money storage, decision 63).
        # The same holds for the paying side, whatever each stock would give:
        # a banked `Load` is the custodian's instruction and fails with it
        # even when the Pop's claim is empty and cash alone would cover it
        # (spec 31 §CustodianProduct, decision 67).
        source = self._payer_endpoint(payable)
        destination = self._creditor_endpoint(payable)
        # A creditor with no claim and no payment policy for the category has
        # no receipt: nothing is drawn and the item stays unpaid (decision 81).
        dr_reason = ("MISSING_CONTAINER_MAPPING" if destination is None
                     else self._movement_gate_reason(source, destination, payable))
        accepted, draws = False, []
        if dr_reason is None:
            # Attempt the debit: all-or-nothing over the payer's parts (a
            # Pop: claim first, then cash). A claim is paid by instructing
            # the custodian; a custodian whose gate is closed refuses.
            accepted, dr_reason, draws = self._debit_endpoint(
                source, amount, simulation_date, simulation_date,
                f"{reason}:{payable.invoice_id}", payable=payable)

        if not accepted:
            # Failed — emit resolution with full residual and operator message.
            resolution = SettlementResolution(
                invoice_id=payable.invoice_id,
                tick_id=tick_id,
                simulation_date=simulation_date,
                pipeline_profile_id=payable.pipeline_profile_id,
                invoice_category=payable.invoice_category,
                creditor_agent_id=payable.creditor_agent_id,
                debtor_agent_id=payable.payer_agent_id,
                beneficiary_product_id=payable.creditor_product_id or payable.creditor_agent_id,
                payer_agent_id=payable.payer_agent_id,
                payer_product_id=payable.payer_product_id,
                fee_id=payable.fee_id,
                settlement_demand_id=payable.settlement_demand_id,
                settled_amount=0.0,
                residual_amount=amount,
                currency=payable.currency,
                mode="failed",
                final_status="failed",
            )
            self._emit_settlement(resolution)
            # Spec 33 §Stage 5 (decision 48): no retry in this pass unless the
            # source is credited; the message only when the condition starts
            # or changes (spec 52).
            payable.failed_in_pass = True
            payable.failure_source_balance = self._source_balance(payable)
            payable.failed_on_gate = (destination is not None
                                      and self._payment_gate_reason(payable) is not None)
            # Spec 52 §Money storage: a custodian's refusal is reported with
            # the existing payment-failure message; the gate reason is in the
            # condition, so a change of reason is reported again.
            message_type = "insufficient_funds" if payable.failed_on_gate else dr_reason.lower()
            self._report_condition(
                payable, (message_type, dr_reason, amount), tick_id, simulation_date,
                body=(f"payment failed for {payable.invoice_id}: {dr_reason}"
                      if destination is not None else
                      f"no claim and no settlement_payment_policy receives "
                      f"{payable.invoice_category} on creditor {payable.creditor_agent_id}"
                      + (f" (product {payable.creditor_product_id})"
                         if payable.creditor_product_id else "")
                      + "; item stays unpaid"))
            return False

        # Debit succeeded. Credit the creditor's receipt.
        dest_part: _Part = self._credit_endpoint(destination, amount, simulation_date,
                                                 simulation_date, f"{reason}:{payable.invoice_id}")
        dest_product_id = dest_part.product_id
        dest_container_ref = dest_part.container_ref
        dest_path = dest_part.path
        # Spec 52 §value_transfer_event: the owner of the credited row. A
        # claim is a row at the custodian, whoever holds it.
        dest_agent_id = dest_part.agent_id

        transfer_id = f"xfer_pay_{payable.invoice_id}_{tick_id}"
        # Spec 52 §Stage 3 / §Stage 5: the Pop whose own funds moved.
        transfer_pop_id = (source.pop_id
                           or (payable.creditor_agent_id
                               if self._is_pop(payable.creditor_agent_id) else None))
        # One value_transfer_event per stock drawn (a Pop that pays from its
        # claim and its cash moves two). Spec 52: explicit source/destination
        # ownership on each. The emitted amounts add up to the invoice amount:
        # each stock but the last is rounded for the wire and the last carries
        # the rest; a stock that gave less than the smallest unit emits none.
        # The resolution names every leg; the first carries the plain id.
        legs: list[tuple[_Part, float]] = []
        emitted_total = 0.0
        for index, (part, drawn) in enumerate(draws):
            if index == len(draws) - 1:
                leg = round_amount(amount - emitted_total, sim.amount_scale_dp,
                                   sim.amount_rounding_mode)
            else:
                leg = min(round_amount(drawn, sim.amount_scale_dp, sim.amount_rounding_mode),
                          round_amount(amount - emitted_total, sim.amount_scale_dp,
                                       sim.amount_rounding_mode))
            if leg > 0.0:
                legs.append((part, leg))
                emitted_total += leg
        if not legs:
            # A zero-amount invoice moves nothing, and is still `paid` by a
            # transfer the resolution names (spec 33 §Invoice and settlement
            # lifecycle): one zero leg from the payer's last stock.
            legs.append((source.parts[-1], 0.0))
        transfer_ids: list[str] = []
        for index, (part, leg) in enumerate(legs):
            event = AssetTransfer(
                transfer_id=transfer_id if index == 0 else f"{transfer_id}_part{index + 1}",
                tick_id=tick_id,
                simulation_date=simulation_date,
                pipeline_profile_id=payable.pipeline_profile_id,
                product_id=part.product_id,
                trigger_id=payable.invoice_id,
                source_container_ref=part.container_ref,
                destination_container_ref=dest_container_ref,
                source_container_path=part.path,
                destination_container_path=dest_path,
                amount=leg,
                currency=payable.currency,
                value_date_policy="same_day",
                resolved_value_date=simulation_date,
                status="executed",
                source_product_id=part.product_id,
                source_agent_id=part.agent_id,
                destination_product_id=dest_product_id,
                destination_agent_id=dest_agent_id,
                pop_id=transfer_pop_id,
                source_holder_id=part.holder_id,
                source_claim_ref=part.claim_ref,
                destination_holder_id=dest_part.holder_id,
                destination_claim_ref=dest_part.claim_ref,
            )
            self._emit_transfer(event)
            self._emit_backing_transfer(event, part, dest_part)
            transfer_ids.append(event.transfer_id)

        resolution = SettlementResolution(
            invoice_id=payable.invoice_id,
            tick_id=tick_id,
            simulation_date=simulation_date,
            pipeline_profile_id=payable.pipeline_profile_id,
            invoice_category=payable.invoice_category,
            creditor_agent_id=payable.creditor_agent_id,
            debtor_agent_id=payable.payer_agent_id,
            beneficiary_product_id=payable.creditor_product_id or payable.creditor_agent_id,
            payer_agent_id=payable.payer_agent_id,
            payer_product_id=payable.payer_product_id,
            fee_id=payable.fee_id,
            settlement_demand_id=payable.settlement_demand_id,
            settled_amount=amount,
            residual_amount=0.0,
            currency=payable.currency,
            mode="paid",
            final_status="paid",
            transfer_ids=tuple(transfer_ids),
        )
        self._emit_settlement(resolution)
        payable.resolved = True
        # Spec 52: an item that leaves a reported failure or hold condition says so once.
        self._report_condition(payable, None, tick_id, simulation_date)
        if payable.invoice_category == "settlement_demand":
            self._settle_components(payable.components, tick_id, simulation_date)
        return True

    # ------------------------------------------------------------------ demand-triggered items (Stage 5)

    def _settle_components(self, components: tuple["_DemandComponent", ...],
                           tick_id: int, simulation_date: _date_t) -> None:
        """Spec 33 §Stage 5 / spec 40 §Stage 5: a settlement demand id may be
        the trigger of a later demand and of an asset-transfer rule; those
        run when the demand is `paid`, in the context of the chain that
        accrued it (its Pop, instrument and origin), at the products of that
        chain whose profile declares such an item."""
        for comp in components:
            if comp.ctx is None:
                continue
            trigger_amounts = {comp.demand_id: (comp.txn_count, comp.amount)}
            for vendor_id, product_id in self._followup_products(comp):
                vendor = self.model.vendors.get(vendor_id)
                product = vendor.products.get(product_id) if vendor is not None else None
                if product is None or product.cfg_profile_id is None:
                    continue
                profile = self._profile_index.get(product.cfg_profile_id)
                if profile is None or not _profile_triggers_on(profile, comp.demand_id):
                    continue
                self._run_profile_stages(
                    profile=profile,
                    owning_product=product,
                    owning_vendor_id=vendor_id,
                    resolver=self._resolver_for(product, comp.ctx),
                    tick_id=tick_id,
                    simulation_date=simulation_date,
                    trigger_amounts=trigger_amounts,
                )

    def _followup_products(self, comp: "_DemandComponent") -> list[tuple[str, str]]:
        """The products of a demand's chain: its instrument, its origin, the
        product that issued the demand, and the products bound in the
        instrument's entity_roles (the funding rail among them). Sorted."""
        ctx = comp.ctx
        keys: set[tuple[str, str]] = {ctx.instrument, ctx.origin}
        if comp.issuing_vendor_id and comp.issuing_product_id:
            keys.add((comp.issuing_vendor_id, comp.issuing_product_id))
        bindings = self._bindings_index.get(ctx.instrument)
        if bindings is not None:
            for sel in bindings.entity_roles.values():
                if sel.product_id:
                    owner = sel.agent_id or _vendor_of_product(self.model, sel.product_id)
                    if owner:
                        keys.add((owner, sel.product_id))
        return sorted(k for k in keys if k[0] and k[1])

    def _resolve_creditor_destination(self,
                                        creditor_agent_id: str,
                                        creditor_product_id: Optional[str],
                                        invoice_category: str,
                                        currency: str,
                                        preferred_product_id: Optional[str] = None,
                                        ) -> Optional["_Endpoint"]:
        """Where a payment to the creditor lands.

        A Pop receives on its claim when it has a custodian, in cash
        otherwise; `MAL` into its sink. A product that names
        `settlement_claim_ref` / `fee_claim_ref` receives a settlement / fee
        payment on that claim (spec 33 §Money storage). Otherwise: the
        container or claim the creditor product's own payment policy for the
        category pays from. A product with neither has no receipt for the
        category and the payment is not made (ADR-0008 decision 81).
        """
        if not creditor_agent_id:
            return None
        party = self._party_endpoint(creditor_agent_id)
        if party is not None:
            return party
        vendor = self.model.vendors.get(creditor_agent_id)
        if vendor is None:
            return None
        product_ids = ([creditor_product_id] if creditor_product_id
                       else self._products_in_order(vendor, preferred_product_id))
        for pid in product_ids:
            product = vendor.products.get(pid) if pid else None
            if product is None:
                continue
            claim = (product.fee_claim_ref if invoice_category == "fee"
                     else product.settlement_claim_ref)
            if claim is not None:
                try:
                    return self._claim_endpoint(product.cfg_role_bindings, claim,
                                                product.product_id)
                except RoleResolutionError:
                    pass
            if product.cfg_profile_id is None:
                continue
            profile = self._profile_index.get(product.cfg_profile_id)
            if profile is None:
                continue

            def vault(ref: str) -> Optional[_Endpoint]:
                container = self.balance_store.get(product.product_id, ref)
                if container is None:
                    return None
                return _Endpoint((_Part(product_id=product.product_id, container_ref=ref,
                                        path=container.path, agent_id=creditor_agent_id),))

            for policy in profile.settlement_payment_policies:
                if policy.applies_to_category != invoice_category:
                    continue
                if policy.source_claim is not None:
                    try:
                        return self._claim_endpoint(product.cfg_role_bindings,
                                                    policy.source_claim, product.product_id)
                    except RoleResolutionError:
                        continue
                found = vault(policy.source_container_ref)
                if found is not None:
                    return found
        return None

    # ------------------------------------------------------------------ operator messages + actions

    def _emit_operator_message(self,
                                severity: str,
                                message_type: str,
                                agent_id: str,
                                body: str,
                                tick_id: int,
                                simulation_date: _date_t,
                                invoice_id: Optional[str] = None,
                                settlement_demand_id: Optional[str] = None,
                                message_id: Optional[str] = None,
                                extra: Optional[dict] = None) -> None:
        """Spec 52 §Message and action acknowledgement contract. `extra`
        carries the fields a message type adds (`non_payment_warning`: the
        authored text and the unpaid aggregate)."""
        self.emit("operator_message_event", {
            "message_id": message_id or f"msg_{tick_id}_{severity}_{agent_id}_"
                           f"{invoice_id or settlement_demand_id or message_type}",
            "tick_id": tick_id,
            "simulation_date": simulation_date.isoformat(),
            "severity": severity,
            "message_type": message_type,
            "agent_id": agent_id,
            "invoice_id": invoice_id,
            "settlement_demand_id": settlement_demand_id,
            "body": body,
            **(extra or {}),
        })

    def _resolve_action_target(self,
                                entity_type: str,
                                entity_id: str) -> tuple[Optional[_OpenPayable], str, Optional[str]]:
        """Spec 73 §R4: resolve an operator action's target entity.

        Returns `(payable, target_key, rejection_reason)`:
          - `payable`: the resolved _OpenPayable, or None on failure.
          - `target_key`: the key the operator used ("invoice_id" or
            "settlement_demand_id").
          - `rejection_reason`: unknown-target / ambiguous-target / None.

        Resolution rules:
          - entity_type="invoice": direct lookup by invoice_id.
          - entity_type="settlement_demand": scan _open_payables for the
            payable whose settlement_demand_id matches OR whose
            component_settlement_demand_ids contains entity_id. If multiple
            match (possible across different issue dates), pick the earliest
            (payment_due_date, invoice_issue_date, invoice_id) for deterministic
            behavior.
        """
        if entity_type == "invoice":
            payable = self._open_payables.get(entity_id)
            if payable is None:
                return None, "invoice_id", "entity_not_open"
            return payable, "invoice_id", None
        if entity_type == "settlement_demand":
            matches: list[_OpenPayable] = []
            for p in self._open_payables.values():
                if p.invoice_category != "settlement_demand":
                    continue
                if p.settlement_demand_id == entity_id:
                    matches.append(p)
                elif entity_id in p.component_settlement_demand_ids:
                    matches.append(p)
            if not matches:
                return None, "settlement_demand_id", "entity_not_open"
            if len(matches) > 1:
                matches.sort(key=lambda p: (p.payment_due_date, p.invoice_issue_date,
                                              p.invoice_id))
            return matches[0], "settlement_demand_id", None
        return None, entity_type, "invalid_entity_type"

    def _action_ack_base(self,
                         action: str,
                         entity_type: str,
                         entity_id: str,
                         payable: Optional[_OpenPayable],
                         target_key: str,
                         rejection_reason: Optional[str]) -> dict:
        """Spec 52 §Message and action ack: ack payload must state which key
        was used and whether target resolution succeeded."""
        target_invoice_id = payable.invoice_id if payable is not None else None
        return {
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "target_key": target_key,
            "target_resolved": payable is not None,
            "target_invoice_id": target_invoice_id,
            "entity_known": payable is not None,
            "rejection_reason": rejection_reason,
        }

    @property
    def held_invoice_ids(self) -> frozenset[str]:
        """Invoices an operator hold is placed on (spec 52 §Snapshot
        additions, `on_hold`)."""
        return frozenset(self._holds)

    def request_hold(self, entity_type: str, entity_id: str) -> dict:
        """Operator action: hold on invoice_id / settlement_demand_id."""
        payable, target_key, reason = self._resolve_action_target(entity_type, entity_id)
        ack = self._action_ack_base("hold", entity_type, entity_id,
                                     payable, target_key, reason)
        if payable is None:
            ack["accepted"] = False
            return ack
        self._holds.add(payable.invoice_id)
        ack["accepted"] = True
        ack["rejection_reason"] = None
        return ack

    def request_release_hold(self, entity_type: str, entity_id: str) -> dict:
        payable, target_key, reason = self._resolve_action_target(entity_type, entity_id)
        ack = self._action_ack_base("release_hold", entity_type, entity_id,
                                     payable, target_key, reason)
        if payable is None:
            ack["accepted"] = False
            return ack
        self._holds.discard(payable.invoice_id)
        ack["accepted"] = True
        ack["rejection_reason"] = None
        return ack

    def request_pay_now(self, entity_type: str, entity_id: str) -> dict:
        """Mark an entity to be paid immediately on the next tick."""
        payable, target_key, reason = self._resolve_action_target(entity_type, entity_id)
        ack = self._action_ack_base("pay_now", entity_type, entity_id,
                                     payable, target_key, reason)
        if payable is None:
            ack["accepted"] = False
            return ack
        if payable.resolved:
            ack["accepted"] = False
            ack["rejection_reason"] = "already_resolved"
            return ack
        self._pending_pay_now.add(payable.invoice_id)
        ack["accepted"] = True
        ack["rejection_reason"] = None
        return ack

    def _calendar_for_vendor(self, vendor_id: str) -> Optional[Calendar]:
        try:
            return self.calendar_lookup(vendor_id)
        except Exception:
            return None

    # ------------------------------------------------------------------ emit shims

    def _emit_intent(self, i: TransactionIntent) -> None:
        """Spec 52 §transaction_intent_event + §Channel-directed spend fields +
        §Stage 2 fields. Count and amount are the accepted quantity (requested
        on a rejected intent); counts are integers, amounts at amount_scale_dp.
        Nothing is emitted without an executable pipeline."""
        if not self.is_runtime:
            return
        sim = self.cfg.simulation
        payload = {
            "tick_id": i.tick_id,
            "simulation_date": i.simulation_date.isoformat(),
            "pipeline_profile_id": i.pipeline_profile_id,
            "product_id": i.source_product_id,
            "intent_id": i.intent_id,
            "parent_intent_id": i.parent_intent_id,
            "intent_stage": i.intent_stage,
            "root_intent_id": i.root_intent_id or i.intent_id,
            "destination_role": i.destination_role,
            "destination_product_id": i.destination_product_id,
            "destination_vendor_id": i.destination_vendor_id,
            "txn_count": round_count(i.txn_count, sim.count_rounding_mode),
            "amount": self._money(i.amount, i.currency),
            "value_date_policy": i.value_date_policy,
            "resolved_value_date": i.resolved_value_date.isoformat(),
            "status": i.status,
            "reason_code": i.reason_code,
        }
        # `routing_completion_mode` only meaningful on routed_outgoing legs.
        if i.intent_stage == "routed_outgoing":
            payload["routing_completion_mode"] = i.routing_completion_mode
        if i.context is not None:
            payload.update(i.context.as_event_fields())
        # Spec 52 §Stage 2: a clearing carries the authorization it closes.
        if i.context is not None and i.context.message_kind == MESSAGE_KIND_CLEARING:
            payload["authorized_txn_count"] = round_count(i.authorized_txn_count or 0.0,
                                                          sim.count_rounding_mode)
            payload["authorized_amount"] = self._money(i.authorized_amount or 0.0, i.currency)
        self.emit("transaction_intent_event", payload)

    def _money(self, amount: float, currency: str) -> dict:
        sim = self.cfg.simulation
        value = round_amount(amount, sim.amount_scale_dp, sim.amount_rounding_mode)
        return {"amount": f"{value:.{sim.amount_scale_dp}f}", "currency": currency}

    def _emit_fee(self, f: FeeAccrual) -> None:
        self.emit("fee_accrual_event", {
            "tick_id": f.tick_id,
            "simulation_date": f.simulation_date.isoformat(),
            "pipeline_profile_id": f.pipeline_profile_id,
            "product_id": f.product_id,
            "fee_id": f.fee_id,
            "trigger_id": f.trigger_id,
            # Spec 52 §fee_accrual_event: "must include resolved creditor/debtor
            # identities for directionality-sensitive fee contracts".
            "beneficiary_role": f.beneficiary_role,
            "beneficiary_agent_id": f.beneficiary_agent_id,
            "beneficiary_product_id": f.beneficiary_product_id,
            "payer_role": f.payer_role,
            "payer_agent_id": f.payer_agent_id,
            "payer_product_id": f.payer_product_id,
            "creditor_agent_id": f.beneficiary_agent_id,
            "creditor_product_id": f.beneficiary_product_id,
            "debtor_agent_id": f.payer_agent_id,
            "debtor_product_id": f.payer_product_id,
            "txn_count_basis": f.txn_count_basis,
            "amount_basis": {"amount": self._amt(f.amount_basis), "currency": f.currency},
            "fixed_component": {"amount": self._amt(f.fixed_component), "currency": f.currency},
            "percent_component": {"amount": self._amt(f.percent_component), "currency": f.currency},
            "fee_amount": {"amount": self._amt(f.fee_amount), "currency": f.currency},
            "settlement_value_date_policy": f.settlement_value_date_policy,
            # v4 lifecycle dates (spec 40 §Lifecycle date semantics).
            "accrual_date": f.accrual_date.isoformat(),
            "invoice_issue_date": f.invoice_issue_date.isoformat(),
            "payment_due_date": f.payment_due_date.isoformat(),
            "settlement_due_date": f.payment_due_date.isoformat(),  # back-compat alias
            "non_payable": f.non_payable,
            "status": f.status,
        })

    def _emit_posting(self, p: PostingEntry) -> None:
        self.emit("posting_entry_event", {
            "tick_id": p.tick_id,
            "simulation_date": p.simulation_date.isoformat(),
            "pipeline_profile_id": p.pipeline_profile_id,
            "product_id": p.product_id,
            "trigger_id": p.trigger_id,
            "posting_id": p.posting_id,
            "source_ledger_ref": p.source_ledger_ref,
            "destination_ledger_ref": p.destination_ledger_ref,
            "source_ledger_path": p.source_ledger_path,
            "destination_ledger_path": p.destination_ledger_path,
            "amount": {"amount": self._amt(p.amount), "currency": p.currency},
            "value_date_policy": p.value_date_policy,
            "resolved_value_date": p.resolved_value_date.isoformat(),
            "status": p.status,
        })

    def _amt(self, value: float) -> str:
        """An emitted amount, at `simulation.amount_scale_dp` decimal places
        (spec 40 numeric typing contract)."""
        return f"{value:.{self.cfg.simulation.amount_scale_dp}f}"

    def _emit_transfer(self, t: AssetTransfer) -> None:
        self.emit("value_transfer_event", {
            "tick_id": t.tick_id,
            "simulation_date": t.simulation_date.isoformat(),
            "pipeline_profile_id": t.pipeline_profile_id,
            # `product_id` kept for back-compat (owning product / audit lens).
            "product_id": t.product_id,
            "trigger_id": t.trigger_id,
            "transfer_id": t.transfer_id,
            "source_container_ref": t.source_container_ref,
            "destination_container_ref": t.destination_container_ref,
            "source_container_path": t.source_container_path,
            "destination_container_path": t.destination_container_path,
            "amount": {"amount": self._amt(t.amount), "currency": t.currency},
            "value_date_policy": t.value_date_policy,
            "resolved_value_date": t.resolved_value_date.isoformat(),
            "status": t.status,
            # Spec 52 §value_transfer_event: explicit ownership on both sides
            # for correct Accounts attribution (spec 73 §7).
            # A backing-cash movement names only the side whose cash moved
            # (spec 52 §Money storage); the other side is null.
            "source_product_id": ((t.source_product_id or t.product_id)
                                  if t.source_container_ref is not None else None),
            "source_agent_id": t.source_agent_id,
            "destination_product_id": ((t.destination_product_id or t.product_id)
                                       if t.destination_container_ref is not None else None),
            "destination_agent_id": t.destination_agent_id,
            # Failure reason present iff status == "failed".
            "reason_code": t.reason_code,
            # Spec 52 §Stage 3: the Pop whose balance or own funds moved, when
            # an endpoint is context-scoped; None otherwise.
            "pop_id": t.pop_id,
            # Spec 52 §Money storage: an end that is a holder row carries the
            # row's identity; a claim is `holder_id` + `claim_ref`.
            "source_holder_id": t.source_holder_id,
            "source_claim_ref": t.source_claim_ref,
            "destination_holder_id": t.destination_holder_id,
            "destination_claim_ref": t.destination_claim_ref,
            # Spec 52 §Money storage: on a backing-cash movement, the transfer
            # whose row this cash stands behind; null on every other transfer.
            "backing_of_transfer_id": t.backing_of_transfer_id,
        })

    def _emit_invoice(self, i: InvoiceEvent) -> None:
        self.emit("invoice_transaction_event", {
            "tick_id": i.tick_id,
            "simulation_date": i.simulation_date.isoformat(),
            "pipeline_profile_id": i.pipeline_profile_id,
            "product_id": i.beneficiary_product_id,
            "invoice_id": i.invoice_id,
            "invoice_category": i.invoice_category,  # spec 52: fee | settlement_demand
            "fee_id": i.fee_id,
            "settlement_demand_id": i.settlement_demand_id,
            "accrual_tick_id": i.accrual_tick_id,
            "accrual_date": i.accrual_date.isoformat(),
            "invoice_issue_date": i.invoice_issue_date.isoformat(),
            "payment_due_date": i.payment_due_date.isoformat(),
            "creditor_agent_id": i.creditor_agent_id,
            "creditor_product_id": i.creditor_product_id,
            "debtor_agent_id": i.debtor_agent_id,
            "debtor_product_id": i.debtor_product_id,
            "beneficiary_product_id": i.beneficiary_product_id,
            "payer_agent_id": i.payer_agent_id,
            "payer_product_id": i.payer_product_id,
            "amount": {"amount": self._amt(i.amount), "currency": i.currency},
            "status": i.status,
            "payable": i.payable,
            "settlement_status": i.settlement_status,
            # v4 aggregation transparency.
            "component_count": i.component_count,
            "component_tick_ids": list(i.component_tick_ids),
        })

    def _emit_settlement(self, r: SettlementResolution) -> None:
        self.emit("settlement_resolution_event", {
            "tick_id": r.tick_id,
            "simulation_date": r.simulation_date.isoformat(),
            "pipeline_profile_id": r.pipeline_profile_id,
            "product_id": r.beneficiary_product_id,
            "invoice_id": r.invoice_id,
            "invoice_category": r.invoice_category,
            "fee_id": r.fee_id,
            "settlement_demand_id": r.settlement_demand_id,
            "creditor_agent_id": r.creditor_agent_id,
            "debtor_agent_id": r.debtor_agent_id,
            "beneficiary_product_id": r.beneficiary_product_id,
            "payer_agent_id": r.payer_agent_id,
            "payer_product_id": r.payer_product_id,
            "settled_amount": {"amount": self._amt(r.settled_amount), "currency": r.currency},
            "residual_amount": {"amount": self._amt(r.residual_amount), "currency": r.currency},
            "mode": r.mode,
            "final_status": r.final_status,
            # Spec 52 §Money storage: every transfer that made the payment,
            # one per stock drawn; `transfer_id` is the first of them.
            # Spec 52 §Money storage: one id per transfer of the payment, in
            # draw order; empty on a failed resolution.
            "transfer_ids": list(r.transfer_ids),
        })


# --------------------------------------------------------------------------- transfer endpoints (Stage 3)

# A draw below this is float residue, not money (the store's own tolerance).
_MONEY_EPS = 1e-9


@dataclass(frozen=True)
class _Part:
    """One stock of money: a cash container, or a row of a context-scoped
    container. `backing` is the cash container that moves with a row (the
    custodian's cash behind a claim; `customer_funds_cash_container` behind a
    customer-funds row). `custodian` names the `CustodianProduct` whose gates
    guard an instruction to pay from the row."""
    product_id: str
    container_ref: str
    path: str
    agent_id: str
    holder_id: Optional[str] = None
    claim_ref: Optional[str] = None
    backing: Optional[tuple[str, str]] = None
    custodian: Optional[tuple[str, str]] = None

    @property
    def key(self) -> tuple[str, str, Optional[str], Optional[str]]:
        return (self.product_id, self.container_ref, self.holder_id, self.claim_ref)


@dataclass(frozen=True)
class _Endpoint:
    """Where money is drawn from or lands. A debit draws the parts in order
    (a Pop's own funds: claim, then cash); a credit lands on the first part.
    `pop_id` is the Pop whose funds or balance the endpoint is."""
    parts: tuple[_Part, ...]
    pop_id: Optional[str] = None


# --------------------------------------------------------------------------- helpers

def cfg_pipeline_runtime(cfg: PrototypeConfig) -> bool:
    return bool(cfg.pipeline is not None and cfg.pipeline.is_runtime)


def _vendor_of_product(model, product_id: str) -> Optional[str]:
    for vid, v in model.vendors.items():
        if product_id in v.products:
            return vid
    return None


def _key_of_product(model, product_id: str) -> tuple[str, str]:
    return (_vendor_of_product(model, product_id) or "", product_id)


def _profile_triggers_on(profile: PipelineProfileConfig, trigger_id: str) -> bool:
    """Whether any fee, settlement demand, posting or asset-transfer rule of
    the profile names `trigger_id` (spec 40 §Stage 5: demand ids as triggers)."""
    for seq in profile.fee_sequences:
        if any(trigger_id in f.trigger_ids for f in seq.fees):
            return True
    for seq in profile.settlement_demand_sequences:
        if any(trigger_id in d.trigger_ids for d in seq.settlement_demands):
            return True
    if any(r.trigger_id == trigger_id for r in profile.posting_rules):
        return True
    return any(r.trigger_id == trigger_id for r in profile.asset_transfer_rules)


def _path_reaches(node: "_PathNode", key: tuple[str, str]) -> bool:
    """Whether the synchronous path under `node` includes product `key`."""
    if node.product.key == key:
        return True
    return any(leg.sync and leg.child is not None and _path_reaches(leg.child, key)
               for leg in node.legs)
