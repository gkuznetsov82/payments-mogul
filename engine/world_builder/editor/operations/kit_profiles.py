"""The primitive batches the kits expand to (spec 97 §Kits).

Every function here is pure: it takes the ids and names a kit was given (or
suggested and noted) and returns a list of `(operation name, arguments)`.
The kit applies each one through `ctx.apply`, so the preview's expanded batch
is exactly what this module returns and every write goes through an operation
of the catalog.

Nothing here reads a document and nothing here names a party of a shipped
world. The only fixed strings are contract tokens chapters 40 and 50 name:

- the root ids a Pop emits and the channel message ids built from them,
- `Load-Funding`, `funding_rail_product`, `correspondent_product`,
  `customer_funds_cash_container`, `load_payer`, `ctx.*` references,
- the four funding settlement demand ids and `fee_funding_rail_load`,
- the issuer ledgers `customer_funds`, `settlement_funds` and
  `withdrawn_funds` (spec 40 §Money storage; spec 50
  `E_CUSTOMER_FUNDS_LEDGER_INVALID` names the first two),
- `invoice_transaction_event`, the only `settlement_trigger_event` a fee is
  invoiced on (spec 40 §Value-date offset rules).
"""

from __future__ import annotations

from typing import Any, Optional

from engine.config.models import (
    CHANNEL_MESSAGE_IDS,
    CORRESPONDENT_ROLE,
    CTX_HOLDER_PLACEHOLDER,
    CTX_POP_PLACEHOLDER,
    CUSTOMER_FUNDS_CASH_CONTAINER_REF,
    FEE_FUNDING_RAIL_LOAD,
    FUNDING_RAIL_ROLE,
    ISSUER_ROOT_INTENT_IDS,
    LOAD_FUNDING_INTENT_ID,
    POP_ROOT_INTENT_IDS,
    SD_LOAD_POP_TO_RAIL,
    SD_LOAD_RAIL_TO_ISSUER,
    SD_WITHDRAW_ISSUER_TO_RAIL,
    SD_WITHDRAW_RAIL_TO_POP,
)
from engine.pipeline.postings import CUSTOMER_FUNDS_LEDGER_REF
from engine.pipeline.role_resolver import CTX_INSTRUMENT

Op = tuple[str, dict[str, Any]]

# Root ids (spec 31 §Root intents, spec 33 §Issuer-directed roots).
SPEND_ROOT, RETURN_ROOT = POP_ROOT_INTENT_IDS
ONBOARD_ROOT, LOAD_ROOT, WITHDRAW_ROOT = ISSUER_ROOT_INTENT_IDS

# Spec 40 §Money storage: the issuer's product-wide ledgers. No constant of
# the config models carries them; chapter 40 and chapter 50 name them.
SETTLEMENT_FUNDS_LEDGER_REF = "settlement_funds"
WITHDRAWN_FUNDS_LEDGER_REF = "withdrawn_funds"

# Spec 40: a fee is folded into an invoice only on this trigger event.
FEE_SETTLEMENT_TRIGGER_EVENT = "invoice_transaction_event"

SAME_DAY = "same_day"
SINGLE_MESSAGE, DUAL_MESSAGE = "single_message", "dual_message"
FEE_CATEGORY, DEMAND_CATEGORY = "fee", "settlement_demand"

#: The destination a custodian forwards a banked `Load` to (spec 40 §Money
#: storage, `E_LOAD_FUNDING_UNFORWARDED`).
CUSTODIAN_LOAD_DESTINATION = f"{CTX_INSTRUMENT}.{FUNDING_RAIL_ROLE}"


def channel_message_ids(message_pattern: str) -> list[str]:
    """The message ids a channel of that pattern turns the two roots into
    (spec 33 §Channel messages), in the order Spend, then Return."""
    if message_pattern != DUAL_MESSAGE:
        return [SPEND_ROOT, RETURN_ROOT]
    ids = [f"{root}-{leg}" for root in (SPEND_ROOT, RETURN_ROOT)
           for leg in ("Authorization", "Clearing")]
    assert all(i in CHANNEL_MESSAGE_IDS for i in ids)
    return ids


def money_moving_message_ids(message_pattern: str) -> tuple[str, str]:
    """The `(purchase, refund)` messages that move money under a pattern: the
    root itself for `single_message`, the clearing for `dual_message`."""
    if message_pattern != DUAL_MESSAGE:
        return SPEND_ROOT, RETURN_ROOT
    return f"{SPEND_ROOT}-Clearing", f"{RETURN_ROOT}-Clearing"


def authorization_message_ids() -> tuple[str, str]:
    return f"{SPEND_ROOT}-Authorization", f"{RETURN_ROOT}-Authorization"


def _path(*segments: str) -> str:
    return "".join(f"[{segment}]" for segment in segments)


def _role(role: str) -> str:
    """A role placeholder of a path pattern."""
    return "{" + role + "}"


# ------------------------------------------------------------------ profiles


def create_profile(profile_id: str) -> Op:
    return ("create_profile", {"pipeline_profile_id": profile_id})


def forwarding_intents(profile_id: str, forwards: list[tuple[str, str]],
                       destination_role: str) -> list[Op]:
    """One `add_intent` per incoming intent id, each forwarded synchronously
    to `destination_role` under its outgoing id. An incoming id named more
    than once gets one destination per outgoing id."""
    grouped: dict[str, list[str]] = {}
    for incoming, outgoing in forwards:
        grouped.setdefault(incoming, []).append(outgoing)
    return [
        ("add_intent", {
            "pipeline_profile_id": profile_id,
            "intent_id": incoming,
            "destinations": [
                {"destination_role": destination_role, "outgoing_intent_id": outgoing,
                 "value_date_policy": SAME_DAY}
                for outgoing in outgoings],
        })
        for incoming, outgoings in grouped.items()
    ]


def terminal_intent(profile_id: str, intent_id: str) -> Op:
    return ("add_intent", {"pipeline_profile_id": profile_id, "intent_id": intent_id})


def fee_contract(profile_id: str, sequence_id: str, fee_id: str, *, trigger_ids: list[str],
                 beneficiary_role: str, beneficiary_product_role: str, payer_role: str,
                 price: dict[str, Any], terms: dict[str, Any]) -> Op:
    """One payable fee whose creditor is the product that runs the profile.
    `price` holds the drivers given (`count_cost`, `amount_percentage`),
    `terms` the three date policies and their offsets."""
    return ("add_fee", {
        "pipeline_profile_id": profile_id,
        "sequence_id": sequence_id,
        "fee_id": fee_id,
        "trigger_ids": list(trigger_ids),
        "beneficiary_role": beneficiary_role,
        "beneficiary_product_role": beneficiary_product_role,
        "payer_role": payer_role,
        "settlement_trigger_event": FEE_SETTLEMENT_TRIGGER_EVENT,
        **terms,
        **price,
    })


def _whole_amount_demand(profile_id: str, sequence_id: str, demand_id: str, trigger_ids: list[str],
                         creditor_role: str, debtor_role: str, *, netting: bool,
                         terms: Optional[dict[str, Any]] = None) -> Op:
    """A settlement demand for the whole amount of its trigger. `terms` holds
    the issue and due date policies and their offsets; `same_day` without."""
    return ("add_settlement_demand", {
        "pipeline_profile_id": profile_id,
        "sequence_id": sequence_id,
        "settlement_demand_id": demand_id,
        "trigger_ids": trigger_ids,
        "creditor_role": creditor_role,
        "debtor_role": debtor_role,
        **(terms if terms is not None else {"invoice_issue_date_policy": SAME_DAY,
                                            "payment_due_date_policy": SAME_DAY}),
        "netting": netting,
        "amount_percentage": 1.0,
    })


def _funding_demand(profile_id: str, sequence_id: str, demand_id: str, trigger_ids: list[str],
                    creditor_role: str, debtor_role: str) -> Op:
    """A funding settlement demand: the whole amount, `same_day` dates,
    `netting` false (spec 40 §Stage 5; ADR-0005 decision 45)."""
    return _whole_amount_demand(profile_id, sequence_id, demand_id, trigger_ids, creditor_role,
                                debtor_role, netting=False)


def custodian_profile(profile_id: str, *, self_product_role: str, cash_container_ref: str,
                      deposits_container_ref: str) -> list[Op]:
    """Spec 40 §Money storage: a cash container, exactly one `{ctx.holder}`
    deposit container, both payment policies sourced from the cash, and
    `Load` forwarded as `Load-Funding` to the instrument's funding rail."""
    own = _role(self_product_role)
    return [
        create_profile(profile_id),
        *forwarding_intents(profile_id, [(LOAD_ROOT, LOAD_FUNDING_INTENT_ID)],
                            CUSTODIAN_LOAD_DESTINATION),
        ("add_container", {"pipeline_profile_id": profile_id, "container_ref": cash_container_ref,
                           "path_pattern": _path("Container", own, "Cash")}),
        ("add_container", {"pipeline_profile_id": profile_id, "container_ref": deposits_container_ref,
                           "path_pattern": _path("Container", own, "Deposit",
                                                 _role(CTX_HOLDER_PLACEHOLDER))}),
        ("add_payment_policy", {"pipeline_profile_id": profile_id, "applies_to_category": FEE_CATEGORY,
                                "source_container_ref": cash_container_ref}),
        ("add_payment_policy", {"pipeline_profile_id": profile_id,
                                "applies_to_category": DEMAND_CATEGORY,
                                "source_container_ref": cash_container_ref}),
    ]


def funding_rail_profile(profile_id: str, *, self_product_role: str, settlement_container_ref: str,
                         demand_sequence_id: str, withdraw_payout_intent_id: str,
                         load_debtor_role: str) -> list[Op]:
    """Spec 40 §Stage 5 and §Money storage: the rail takes `Load` from an
    unbanked Pop and `Load-Funding` from a custodian, bills the payer
    (`sd_load_pop_to_rail`), and pays the Pop once the issuer has paid it
    (`sd_withdraw_rail_to_pop`). It pays and receives in one container."""
    return [
        create_profile(profile_id),
        terminal_intent(profile_id, LOAD_ROOT),
        terminal_intent(profile_id, LOAD_FUNDING_INTENT_ID),
        terminal_intent(profile_id, withdraw_payout_intent_id),
        ("add_container", {"pipeline_profile_id": profile_id,
                           "container_ref": settlement_container_ref,
                           "path_pattern": _path("Container", _role(self_product_role), "Settlement")}),
        ("add_settlement_demand_sequence", {"pipeline_profile_id": profile_id,
                                            "sequence_id": demand_sequence_id}),
        _funding_demand(profile_id, demand_sequence_id, SD_LOAD_POP_TO_RAIL,
                        [LOAD_ROOT, LOAD_FUNDING_INTENT_ID], self_product_role, load_debtor_role),
        _funding_demand(profile_id, demand_sequence_id, SD_WITHDRAW_RAIL_TO_POP,
                        [SD_WITHDRAW_ISSUER_TO_RAIL], CTX_POP_PLACEHOLDER, self_product_role),
        ("add_payment_policy", {"pipeline_profile_id": profile_id,
                                "applies_to_category": DEMAND_CATEGORY,
                                "source_container_ref": settlement_container_ref}),
        # ADR-0008 decision 81: the receipt of the rail's fees.
        ("add_payment_policy", {"pipeline_profile_id": profile_id, "applies_to_category": FEE_CATEGORY,
                                "source_container_ref": settlement_container_ref}),
    ]


def issuer_profile(profile_id: str, *, self_product_role: str, balance_container_ref: str,
                   settlement_claim_ref: str, fee_claim_ref: str, demand_sequence_id: str,
                   withdraw_payout_intent_id: str, spend_intent_id: str,
                   refund_intent_id: str) -> list[Op]:
    """Spec 40 §Stage 5 and §Money storage (ADR-0008 decisions 93, 94): the
    per-holder `customer_funds` ledger and balance container, the local
    customer-funds cash, the load and withdraw demands with the postings and
    transfers they trigger when paid, the spend and refund postings and
    transfers, `Withdraw` forwarded to the funding rail, and a terminal
    `Onboard` intent (spec 97 §Kits); a fee may be triggered by `Onboard`.
    The purchase and refund ids the profile posts on are declared as
    incoming intents with no onward route (ADR-0012 decision 37), so that
    the posting triggers are known to the loader before any channel
    forwards them (`E_FEE_TRIGGER_UNKNOWN`, ADR-0008 decision 102). An
    instrument is the last product of a purchase either way: it runs the
    same stages on a declared id with no destination as on an id its profile
    does not declare. Settlement and fee payments are sourced from the two
    claims at the correspondent."""
    own = _role(self_product_role)
    holder = _role(CTX_HOLDER_PLACEHOLDER)
    settlement_claim = {"custodian_role": CORRESPONDENT_ROLE, "claim_ref": settlement_claim_ref}
    fee_claim = {"custodian_role": CORRESPONDENT_ROLE, "claim_ref": fee_claim_ref}

    def ledger(ledger_ref: str, *tail: str) -> Op:
        return ("add_ledger", {"pipeline_profile_id": profile_id, "ledger_ref": ledger_ref,
                               "path_pattern": _path("Funds", own, *tail)})

    def posting(trigger_id: str, source: str, destination: str) -> Op:
        return ("add_posting_rule", {
            "pipeline_profile_id": profile_id, "trigger_id": trigger_id,
            "source_ledger_ref": source, "destination_ledger_ref": destination,
            "value_date_policy": SAME_DAY})

    def into_balance(trigger_id: str) -> Op:
        return ("add_asset_transfer", {
            "pipeline_profile_id": profile_id, "trigger_id": trigger_id,
            "source_claim": dict(settlement_claim),
            "destination_container_ref": balance_container_ref, "value_date_policy": SAME_DAY})

    def out_of_balance(trigger_id: str) -> Op:
        return ("add_asset_transfer", {
            "pipeline_profile_id": profile_id, "trigger_id": trigger_id,
            "source_container_ref": balance_container_ref,
            "destination_claim": dict(settlement_claim), "value_date_policy": SAME_DAY})

    customer, settlement = CUSTOMER_FUNDS_LEDGER_REF, SETTLEMENT_FUNDS_LEDGER_REF
    return [
        create_profile(profile_id),
        *forwarding_intents(profile_id, [(WITHDRAW_ROOT, withdraw_payout_intent_id)],
                            FUNDING_RAIL_ROLE),
        terminal_intent(profile_id, ONBOARD_ROOT),
        terminal_intent(profile_id, spend_intent_id),
        terminal_intent(profile_id, refund_intent_id),
        ledger(customer, "Customer", holder),
        ledger(settlement, "Settlement"),
        ledger(WITHDRAWN_FUNDS_LEDGER_REF, "Withdrawn"),
        posting(spend_intent_id, customer, settlement),
        posting(refund_intent_id, settlement, customer),
        posting(SD_LOAD_RAIL_TO_ISSUER, settlement, customer),
        posting(WITHDRAW_ROOT, customer, settlement),
        posting(SD_WITHDRAW_ISSUER_TO_RAIL, settlement, WITHDRAWN_FUNDS_LEDGER_REF),
        ("add_container", {"pipeline_profile_id": profile_id, "container_ref": balance_container_ref,
                           "path_pattern": _path("Container", own, "Customer", holder)}),
        ("add_container", {"pipeline_profile_id": profile_id,
                           "container_ref": CUSTOMER_FUNDS_CASH_CONTAINER_REF,
                           "path_pattern": _path("Container", own, "Customer-Cash")}),
        into_balance(SD_LOAD_RAIL_TO_ISSUER),
        out_of_balance(SD_WITHDRAW_ISSUER_TO_RAIL),
        out_of_balance(spend_intent_id),
        into_balance(refund_intent_id),
        ("add_settlement_demand_sequence", {"pipeline_profile_id": profile_id,
                                            "sequence_id": demand_sequence_id}),
        _funding_demand(profile_id, demand_sequence_id, SD_LOAD_RAIL_TO_ISSUER,
                        [SD_LOAD_POP_TO_RAIL], self_product_role, FUNDING_RAIL_ROLE),
        _funding_demand(profile_id, demand_sequence_id, SD_WITHDRAW_ISSUER_TO_RAIL,
                        [WITHDRAW_ROOT], FUNDING_RAIL_ROLE, self_product_role),
        ("add_payment_policy", {"pipeline_profile_id": profile_id, "applies_to_category": FEE_CATEGORY,
                                "source_claim": dict(fee_claim)}),
        ("add_payment_policy", {"pipeline_profile_id": profile_id,
                                "applies_to_category": DEMAND_CATEGORY,
                                "source_claim": dict(settlement_claim)}),
        # Spec 40 §Money storage: the settlement ledger maps to the settlement claim.
        ("add_ledger_map", {"pipeline_profile_id": profile_id, "ledger_ref": settlement,
                            "custodian_role": CORRESPONDENT_ROLE, "claim_ref": settlement_claim_ref,
                            "mapping_mode": "aggregate"}),
    ]


def receipt_container(profile_id: str, *, self_product_role: str, container_ref: str) -> list[Op]:
    """The container a path sink receives its fees in, and the `fee` payment
    policy that names it (ADR-0008 decision 81)."""
    return [
        ("add_container", {"pipeline_profile_id": profile_id, "container_ref": container_ref,
                           "path_pattern": _path("Container", _role(self_product_role), "Settlement")}),
        ("add_payment_policy", {"pipeline_profile_id": profile_id, "applies_to_category": FEE_CATEGORY,
                                "source_container_ref": container_ref}),
    ]


def scheme_settlement(profile_id: str, *, self_product_role: str, container_ref: str,
                      demand_sequence_id: str, purchase_demand_id: str, refund_demand_id: str,
                      purchase_trigger_id: str, refund_trigger_id: str,
                      terms: dict[str, Any]) -> list[Op]:
    """Spec 97 §Settlement in the four-party kit: on the scheme's profile, one
    container that is not context-scoped, the `settlement_demand` and `fee`
    payment policies sourced from it, and the two demands. The purchase demand
    is owed by the instrument to the scheme's product, the refund demand the
    reverse; both are for the whole amount, netted, and share `terms`, so
    that they net (ADR-0005 decision 45). No non-payment sequence."""
    return [
        ("add_container", {"pipeline_profile_id": profile_id, "container_ref": container_ref,
                           "path_pattern": _path("Container", _role(self_product_role), "Settlement")}),
        ("add_payment_policy", {"pipeline_profile_id": profile_id,
                                "applies_to_category": DEMAND_CATEGORY,
                                "source_container_ref": container_ref}),
        # ADR-0008 decision 81: the receipt of a scheme fee and of a penalty fee.
        ("add_payment_policy", {"pipeline_profile_id": profile_id, "applies_to_category": FEE_CATEGORY,
                                "source_container_ref": container_ref}),
        ("add_settlement_demand_sequence", {"pipeline_profile_id": profile_id,
                                            "sequence_id": demand_sequence_id}),
        _whole_amount_demand(profile_id, demand_sequence_id, purchase_demand_id,
                             [purchase_trigger_id], self_product_role, CTX_INSTRUMENT,
                             netting=True, terms=terms),
        _whole_amount_demand(profile_id, demand_sequence_id, refund_demand_id,
                             [refund_trigger_id], CTX_INSTRUMENT, self_product_role,
                             netting=True, terms=terms),
    ]


# -------------------------------------------------------------------- parties


def self_roles(vendor_id: str, product_id: str, *, self_agent_role: str,
               self_product_role: str) -> dict[str, dict[str, str]]:
    return {self_agent_role: {"agent_id": vendor_id}, self_product_role: {"product_id": product_id}}


def create_vendor(vendor_id: str, vendor_label: str, product: dict[str, Any],
                  operational: Optional[bool] = None) -> Op:
    args: dict[str, Any] = {"vendor_id": vendor_id, "vendor_label": vendor_label, "product": product}
    if operational is not None:
        args["operational"] = operational
    return ("create_vendor", args)


RAIL_LOAD_FEE_ID = FEE_FUNDING_RAIL_LOAD
